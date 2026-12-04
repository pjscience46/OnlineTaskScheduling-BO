"""Generate varied Pegasus Montage DAGs with odd/even task counts (no LIGO files).

Instead of -n (which fixes Montage's mProject/mDiffFit ratio), this script
specifies -s 1 -i <inputs> -p <overlap_probability> and derives parameters
so that the exact requested task count is obtained:
    n = 2 * mProjectPP + mDiffFit + 6.

For each desired n it generates multiple candidates with distinct compositions
and selects the one most different from previously selected workflows using
structural metrics. It preserves original Pegasus dependencies.

Requires Python 3.10+ and a compiled Pegasus WorkflowGenerator/bharathi.
No third-party Python packages are needed.

Examples:
  python generate_montage_diverse_independent.py --dry-run
  python generate_montage_diverse_independent.py --count 4 --candidates 4 --output-root MONTAGE_TEST
  python generate_montage_diverse_independent.py --count 100 --candidates 12
  python generate_montage_diverse_independent.py --pegasus-root "D:\\WorkflowGenerator\\bharathi"
"""
from __future__ import annotations

import argparse
import csv
import heapq
import math
import os
import random
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from io import StringIO
from pathlib import Path

HERE = Path(__file__).resolve().parent
PEGASUS_ROOT = Path(r"C:\Thesis\Paper2\JPDC_Reviews\WorkflowGenerator\bharathi")
DEFAULT_OUTPUT = HERE / "MONTAGE_DIVERSE"  # avoids changing earlier experiments
FIELDS = [
    "Index", "n", "parity", "edges", "mProjectPP", "mDiffFit",
    "overlap_probability", "graph_depth", "max_parallel_width",
    "edge_per_task", "branch_fraction", "join_fraction", "novelty_score",
    "graph_file", "dax_file",
]


