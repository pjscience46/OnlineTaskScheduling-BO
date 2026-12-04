"""Generate structurally varied, Pegasus-native CyberShake task graphs.

Generates 100 graphs by default: 50 even-size and 50 odd-size, 100..1000 jobs,
with varied numbers of ExtractSGT roots and varied assignment of seismogram
synthesis jobs per root. CyberShake stages remain those of Pegasus Bharathi.

IMPORTANT: The original Pegasus CyberShake.java -n option does not expose the
ExtractSGT count or the per-root-load tolerance. This script makes a small,
backed-up, idempotent Java source patch, runs `ant compile`, and then uses the
actual Pegasus generator to emit complete DAX workflows.

Folder layout (default):
  CYBER/GRAPHS/Cyber_output_1.csv ... Cyber_output_100.csv
  CYBER/ORIGINAL/Cyber_output_1.dax ... Cyber_output_100.dax
  CYBER/Tasks/   (created empty, never overwritten)
  CYBER/graph_manifest.csv

Examples:
  python generate_cybershake_stronger_diversity.py --dry-run
  python generate_cybershake_stronger_diversity.py --count 4 --candidates 3 --output-root CYBER_TEST
  python generate_cybershake_stronger_diversity.py --candidates 12 --overwrite
  python generate_cybershake_stronger_diversity.py --pegasus-root "C:\\path\\WorkflowGenerator\\bharathi" --output-root CYBER_NEW

No third-party Python packages. Requires Java and Ant and the Pegasus Bharathi
source tree. A file CyberShake.java.pre_diversity_patch.bak is created on first
patching, and remains available for restoration.
"""
from __future__ import annotations

import argparse
import csv
import heapq
import math
import os
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from io import StringIO
from pathlib import Path

HERE = Path(__file__).resolve().parent
PEGASUS_ROOT = Path(r"C:\Thesis\Paper2\JPDC_Reviews\WorkflowGenerator\bharathi")
OUTPUT_ROOT = HERE / "CYBER"
PATCH_MARKER = "CYBER_DIVERSITY_EXTRACT_OVERRIDE_V1"

FIELDS = [
    "Index", "n", "parity", "profile", "extractSGT_count",
    "seismogram_count", "peakval_count", "load_tolerance",
    "edges", "roots", "sinks", "depth", "max_width",
    "max_fanout", "extract_load_cv", "novelty_score",
    "site", "graph_file", "dax_file",
]
PROFILES = ("few_roots", "moderate_roots", "many_roots", "very_many_roots")


