"""Plot the MONTAGE / FCFS / BO_MAST / General Bayesian-optimization map.

Preserves the supplied reference style:
  * GP (Matern) surrogate contour lines and right-side colorbar
  * all evaluated parameter pairs as black X marks
  * global best as a large red X, annotated with its makespan ratio
  * beta horizontal, mu vertical (inverted), no plot title

Output: MONTAGE/FCFS/BO_MAST/BO_plot/General.png

Requires: pip install numpy pandas matplotlib scikit-learn
"""
from pathlib import Path
import warnings

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.cm import ScalarMappable
from matplotlib.colors import Normalize
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import Matern, ConstantKernel as C, WhiteKernel

# -------------- EDIT THESE PATHS IF NEEDED --------------
PROJECT_ROOT = Path(r"C:\Thesis\Paper2\Online_Rebuttal\OnlineTaskScheduling-BO")
CSV_PATH = PROJECT_ROOT / "MONTAGE" / "FCFS" / "BO_MAST" / "combo_results_General.csv"
OUTPUT_DIR = PROJECT_ROOT / "MONTAGE" / "FCFS" / "BO_MAST" / "BO_plot"
# ---------------------------------------------------------

GRID_N = 240
CONTOUR_ALPHA = 0.55
CONTOUR_LINEWIDTH = 1.4
LOW_Q_START = 0.01
LOW_Q_END = 0.20
N_LOW_LEVELS = 25
N_MID_LEVELS = 4
SHOW_BEST_VALUE = True  # Set False to hide the red numeric annotation.
SHOW_PLOT = True         # Set False to save the PNG without opening a window.


