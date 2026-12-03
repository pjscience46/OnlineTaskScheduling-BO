"""Generate task parameters matching variable-size LIGO Pegasus DAG files.

Input:
    LIGO/graph_manifest.csv  (columns: Index, n)
    LIGO/GRAPHS/Ligo_output_1.csv, ...
Output:
    LIGO/Tasks/1.csv, LIGO/Tasks/2.csv, ...

Each output has a header `w,p,d,c` and EXACTLY n data rows.
The parameters follow the original single-resource experiment distributions:
    w = 10 ** U(2, 5)
    p = integer uniformly chosen from 1 to 1024 inclusive
    d = 10 ** U(-3, -0.5)
    c = 10 ** U(-6, -2)

Run from the OnlineTaskScheduling-BO project folder:
    python generate_ligo_matching_tasks.py
Or overwrite existing task CSVs after regenerating graphs:
    python generate_ligo_matching_tasks.py --overwrite
"""

from __future__ import annotations

import argparse
import csv
import os
import random
import re
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_LIGO_ROOT = PROJECT_DIR / "LIGO"
EDGE_RE = re.compile(r"^\s*(\d+)\s*->\s*(\d+)\s*;?\s*$")
COLUMNS = ["w", "p", "d", "c"]


def verify_graph(graph_path: Path, n: int) -> None:
    """Confirm numeric task IDs 1..n are present in the dependency graph."""
    if not graph_path.is_file():
        raise FileNotFoundError(f"Missing graph: {graph_path}")

    ids: set[int] = set()
    for line in graph_path.read_text(encoding="utf-8-sig").splitlines():
        match = EDGE_RE.fullmatch(line)
        if match:
            a, b = map(int, match.groups())
            if a == b:
                raise ValueError(f"Self-dependency in {graph_path.name}: {a}")
            ids.update((a, b))
        elif line.strip() not in ("", "digraph G {", "}") and not line.lstrip().startswith("//"):
            raise ValueError(f"Unexpected graph line in {graph_path.name}: {line!r}")

    expected = set(range(1, n + 1))
    if ids != expected:
        missing = sorted(expected - ids)
        extra = sorted(ids - expected)
        raise ValueError(
            f"{graph_path.name}: manifest says n={n}, but graph IDs do not match. "
            f"Missing: {missing[:10]}, extra: {extra[:10]}"
        )


def verify_existing_tasks(task_path: Path, n: int) -> None:
    with task_path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = next(reader, None)
        if header != COLUMNS:
            raise ValueError(f"{task_path}: expected header {COLUMNS}, got {header}")
        rows = 0
        for row in reader:
            if len(row) != 4:
                raise ValueError(f"{task_path}: row {rows + 2} does not have 4 columns")
            float(row[0]); int(row[1]); float(row[2]); float(row[3])
            rows += 1
    if rows != n:
        raise ValueError(f"{task_path}: has {rows} tasks; expected {n}. Use --overwrite.")


def generate_task_file(task_path: Path, n: int, seed: int) -> None:
    """Use a separate deterministic random stream for each graph."""
    rng = random.Random(seed)
    temp_path = task_path.with_suffix(".csv.tmp")
    try:
        with temp_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(COLUMNS)
            for _ in range(n):
                w = 10 ** rng.uniform(2.0, 5.0)
                p = rng.randint(1, 1024)
                d = 10 ** rng.uniform(-3.0, -0.5)
                c = 10 ** rng.uniform(-6.0, -2.0)
                writer.writerow((w, p, d, c))
        os.replace(temp_path, task_path)
    finally:
        if temp_path.exists():
            temp_path.unlink()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ligo-root", type=Path, default=DEFAULT_LIGO_ROOT)
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--overwrite", action="store_true", help="Replace existing task-parameter files")
    args = ap.parse_args()

    root = args.ligo_root.expanduser().resolve()
    manifest = root / "graph_manifest.csv"
    if not manifest.is_file():
        ap.error(f"Manifest not found: {manifest}. Run graph generation first.")

    with manifest.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not {"Index", "n"}.issubset(reader.fieldnames or []):
            ap.error("Manifest must contain Index and n columns")
        rows = list(reader)

    if not rows:
        ap.error("The graph manifest has no rows")

    items = []
    used_indices = set()
    for row in rows:
        index, n = int(row["Index"]), int(row["n"])
        if index <= 0 or n <= 0 or index in used_indices:
            raise ValueError(f"Invalid/duplicate Index or n: Index={index}, n={n}")
        used_indices.add(index)
        items.append((index, n))
    items.sort()

    # Validate ALL graphs before creating task files.
    for index, n in items:
        graph_path = root / "GRAPHS" / f"Ligo_output_{index}.csv"
        verify_graph(graph_path, n)

    out_dir = root / "Tasks"
    out_dir.mkdir(exist_ok=True, parents=True)
    created = skipped = 0
    for index, n in items:
        dest = out_dir / f"{index}.csv"
        if dest.exists() and not args.overwrite:
            verify_existing_tasks(dest, n)
            skipped += 1
            print(f"[SKIP] {dest.name}: existing {n} tasks checked")
            continue

        # Independent deterministic data for each graph index.
        generate_task_file(dest, n, args.seed + index * 1_000_003)
        verify_existing_tasks(dest, n)
        created += 1
        print(f"[OK] Graph {index}: n={n} -> Tasks/{index}.csv")

    print(f"\nFinished: created={created}, skipped={skipped}, total={len(items)}")
    print(f"Task files: {out_dir}")
    print("Graph files and graph_manifest.csv were not changed.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, FileNotFoundError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