def choose_sizes(count: int, low: int, high: int, seed: int) -> list[int]:
    if count < 1 or high < low or low < 5:
        raise ValueError("Require count >= 1 and 5 <= min-tasks <= max-tasks")
    even = [n for n in range(low, high + 1) if n % 2 == 0]
    odd = [n for n in range(low, high + 1) if n % 2]
    if len(even) < (count + 1) // 2 or len(odd) < count // 2:
        raise ValueError("The range does not contain enough distinct odd/even counts")
    rng = random.Random(seed)
    e = rng.sample(even, (count + 1) // 2)
    o = rng.sample(odd, count // 2)
    return [e[i // 2] if i % 2 == 0 else o[i // 2] for i in range(count)]


def legal_extract_counts(n: int, max_extractions: int = 45) -> list[int]:
    # n = 2 Zip jobs + e ExtractSGT jobs + 2*s Seismogram/PeakVal pairs.
    # Each ExtractSGT must have >= 1 Seismogram child (required by Pegasus).
    upper = min(max_extractions, (n - 2) // 3)
    return [e for e in range(1, upper + 1)
            if (n - 2 - e) % 2 == 0 and (n - 2 - e) // 2 >= e]


def profile_extract_choices(n: int, profile_index: int, max_extract: int) -> list[int]:
    all_counts = legal_extract_counts(n, max_extract)
    if not all_counts:
        raise ValueError(f"No valid extraction counts for n={n}")
    start = (profile_index * len(all_counts)) // len(PROFILES)
    stop = ((profile_index + 1) * len(all_counts)) // len(PROFILES)
    return all_counts[start:stop] or [all_counts[min(start, len(all_counts) - 1)]]


def patch_java_source(src: str) -> str:
    """Minimal, checked patch; does not change other workflow generators."""
    if PATCH_MARKER in src:
        return src

    edits = [
        ("LongOpt[] longopts = new LongOpt[7];", "LongOpt[] longopts = new LongOpt[9];"),
        (
            'longopts[6] = new LongOpt("variations", LongOpt.REQUIRED_ARGUMENT,\n                null, \'v\');',
            'longopts[6] = new LongOpt("variations", LongOpt.REQUIRED_ARGUMENT,\n'
            '                null, \'v\');\n'
            '        longopts[7] = new LongOpt("extract-count", LongOpt.REQUIRED_ARGUMENT, null, \'e\');\n'
            '        longopts[8] = new LongOpt("load-tolerance", LongOpt.REQUIRED_ARGUMENT, null, \'t\');',
        ),
        (
            'Getopt g = new Getopt("CyberShake", args, "d:f:hn:r:s:v:", longopts);',
            'Getopt g = new Getopt("CyberShake", args, "d:e:f:hn:r:s:t:v:", longopts);',
        ),
        (
            'int numJobs = 0;',
            'int numJobs = 0;\n'
            '        int requestedExtractCount = -1; // ' + PATCH_MARKER + '\n'
            '        double requestedLoadTolerance = 0.25;',
        ),
        (
            "case 'd':\n                    data = Long.parseLong(g.getOptarg());\n                    break;",
            "case 'd':\n                    data = Long.parseLong(g.getOptarg());\n                    break;\n"
            "                case 'e':\n                    requestedExtractCount = Integer.parseInt(g.getOptarg());\n                    break;\n"
            "                case 't':\n                    requestedLoadTolerance = Double.parseDouble(g.getOptarg());\n                    break;",
        ),
        (
            '            numSeismogramSynthesis = (remaining - numExtractSGT) / 2;\n\n'
            '            counts = Misc.closeNonZeroRandoms(numExtractSGT, numSeismogramSynthesis, 0.25);',
            '            // Optional diversity controls, only for the -n job-count mode.\n'
            '            if (requestedExtractCount >= 0) {\n'
            '                int synthesisJobs = remaining - requestedExtractCount;\n'
            '                if (requestedExtractCount < 1 || synthesisJobs < 0 ||\n'
            '                    synthesisJobs % 2 != 0 || synthesisJobs / 2 < requestedExtractCount) {\n'
            '                    throw new RuntimeException("Invalid extract count " + requestedExtractCount +\n'
            '                        " for numJobs=" + numJobs);\n'
            '                }\n'
            '                numExtractSGT = requestedExtractCount;\n'
            '            }\n'
            '            if (!Double.isFinite(requestedLoadTolerance) ||\n'
            '                requestedLoadTolerance < 0.0 || requestedLoadTolerance > 0.90) {\n'
            '                throw new RuntimeException("load-tolerance must be in [0.0, 0.90]");\n'
            '            }\n'
            '            numSeismogramSynthesis = (remaining - numExtractSGT) / 2;\n\n'
            '            counts = Misc.closeNonZeroRandoms(numExtractSGT,\n'
            '                numSeismogramSynthesis, requestedLoadTolerance);',
        ),
    ]
    out = src
    for old, new in edits:
        count = out.count(old)
        if count != 1:
            raise ValueError(
                f"CyberShake.java structure differs from tested Pegasus version; "
                f"expected one patch location but found {count}: {old[:90]!r}. "
                "No changes have been written."
            )
        out = out.replace(old, new, 1)
    return out


def prepare_pegasus(root: Path, ant_exe: str, skip_compile: bool = False) -> str:
    source = root / "src" / "simulation" / "generator" / "app" / "CyberShake.java"
    if not source.is_file():
        raise FileNotFoundError(
            f"Cannot find Pegasus Java source: {source}\n"
            "Pass --pegasus-root with the location of WorkflowGenerator\\bharathi."
        )
    original = source.read_text(encoding="utf-8")
    modified = patch_java_source(original)
    if modified != original:
        backup = source.with_name("CyberShake.java.pre_diversity_patch.bak")
        if backup.exists():
            raise FileExistsError(
                f"Backup already exists but the source is not patched: {backup}. "
                "Inspect the files before continuing."
            )
        shutil.copy2(source, backup)
        source.write_text(modified, encoding="utf-8")
        print(f"Backed up original Java source: {backup}", flush=True)
        print(f"Patched CyberShake.java to support -e and -t", flush=True)
    else:
        print("CyberShake.java already contains the diversity patch", flush=True)

    if not skip_compile:
        ant_path = shutil.which(ant_exe) or ant_exe
        try:
            result = subprocess.run([ant_path, "compile"], cwd=root, check=True,
                                    capture_output=True, text=True, encoding="utf-8",
                                    errors="replace", timeout=240)
            print("ant compile completed successfully", flush=True)
            if result.stdout:
                print("\n".join(result.stdout.splitlines()[-8:]), flush=True)
        except (subprocess.CalledProcessError, OSError, subprocess.TimeoutExpired) as exc:
            out = getattr(exc, "stdout", "") or ""
            err = getattr(exc, "stderr", "") or ""
            raise RuntimeError(f"ant compile failed:\n{(out + err)[-3000:]}\n{exc}") from exc

    classes = root / "classes"
    jars = sorted((root / "lib").glob("*.jar"))
    if not classes.is_dir() or not jars:
        raise FileNotFoundError("Compiled Pegasus classes or jars missing; run ant compile")
    return os.pathsep.join(map(str, (classes, *jars)))


def local_tag(element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def parse_dax(xml: str):
    root = ET.fromstring(xml.lstrip("\ufeff\n\r\t "))
    if local_tag(root) != "adag":
        raise ValueError("Generated output does not contain a Pegasus DAX adag")
    jobs = [e for e in root.iter() if local_tag(e) == "job"]
    ids = [j.get("id") for j in jobs]
    if not ids or any(not i for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("Invalid job IDs in generated DAX")

    pos = {j: i for i, j in enumerate(ids)}
    names = {j.get("id"): j.get("name", "") for j in jobs}
    succ: dict[str, set[str]] = {j: set() for j in ids}
    indeg = {j: 0 for j in ids}
    for child in root.iter():
        if local_tag(child) != "child":
            continue
        dest = child.get("ref")
        if dest not in pos:
            raise ValueError(f"Unknown child job {dest}")
        for parent in child:
            if local_tag(parent) != "parent":
                continue
            src = parent.get("ref")
            if src not in pos or src == dest:
                raise ValueError(f"Unknown parent job {src}")
            if dest not in succ[src]:
                succ[src].add(dest)
                indeg[dest] += 1

    ready = [(pos[j], j) for j in ids if indeg[j] == 0]
    heapq.heapify(ready)
    topo = []
    while ready:
        _, j = heapq.heappop(ready)
        topo.append(j)
        for nxt in sorted(succ[j], key=pos.__getitem__):
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                heapq.heappush(ready, (pos[nxt], nxt))
    if len(topo) != len(ids):
        raise ValueError("Generated workflow has a cycle")
    numeric = {j: k for k, j in enumerate(topo, 1)}
    edges = tuple(sorted((numeric[u], numeric[v])
                         for u, children in succ.items() for v in children))
    if len({a for edge in edges for a in edge}) != len(ids):
        raise ValueError("Edge-only output cannot represent isolated jobs")
    types = {numeric[j]: name for j, name in names.items()}
    return len(ids), edges, types


def features(n: int, edges, names):
    indeg = [0] * n
    outdeg = [0] * n
    succ = [[] for _ in range(n)]
    for a, b in edges:
        outdeg[a - 1] += 1
        indeg[b - 1] += 1
        succ[a - 1].append(b - 1)
    depths = [0] * n
    for i in range(n):
        for j in succ[i]:
            depths[j] = max(depths[j], depths[i] + 1)
    extract = [k for k, t in names.items() if t.lower() == "extractsgt"]
    synth = sum(t.lower() == "seismogramsynthesis" for t in names.values())
    peak = sum(t.lower() == "peakvalcalcokaya" for t in names.values())
    loads = [outdeg[k - 1] for k in extract]
    load_cv = (statistics.pstdev(loads) / statistics.mean(loads)
               if loads and statistics.mean(loads) > 0 else 0.0)
    width = max(Counter(depths).values())
    return {
        "edges": len(edges), "roots": indeg.count(0), "sinks": outdeg.count(0),
        "depth": max(depths) + 1, "width": width, "max_fanout": max(outdeg),
        "extract": len(extract), "synth": synth, "peak": peak, "load_cv": load_cv,
        "root_ratio": indeg.count(0) / n,
        "branch_density": sum(d > 1 for d in outdeg) / n,
        "max_fanout_ratio": max(outdeg) / n,
        "width_ratio": width / n,
        "extract_ratio": len(extract) / n,
        "edge_density": len(edges) / n,
    }


def novelty(f, previous):
    if not previous:
        return float("inf")
    weights = {"root_ratio": 3, "branch_density": 3, "max_fanout_ratio": 3,
               "width_ratio": 1.5, "extract_ratio": 3, "load_cv": 0.6,
               "edge_density": 0.5}
    return min(math.sqrt(sum((w * (f[k] - p[k])) ** 2 for k, w in weights.items()))
               for p in previous)


def generate_with_pegasus(classpath, java, n, extracts, tolerance, site, timeout, retries):
    command = [java, "-cp", classpath, "simulation.generator.AppGenerator",
               "-a", "CYBERSHAKE", "-n", str(n), "-e", str(extracts),
               "-t", f"{tolerance:.3f}", "-s", site]
    problems = []
    for _ in range(retries):
        try:
            cp = subprocess.run(command, check=True, capture_output=True,
                                text=True, encoding="utf-8", errors="replace",
                                timeout=timeout)
            xml = cp.stdout.strip()
            actual, edges, types = parse_dax(xml)
            if actual != n:
                raise ValueError(f"Pegasus generated {actual} tasks instead of {n}")
            if sum(t.lower() == "extractsgt" for t in types.values()) != extracts:
                raise ValueError("Pegasus did not apply the requested ExtractSGT count. "
                                 "Check that patched Java classes were recompiled.")
            return xml + "\n", edges, types
        except (subprocess.CalledProcessError, OSError, subprocess.TimeoutExpired,
                ValueError, ET.ParseError) as exc:
            err = getattr(exc, "stderr", "") or ""
            problems.append((err or str(exc))[-500:])
    raise RuntimeError(f"n={n}, extracts={extracts} failed: {problems[-1]}")


def to_dot_csv(edges) -> str:
    return "digraph G {\n" + "".join(f"  {a} -> {b} \n" for a, b in edges) + "}\n"


def atomic_text(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="",
                                         dir=path.parent, prefix=".cyber_diverse_",
                                         delete=False) as f:
            tmp = Path(f.name)
            f.write(text)
        os.replace(tmp, path)
    finally:
        if tmp is not None and tmp.exists():
            tmp.unlink()


def save_manifest(path, rows):
    buf = StringIO()
    writer = csv.DictWriter(buf, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    atomic_text(path, buf.getvalue())


def run(args):
    sizes = choose_sizes(args.count, args.min_tasks, args.max_tasks, args.seed)
    print(f"Will generate {len(sizes)} CyberShake DAGs: "
          f"{sum(not(n%2) for n in sizes)} even and {sum(n%2 for n in sizes)} odd", flush=True)
    rng = random.Random(args.seed + 991)
    plan = []
    for i, n in enumerate(sizes, 1):
        profile_idx = (i - 1) % len(PROFILES)
        valid = profile_extract_choices(n, profile_idx, args.max_extract)
        plan.append((i, n, PROFILES[profile_idx], valid))
        if args.dry_run:
            print(f"{i:3d}: n={n:4d}, profile={PROFILES[profile_idx]}, "
                  f"ExtractSGT choices={valid}")
    if args.dry_run:
        return

    root = args.pegasus_root.expanduser().resolve()
    classpath = prepare_pegasus(root, args.ant, skip_compile=args.skip_compile)
    if args.patch_only:
        print("Java generator patched and compiled. No graphs created.")
        return

    output = args.output_root.expanduser().resolve()
    graph_dir = output / "GRAPHS"
    dax_dir = output / "ORIGINAL"
    task_dir = output / "Tasks"
    for d in (graph_dir, dax_dir, task_dir):
        d.mkdir(parents=True, exist_ok=True)
    manifest_file = output / "graph_manifest.csv"

    selected = []
    rows = []
    for i, n, profile, options in plan:
        basename = f"Cyber_output_{i}"
        graph_path = graph_dir / f"{basename}.csv"
        dax_path = dax_dir / f"{basename}.dax"
        exists = graph_path.exists() or dax_path.exists()
        if exists and not args.overwrite:
            raise FileExistsError(
                f"{basename} already exists. Use --overwrite to replace graphs or "
                "--output-root CYBER_NEW to leave the previous set intact."
            )

        best = None
        errors = []
        for cand in range(args.candidates):
            e = rng.choice(options)
            # Independently vary how synthesis pairs are distributed among roots.
            tol_base = (0.12, 0.34, 0.56, 0.79)[(i - 1) % 4]
            tol = min(0.90, max(0.0, tol_base + rng.uniform(-0.08, 0.08)))
            try:
                xml, edges, types = generate_with_pegasus(
                    classpath, args.java, n, e, tol, args.site,
                    args.timeout, args.retries)
                f = features(n, edges, types)
                score = novelty(f, selected)
                # If there is no prior graph, prefer a moderate extraction count.
                if math.isinf(score):
                    score = 0.0
                score += (rng.random() * 0.000001)
                if best is None or score > best[0]:
                    best = (score, xml, edges, f, e, tol)
            except (ValueError, RuntimeError) as ex:
                errors.append(str(ex))
        if best is None:
            raise RuntimeError(f"Could not generate index {i}, n={n}. "
                               f"Example problem: {errors[-1] if errors else '?'}")

        score, xml, edges, f, e, tol = best
        atomic_text(dax_path, xml)
        atomic_text(graph_path, to_dot_csv(edges))
        selected.append(f)
        rows.append({
            "Index": i, "n": n, "parity": "even" if n % 2 == 0 else "odd",
            "profile": profile, "extractSGT_count": e,
            "seismogram_count": f["synth"], "peakval_count": f["peak"],
            "load_tolerance": f"{tol:.4f}", "edges": f["edges"],
            "roots": f["roots"], "sinks": f["sinks"], "depth": f["depth"],
            "max_width": f["width"], "max_fanout": f["max_fanout"],
            "extract_load_cv": f"{f['load_cv']:.5f}",
            "novelty_score": f"{score:.6f}", "site": args.site,
            "graph_file": f"GRAPHS/{basename}.csv",
            "dax_file": f"ORIGINAL/{basename}.dax",
        })
        save_manifest(manifest_file, rows)
        print(f"[{i:3d}/{len(plan)}] n={n:4d} {profile:<16s} "
              f"ExtractSGT={e:2d} fanout={f['max_fanout']:3d} "
              f"edges={f['edges']:4d} score={score:.3f}", flush=True)
    print(f"\nCompleted {len(rows)} workflows: {output}")
    print(f"Native Pegasus DAX: {dax_dir}")
    print(f"DOT-style graph CSV: {graph_dir}")
    print(f"Structural metadata: {manifest_file}")
    print("Tasks/ was not modified; generate w,p,d,c separately if needed.")


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--pegasus-root", type=Path, default=PEGASUS_ROOT)
    p.add_argument("--output-root", type=Path, default=OUTPUT_ROOT)
    p.add_argument("--java", default="java")
    p.add_argument("--ant", default="ant")
    p.add_argument("--skip-compile", action="store_true",
                   help="Only if the diversity patch was previously compiled")
    p.add_argument("--patch-only", action="store_true",
                   help="Patch and compile CyberShake.java; do not generate files")
    p.add_argument("--count", type=int, default=100)
    p.add_argument("--min-tasks", type=int, default=100)
    p.add_argument("--max-tasks", type=int, default=1000)
    p.add_argument("--max-extract", type=int, default=45)
    p.add_argument("--candidates", type=int, default=8)
    p.add_argument("--seed", type=int, default=2026)
    p.add_argument("--site", default="FFI",
                   choices=("CCP", "DLA", "FFI", "LADT", "LBP", "PAS", "SABD",
                            "SBSM", "SMCA", "USC", "WNGC"))
    p.add_argument("--timeout", type=int, default=90)
    p.add_argument("--retries", type=int, default=3)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--overwrite", action="store_true")
    args = p.parse_args()
    if min(args.count, args.candidates, args.max_extract, args.timeout, args.retries) < 1:
        p.error("count, candidates, max-extract, retries and timeout must be positive")
    try:
        run(args)
    except (OSError, ValueError, RuntimeError, ET.ParseError) as exc:
        print("ERROR:", exc, file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
