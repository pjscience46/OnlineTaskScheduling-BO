"""Generate independent task parameters for Pegasus CyberShake DAGs.

Reads:
    CYBER/GRAPHS/Cyber_output_<index>.csv
    CYBER/graph_manifest.csv  (if available)

Writes:
    CYBER/Tasks/<index>.csv

Each task file contains a header (w,p,d,c) and exactly one row for
*each node* in the matching graph, including odd- and even-sized DAGs.

Distributions (same experiment ranges):
    w = 10 ** Uniform(2, 5)
    p = UniformInteger(1, 1024)
    d = 10 ** Uniform(-0.5, -3)
    c = 10 ** Uniform(-2, -6)

Examples (from the project directory):
    python generate_cyber_tasks.py
    python generate_cyber_tasks.py --count 4
    python generate_cyber_tasks.py --overwrite --seed 2027
    python generate_cyber_tasks.py --cyber-root CYBER_TEST

Only Python's standard library is used. Workflow graphs and DAX files
are never changed.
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

PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_CYBER_ROOT = PROJECT_DIR / "CYBER"

GRAPH_FILENAME = re.compile(r"Cyber_output_(\d+)\.csv\Z", re.IGNORECASE)
EDGE_LINE = re.compile(r"\s*(\d+)\s*->\s*(\d+)\s*;?\s*\Z")
CSV_COLUMNS = ["w", "p", "d", "c"]


def count_nodes(graph_csv: Path) -> int:
    """Count exact DAG node IDs from Pegasus's edge-only DOT-style CSV."""
    nodes: set[int] = set()
    with graph_csv.open("r", encoding="utf-8-sig") as handle:
        for line_no, raw in enumerate(handle, 1):
            line = raw.strip()
            if not line or line.startswith(("//", "#")) or line in ("digraph G {", "}"):
                continue
            match = EDGE_LINE.fullmatch(line)
            if match is None:
                raise ValueError(
                    f"Unexpected graph content at {graph_csv.name}:{line_no}: {line!r}"
                )
            source, target = map(int, match.groups())
            if source < 1 or target < 1 or source == target:
                raise ValueError(f"Invalid edge in {graph_csv.name}:{line_no}")
            nodes.update((source, target))

    if not nodes:
        raise ValueError(f"No task nodes found in {graph_csv}")

    expected_ids = set(range(1, max(nodes) + 1))
    if nodes != expected_ids:
        raise ValueError(
            f"{graph_csv.name} has missing/isolated numeric task IDs. "
            "This edge-only format cannot safely count isolated tasks."
        )
    return len(nodes)


def read_graphs(cyber_root: Path) -> list[tuple[int, int]]:
    graph_dir = cyber_root / "GRAPHS"
    if not graph_dir.is_dir():
        raise FileNotFoundError(f"Missing CyberShake graph folder: {graph_dir}")

    graphs = {}
    for path in graph_dir.iterdir():
        if path.is_file():
            match = GRAPH_FILENAME.fullmatch(path.name)
            if match:
                index = int(match.group(1))
                if index in graphs:
                    raise ValueError(f"Duplicate graph index {index} in {graph_dir}")
                graphs[index] = path

    if not graphs:
        raise FileNotFoundError(f"No Cyber_output_<index>.csv files in {graph_dir}")

    manifest_file = cyber_root / "graph_manifest.csv"
    manifest_counts = {}
    if manifest_file.is_file():
        with manifest_file.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not {"Index", "n"}.issubset(reader.fieldnames or []):
                raise ValueError(f"Manifest must contain Index and n columns: {manifest_file}")
            for row in reader:
                index = int(row["Index"])
                n = int(row["n"])
                if index in manifest_counts:
                    raise ValueError(f"Duplicate graph {index} in manifest")
                manifest_counts[index] = n

    output = []
    for index, path in sorted(graphs.items()):
        actual = count_nodes(path)
        if index in manifest_counts and manifest_counts[index] != actual:
            raise ValueError(
                f"Task-count mismatch for {path.name}: "
                f"manifest n={manifest_counts[index]}, graph n={actual}"
            )
        if manifest_counts and index not in manifest_counts:
            raise ValueError(f"Graph {path.name} is missing from graph_manifest.csv")
        output.append((index, actual))

    if manifest_counts and set(manifest_counts) != set(graphs):
        extra = sorted(set(manifest_counts) - set(graphs))
        raise ValueError(f"Manifest contains graphs that are missing from GRAPHS: {extra}")

    return output


