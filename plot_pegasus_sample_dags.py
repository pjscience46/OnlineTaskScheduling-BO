"""Draw publication-ready sample task graphs for LIGO, CyberShake and Montage.

The images are based on real edges from the Pegasus WorkflowGenerator (legacy
Bharathi Java implementation), not randomly constructed dependencies.

DEFAULT: generate a FRESH 100-task Pegasus workflow of each type and plot it.
    python plot_pegasus_sample_dags.py

Or visualize workflows from the exact dataset used in the scheduling study:
    python plot_pegasus_sample_dags.py --source existing

Optional: generate a different random valid task count for each workflow:
    python plot_pegasus_sample_dags.py --random-tasks --min-tasks 100 --max-tasks 200

Output: WORKFLOW_SAMPLE_FIGURES/LIGO_100.png, LIGO_100.pdf, etc., plus
         figures_manifest.csv. In fresh mode, original DAX files are also saved.

Requirements: pip install networkx matplotlib numpy pydot
Optional for best layout: Graphviz 'dot' executable installed and on PATH.
Original Pegasus Java generator must be built with `ant compile` for fresh mode.
"""
from __future__ import annotations

import argparse
import csv
import heapq
import os
import random
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")  # Save figures without opening GUI windows
import matplotlib.pyplot as plt
import networkx as nx
import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR
PEGASUS_BHARATHI = Path(
    r"C:\Thesis\Paper2\JPDC_Reviews\WorkflowGenerator\bharathi"
)
OUTPUT_DIR = PROJECT_ROOT / "WORKFLOW_SAMPLE_FIGURES"

# (local folder, file name prefix, application name passed to Java)
WORKFLOWS = (
    ("LIGO", "Ligo", "LIGO"),
    ("CYBER", "Cyber", "CYBERSHAKE"),
    ("MONTAGE", "Montage", "MONTAGE"),
)

# Comparable to the colorful DAGGEN example: pastel/vivid node fills.
NODE_COLORS = (
    "#f67c9b", "#f6d06b", "#2bc4aa", "#6b55a3", "#119ac1",
    "#f7a474", "#e6ed66", "#a59bcd", "#5abe8a", "#ef838c",
)
DPI = 450
FIGURE_SIZE = (13.5, 7.0)
NODE_SIZE = 135          # matplotlib points^2; optimized for ~100 nodes
NODE_FONT_SIZE = 6.0
EDGE_WIDTH = 0.56
EDGE_ALPHA = 0.35


