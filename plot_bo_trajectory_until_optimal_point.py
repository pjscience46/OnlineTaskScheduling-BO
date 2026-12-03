"""Plot BO trajectories, stopping at the first overall optimum.

Initial evaluations: black X markers
BO evaluations: blue dots connected in evaluation order
First overall optimum: red star

Only evaluations leading to the optimum are displayed.
No title, legend, evaluation numbers, or annotations.

Axis settings:
  MTPA/gamma: X ticks = 0.0 to 1.0, interval 0.2
  MAST/beta:  X ticks = 1.0 to 5.0, interval 1.0
  MTSA/alpha: X ticks = 1.0 to 5.0, interval 1.0
  All:        Y ticks = 0.1 to 0.9, interval 0.1 (inverted)

Requires:
    pip install pandas matplotlib numpy
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.patches import FancyArrowPatch
from matplotlib.ticker import FormatStrFormatter


# ================== EDIT THESE SETTINGS ==================

PROJECT_ROOT = Path(
    r"C:\Thesis\Paper2\Online_Rebuttal\OnlineTaskScheduling-BO"
)

CSV_PATHS = [
    PROJECT_ROOT / "Allocation" / "BO_MAST" / "combo_results_comm.csv",
    PROJECT_ROOT / "Allocation" / "BO_MAST" / "combo_results_Amdahl.csv",
    PROJECT_ROOT / "Allocation" / "BO_MAST" / "combo_results_General.csv",
    PROJECT_ROOT / "Allocation" / "BO_MAST" / "combo_results_Roofline.csv",

    PROJECT_ROOT / "Allocation" / "BO_MTSA" / "combo_results_comm.csv",
    PROJECT_ROOT / "Allocation" / "BO_MTSA" / "combo_results_Amdahl.csv",
    PROJECT_ROOT / "Allocation" / "BO_MTSA" / "combo_results_General.csv",
    PROJECT_ROOT / "Allocation" / "BO_MTSA" / "combo_results_Roofline.csv",

    PROJECT_ROOT / "Allocation" / "BO_MTPA" / "combo_results_comm.csv",
    PROJECT_ROOT / "Allocation" / "BO_MTPA" / "combo_results_Amdahl.csv",
    PROJECT_ROOT / "Allocation" / "BO_MTPA" / "combo_results_General.csv",
    PROJECT_ROOT / "Allocation" / "BO_MTPA" / "combo_results_Roofline.csv",
]

N_INITIAL = 20
N_INITIAL_OVERRIDES = {}

P1_LABEL = r"$\mu$"
P2_LABELS = {
    "BO_MAST": r"$\beta$",
    "BO_MTSA": r"$\alpha$",
    "BO_MTPA": r"$\gamma$",
}
DEFAULT_P2_LABEL = r"$\beta$"

INVERT_P1_AXIS = True
SHOW_DIRECTION_ARROWS = True

# "auto", "gamma", or "beta_alpha"
X_AXIS_MODE = "auto"

# Tick values must remain exactly these
Y_MIN = 0.1
Y_MAX = 0.9
Y_STEP = 0.1

# Small padding so points do not touch plot borders
X_PAD_GAMMA = 0.02
X_PAD_BETA_ALPHA = 0.08
Y_PAD = 0.02

FIGURE_SIZE = (9.5, 6.8)
EQUAL_BORDER_INCHES = 0.9
DPI = 300

# Visual styling
INITIAL_MARKER_SIZE = 110
INITIAL_LINEWIDTH = 2.3

BO_LINEWIDTH = 2.25
BO_MARKER_SIZE = 70
BO_COLOR = "#2563a5"

ARROW_SCALE = 13
ARROW_LINEWIDTH = 1.35
ARROW_ALPHA = 0.85

BEST_MARKER_SIZE = 360
BEST_EDGE_LINEWIDTH = 0.9

GRID_LINEWIDTH = 0.7
GRID_ALPHA = 0.65

# =========================================================


def initial_count_for(csv_path: Path, default: int) -> int:
    return int(
        N_INITIAL_OVERRIDES.get(
            str(csv_path),
            N_INITIAL_OVERRIDES.get(csv_path.name, default)
        )
    )


def add_direction_arrows(ax, xs: list[float], ys: list[float]) -> None:
    """Draw arrows between successive BO evaluations."""
    for x0, y0, x1, y1 in zip(xs[:-1], ys[:-1], xs[1:], ys[1:]):
        if x0 == x1 and y0 == y1:
            continue

        start = (
            x0 + 0.40 * (x1 - x0),
            y0 + 0.40 * (y1 - y0)
        )
        end = (
            x0 + 0.68 * (x1 - x0),
            y0 + 0.68 * (y1 - y0)
        )

        ax.add_patch(
            FancyArrowPatch(
                start,
                end,
                arrowstyle="-|>",
                mutation_scale=ARROW_SCALE,
                linewidth=ARROW_LINEWIDTH,
                color=BO_COLOR,
                alpha=ARROW_ALPHA,
                zorder=4,
            )
        )


def x_axis_settings(csv_path: Path, df: pd.DataFrame):
    """Choose fixed X-axis limits and tick spacing."""
    mode = X_AXIS_MODE

    if mode == "auto":
        parts_upper = {part.upper() for part in csv_path.parts}

        if "BO_MTPA" in parts_upper:
            mode = "gamma"
        elif "BO_MAST" in parts_upper or "BO_MTSA" in parts_upper:
            mode = "beta_alpha"
        else:
            mode = "gamma" if df["P2"].max() <= 1.0 + 1e-9 else "beta_alpha"

    if mode == "gamma":
        return (
            (0.0 - X_PAD_GAMMA, 1.0 + X_PAD_GAMMA),
            np.arange(0.0, 1.01, 0.2)
        )

    if mode == "beta_alpha":
        return (
            (1.0 - X_PAD_BETA_ALPHA, 5.0 + X_PAD_BETA_ALPHA),
            np.arange(1.0, 5.01, 1.0)
        )

    raise ValueError("X_AXIS_MODE must be auto, gamma, or beta_alpha")


def default_output_path(csv_path: Path) -> Path:
    csv_path = csv_path.resolve()

    root = next(
        (p for p in csv_path.parents if p.name.casefold() == "onlinetaskscheduling-bo"),
        None
    )

    prefix = "combo_results_"
    if csv_path.stem.casefold().startswith(prefix):
        model = csv_path.stem[len(prefix):]
    else:
        model = csv_path.stem

    if not model:
        raise ValueError(f"Cannot determine model from {csv_path.name}")

    if root is not None:
        relative_subfolder = csv_path.parent.relative_to(root)
        target_folder = root / "BO_Trajectory" / relative_subfolder / model
    else:
        target_folder = csv_path.parent / "BO_Trajectory" / model

    return target_folder / f"{csv_path.stem}_BO_trajectory.png"


def p2_label_for(csv_path: Path, df: pd.DataFrame) -> str:
    folder = csv_path.parent.name.upper()

    if folder in P2_LABELS:
        return P2_LABELS[folder]

    (_, _), ticks = x_axis_settings(csv_path, df)
    return r"$\gamma$" if len(ticks) == 6 else DEFAULT_P2_LABEL


def equal_axes_borders(fig, border_in: float) -> None:
    width_in, height_in = fig.get_size_inches()

    if not (0 < border_in < min(width_in, height_in) / 2):
        raise ValueError("EQUAL_BORDER_INCHES is too large")

    fig.subplots_adjust(
        left=border_in / width_in,
        right=1 - border_in / width_in,
        bottom=border_in / height_in,
        top=1 - border_in / height_in,
    )


def plot_trajectory(csv_path: Path, n_initial: int) -> Path:
    if not csv_path.is_file():
        raise FileNotFoundError(f"CSV file not found: {csv_path}")

    df = pd.read_csv(csv_path)

    required = ["eval_id", "P1", "P2", "value"]
    missing = set(required).difference(df.columns)

    if missing:
        raise ValueError(f"Missing CSV columns: {sorted(missing)}")

    if df.empty:
        raise ValueError("CSV contains no evaluations")

    for name in required:
        df[name] = pd.to_numeric(df[name], errors="raise")

    if df[required].isna().any().any():
        raise ValueError("CSV contains missing numerical values")

    if not np.isfinite(df[required].to_numpy(dtype=float)).all():
        raise ValueError("CSV contains infinite numerical values")

    df = df.sort_values("eval_id", kind="stable").reset_index(drop=True)

    if df["eval_id"].duplicated().any():
        raise ValueError("eval_id values must be unique")

    if not 0 <= n_initial <= len(df):
        raise ValueError(f"Invalid initial count: {n_initial}")

    # Stop trajectory at the first overall optimum
    total_evaluations = len(df)
    first_best_row = int(df["value"].idxmin())
    best = df.iloc[first_best_row].copy()
    df = df.iloc[:first_best_row + 1].copy()
    omitted = total_evaluations - len(df)

    initial = df.iloc[:n_initial]
    suggested = df.iloc[n_initial:]

    plt.rcParams.update({
        "font.family": "serif",
        "font.size": 12,
        "axes.labelsize": 17,
        "ps.fonttype": 42,
    })

    fig, ax = plt.subplots(figsize=FIGURE_SIZE, constrained_layout=False)

    # Initial evaluations
    if not initial.empty:
        ax.scatter(
            initial["P2"],
            initial["P1"],
            marker="x",
            s=INITIAL_MARKER_SIZE,
            linewidths=INITIAL_LINEWIDTH,
            color="black",
            zorder=5
        )

    # BO evaluations
    if not suggested.empty:
        xs = suggested["P2"].tolist()
        ys = suggested["P1"].tolist()

        ax.plot(
            xs,
            ys,
            color=BO_COLOR,
            linewidth=BO_LINEWIDTH,
            alpha=0.78,
            zorder=2
        )

        ax.scatter(
            xs,
            ys,
            marker="o",
            s=BO_MARKER_SIZE,
            color=BO_COLOR,
            edgecolors=BO_COLOR,
            linewidths=0.0,
            zorder=6
        )

        if SHOW_DIRECTION_ARROWS:
            add_direction_arrows(ax, xs, ys)

    # Best point
    ax.scatter(
        [best["P2"]],
        [best["P1"]],
        marker="*",
        s=BEST_MARKER_SIZE,
        color="red",
        edgecolor="white",
        linewidth=BEST_EDGE_LINEWIDTH,
        zorder=10
    )

    ax.set_xlabel(p2_label_for(csv_path, df))
    ax.set_ylabel(P1_LABEL)

    # X-axis
    (xmin, xmax), xticks = x_axis_settings(csv_path, df)
    ax.set_xlim(xmin, xmax)
    ax.set_xticks(xticks)
    ax.xaxis.set_major_formatter(FormatStrFormatter("%.1f"))

    # Y-axis with padding so top/bottom points don't touch border
    y_ticks = np.arange(Y_MIN, Y_MAX + Y_STEP / 2, Y_STEP)
    if INVERT_P1_AXIS:
        ax.set_ylim(Y_MAX + Y_PAD, Y_MIN - Y_PAD)
    else:
        ax.set_ylim(Y_MIN - Y_PAD, Y_MAX + Y_PAD)

    ax.set_yticks(y_ticks)
    ax.yaxis.set_major_formatter(FormatStrFormatter("%.1f"))

    ax.grid(
        True,
        linestyle="--",
        color="0.84",
        alpha=GRID_ALPHA,
        linewidth=GRID_LINEWIDTH
    )

    equal_axes_borders(fig, EQUAL_BORDER_INCHES)

    output = default_output_path(csv_path)
    output.parent.mkdir(parents=True, exist_ok=True)

    fig.savefig(output, dpi=DPI)
    plt.close(fig)

    print(
        f"[OK] {csv_path.name} -> {output} "
        f"(first optimum at eval_id={best['eval_id']:g}, "
        f"minimum={best['value']:.6f}, "
        f"shown={len(df)}, "
        f"hidden_after_optimum={omitted}, "
        f"initial={len(initial)}, "
        f"BO={len(suggested)})"
    )

    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)

    parser.add_argument(
        "--csv",
        action="append",
        type=Path,
        dest="csvs",
        help="CSV to plot; may be repeated."
    )

    parser.add_argument(
        "--initial",
        type=int,
        default=N_INITIAL,
        help="Number of initial evaluations"
    )

    args = parser.parse_args()

    files = args.csvs if args.csvs else CSV_PATHS

    if not files:
        parser.error("No CSV files configured.")

    done = 0
    missing = 0
    failed = 0

    for path in files:
        if not path.is_file():
            print(f"[SKIP — FILE NOT FOUND] {path}")
            missing += 1
            continue

        try:
            plot_trajectory(path, initial_count_for(path, args.initial))
            done += 1
        except (OSError, ValueError, KeyError) as exc:
            failed += 1
            print(f"[ERROR] {path}: {exc}")

    print(
        f"\nFinished: {done} PNG(s) saved, "
        f"{missing} missing file(s), "
        f"{failed} error(s)."
    )

    if not done:
        raise SystemExit(1)


if __name__ == "__main__":
    main()