"""Generate NEW task parameters for Pegasus Montage workflow graphs.

Input (from generate_montage_diverse_independent.py):
    Montage/graph_manifest.csv
    Montage/GRAPHS/Montage_output_<index>.csv

Output:
    Montage/Tasks/<index>.csv

Each CSV contains one header line: w,p,d,c
and exactly one data row per node of the corresponding graph.

Task distributions:
    w = 10**U(2,5)
    p = UniformInteger(1,1024)
    d = 10**U(-0.5,-3)
    c = 10**U(-2,-6)

All samples are freshly generated, with an independent RNG stream per graph.
No third-party packages or Java are needed to generate task attributes.

Examples:
    python generate_montage_tasks.py
    python generate_montage_tasks.py --count 3
    python generate_montage_tasks.py --overwrite
    python generate_montage_tasks.py --montage-root Montage_TEST --seed 15
"""
from __future__ import annotations

import argparse
import csv
import math
import os
import random
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_Montage_ROOT = SCRIPT_DIR / "Montage"
GRAPH_NAME = re.compile(r"Montage_output_(\d+)\.csv$", re.IGNORECASE)
EDGE = re.compile(r"\s*(\d+)\s*->\s*(\d+)\s*;?\s*")
FIELDS = ["w", "p", "d", "c"]


def count_graph_nodes(graph_path: Path) -> int:
    """Read the DAGGEN-style Pegasus graph CSV; verify task IDs 1..n."""
    ids: set[int] = set()
    for line_number, line in enumerate(graph_path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith(("//", "#")) or line in {"digraph G {", "}"}:
            continue
        match = EDGE.fullmatch(line)
        if match is None:
            raise ValueError(f"Unexpected line {line_number} in {graph_path}: {line!r}")
        parent, child = map(int, match.groups())
        if parent < 1 or child < 1 or parent == child:
            raise ValueError(f"Invalid edge on line {line_number} in {graph_path}")
        ids.update((parent, child))
    if not ids:
        raise ValueError(f"No graph edges found: {graph_path}")
    n = max(ids)
    if ids != set(range(1, n + 1)):
        raise ValueError(f"Missing node IDs in {graph_path.name}; expected consecutive IDs 1..{n}")
    return n


def get_graphs(root: Path) -> list[tuple[int, int]]:
    graph_dir = root / "GRAPHS"
    if not graph_dir.is_dir():
        raise FileNotFoundError(f"Graph directory not found: {graph_dir}")

    manifest = root / "graph_manifest.csv"
    records: list[tuple[int, int]] = []
    if manifest.is_file():
        with manifest.open(newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            if not {"Index", "n"}.issubset(reader.fieldnames or []):
                raise ValueError(f"{manifest} must have Index,n columns")
            records = [(int(row["Index"]), int(row["n"])) for row in reader]
    else:
        # Fallback when a manifest has not been created.
        for graph in graph_dir.glob("Montage_output_*.csv"):
            match = GRAPH_NAME.fullmatch(graph.name)
            if match:
                records.append((int(match.group(1)), count_graph_nodes(graph)))

    if not records:
        raise FileNotFoundError(f"No Montage graphs found in {graph_dir}")

    indexes = [index for index, _ in records]
    if len(indexes) != len(set(indexes)) or any(index < 1 for index in indexes):
        raise ValueError("Graph index values must be unique positive integers")

    for index, expected_n in records:
        graph = graph_dir / f"Montage_output_{index}.csv"
        if not graph.is_file():
            raise FileNotFoundError(f"Graph not found: {graph}")
        actual_n = count_graph_nodes(graph)
        if expected_n != actual_n:
            raise ValueError(
                f"Mismatch for {graph.name}: manifest n={expected_n}, "
                f"graph has {actual_n} nodes"
            )

    return sorted(records)


def generate_task(rng: random.Random) -> tuple[float, int, float, float]:
    """Sample an independent task from the requested parameter ranges."""
    w = 10 ** rng.uniform(2, 5)
    p = rng.randint(1, 1024)
    d = 10 ** rng.uniform(-0.5, -3)
    c = 10 ** rng.uniform(-2, -6)
    return (w, p, d, c)


def validate_task_csv(path: Path, required_n: int) -> None:
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        if next(reader, None) != FIELDS:
            raise ValueError(f"Incorrect header in {path}; expected {FIELDS}")
        count = 0
        for count, row in enumerate(reader, start=1):
            if len(row) != 4:
                raise ValueError(f"{path}: task row {count} does not contain four values")
            w, p, d, c = map(float, row)
            if not all(map(math.isfinite, (w, p, d, c))) or not p.is_integer():
                raise ValueError(f"{path}: invalid numeric value in row {count}")
            if not (1e2 <= w <= 1e5 and 1 <= p <= 1024 and 1e-3 <= d <= 10**(-0.5)
                    and 1e-6 <= c <= 1e-2):
                raise ValueError(f"{path}: out-of-range value in task row {count}")
    if count != required_n:
        raise ValueError(f"{path}: found {count} tasks; expected {required_n}")


def write_tasks(path: Path, n: int, seed: int) -> None:
    rng = random.Random(seed)
    temp = path.with_suffix(".csv.tmp")
    try:
        with temp.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(FIELDS)
            for _ in range(n):
                writer.writerow(generate_task(rng))
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--montage-root", type=Path, default=DEFAULT_Montage_ROOT)
    ap.add_argument("--count", type=int, help="Generate tasks for only the first N graphs")
    ap.add_argument("--seed", type=int, default=2026, help="Random seed for reproducible output")
    ap.add_argument("--overwrite", action="store_true", help="Regenerate existing task files")
    args = ap.parse_args()

    graphs = get_graphs(args.montage_root.expanduser().resolve())
    if args.count is not None:
        if args.count < 1:
            ap.error("--count must be positive")
        graphs = graphs[:args.count]

    task_dir = args.montage_root.expanduser().resolve() / "Tasks"
    task_dir.mkdir(parents=True, exist_ok=True)
    created = skipped = 0
    for index, n in graphs:
        destination = task_dir / f"{index}.csv"
        if destination.exists() and not args.overwrite:
            validate_task_csv(destination, n)
            skipped += 1
            print(f"[SKIP] Tasks/{index}.csv: existing {n} tasks validated")
            continue
        # Different reproducible random stream for every Montage graph.
        write_tasks(destination, n, args.seed + index * 1_000_003)
        validate_task_csv(destination, n)
        created += 1
        print(f"[OK] Montage_output_{index}.csv: {n} nodes -> Tasks/{index}.csv")
    print(f"\nDone: {created} generated, {skipped} existing, {len(graphs)} graphs")
    print(f"Output: {task_dir}")
    print("Graph/DAX files and processor configurations were not changed.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