def generate_task(rng: random.Random) -> tuple[float, int, float, float]:
    """Generate one independent task with the specified parameter ranges."""
    w = 10 ** rng.uniform(2, 5)
    p = rng.randint(1, 1024)
    d = 10 ** rng.uniform(-0.5, -3)
    c = 10 ** rng.uniform(-2, -6)
    return w, p, d, c


def validate_task_file(path: Path, expected_count: int) -> None:
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.reader(handle)
        if next(reader, None) != CSV_COLUMNS:
            raise ValueError(f"Wrong task CSV header in {path}; expected {CSV_COLUMNS}")

        count = 0
        for count, row in enumerate(reader, start=1):
            if len(row) != 4:
                raise ValueError(f"Invalid task row {count} in {path}")
            w, p, d, c = (float(x) for x in row)
            if not all(math.isfinite(x) for x in (w, p, d, c)):
                raise ValueError(f"Non-finite value in row {count} of {path}")
            if not (100 <= w <= 100000 and p.is_integer() and 1 <= p <= 1024
                    and 1e-3 <= d <= 10 ** (-0.5) and 1e-6 <= c <= 1e-2):
                raise ValueError(f"Out-of-range value in row {count} of {path}")

    if count != expected_count:
        raise ValueError(f"{path} contains {count} tasks, expected {expected_count}")


def write_task_file(path: Path, task_count: int, seed: int) -> None:
    rng = random.Random(seed)
    temporary = path.with_suffix(".csv.tmp")
    try:
        with temporary.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(CSV_COLUMNS)
            for _ in range(task_count):
                writer.writerow(generate_task(rng))
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--cyber-root", type=Path, default=DEFAULT_CYBER_ROOT,
                        help="CyberShake dataset folder (default: CYBER beside this script)")
    parser.add_argument("--count", type=int, default=None,
                        help="Generate task files for the first N graphs")
    parser.add_argument("--seed", type=int, default=2026,
                        help="Seed for reproducible, independent task values")
    parser.add_argument("--overwrite", action="store_true",
                        help="Replace existing CYBER/Tasks/*.csv files")
    args = parser.parse_args()

    if args.count is not None and args.count < 1:
        parser.error("--count must be positive")

    root = args.cyber_root.expanduser().resolve()
    graphs = read_graphs(root)
    if args.count is not None:
        graphs = graphs[:args.count]

    task_dir = root / "Tasks"
    task_dir.mkdir(parents=True, exist_ok=True)

    created = skipped = 0
    for index, n in graphs:
        out = task_dir / f"{index}.csv"
        if out.exists() and not args.overwrite:
            validate_task_file(out, n)
            skipped += 1
            print(f"[SKIP] CYBER/Tasks/{index}.csv ({n} rows already valid)")
            continue

        # Stable independent RNG per graph. The graph's index determines its stream.
        task_seed = args.seed + index * 1_000_003
        write_task_file(out, n, task_seed)
        validate_task_file(out, n)
        print(f"[OK] Cyber_output_{index}.csv: {n} graph nodes -> Tasks/{index}.csv")
        created += 1

    print(f"\nFinished: {created} files generated, {skipped} skipped, {len(graphs)} checked")
    print(f"Task files: {task_dir}")
    print("No graph files, DAX files, or processor assignments were modified.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