def plot_bo_map(csv_path: Path, output_dir: Path, grid_n: int = GRID_N) -> Path:
    csv_path = Path(csv_path)
    output_dir = Path(output_dir)
    if not csv_path.is_file():
        raise FileNotFoundError(f"Could not find CSV: {csv_path}")

    df = pd.read_csv(csv_path)
    required = {"P1", "P2", "value"}
    missing = required.difference(df.columns)
    if missing:
        raise ValueError(f"Missing columns {sorted(missing)} in {csv_path}")

    # Ignore incomplete evaluations; otherwise preserve the original sample order.
    df = df.copy()
    for col in required:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=list(required))
    if df.empty:
        raise ValueError("CSV has no valid numerical P1, P2, value rows")

    X = df[["P1", "P2"]].to_numpy(dtype=float)
    y = df["value"].to_numpy(dtype=float)
    if not np.isfinite(X).all() or not np.isfinite(y).all():
        raise ValueError("P1, P2 and value must be finite numbers")

    best_columns = {"global_best_P1", "global_best_P2", "global_best_value"}
    best = None
    if best_columns.issubset(df.columns):
        candidates = df[list(best_columns)].apply(pd.to_numeric, errors="coerce").dropna()
        if not candidates.empty:
            last = candidates.iloc[-1]
            best = (float(last["global_best_P1"]), float(last["global_best_P2"]),
                    float(last["global_best_value"]))
    if best is None:
        i = int(np.argmin(y))
        best = (float(X[i, 0]), float(X[i, 1]), float(y[i]))
    best_p1, best_p2, best_y = best

    # Match the original plot: use sampled bounds + a small padding for GP fit.
    def pad(lo: float, hi: float, frac: float = 0.05):
        if np.isclose(lo, hi):
            d = max(abs(lo) * 0.1, 0.1)
            return lo - d, hi + d
        d = (hi - lo) * frac
        return lo - d, hi + d

    p1_lo, p1_hi = pad(float(X[:, 0].min()), float(X[:, 0].max()))
    p2_lo, p2_hi = pad(float(X[:, 1].min()), float(X[:, 1].max()))

    # Same GP and contour quantiles as the attached reference code.
    kernel = (C(1.0, (1e-2, 1e2)) *
              Matern(length_scale=[0.5, 0.5], length_scale_bounds=(1e-2, 1e2), nu=2.5)
              + WhiteKernel(noise_level=1e-6))
    gp = GaussianProcessRegressor(kernel=kernel, normalize_y=True, random_state=0)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=UserWarning)
        gp.fit(X, y)

    p1_grid = np.linspace(p1_lo, p1_hi, grid_n)
    p2_grid = np.linspace(p2_lo, p2_hi, grid_n)
    P1g, P2g = np.meshgrid(p1_grid, p2_grid)
    Xg = np.column_stack([P1g.ravel(), P2g.ravel()])
    MU = gp.predict(Xg).reshape(grid_n, grid_n)

    lo = np.quantile(MU, LOW_Q_START)
    hi = np.quantile(MU, LOW_Q_END)
    low_levels = np.linspace(lo, hi, N_LOW_LEVELS)
    hi2 = np.quantile(MU, 0.95)
    mid_levels = np.linspace(hi, hi2, N_MID_LEVELS + 1)[1:]
    levels = np.unique(np.concatenate([low_levels, mid_levels]))

    fig = plt.figure(figsize=(8, 6))
    # Leave space for a colorbar on the right.
    ax = fig.add_axes([0.14, 0.15, 0.68, 0.73])
    ax.set_facecolor("#f2f2f2")

    if len(levels) > 1:
        ax.contour(P2g, P1g, MU, levels=levels, cmap="RdBu_r",
                   linewidths=CONTOUR_LINEWIDTH, alpha=CONTOUR_ALPHA, zorder=1)
        positive_levels = levels[levels > 0]
        if len(positive_levels) > 1 and positive_levels.max() > positive_levels.min():
            vmin, vmax = float(positive_levels.min()), float(positive_levels.max())
            sm = ScalarMappable(norm=Normalize(vmin=vmin, vmax=vmax), cmap="RdBu_r")
            sm.set_array([])
            # Dedicated colorbar axes keep the plot position consistent.
            cax = fig.add_axes([0.86, 0.15, 0.028, 0.73])
            cbar = fig.colorbar(sm, cax=cax)
            ticks = np.linspace(vmin, vmax, 10)
            cbar.set_ticks(ticks)
            cbar.set_ticklabels([f"{tick:.3f}" for tick in ticks])

    # Note: P2 on the X-axis and P1 on the Y-axis (same as reference).
    ax.scatter(X[:, 1], X[:, 0], marker="x", c="black", s=90,
               linewidths=2, alpha=0.95, zorder=3)
    ax.scatter([best_p2], [best_p1], marker="x", c="red",
               s=220, linewidths=3, zorder=4)

    # Keep the best makespan-ratio label inside the fixed plot bounds.
    if SHOW_BEST_VALUE:
        if best_p2 > 4.6:
            offset = (-9, -10)
            ha = "right"
        else:
            offset = (9, -10)
            ha = "left"
        ax.annotate(f"{best_y:.4f}", xy=(best_p2, best_p1), xytext=offset,
                    textcoords="offset points", color="red", fontweight="bold",
                    ha=ha, va="top", zorder=5,
                    bbox=dict(facecolor="white", edgecolor="none", alpha=0.9, pad=1.2))

    ax.set_xlabel(r"$\beta$", fontsize=16)
    ax.set_ylabel(r"$\mu$", fontsize=16)
    ax.tick_params(axis="both", labelsize=12)
    # Original MAST ranges and inverted vertical mu axis.
    ax.set_xlim(1.0, 5.0)
    ax.set_xticks(np.arange(1.0, 5.01, 0.5))
    ax.set_ylim(0.1, 0.9)
    ax.set_yticks(np.arange(0.1, 0.91, 0.1))
    ax.invert_yaxis()

    output_dir.mkdir(parents=True, exist_ok=True)
    output_file = output_dir / f"{csv_path.stem.removeprefix('combo_results_')}.png"
    fig.savefig(output_file, dpi=300)
    print(f"Plot saved to: {output_file}")
    if SHOW_PLOT:
        plt.show()
    plt.close(fig)
    return output_file


if __name__ == "__main__":
    plot_bo_map(CSV_PATH, OUTPUT_DIR)
