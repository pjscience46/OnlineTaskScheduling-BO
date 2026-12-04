"""Generate 25- and 50-task Pegasus workflow examples for three applications.

For each of LIGO, CyberShake and Montage, create:
  WORKFLOW_SAMPLE_FIGURES/DAX/<WORKFLOW>_<N>.dax
  WORKFLOW_SAMPLE_FIGURES/GRAPHS/<WORKFLOW>_<N>.csv  (DOT-formatted)
  WORKFLOW_SAMPLE_FIGURES/<WORKFLOW>_<N>_tasks_clear.pdf
  WORKFLOW_SAMPLE_FIGURES/<WORKFLOW>_<N>_tasks_clear.png
  WORKFLOW_SAMPLE_FIGURES/figures_manifest_25_50.csv

These are SYNTHETIC Pegasus workflows that model scientific applications.
The original Java LIGO -n option rejects odd counts, so the 25-task LIGO
example is derived from a native 26-task Pegasus DAG by removing one sink
job. The original 26-task DAX is also saved for provenance.

Prerequisites:
  python -m pip install networkx matplotlib
  Java and an existing *compiled* Pegasus WorkflowGenerator/bharathi tree
  (build with 'ant compile' in the bharathi directory).

Example:
  python generate_pegasus_workflow_figures_25_50.py
  python generate_pegasus_workflow_figures_25_50.py --generator-root "C:\\path\\to\\WorkflowGenerator\\bharathi"
"""
from __future__ import annotations

import argparse
import csv
import os
import random
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import networkx as nx

PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_OUTPUT = PROJECT_ROOT / "WORKFLOW_SAMPLE_FIGURES"
POSSIBLE_GENERATORS = [
    PROJECT_ROOT / "WorkflowGenerator" / "bharathi",
    PROJECT_ROOT.parent / "WorkflowGenerator" / "bharathi",
    Path(r"C:\Thesis\Paper2\JPDC_Reviews\WorkflowGenerator\bharathi"),
]
WORKFLOWS = (
    ("LIGO", "LIGO"),
    ("CYBER", "CYBERSHAKE"),
    ("MONTAGE", "MONTAGE"),
)
SIZES = (25, 50)

PALETTE = (
    "#f39bb6", "#ffcd6b", "#58cdbd", "#a69bd9", "#75c5ed",
    "#ffaf86", "#c8dd82", "#87d5ae", "#d7abd1", "#90b5ee",
)
DPI = 600
NODE_SIZE = 900.0    # upper bound; automatically reduced if a row is too crowded
LABEL_SIZE = 12.5
EDGE_ALPHA = 0.28
EDGE_WIDTH = 0.85
LAYER_GAP = 1.75