def local_tag(element: ET.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def parse_pegasus_dax(xml_text: str) -> tuple[int, list[tuple[int, int]]]:
    """Return topologically numbered tasks and exact Pegasus dependencies.

    Numerically relabeling tasks 1..n preserves the graph and avoids including
    Pegasus DAX job ID strings in the plot. Isolated tasks are kept.
    """
    root = ET.fromstring(xml_text)
    if local_tag(root) != "adag":
        raise ValueError("Expected Pegasus DAX XML with <adag> root")

    jobs = [el for el in root.iter() if local_tag(el) == "job"]
    ids = [el.get("id") for el in jobs]
    if not ids or any(not x for x in ids) or len(set(ids)) != len(ids):
        raise ValueError("Missing, empty or duplicated Pegasus job IDs")

    job_order = {job_id: i for i, job_id in enumerate(ids)}
    outgoing: dict[str, set[str]] = {j: set() for j in ids}
    indegree = {j: 0 for j in ids}

    for child in root.iter():
        if local_tag(child) != "child":
            continue
        child_id = child.get("ref")
        if child_id not in job_order:
            raise ValueError(f"DAX references unknown child job {child_id!r}")
        for parent in child:
            if local_tag(parent) != "parent":
                continue
            parent_id = parent.get("ref")
            if parent_id not in job_order:
                raise ValueError(f"DAX references unknown parent job {parent_id!r}")
            if parent_id == child_id:
                raise ValueError("Self edge is not a DAG")
            if child_id not in outgoing[parent_id]:
                outgoing[parent_id].add(child_id)
                indegree[child_id] += 1

    ready = [(job_order[j], j) for j in ids if indegree[j] == 0]
    heapq.heapify(ready)
    order = []
    while ready:
        _, job_id = heapq.heappop(ready)
        order.append(job_id)
        for target in sorted(outgoing[job_id], key=job_order.__getitem__):
            indegree[target] -= 1
            if indegree[target] == 0:
                heapq.heappush(ready, (job_order[target], target))
    if len(order) != len(ids):
        raise ValueError("Cycle in Pegasus DAX")

    one_based = {job: i for i, job in enumerate(order, start=1)}
    edges = sorted(
        (one_based[source], one_based[target])
        for source in ids for target in outgoing[source]
    )
    return len(ids), edges


def make_java_classpath(generator_root: Path) -> str:
    classes = generator_root / "classes"
    jars = sorted((generator_root / "lib").glob("*.jar"))
    if not classes.is_dir() or not jars:
        raise FileNotFoundError(
            f"Pegasus generator classes or libraries not found in {generator_root}.\n"
            "Check --generator-root, then run 'ant compile' inside WorkflowGenerator/bharathi."
        )
    return os.pathsep.join(str(p) for p in (classes, *jars))


def make_fresh_workflow(
    app_name: str, n: int, classpath: str, retries: int
) -> tuple[int, list[tuple[int, int]], str]:
    cmd = [
        "java", "-cp", classpath, "simulation.generator.AppGenerator",
        "-a", app_name, "-n", str(n),
    ]
    last_error = ""
    for _ in range(retries):
        try:
            completed = subprocess.run(
                cmd, capture_output=True, text=True, encoding="utf-8",
                errors="replace", check=True,
            )
            dax = completed.stdout.strip()
            actual_n, edges = parse_pegasus_dax(dax)
            if actual_n != n:
                raise ValueError(
                    f"Pegasus produced {actual_n} jobs, requested {n}"
                )
            return actual_n, edges, dax + "\n"
        except subprocess.CalledProcessError as exc:
            last_error = (exc.stderr or exc.stdout or str(exc))[-1300:]
        except (ValueError, ET.ParseError, OSError) as exc:
            last_error = str(exc)
    raise RuntimeError(
        f"Could not generate {app_name} workflow with n={n} "
        f"after {retries} attempts: {last_error}"
    )


def read_manifest_n(folder: Path) -> dict[int, int]:
    """Find task counts in an optional graph_manifest.csv, indexed by Index."""
    manifest = folder / "graph_manifest.csv"
    if not manifest.exists():
        return {}
    with manifest.open("r", newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not {"Index", "n"}.issubset(reader.fieldnames or []):
            return {}
        return {int(row["Index"]): int(row["n"]) for row in reader}


def read_dot_graph(path: Path, explicit_n: int | None) -> tuple[int, list[tuple[int, int]]]:
    """Read legacy '.csv' files that contain DOT edges (not tabular CSV)."""
    raw = path.read_text(encoding="utf-8-sig")
    edges = [
        (int(a), int(b))
        for a, b in re.findall(r"(?m)^\s*(\d+)\s*->\s*(\d+)\b", raw)
    ]
    standalone_nodes = [
        int(node) for node in re.findall(r"(?m)^\s*(\d+)\s*;?\s*$", raw)
    ]
    max_node = max([0, *standalone_nodes, *(v for edge in edges for v in edge)])
    n = explicit_n if explicit_n is not None else max_node
    if n < 1:
        raise ValueError(f"Cannot identify tasks from {path}")
    if max_node > n:
        raise ValueError(f"Graph {path} references task {max_node}, but n={n}")
    return n, sorted(set(edges))


def select_existing_graph(
    folder: Path, file_prefix: str, requested_n: int, seed: int,
) -> tuple[int, list[tuple[int, int]], Path]:
    """Select an intact graph closest to target size from existing study files.

    Does not truncate graphs: cropping a DAG would change the dependencies.
    """
    graphs_root = folder / "GRAPHS"
    if not graphs_root.exists():
        raise FileNotFoundError(f"Cannot find graph folder: {graphs_root}")
    counts_by_index = read_manifest_n(folder)
    regexp = re.compile(rf"^{re.escape(file_prefix)}_output_(\d+)\.csv$", re.I)
    candidates = []
    for file in graphs_root.rglob("*.csv"):
        match = regexp.match(file.name)
        if not match:
            continue
        index = int(match.group(1))
        # The folder n=100 is authoritative in the old dataset structure.
        match_size = re.fullmatch(r"n=(\d+)", file.parent.name, re.I)
        n_hint = int(match_size.group(1)) if match_size else counts_by_index.get(index)
        n, edges = read_dot_graph(file, n_hint)
        candidates.append((abs(n - requested_n), n, file, edges))
    if not candidates:
        raise FileNotFoundError(
            f"No {file_prefix}_output_*.csv graphs found below {graphs_root}"
        )
    best_distance = min(row[0] for row in candidates)
    nearest = [row for row in candidates if row[0] == best_distance]
    rng = random.Random(seed)
    _, n, file, edges = rng.choice(sorted(nearest, key=lambda row: str(row[2])))
    return n, edges, file


def fallback_layered_layout(graph: nx.DiGraph) -> dict[int, tuple[float, float]]:
    """Pure-Python hierarchical layout when Graphviz is not installed."""
    level = {}
    for node in nx.topological_sort(graph):
        level[node] = 0 if graph.in_degree(node) == 0 else 1 + max(
            level[parent] for parent in graph.predecessors(node)
        )
    groups = defaultdict(list)
    for node, depth in level.items():
        groups[depth].append(node)
    out = {}
    max_depth = max(groups)
    for depth, nodes in groups.items():
        nodes = sorted(nodes, key=lambda u: (
            np.median([float(x) for x in graph.predecessors(u)])
            if graph.in_degree(u) else float(u),
            u,
        ))
        for col, node in enumerate(nodes):
            out[node] = (
                (col + 0.5) / len(nodes),
                1.0 - depth / max(1, max_depth),
            )
    return out


def layout_positions(graph: nx.DiGraph):
    if shutil.which("dot"):
        try:
            return nx.nx_pydot.graphviz_layout(graph, prog="dot"), "Graphviz dot"
        except (OSError, ImportError, ValueError) as exc:
            print(f"[WARNING] Graphviz layout failed ({exc}); using fallback.")
    return fallback_layered_layout(graph), "layered fallback"


def save_figure(n: int, edges: list[tuple[int, int]], output_stem: Path,
                color_seed: int, figure_size: tuple[float, float] = FIGURE_SIZE):
    graph = nx.DiGraph()
    graph.add_nodes_from(range(1, n + 1))  # Retain isolated tasks too
    graph.add_edges_from(edges)
    if not nx.is_directed_acyclic_graph(graph):
        raise ValueError(f"Graph for {output_stem.stem} contains a cycle")
    if len(graph.nodes) != n:
        raise ValueError("An edge references a task outside 1..n")
    if len(edges) != len(graph.edges):
        raise ValueError("Found duplicate dependencies")

    pos, method = layout_positions(graph)
    rng = random.Random(color_seed)
    node_colors = [rng.choice(NODE_COLORS) for _ in graph.nodes]

    plt.rcParams.update({
        "font.family": "serif",
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
    })
    fig, ax = plt.subplots(figsize=figure_size)
    fig.patch.set_facecolor("white")
    ax.set_facecolor("white")

    nx.draw_networkx_edges(
        graph, pos, ax=ax, arrows=True, arrowstyle="-|>", arrowsize=7,
        edge_color="#474747", alpha=EDGE_ALPHA, width=EDGE_WIDTH,
        node_size=NODE_SIZE, connectionstyle="arc3,rad=0.0",
    )
    nx.draw_networkx_nodes(
        graph, pos, ax=ax, node_color=node_colors, node_size=NODE_SIZE,
        edgecolors="#343434", linewidths=0.50,
    )
    nx.draw_networkx_labels(
        graph, pos, ax=ax, labels={node: str(node) for node in graph},
        font_size=NODE_FONT_SIZE, font_color="#151515",
    )

    xs, ys = np.array(list(pos.values()), dtype=float).T
    xspread = max(float(xs.max() - xs.min()), 1.0)
    yspread = max(float(ys.max() - ys.min()), 1.0)
    ax.set_xlim(xs.min() - xspread * 0.045, xs.max() + xspread * 0.045)
    ax.set_ylim(ys.min() - yspread * 0.10, ys.max() + yspread * 0.10)
    ax.set_axis_off()
    fig.subplots_adjust(left=0.02, right=0.98, top=0.98, bottom=0.02)

    output_stem.parent.mkdir(parents=True, exist_ok=True)
    png = output_stem.with_suffix(".png")
    pdf = output_stem.with_suffix(".pdf")
    fig.savefig(png, dpi=DPI, facecolor="white", bbox_inches="tight", pad_inches=0.03)
    fig.savefig(pdf, facecolor="white", bbox_inches="tight", pad_inches=0.03)
    plt.close(fig)
    return png, pdf, method


def choose_requested_sizes(args):
    if not args.random_tasks:
        return {folder: args.tasks for folder, _, _ in WORKFLOWS}
    if args.min_tasks < 21 or args.min_tasks > args.max_tasks:
        raise ValueError("--random-tasks requires 21 <= --min-tasks <= --max-tasks")
    rng = random.Random(args.seed)
    sizes = {}
    for folder, _, _ in WORKFLOWS:
        choices = list(range(args.min_tasks, args.max_tasks + 1))
        if folder == "LIGO":
            # Original legacy LIGO.java rejects odd job counts in -n mode.
            choices = [n for n in choices if n % 2 == 0]
        if not choices:
            raise ValueError("No valid even LIGO sizes in the requested range")
        sizes[folder] = rng.choice(choices)
    return sizes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=("fresh", "existing"), default="fresh",
                        help="fresh: call Pegasus Java; existing: plot graphs in experiment folders")
    parser.add_argument("--tasks", type=int, default=100,
                        help="Desired number of tasks in each graph (default: 100)")
    parser.add_argument("--random-tasks", action="store_true",
                        help="Randomly select a task count independently for each workflow")
    parser.add_argument("--min-tasks", type=int, default=100)
    parser.add_argument("--max-tasks", type=int, default=200)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--project-root", type=Path, default=PROJECT_ROOT)
    parser.add_argument("--generator-root", type=Path, default=PEGASUS_BHARATHI)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--retries", type=int, default=12)
    args = parser.parse_args()

    if args.tasks < 21:
        parser.error("--tasks must be at least 21")
    if not args.random_tasks and args.tasks % 2 and args.source == "fresh":
        parser.error("LIGO's legacy -n generator requires an even --tasks count")
    if args.retries < 1:
        parser.error("--retries must be positive")

    root = args.project_root.resolve()
    output = (args.output or (root / "WORKFLOW_SAMPLE_FIGURES")).resolve()
    output.mkdir(parents=True, exist_ok=True)
    sizes = choose_requested_sizes(args)
    classpath = make_java_classpath(args.generator_root) if args.source == "fresh" else None

    records = []
    for number, (folder, prefix, app) in enumerate(WORKFLOWS, start=1):
        requested_n = sizes[folder]
        if args.source == "fresh":
            n, edges, dax = make_fresh_workflow(app, requested_n, classpath, args.retries)
            dax_path = output / "DAX" / f"{folder}_{n}.dax"
            dax_path.parent.mkdir(parents=True, exist_ok=True)
            dax_path.write_text(dax, encoding="utf-8")
            origin = str(dax_path)
        else:
            n, edges, source_path = select_existing_graph(
                root / folder, prefix, requested_n, args.seed + number
            )
            origin = str(source_path)
            if n != requested_n:
                print(f"[NOTICE] {folder}: no {requested_n}-task graph is selected. "
                      f"Using nearest available graph with n={n}; no tasks were removed.")

        stem = output / f"{folder}_{n}_tasks"
        png, pdf, layout = save_figure(n, edges, stem, args.seed + number)
        print(f"[OK] {folder:8s} tasks={n:4d} edges={len(edges):4d} "
              f"layout={layout} -> {png.name}, {pdf.name}")
        records.append({
            "workflow": "CyberShake" if folder == "CYBER" else folder,
            "tasks": n, "dependencies": len(edges), "original_file": origin,
            "png": str(png), "pdf": str(pdf),
        })

    manifest = output / "figures_manifest.csv"
    with manifest.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(records[0].keys()))
        writer.writeheader()
        writer.writerows(records)
    print(f"\nSaved 3 figures and manifest to: {output}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, ET.ParseError) as error:
        print(f"[ERROR] {error}", file=sys.stderr)
        sys.exit(1)