def select_task_counts(count: int, minimum: int, maximum: int, seed: int) -> list[int]:
    if minimum < 15 or maximum < minimum or count < 1:
        raise ValueError("Need count>=1 and 15<=min-tasks<=max-tasks")
    evens = list(range(minimum + minimum % 2, maximum + 1, 2))
    odds = list(range(minimum + (1 - minimum % 2), maximum + 1, 2))
    a, b = (count + 1) // 2, count // 2
    if a > len(evens) or b > len(odds):
        raise ValueError("Not enough unique odd and even task counts in requested range")
    rng = random.Random(seed)
    e = rng.sample(evens, a)
    o = rng.sample(odds, b)
    return [e[i // 2] if i % 2 == 0 else o[i // 2] for i in range(count)]


def possible_compositions(n: int, p_min: float, p_max: float) -> list[tuple[int, int, float]]:
    """All combinations giving *exactly* n jobs, within sensible overlap rates."""
    options = []
    for proj in range(5, (n - 7) // 2 + 1):
        diff = n - (2 * proj) - 6
        possible_pairs = proj * (proj - 1) // 2
        if diff <= 0 or possible_pairs < diff:
            continue
        # Give Java Math.round() a safe fractional cushion (+0.1).
        probability = 1.0 if diff == possible_pairs else (diff + 0.1) / possible_pairs
        if p_min <= probability <= p_max:
            options.append((proj, diff, probability))
    return options


def diverse_options(options: list[tuple[int, int, float]], k: int, rng: random.Random):
    """Stratified sampling across the full feasible mProjectPP range."""
    if len(options) <= k:
        choices = options[:]
        rng.shuffle(choices)
        return choices
    selected = []
    used = set()
    for i in range(k):
        low = int(i * len(options) / k)
        high = max(low + 1, int((i + 1) * len(options) / k))
        j = rng.randrange(low, high)
        if j not in used:
            selected.append(options[j])
            used.add(j)
    return selected


def localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_dax(xml: str) -> tuple[int, tuple[tuple[int, int], ...]]:
    root = ET.fromstring(xml)
    if localname(root.tag) != "adag":
        raise ValueError("Pegasus output is not a DAX <adag> document")
    job_ids = [node.attrib.get("id") for node in root.iter() if localname(node.tag) == "job"]
    if not job_ids or any(not j for j in job_ids) or len(job_ids) != len(set(job_ids)):
        raise ValueError("Invalid or duplicate DAX job IDs")
    index = {job: i for i, job in enumerate(job_ids)}
    edges: set[tuple[int, int]] = set()
    for child in root.iter():
        if localname(child.tag) != "child":
            continue
        v = index.get(child.attrib.get("ref"))
        if v is None:
            raise ValueError("Unknown child job in DAX")
        for parent in child:
            if localname(parent.tag) != "parent":
                continue
            u = index.get(parent.attrib.get("ref"))
            if u is None or u == v:
                raise ValueError("Invalid parent job in DAX")
            edges.add((u, v))
    n = len(job_ids)
    successors = [[] for _ in range(n)]
    indegree = [0] * n
    for u, v in edges:
        successors[u].append(v)
        indegree[v] += 1
    ready = [u for u in range(n) if indegree[u] == 0]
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
        raise ValueError("Generated graph is cyclic")
    participating = {v for pair in edges for v in pair}
    if len(participating) != n:
        raise ValueError("Some generated jobs have no dependencies; edge-only CSV cannot represent them")
    new_id = {old: i + 1 for i, old in enumerate(order)}
    return n, tuple(sorted((new_id[u], new_id[v]) for u, v in edges))


def metrics(n: int, edges: tuple[tuple[int, int], ...], project_count: int | None = None):
    """Compute comparable, mostly scale-normalized structural descriptors."""
    in_degrees = [0] * n
    out_degrees = [0] * n
    next_nodes = [[] for _ in range(n)]
    for u, v in edges:
        u, v = u - 1, v - 1
        in_degrees[v] += 1
        out_degrees[u] += 1
        next_nodes[u].append(v)
    levels = [0] * n  # nodes already numbered in topological order
    for u in range(n):
        for v in next_nodes[u]:
            levels[v] = max(levels[v], levels[u] + 1)
    widths = Counter(levels)
    width_max = max(widths.values())
    depth = max(levels) + 1
    entropy = -sum((cnt / n) * math.log(cnt / n) for cnt in widths.values()) / max(math.log(depth), 1)
    return {
        "depth": depth,
        "width": width_max,
        "edge_per_task": len(edges) / n,
        "branch": sum(x >= 2 for x in out_degrees) / n,
        "join": sum(x >= 2 for x in in_degrees) / n,
        "max_out": max(out_degrees) / n,
        "max_in": max(in_degrees) / n,
        "width_ratio": width_max / n,
        "layer_entropy": entropy,
        "project_ratio": project_count / n if project_count is not None else None,
        "n_ratio": n / 1000.0,
    }


def distance(a: dict, b: dict) -> float:
    # Normalized, interpretable proxies for structural difference.
    scales = {
        "edge_per_task": 1.0,
        "branch": 2.0,
        "join": 2.0,
        "max_out": 0.6,
        "max_in": 0.6,
        "width_ratio": 2.0,
        "layer_entropy": 0.8,
        "depth": 0.08,
        "n_ratio": 0.2,  # n is already unique; favor structural diversity
    }
    # Strongest independent lever is the fraction of mProjectPP tasks.
    if a["project_ratio"] is not None and b["project_ratio"] is not None:
        scales["project_ratio"] = 3.0
    return math.sqrt(sum((weight * (a[key] - b[key])) ** 2 for key, weight in scales.items()))


def novelty(candidate: dict, selected: list[dict]) -> float:
    return min((distance(candidate, old) for old in selected), default=float("inf"))


def java_classpath(root: Path) -> str:
    classes = root / "classes"
    jars = sorted((root / "lib").glob("*.jar"))
    if not classes.is_dir() or not jars:
        raise FileNotFoundError(
            f"Cannot find compiled Pegasus at {root}. Run 'ant compile' inside the bharathi directory."
        )
    return os.pathsep.join(map(str, [classes, *jars]))


def run_montage(n: int, proj: int, diff: int, prob: float, classpath: str,
                java: str, retries: int, timeout: int):
    # -s,-p,-i allow the Montage stage widths to vary while keeping exact n.
    cmd = [java, "-cp", classpath, "simulation.generator.AppGenerator",
           "-a", "MONTAGE", "-s", "1", "-i", str(proj), "-p", f"{prob:.15g}"]
    error = "unknown"
    for _ in range(retries):
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=timeout, check=True)
            xml = p.stdout.strip()
            actual, edges = parse_dax(xml)
            if actual != n:
                raise ValueError(f"Expected n={n} jobs; actual={actual} (proj={proj}, diff={diff})")
            return xml + "\n", edges
        except subprocess.CalledProcessError as e:
            error = (e.stderr or e.stdout or str(e))[-1200:]
        except (OSError, ValueError, ET.ParseError, subprocess.TimeoutExpired) as e:
            error = str(e)
    raise RuntimeError(f"Montage command failed for n={n}, mProjectPP={proj}: {error}")


def to_dot_csv(edges) -> str:
    return "digraph G {\n" + "".join(f"  {u} -> {v} \n" for u, v in edges) + "}\n"


def atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    filename = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="",
                                         dir=path.parent, prefix=".tmp_", delete=False) as handle:
            filename = handle.name
            handle.write(content)
        os.replace(filename, path)
    finally:
        if filename and os.path.exists(filename):
            os.unlink(filename)


def write_manifest(path: Path, rows: list[dict]) -> None:
    buff = StringIO()
    writer = csv.DictWriter(buff, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    atomic_write(path, buff.getvalue())


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pegasus-root", type=Path, default=PEGASUS_ROOT)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--java", default="java")
    parser.add_argument("--count", type=int, default=100)
    parser.add_argument("--min-tasks", type=int, default=100)
    parser.add_argument("--max-tasks", type=int, default=1000)
    parser.add_argument("--candidates", type=int, default=12, help="Candidates per graph; 8-20 recommended")
    parser.add_argument("--overlap-min", type=float, default=0.002)
    parser.add_argument("--overlap-max", type=float, default=0.60)
    parser.add_argument("--min-novelty", type=float, default=0.0,
                        help="Optional strict structural-separation threshold; may be infeasible")
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--timeout", type=int, default=90)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    if not (0 < args.overlap_min <= args.overlap_max <= 1):
        parser.error("Require 0 < overlap-min <= overlap-max <= 1")
    if args.candidates < 1 or args.retries < 1 or args.timeout < 1 or args.min_novelty < 0:
        parser.error("candidates/retries/timeout must be positive and min-novelty nonnegative")
    sizes = select_task_counts(args.count, args.min_tasks, args.max_tasks, args.seed)
    rng = random.Random(args.seed + 97)
    out = args.output_root.expanduser().resolve()
    print(f"Creating {len(sizes)} graphs at {out}; {sum(n%2==0 for n in sizes)} even, "
          f"{sum(n%2==1 for n in sizes)} odd", flush=True)
    for idx, n in enumerate(sizes, 1):
        options = possible_compositions(n, args.overlap_min, args.overlap_max)
        if not options:
            raise ValueError(f"No feasible Montage parameters for n={n} with selected overlap range")
        if args.dry_run:
            print(f"{idx:3d}: n={n:4d}, feasible mProjectPP={options[0][0]}..{options[-1][0]}, "
                  f"mDiffFit={options[-1][1]}..{options[0][1]}")
    if args.dry_run:
        return
    cp = java_classpath(args.pegasus_root.expanduser().resolve())
    graphs, originals = out / "GRAPHS", out / "ORIGINAL"
    graphs.mkdir(parents=True, exist_ok=True)
    originals.mkdir(parents=True, exist_ok=True)
    (out / "Tasks").mkdir(parents=True, exist_ok=True)  # task parameters generated separately
    manifest_path = out / "graph_manifest.csv"
    prior_rows = {}
    if manifest_path.is_file():
        with manifest_path.open(encoding="utf-8-sig", newline="") as f:
            prior_rows = {int(r["Index"]): r for r in csv.DictReader(f)}
    selected: list[dict] = []
    rows: list[dict] = []

    for idx, n in enumerate(sizes, 1):
        basename = f"Montage_output_{idx}"
        graph = graphs / f"{basename}.csv"
        dax = originals / f"{basename}.dax"
        options = possible_compositions(n, args.overlap_min, args.overlap_max)
        selected_score = None
        chosen = None
        if graph.exists() and dax.exists() and not args.overwrite:
            xml = dax.read_text(encoding="utf-8-sig")
            actual, edges = parse_dax(xml)
            if actual != n or graph.read_text(encoding="utf-8-sig") != to_dot_csv(edges):
                raise ValueError(f"Existing {basename} does not match the current settings. "
                                 "Use a new output folder or --overwrite")
            existing = prior_rows.get(idx, {})
            proj = int(existing["mProjectPP"]) if existing.get("mProjectPP") else None
            diff = int(existing["mDiffFit"]) if existing.get("mDiffFit") else None
            prob = float(existing["overlap_probability"]) if existing.get("overlap_probability") else None
            chosen = (proj, diff, prob)
            desc = metrics(n, edges, proj)
            selected_score = novelty(desc, selected)
            print(f"[SKIP] {idx:3d}/{len(sizes)} n={n}, {len(edges)} edges", flush=True)
        else:
            if (graph.exists() or dax.exists()) and not args.overwrite:
                raise FileExistsError(f"Incomplete prior files for {basename}; use --overwrite")
            best = None
            failures = []
            for proj, diff, prob in diverse_options(options, args.candidates, rng):
                try:
                    candidate_xml, candidate_edges = run_montage(
                        n, proj, diff, prob, cp, args.java, args.retries, args.timeout
                    )
                    desc = metrics(n, candidate_edges, proj)
                    score = novelty(desc, selected)
                    if best is None or score > best[0]:
                        best = (score, candidate_xml, candidate_edges, desc, proj, diff, prob)
                except RuntimeError as exc:
                    failures.append(str(exc))
            if best is None:
                raise RuntimeError(f"No candidate succeeded for n={n}: {failures[:2]}")
            selected_score, xml, edges, desc, proj, diff, prob = best
            if selected and selected_score < args.min_novelty:
                raise ValueError(
                    f"No candidate reaches --min-novelty={args.min_novelty} at n={n}; "
                    f"best score={selected_score:.4f}. Increase candidates or lower threshold."
                )
            chosen = (proj, diff, prob)
            atomic_write(dax, xml)
            atomic_write(graph, to_dot_csv(edges))
            print(f"[OK] {idx:3d}/{len(sizes)} n={n:4d} ({'odd' if n%2 else 'even'}), "
                  f"proj={proj}, diff={diff}, overlap={prob:.4f}, "
                  f"edges={len(edges)}, novelty={selected_score:.4f}", flush=True)
        selected.append(desc)
        proj, diff, prob = chosen
        rows.append({
            "Index": idx, "n": n, "parity": "odd" if n % 2 else "even",
            "edges": len(edges), "mProjectPP": proj if proj is not None else "",
            "mDiffFit": diff if diff is not None else "",
            "overlap_probability": f"{prob:.12g}" if prob is not None else "",
            "graph_depth": desc["depth"], "max_parallel_width": desc["width"],
            "edge_per_task": f"{desc['edge_per_task']:.5f}",
            "branch_fraction": f"{desc['branch']:.5f}",
            "join_fraction": f"{desc['join']:.5f}",
            "novelty_score": "first" if math.isinf(selected_score) else f"{selected_score:.5f}",
            "graph_file": f"GRAPHS/{basename}.csv", "dax_file": f"ORIGINAL/{basename}.dax",
        })
        write_manifest(manifest_path, rows)
    print(f"\nCompleted: {graphs}\nManifest: {manifest_path}")
    print("No LIGO files were read. Task parameters and processor combinations were not generated.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, ET.ParseError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