def tag(element: ET.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def parse_dax(text: str) -> tuple[ET.Element, nx.DiGraph]:
    root = ET.fromstring(text)
    if tag(root) != "adag":
        raise ValueError("Expected Pegasus DAX XML with an <adag> root")
    jobs = [e for e in root.iter() if tag(e) == "job"]
    ids = [j.get("id") for j in jobs]
    if not ids or any(not job for job in ids) or len(ids) != len(set(ids)):
        raise ValueError("DAX has missing/duplicate job IDs")
    graph = nx.DiGraph()
    graph.add_nodes_from(ids)
    for child in root.iter():
        if tag(child) != "child":
            continue
        dest = child.get("ref")
        if dest not in graph:
            raise ValueError(f"Unknown child job {dest!r}")
        for parent in child:
            if tag(parent) == "parent":
                src = parent.get("ref")
                if src not in graph:
                    raise ValueError(f"Unknown parent job {src!r}")
                graph.add_edge(src, dest)
    if not nx.is_directed_acyclic_graph(graph):
        raise ValueError("Generated graph is cyclic")
    return root, graph


def pick_generator_root(provided: Path | None) -> Path:
    if provided is not None:
        root = provided.expanduser().resolve()
        if not (root / "classes").is_dir():
            raise FileNotFoundError(f"No compiled classes under {root}; run ant compile")
        return root
    for root in POSSIBLE_GENERATORS:
        if (root / "classes").is_dir():
            return root
    raise FileNotFoundError(
        "Could not locate compiled Pegasus/bharathi generator. "
        "Use --generator-root <path-to-WorkflowGenerator/bharathi> "
        "and compile it with 'ant compile' first."
    )


def classpath_for(root: Path) -> str:
    jars = sorted((root / "lib").glob("*.jar"))
    classes = root / "classes"
    if not classes.is_dir() or not jars:
        raise FileNotFoundError(f"Missing classes/ or lib/*.jar under {root}")
    return os.pathsep.join(str(x) for x in [classes, *jars])


def generate_java_dax(application: str, n: int, cp: str, attempts: int) -> str:
    command = [
        "java", "-cp", cp, "simulation.generator.AppGenerator",
        "-a", application, "-n", str(n),
    ]
    reason = ""
    for attempt in range(1, attempts + 1):
        try:
            result = subprocess.run(command, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=120)
            if result.returncode != 0:
                reason = (result.stderr or result.stdout)[-1500:]
                continue
            xml = result.stdout.strip()
            _, graph = parse_dax(xml)
            if graph.number_of_nodes() != n:
                reason = f"Requested {n} jobs, got {graph.number_of_nodes()}"
                continue
            return xml + "\n"
        except (ValueError, ET.ParseError, subprocess.TimeoutExpired) as exc:
            reason = str(exc)
    raise RuntimeError(f"Failed to generate {application} with {n} jobs after "
                       f"{attempts} tries: {reason}")


def derive_ligo_25_from_26(native_xml: str) -> str:
    """Remove one sink job, retaining all *other* original dependencies.

    This is NOT a native 25-job Pegasus LIGO generation and is labeled as such.
    """
    root, graph = parse_dax(native_xml)
    if graph.number_of_nodes() != 26:
        raise ValueError("Expected 26-job LIGO source")
    sinks = [job for job in graph.nodes if graph.out_degree(job) == 0]
    if not sinks:
        raise ValueError("26-job LIGO graph has no terminal task")

    # Prefer the final serialized terminal job (typically a terminal Thinca).
    removed = sinks[-1]
    for job in list(root):
        if tag(job) == "job" and job.get("id") == removed:
            root.remove(job)
        elif tag(job) == "child" and job.get("ref") == removed:
            root.remove(job)

    # A sink cannot be a parent of other jobs. Still validate all refs.
    for element in root.iter():
        if tag(element) in ("parent", "child") and element.get("ref") == removed:
            raise ValueError("Residual dependency references removed LIGO job")

    # Update common DAX count attributes if present.
    for key in ("count", "jobCount", "jobs"):
        if key in root.attrib:
            root.set(key, "25")

    if hasattr(ET, "indent"):
        ET.indent(root, space="  ")
    xml = ET.tostring(root, encoding="unicode", xml_declaration=False)
    _, trimmed = parse_dax(xml)
    if trimmed.number_of_nodes() != 25:
        raise ValueError("LIGO adaptation did not yield 25 jobs")
    if set(trimmed.edges) != set(graph.edges) - {
        e for e in graph.edges if removed in e
    }:
        raise ValueError("LIGO adaptation changed unrelated dependencies")
    return xml + "\n"


def label_graph(graph: nx.DiGraph) -> nx.DiGraph:
    """Use topologically ordered numeric job IDs 1..N for plotting and DOT."""
    order = {job: i for i, job in enumerate(graph.nodes)}
    topo = list(nx.lexicographical_topological_sort(graph, key=order.__getitem__))
    new_ids = {job: i for i, job in enumerate(topo, 1)}
    return nx.relabel_nodes(graph, new_ids, copy=True)


def layered_layout(graph: nx.DiGraph):
    """Hierarchical layout with barycentric ordering to reduce crossings."""
    ranks = {}
    for node in nx.topological_sort(graph):
        ranks[node] = max((ranks[p] + 1 for p in graph.predecessors(node)), default=0)
    layers = defaultdict(list)
    for node, rank in ranks.items():
        layers[rank].append(node)
    for nodes in layers.values():
        nodes.sort()

    top = max(layers)
    for _ in range(5):
        for rank in range(1, top + 1):
            previous = {n: i for i, n in enumerate(layers[rank - 1])}
            def key_fw(node):
                xs = [previous[n] for n in graph.predecessors(node) if n in previous]
                return (sum(xs) / len(xs), node) if xs else (float(node), node)
            layers[rank].sort(key=key_fw)
        for rank in range(top - 1, -1, -1):
            nexts = {n: i for i, n in enumerate(layers[rank + 1])}
            def key_bw(node):
                xs = [nexts[n] for n in graph.successors(node) if n in nexts]
                return (sum(xs) / len(xs), node) if xs else (float(node), node)
            layers[rank].sort(key=key_bw)

    widest = max(map(len, layers.values()))
    positions = {}
    for rank in range(top + 1):
        nodes = layers[rank]
        offset = (widest - len(nodes)) / 2.0
        for i, node in enumerate(nodes):
            positions[node] = (offset + i, -rank * LAYER_GAP)
    return positions, widest, top + 1


def save_dot(graph: nx.DiGraph, dest: Path) -> None:
    """Save DOT-format graph (compatible with previous *.csv DAG files)."""
    with dest.open("w", encoding="utf-8") as fh:
        fh.write("digraph G {\n")
        for node in graph.nodes:
            fh.write(f"  {node};\n")
        for a, b in sorted(graph.edges):
            fh.write(f"  {a} -> {b};\n")
        fh.write("}\n")


def render(graph: nx.DiGraph, target: Path, dpi: int,
           desired_node_size: float, desired_font_size: float,
           color_seed: int) -> tuple[Path, Path, float]:
    pos, widest, nlevels = layered_layout(graph)
    num_tasks = graph.number_of_nodes()
    figure_width = 14.5 if num_tasks <= 25 else 18.0
    figure_height = max(6.8, min(10.5, 1.9 + 0.86 * nlevels))

    # Prevent circles overlapping in the busiest layer; keep labels readable.
    available_points = figure_width * 72 * 0.90 / (widest + 0.5)
    safe_node_size = (0.76 * available_points) ** 2
    node_size = max(90, min(desired_node_size, safe_node_size))
    font_size = min(desired_font_size, 0.56 * (node_size ** 0.5))

    rng = random.Random(color_seed)
    nodes = sorted(graph.nodes)
    node_colors = [rng.choice(PALETTE) for _ in nodes]

    plt.rcParams.update({"font.family": "serif", "pdf.fonttype": 42, "ps.fonttype": 42})
    fig, ax = plt.subplots(figsize=(figure_width, figure_height))
    ax.set_facecolor("white")

    nx.draw_networkx_edges(
        graph, pos, ax=ax, arrows=True, arrowstyle="-|>", arrowsize=9,
        node_size=node_size, width=EDGE_WIDTH, edge_color="#64748b",
        alpha=EDGE_ALPHA, min_source_margin=2, min_target_margin=2,
    )
    nx.draw_networkx_nodes(
        graph, pos, nodelist=nodes, ax=ax, node_size=node_size,
        node_color=node_colors, edgecolors="#374151", linewidths=0.9,
    )
    nx.draw_networkx_labels(
        graph, pos, labels={n: str(n) for n in nodes}, ax=ax,
        font_size=font_size, font_color="#171717", font_weight="bold",
    )

    ax.set_xlim(-0.85, widest - 0.15)
    ax.set_ylim(-(nlevels - 1) * LAYER_GAP - 0.9, 0.9)
    ax.set_axis_off()
    fig.subplots_adjust(left=0.012, right=0.988, top=0.98, bottom=0.02)

    png = target.with_suffix(".png")
    pdf = target.with_suffix(".pdf")
    fig.savefig(png, dpi=dpi, bbox_inches="tight", pad_inches=0.07, facecolor="white")
    fig.savefig(pdf, bbox_inches="tight", pad_inches=0.07, facecolor="white")
    plt.close(fig)
    return png, pdf, node_size


def run(args: argparse.Namespace) -> None:
    if not shutil.which("java"):
        raise FileNotFoundError("Java not found on PATH. Install Java or add java.exe to PATH.")
    generator = pick_generator_root(args.generator_root)
    cp = classpath_for(generator)
    output = args.output_dir.expanduser().resolve()
    dax_dir = output / "DAX"
    graph_dir = output / "GRAPHS"
    dax_dir.mkdir(parents=True, exist_ok=True)
    graph_dir.mkdir(parents=True, exist_ok=True)
    print(f"Pegasus generator: {generator}")
    print(f"Output folder: {output}\n")

    records = []
    for workflow, app in WORKFLOWS:
        for n in SIZES:
            print(f"Generating {workflow} ({n} tasks)...")
            note = "Native Pegasus generation"
            if workflow == "LIGO" and n == 25:
                raw26 = generate_java_dax(app, 26, cp, args.retries)
                source = dax_dir / "LIGO_26_native_source.dax"
                source.write_text(raw26, encoding="utf-8")
                xml = derive_ligo_25_from_26(raw26)
                note = "Adapted from native 26-task LIGO; one terminal job removed"
            else:
                xml = generate_java_dax(app, n, cp, args.retries)

            dax_path = dax_dir / f"{workflow}_{n}.dax"
            dax_path.write_text(xml, encoding="utf-8")
            _, graph = parse_dax(xml)
            if graph.number_of_nodes() != n:
                raise AssertionError(f"Expected {n} tasks in {dax_path}")
            plot_graph = label_graph(graph)
            dot_path = graph_dir / f"{workflow}_{n}.csv"
            save_dot(plot_graph, dot_path)

            target = output / f"{workflow}_{n}_tasks_clear"
            png, pdf, used_size = render(
                plot_graph, target, args.dpi, args.node_size,
                args.font_size, color_seed=args.seed + n + sum(map(ord, workflow)),
            )
            records.append({
                "workflow": "CyberShake" if workflow == "CYBER" else workflow,
                "tasks": n,
                "dependencies": graph.number_of_edges(),
                "generation": note,
                "dax": str(dax_path), "graph_csv": str(dot_path),
                "png": str(png), "pdf": str(pdf),
            })
            print(f"  OK: {graph.number_of_edges()} edges, node-size={used_size:.0f}")
            print(f"      {png.name} / {pdf.name}\n")

    manifest = output / "figures_manifest_25_50.csv"
    with manifest.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=records[0].keys())
        writer.writeheader()
        writer.writerows(records)
    print(f"DONE: {len(records)} graphs; manifest: {manifest}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generator-root", type=Path, default=None,
                        help="Path to compiled WorkflowGenerator/bharathi")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--retries", type=int, default=25)
    parser.add_argument("--dpi", type=int, default=DPI)
    parser.add_argument("--node-size", type=float, default=NODE_SIZE)
    parser.add_argument("--font-size", type=float, default=LABEL_SIZE)
    parser.add_argument("--seed", type=int, default=2026)
    args = parser.parse_args()
    if args.retries < 1 or args.dpi < 72 or args.node_size <= 0 or args.font_size <= 0:
        parser.error("Invalid numeric settings")
    run(args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, ET.ParseError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
