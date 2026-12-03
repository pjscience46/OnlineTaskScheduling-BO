"""Generate 100 size-stratified, structurally diverse LIGO DAGs.

Uses the ORIGINAL, UNMODIFIED Pegasus WorkflowGenerator 'bharathi' Java code.
Each graph has a distinct EVEN task count from 100 through 1000.
For each selected task count, generate 20 candidate DAX files and choose one
with greater novelty in level widths, bottleneck widths and branching.

Outputs (relative to this script):
    LIGO/GRAPHS/Ligo_output_1.csv ... Ligo_output_100.csv
    LIGO/ORIGINAL/Ligo_output_1.dax ... Ligo_output_100.dax
    LIGO/graph_manifest.csv

The .csv graph files deliberately contain DOT-style 'digraph G { ... }' data,
as required by the existing scheduler. No task-parameter files are created.

Examples:
    python generate_ligo_100_stronger_diversity.py --count 3 --candidates 3 --output-root LIGO_TEST
    python generate_ligo_100_stronger_diversity.py --candidates 20 --overwrite

The Python random seed controls *task count selection*. Pegasus's internal
Java RNG is not seeded here; reruns may generate different DAGs.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import heapq
import math
import os
import random
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

HERE = Path(__file__).resolve().parent
PEGASUS_BHARATHI = Path(r"C:\Thesis\Paper2\JPDC_Reviews\WorkflowGenerator\bharathi")
DEFAULT_OUTPUT = HERE / "LIGO"
MIN_N, MAX_N = 100, 1000


def local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


@dataclass
class Graph:
    dax: str
    n: int
    edges: tuple[tuple[int, int], ...]
    widths: tuple[int, ...]
    edge_stage_counts: tuple[int, ...]
    signature: tuple[float, ...]
    sha256: str


def parse_dax(dax: str) -> tuple[int, tuple[tuple[int, int], ...]]:
    """Parse Pegasus DAX; return valid DAG edges with topological IDs 1..n."""
    root = ET.fromstring(dax)
    if local_tag(root.tag) != "adag":
        raise ValueError("Java output is not a Pegasus <adag> workflow")

    original_ids = [e.attrib.get("id") for e in root.iter() if local_tag(e.tag) == "job"]
    if not original_ids or any(not v for v in original_ids) or len(set(original_ids)) != len(original_ids):
        raise ValueError("Invalid or duplicate Pegasus job IDs")

    original_pos = {name: i for i, name in enumerate(original_ids)}
    dependencies: set[tuple[int, int]] = set()
    for e in root.iter():
        if local_tag(e.tag) != "child":
            continue
        child = e.attrib.get("ref")
        if child not in original_pos:
            raise ValueError(f"Unknown child: {child}")
        for p in e:
            if local_tag(p.tag) != "parent":
                continue
            parent = p.attrib.get("ref")
            if parent not in original_pos or parent == child:
                raise ValueError(f"Invalid parent: {parent}")
            dependencies.add((original_pos[parent], original_pos[child]))

    n = len(original_ids)
    successors = [[] for _ in range(n)]
    indegree = [0] * n
    for u, v in dependencies:
        successors[u].append(v)
        indegree[v] += 1

    ready = [i for i, deg in enumerate(indegree) if deg == 0]
    heapq.heapify(ready)
    order = []
    while ready:
        u = heapq.heappop(ready)
        order.append(u)
        for v in successors[u]:
            indegree[v] -= 1
            if indegree[v] == 0:
                heapq.heappush(ready, v)
    if len(order) != n:
        raise ValueError("Pegasus output contains a directed cycle")

    topological_index = {old: i + 1 for i, old in enumerate(order)}
    edges = tuple(sorted((topological_index[u], topological_index[v]) for u, v in dependencies))

    # The scheduler's existing DOT-like edge format cannot represent isolated
    # jobs; fail loudly instead of silently losing such tasks.
    present = {x for edge in edges for x in edge}
    if len(present) != n:
        raise ValueError(f"{n - len(present)} isolated tasks cannot be represented by edge-only CSV")
    return n, edges


def describe_graph(dax: str, expected_n: int) -> Graph:
    n, edges = parse_dax(dax)
    if n != expected_n:
        raise ValueError(f"Requested {expected_n} tasks; got {n}")

    succ = [[] for _ in range(n)]
    indeg = [0] * n
    outdeg = [0] * n
    levels = [0] * n
    for u1, v1 in edges:
        u, v = u1 - 1, v1 - 1
        succ[u].append(v)
        indeg[v] += 1
        outdeg[u] += 1

    # Task labels are topologically sorted; longest-path levels are exact.
    for u in range(n):
        for v in succ[u]:
            levels[v] = max(levels[v], levels[u] + 1)

    depth = max(levels) + 1
    widths = tuple(levels.count(k) for k in range(depth))
    if depth != 6:
        # The old LIGO model is a 6-stage model. If its generated graph ever
        # differs, it is still valid, but the result is explicitly reported.
        print(f"  Warning: generated n={n} graph has {depth} DAG levels, expected 6", flush=True)

    transitions = [0] * max(depth - 1, 0)
    skip_edges = 0
    for u1, v1 in edges:
        a, b = levels[u1 - 1], levels[v1 - 1]
        if b == a + 1:
            transitions[a] += 1
        else:
            skip_edges += 1

    # All features below are size-normalized, so large graphs are not
    # automatically scored as more structurally diverse than small graphs.
    # The six level proportions are strongly weighted, addressing the
    # repeated first-stage width observed in graphs 85 and 96.
    padded_widths = (list(widths) + [0] * 6)[:6]
    padded_transition = (transitions + [0] * 5)[:5]
    signature = (
        *(2.5 * w / n for w in padded_widths),
        *(1.2 * e / n for e in padded_transition),
        0.5 * len(edges) / n,
        0.7 * sum(d >= 2 for d in outdeg) / n,
        0.7 * sum(d >= 5 for d in outdeg) / n,
        0.7 * sum(d >= 2 for d in indeg) / n,
        0.7 * sum(d >= 5 for d in indeg) / n,
        0.4 * sum(d == 0 for d in indeg) / n,
        0.4 * sum(d == 0 for d in outdeg) / n,
        0.4 * skip_edges / n,
        0.4 * (depth / 6),
    )

    return Graph(
        dax=dax.rstrip() + "\n", n=n, edges=edges,
        widths=widths, edge_stage_counts=tuple(transitions),
        signature=signature,
        sha256=hashlib.sha256(repr(edges).encode("utf-8")).hexdigest(),
    )


def profile_distance(a: Graph, b: Graph) -> float:
    """Shape distance; penalize repeated first-stage and bottleneck widths."""
    d = math.sqrt(sum((x - y) ** 2 for x, y in zip(a.signature, b.signature)))
    # Width collisions mattered in graphs 85/96.  A matching initial width
    # substantially reduces novelty even if graph sizes differ.
    if a.widths[0] == b.widths[0]:
        d *= 0.40
    if len(a.widths) >= 6 and len(b.widths) >= 6:
        if a.widths[2] == b.widths[2]:  # upper Thinca bottleneck
            d *= 0.75
        if a.widths[5] == b.widths[5]:  # final Thinca bottleneck
            d *= 0.90
    return d


def select_candidate(candidates: Sequence[Graph], selected: Sequence[Graph]) -> tuple[int, float, int | None]:
    """Greedy maximin novelty against ALL graphs already selected."""
    if not selected:
        # Start from a representative candidate, not a pathological outlier.
        scores = [sum(profile_distance(c, other) for other in candidates) for c in candidates]
        return min(range(len(candidates)), key=scores.__getitem__), 0.0, None

    scores = []
    for c in candidates:
        scores.append(min((profile_distance(c, prev), i + 1) for i, prev in enumerate(selected)))
    i = max(range(len(candidates)), key=lambda j: scores[j][0])
    return i, scores[i][0], scores[i][1]


def sample_task_counts(count: int, seed: int) -> list[int]:
    """Stratify 100..1000, choosing one unique even size per interval."""
    values = list(range(MIN_N, MAX_N + 1, 2))
    if not 1 <= count <= len(values):
        raise ValueError(f"--count must be between 1 and {len(values)}")
    rng = random.Random(seed)
    chosen = []
    for i in range(count):
        lo = i * len(values) // count
        hi = (i + 1) * len(values) // count
        chosen.append(rng.choice(values[lo:hi]))
    rng.shuffle(chosen)
    assert len(set(chosen)) == count
    return chosen


def compiled_classpath(root: Path) -> str:
    classes = root / "classes"
    jars = sorted((root / "lib").glob("*.jar"))
    if not classes.is_dir() or not jars:
        raise FileNotFoundError(
            f"Expected compiled classes and lib/*.jar in {root}. "
            "Check --pegasus-root and run 'ant compile' inside the bharathi folder."
        )
    return os.pathsep.join([str(classes), *(str(jar) for jar in jars)])


def generate_candidate(n: int, cp: str, java: str, retries: int) -> Graph:
    command = [java, "-cp", cp, "simulation.generator.AppGenerator", "-a", "LIGO", "-n", str(n)]
    error = ""
    for _ in range(retries):
        try:
            result = subprocess.run(
                command, check=True, capture_output=True, text=True,
                encoding="utf-8", errors="replace",
            )
            return describe_graph(result.stdout, n)
        except subprocess.CalledProcessError as exc:
            error = (exc.stderr or exc.stdout or str(exc)).strip()[-1200:]
        except (OSError, ValueError, ET.ParseError) as exc:
            error = str(exc)
    raise RuntimeError(f"Pegasus failed for n={n}: {error}")


def write_dot(edges: Sequence[tuple[int, int]]) -> str:
    return "digraph G {\n" + "".join(f"  {u} -> {v} \n" for u, v in edges) + "}\n"


def run(args: argparse.Namespace) -> None:
    if args.candidates < 1 or args.retries < 1:
        raise ValueError("--candidates and --retries must be positive")
    sizes = sample_task_counts(args.count, args.seed)
    cp = compiled_classpath(args.pegasus_root)
    root = args.output_root
    graph_dir, dax_dir = root / "GRAPHS", root / "ORIGINAL"
    manifest = root / "graph_manifest.csv"

    # Do not silently overwrite the user's previous experimental dataset.
    existing = [graph_dir / f"Ligo_output_{i}.csv" for i in range(1, args.count + 1)]
    if (any(p.exists() for p in existing) or manifest.exists()) and not args.overwrite:
        raise FileExistsError(
            f"Existing LIGO dataset in {root}. Supply --overwrite or use --output-root LIGO_NEW."
        )
    root.mkdir(parents=True, exist_ok=True)

    print(f"Pegasus: {args.pegasus_root}", flush=True)
    print(f"Output: {root}", flush=True)
    print(f"Instances: {args.count} | candidates per size: {args.candidates} | seed: {args.seed}", flush=True)
    print("Only EVEN task counts; selection emphasizes six-level structure and branching.", flush=True)

    chosen: list[Graph] = []
    records = []
    with tempfile.TemporaryDirectory(prefix="ligo_diverse_", dir=root) as tmp:
        stage = Path(tmp)
        (stage / "GRAPHS").mkdir()
        (stage / "ORIGINAL").mkdir()

        for index, n in enumerate(sizes, 1):
            candidates: list[Graph] = []
            hashes = set()
            attempts = 0
            max_attempts = args.candidates * 3
            while len(candidates) < args.candidates and attempts < max_attempts:
                attempts += 1
                c = generate_candidate(n, cp, args.java, args.retries)
                if c.sha256 in hashes:
                    continue
                hashes.add(c.sha256)
                candidates.append(c)

            if not candidates:
                raise RuntimeError(f"No valid candidates generated for n={n}")

            best_index, diversity_score, nearest = select_candidate(candidates, chosen)
            best = candidates[best_index]
            chosen.append(best)

            name = f"Ligo_output_{index}"
            (stage / "GRAPHS" / f"{name}.csv").write_text(write_dot(best.edges), encoding="utf-8")
            (stage / "ORIGINAL" / f"{name}.dax").write_text(best.dax, encoding="utf-8")
            row = {
                "Index": index, "n": n, "edges": len(best.edges),
                "num_levels": len(best.widths),
                **{f"level_{k + 1}_tasks": best.widths[k] if k < len(best.widths) else 0 for k in range(6)},
                "edge_transitions": "|".join(str(x) for x in best.edge_stage_counts),
                "sources": best.widths[0],
                "sinks": best.n - len({u for u, _ in best.edges}),
                "selected_candidate": best_index + 1,
                "unique_candidates": len(candidates),
                "novelty_score": round(diversity_score, 6),
                "closest_previous_graph": nearest if nearest is not None else "",
                "graph_file": f"GRAPHS/{name}.csv",
                "dax_file": f"ORIGINAL/{name}.dax",
                "graph_sha256": best.sha256, "python_seed": args.seed,
            }
            records.append(row)
            print(
                f"[{index:3d}/{args.count}] {name}.csv | n={n:4d} "
                f"| levels={','.join(map(str, best.widths))} "
                f"| edges={len(best.edges)} | candidates={len(candidates)} "
                f"| novelty={diversity_score:.3f}", flush=True,
            )
            if len(candidates) < args.candidates:
                print(f"  Warning: found only {len(candidates)} unique candidates in {attempts} trials", flush=True)

        fieldnames = list(records[0])
        with (stage / "graph_manifest.csv").open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(records)

        graph_dir.mkdir(parents=True, exist_ok=True)
        dax_dir.mkdir(parents=True, exist_ok=True)
        for index in range(1, args.count + 1):
            name = f"Ligo_output_{index}"
            os.replace(stage / "GRAPHS" / f"{name}.csv", graph_dir / f"{name}.csv")
            os.replace(stage / "ORIGINAL" / f"{name}.dax", dax_dir / f"{name}.dax")
        os.replace(stage / "graph_manifest.csv", manifest)

    print(f"\nSaved {args.count} selected DAGs to {graph_dir}")
    print(f"Details: {manifest}")
    print("Task-parameter CSVs were NOT generated. Match each task file to manifest n.")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--pegasus-root", type=Path, default=PEGASUS_BHARATHI)
    p.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT)
    p.add_argument("--count", type=int, default=100)
    p.add_argument("--candidates", type=int, default=20)
    p.add_argument("--seed", type=int, default=2026)
    p.add_argument("--java", default="java")
    p.add_argument("--retries", type=int, default=8)
    p.add_argument("--overwrite", action="store_true")
    args = p.parse_args()
    args.pegasus_root = args.pegasus_root.expanduser().resolve()
    args.output_root = args.output_root.expanduser().resolve()
    try:
        run(args)
    except (OSError, ValueError, FileNotFoundError, FileExistsError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
