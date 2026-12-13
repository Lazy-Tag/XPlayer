#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
# -*- coding: utf-8 -*-

"""
Overall performance scatter and QoE-breakdown figures.

Mode A) Default (scatter):
- For each test_name: compute representative point (mean/median) on (x=waste_rate, y=qoe)
- Draw BOTH x/y error bars (CI for the mean)
- One legend entry per (aliased) test_name

Mode B) --performance-breakdown  (BAR, style copied from your plot_qoe_bitrate_rebuf.py):
- Draw BAR chart for these 5 metrics (columns):
    1) avg_bitrate         -> "Bitrate"        (normalized by global p95)
    2) switch_pen          -> "Switch Penalty" (normalized by global p95)
    3) rebuffering_time    -> "Rebuffering"    (normalized by global p95)
    4) qoe                 -> "QoE"            (normalized by global p95)
    5) waste_rate          -> "Waste Rate"     (RAW 0~1, clamped)
- Print raw means and (where applicable) normalized means for selected groups
- Groups to print/plot come from a LIST (DEFAULT_PRINT_GROUPS), can override by --groups
- Save BOTH PNG(600dpi) and PDF (same basename as --out) and exit.

Input:
- A legacy single CSV, or a result directory containing qoe.csv,
  waste_rate.csv, transport.csv, and others.csv.

Output:
- Scatter: always outputs BOTH .png and .pdf derived from --out
- Breakdown: always outputs BOTH .png and .pdf derived from --out

Notes:
- Label aliasing is shared between modes.
- In breakdown mode, we do NOT draw scatter at all; we only draw the bar chart and exit.
"""

from __future__ import annotations
import argparse
import os
import math
import sys
from dataclasses import dataclass
from typing import Dict, Tuple, List, DefaultDict, Iterable, Any
from collections import defaultdict

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from scipy import stats as sp_stats

try:
    from plot_config import (
        AXIS_LABEL_FONTSIZE,
        DENSE_XTICK_FONTSIZE,
        FIGURE_SIZES,
        apply_fixed_layout,
        LEGEND_FONTSIZE,
        OVERALL_AMPHI_MARKER_SIZE,
        OVERALL_SCATTER_CAPSIZE as SCATTER_CAPSIZE,
        OVERALL_SCATTER_ERRORBAR_WIDTH as SCATTER_ERRORBAR_WIDTH,
        OVERALL_SCATTER_MARKER_EDGE_WIDTH as SCATTER_MARKER_EDGE_WIDTH,
        OVERALL_SCATTER_MARKER_SIZE as SCATTER_MARKER_SIZE,
        XTICK_FONTSIZE,
        WIDE_BAR_LEGEND_FONTSIZE,
        YTICK_FONTSIZE,
        add_named_better_arrow as add_shared_better_arrow,
        algorithm_name,
        apply_plot_style,
        bar_style,
        enable_quiet_mode,
        reserve_lower_right_space,
        overall_scatter_style,
    )
except ImportError:
    from .plot_config import (
        AXIS_LABEL_FONTSIZE,
        DENSE_XTICK_FONTSIZE,
        FIGURE_SIZES,
        apply_fixed_layout,
        LEGEND_FONTSIZE,
        OVERALL_AMPHI_MARKER_SIZE,
        OVERALL_SCATTER_CAPSIZE as SCATTER_CAPSIZE,
        OVERALL_SCATTER_ERRORBAR_WIDTH as SCATTER_ERRORBAR_WIDTH,
        OVERALL_SCATTER_MARKER_EDGE_WIDTH as SCATTER_MARKER_EDGE_WIDTH,
        OVERALL_SCATTER_MARKER_SIZE as SCATTER_MARKER_SIZE,
        XTICK_FONTSIZE,
        WIDE_BAR_LEGEND_FONTSIZE,
        YTICK_FONTSIZE,
        add_named_better_arrow as add_shared_better_arrow,
        algorithm_name,
        apply_plot_style,
        bar_style,
        enable_quiet_mode,
        reserve_lower_right_space,
        overall_scatter_style,
    )

# =========================
# Global style (scatter part)
# =========================
SCATTER_AXIS_LABEL_FONTSIZE = AXIS_LABEL_FONTSIZE
SCATTER_AXIS_TICK_FONTSIZE = XTICK_FONTSIZE
SCATTER_LEGEND_FONTSIZE = LEGEND_FONTSIZE


def configure_scatter_style() -> None:
    apply_plot_style()

EPS = 1e-12


@dataclass
class Pt:
    name: str
    n: int
    x: float   # waste rate rep
    y: float   # qoe rep
    xerr: float
    yerr: float


# =========================
# Result loading
# =========================
SPLIT_RESULT_TABLES = ("qoe", "waste_rate", "transport", "others")
RESULT_KEY_COLUMNS = [
    "test_name",
    "group",
    "scene",
    "horizon",
    "avg_smdp_cost_ms",
    "loss_rate",
    "link_buf",
    "recv_win",
    "I",
    "lambda",
    "K",
    "smdp_k",
    "amphi_min_play_prob",
    "cold_start",
]


def normalize_result_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Add legacy metric names expected by this plotting script."""
    if "qoe" not in df.columns and "avg_qoe" in df.columns:
        df["qoe"] = df["avg_qoe"]
    if "waste_rate" not in df.columns and "avg_waste_rate" in df.columns:
        df["waste_rate"] = df["avg_waste_rate"]
    return df


def read_result_table(path: str, table_name: str = "") -> pd.DataFrame:
    df = pd.read_csv(path)
    if table_name and "details" in df.columns:
        df = df.rename(columns={"details": f"{table_name}_details"})
    return normalize_result_columns(df)


def merge_result_tables(frames: List[pd.DataFrame]) -> pd.DataFrame:
    if not frames:
        raise FileNotFoundError("no result csv files found")

    merged = frames[0]
    for df in frames[1:]:
        keys = [c for c in RESULT_KEY_COLUMNS if c in merged.columns and c in df.columns]
        if not keys:
            keys = [c for c in ("test_name", "group", "scene") if c in merged.columns and c in df.columns]
        if not keys:
            raise KeyError("cannot merge result tables: no shared key columns")

        overlap = [c for c in df.columns if c in merged.columns and c not in keys]
        df_merge = df.drop(columns=overlap) if overlap else df
        merged = merged.merge(df_merge, on=keys, how="outer")

    return normalize_result_columns(merged)


def load_result_dataframe(input_path: str) -> pd.DataFrame:
    if os.path.isdir(input_path):
        frames: List[pd.DataFrame] = []
        for table_name in SPLIT_RESULT_TABLES:
            table_path = os.path.join(input_path, f"{table_name}.csv")
            if os.path.exists(table_path):
                frames.append(read_result_table(table_path, table_name))
        if not frames:
            raise FileNotFoundError(f"no split result csv files found under: {input_path}")
        return merge_result_tables(frames)

    return read_result_table(input_path)


# =========================
# CI helpers (scatter)
# =========================
def ci_halfwidth_mean_t(x: np.ndarray, alpha: float) -> float:
    """Two-sided CI half width for mean via t-dist."""
    x = np.asarray(x, dtype=np.float64)
    x = x[np.isfinite(x)]
    n = int(x.size)
    if n <= 1:
        return 0.0
    sd = float(np.std(x, ddof=1))
    sem = sd / np.sqrt(n)
    tcrit = float(sp_stats.t.ppf(1.0 - alpha / 2.0, n - 1))
    return float(tcrit * sem)


def ci_halfwidth_mean_parametric_z(x: np.ndarray, alpha: float) -> float:
    """Two-sided CI half width for mean via normal approx (z)."""
    x = np.asarray(x, dtype=np.float64)
    x = x[np.isfinite(x)]
    n = int(x.size)
    if n <= 1:
        return 0.0
    sd = float(np.std(x, ddof=1))
    sem = sd / np.sqrt(n)
    z = float(sp_stats.norm.ppf(1.0 - alpha / 2.0))
    return float(z * sem)


def ci_halfwidth_mean_bootstrap(x: np.ndarray, alpha: float, B: int, seed: int) -> float:
    x = np.asarray(x, dtype=np.float64)
    x = x[np.isfinite(x)]
    n = int(x.size)
    if n <= 1:
        return 0.0
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, n, size=(B, n))
    means = x[idx].mean(axis=1)
    lo = float(np.quantile(means, alpha / 2.0))
    hi = float(np.quantile(means, 1.0 - alpha / 2.0))
    return 0.5 * (hi - lo)


def compute_points(
        df: pd.DataFrame,
        name_col: str,
        xcol: str,
        ycol: str,
        rep: str,
        ci_method: str,
        ci_level: float,
        min_n: int,
        bootstrap_B: int,
        bootstrap_seed: int,
) -> List[Pt]:
    alpha = 1.0 - float(ci_level)

    pts: List[Pt] = []
    for name, g in df.groupby(name_col, sort=False):
        xx = pd.to_numeric(g[xcol], errors="coerce").to_numpy(dtype=np.float64)
        yy = pd.to_numeric(g[ycol], errors="coerce").to_numpy(dtype=np.float64)
        m = np.isfinite(xx) & np.isfinite(yy)
        xx = xx[m]
        yy = yy[m]
        n = int(xx.size)
        if n < min_n:
            continue

        if rep == "median":
            x_rep = float(np.median(xx))
            y_rep = float(np.median(yy))
        else:
            x_rep = float(np.mean(xx))
            y_rep = float(np.mean(yy))

        if ci_method == "bootstrap":
            xerr = ci_halfwidth_mean_bootstrap(xx, alpha=alpha, B=bootstrap_B, seed=bootstrap_seed)
            yerr = ci_halfwidth_mean_bootstrap(yy, alpha=alpha, B=bootstrap_B, seed=bootstrap_seed)
        elif ci_method == "z":
            xerr = ci_halfwidth_mean_parametric_z(xx, alpha=alpha)
            yerr = ci_halfwidth_mean_parametric_z(yy, alpha=alpha)
        else:
            xerr = ci_halfwidth_mean_t(xx, alpha=alpha)
            yerr = ci_halfwidth_mean_t(yy, alpha=alpha)

        pts.append(Pt(str(name), n, x_rep, y_rep, float(xerr), float(yerr)))

    return pts


# =========================
# Improvement metrics (scatter printing, mean only)
# =========================
def qoe_improvement_percent(a: float, b: float, eps: float = EPS) -> float:
    """QoE improvement relative to baseline B: 100*(A-B)/|B|."""
    if not (np.isfinite(a) and np.isfinite(b)):
        return np.nan
    den = abs(b)
    if den < eps:
        return np.nan
    return 100.0 * (a - b) / den


def waste_reduction_percent(amphi_w: float, base_w: float, eps: float = EPS) -> float:
    """Positive means Amphi reduces waste: 100*(B-A)/|B|."""
    if not (np.isfinite(amphi_w) and np.isfinite(base_w)):
        return np.nan
    if abs(base_w) < eps:
        return np.nan
    return 100.0 * (base_w - amphi_w) / abs(base_w)


def print_aligned_table(headers: List[str], rows: List[List[str]]) -> None:
    widths = [
        max(len(str(row[i])) for row in [headers] + rows)
        for i in range(len(headers))
    ]

    def format_row(row: List[str]) -> str:
        cells = []
        for i, value in enumerate(row):
            text = str(value)
            cells.append(text.ljust(widths[i]) if i < 2 else text.rjust(widths[i]))
        return "  ".join(cells)

    print(format_row(headers))
    print(format_row(["-" * width for width in widths]))
    for row in rows:
        print(format_row(row))


def print_scheduler_improvement_ranges(points: List[Pt], ci_level: float) -> None:
    amphi = next((point for point in points if point.name == "Amphi"), None)
    if amphi is None:
        return
    rows: List[List[str]] = []
    for scheme in ("Dashlet", "Gamora", "DeLoad"):
        baselines = [point for point in points if point.name.startswith(f"{scheme}-")]
        if not baselines:
            continue
        metrics = (
            ("QoE increase", amphi.y, amphi.yerr, 3,
             [(qoe_improvement_percent(amphi.y, p.y), p.name) for p in baselines]),
            ("Waste reduction", amphi.x, amphi.xerr, 4,
             [(waste_reduction_percent(amphi.x, p.x), p.name) for p in baselines]),
        )
        for metric, mean, error, digits, values in metrics:
            finite = [(value, name) for value, name in values if np.isfinite(value)]
            if finite:
                low, low_name = min(finite)
                high, high_name = max(finite)
                interval = f"[{low:+.2f}%, {high:+.2f}%]"
            else:
                interval, low_name, high_name = "-", "-", "-"
            rows.append([
                scheme, metric, f"{mean:.{digits}f} ± {error:.{digits}f}",
                interval, low_name, high_name,
            ])
    if rows:
        print("\n=== Amphi improvement by scheme across all available path schedulers ===")
        print("Ranges compare scheduler-specific means; positive means Amphi is better.")
        print_aligned_table(
            ["Scheme", "Metric", f"Amphi mean ± {100.0 * ci_level:g}%CI",
             "Improvement range", "Min vs", "Max vs"], rows,
        )


def pareto_frontier(points: Iterable[Pt]) -> List[Pt]:
    """Return non-dominated points for lower x and higher y."""
    finite_points = [
        point for point in points
        if np.isfinite(point.x) and np.isfinite(point.y)
    ]
    frontier = [
        point
        for point in finite_points
        if not any(
            other.x <= point.x
            and other.y >= point.y
            and (other.x < point.x or other.y > point.y)
            for other in finite_points
            if other is not point
        )
    ]
    return sorted(frontier, key=lambda point: (point.x, -point.y, point.name))


def print_pareto_frontier(points: Iterable[Pt], ci_level: float) -> None:
    baseline_points = [
        point for point in points
        if point.name.strip().casefold() != "amphi"
    ]
    frontier = pareto_frontier(baseline_points)
    ci_text = f"{100.0 * ci_level:g}%CI"
    rows = [
        [
            point.name,
            str(point.n),
            f"{point.x:.4f} ± {point.xerr:.4f}",
            f"{point.y:.3f} ± {point.yerr:.3f}",
        ]
        for point in frontier
    ]

    print("\n=== Pareto frontier (Amphi excluded; lower Waste Rate, higher QoE) ===")
    print("Dominance uses group means; confidence intervals are reporting only.")
    print_aligned_table(
        [
            "Group",
            "n",
            f"Waste Rate (mean ± {ci_text})",
            f"QoE (mean ± {ci_text})",
        ],
        rows,
    )


# =========================
# X-axis ticks for scatter: sparse but no forced rounding
# =========================
def nice_step(raw: float) -> float:
    """Round raw step to a 'nice' step: 1/2/2.5/5/10 × 10^k."""
    if not np.isfinite(raw) or raw <= 0:
        return 1.0
    exp = 10.0 ** math.floor(math.log10(raw))
    frac = raw / exp
    if frac <= 1.0:
        n = 1.0
    elif frac <= 2.0:
        n = 2.0
    elif frac <= 2.5:
        n = 2.5
    elif frac <= 5.0:
        n = 5.0
    else:
        n = 10.0
    return n * exp


def decimals_for_step(step: float, max_d: int = 6) -> int:
    """Find minimal decimals d such that step * 10^d is (almost) integer."""
    if not np.isfinite(step) or step <= 0:
        return 0
    for d in range(max_d + 1):
        v = step * (10 ** d)
        if abs(v - round(v)) < 1e-9:
            return d
    return max_d


def fmt_by_decimals(x: float, dec: int) -> str:
    """Format with dec decimals then strip trailing zeros/dot."""
    s = f"{x:.{dec}f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


def add_better_arrow(
        ax: Any,
        arrow_dir: int,
        text: str = "Better",
        pad_frac: float = 0.8,
        len_frac: float = 0.17,
) -> None:
    del arrow_dir, text, pad_frac, len_frac
    add_shared_better_arrow(ax, "overall_performance")


# ============================================================
# BAR PLOT STYLE (copied from your plot_qoe_bitrate_rebuf.py)
# ============================================================
import matplotlib as mpl  # noqa: E402

apply_plot_style()

BASE_COLORS  = ['#FF6B6B', '#FFD93D', '#6BCF7F', '#4ECDC4',
                '#45B7D1', '#96CEB4', '#FFEAA7', '#DDA0DD']
BASE_HATCHES = ['', '///', '...', 'xxx', '\\\\\\', '+++', 'ooo', '|||']

CUSTOM_STYLE = {
    "Amphi":            {"color": (238/255, 22/255, 22/255),   "hatch": "",   "white_bg": True},
    "DA-S":             {"color": (127/255, 127/255, 127/255), "hatch": "///","white_bg": True},
    "DE-S":             {"color": (8/255, 126/255, 210/255),   "hatch": "...","white_bg": True},
    "OR-S":             {"color": (132/255, 19/255, 238/255),  "hatch": "xx", "white_bg": True},
    "Dashlet-MinRTT":   {"color": (254/255, 122/255, 6/255),   "hatch": "\\\\\\\\", "white_bg": True},
    "DeLoad-MinRTT":    {"color": (11/255, 174/255, 11/255),   "hatch": "++", "white_bg": True},
    "OR-M":             {"color": (8/255, 193/255, 213/255),   "hatch": "oo", "white_bg": True},
    "Gamora-MinRTT":    {"color": "#264653",                  "hatch": "--", "white_bg": True},
    "Dashlet-XLINK":    {"color": (127/255, 72/255, 61/255),   "hatch": "",   "white_bg": False},
    "DeLoad-XLINK":     {"color": (213/255, 213/255, 7/255),   "hatch": "*",  "white_bg": True},
    "OR-X":             {"color": (232/255, 82/255, 187/255),  "hatch": "|||","white_bg": True},
    "Gamora-XLINK":     {"color": "#e76f51",                  "hatch": "..", "white_bg": True},
    "Dashlet-Chorus":   {"color": "#1f77b4",                  "hatch": "//", "white_bg": True},
    "DeLoad-Chorus":    {"color": "#111111",                  "hatch": "xx", "white_bg": True},
    "OR-C":             {"color": "#9467bd",                  "hatch": "OO", "white_bg": True},
    "Gamora-Chorus":    {"color": "#2a9d8f",                  "hatch": "++", "white_bg": True},
    "SS-SP":            {"color": (127/255, 127/255, 127/255), "hatch": "///","white_bg": True},
    "SS-MinRTT":        {"color": (8/255, 126/255, 210/255),   "hatch": "...","white_bg": True},
    "SS-XLINK":         {"color": (127/255, 72/255, 61/255),   "hatch": "xx", "white_bg": True},
    "RR-SP":            {"color": (254/255, 122/255, 6/255),   "hatch": "\\\\\\\\", "white_bg": True},
    "RR-MinRTT":        {"color": (132/255, 19/255, 238/255),  "hatch": "++", "white_bg": True},
    "RR-XLINK":         {"color": (11/255, 174/255, 11/255),   "hatch": "oo", "white_bg": True},
    "PO-SP":            {"color": (232/255, 82/255, 187/255),  "hatch": "",   "white_bg": False},
    "PO-MinRTT":        {"color": (8/255, 193/255, 213/255),   "hatch": "*",  "white_bg": True},
    "PO-XLINK":         {"color": (213/255, 213/255, 7/255),   "hatch": "|||","white_bg": True},
}

def _get_style_for_label(lab: str, idx: int, colors: List[str], hatches: List[str]) -> Tuple[Any, str, bool]:
    del idx, colors, hatches
    color, hatch = bar_style(lab)
    return color, hatch, bool(hatch)

def _safe_np_list(a: List[float]) -> np.ndarray:
    arr = np.asarray(a, dtype=float)
    return arr[np.isfinite(arr)]

def _fmt(x: float, nd: int = 6) -> str:
    if x is None or (isinstance(x, float) and (not np.isfinite(x))):
        return "nan"
    return f"{float(x):.{nd}f}"

def calculate_statistics(data_dict: Dict[str, List[float]]) -> Dict[str, Tuple[float, float, float]]:
    """mean, lo, hi (95% CI via t)"""
    out: Dict[str, Tuple[float, float, float]] = {}
    for label, vals in data_dict.items():
        arr = _safe_np_list(vals)
        if arr.size == 0:
            continue
        mean = float(arr.mean())
        n = int(arr.size)
        if n > 1:
            sd = float(arr.std(ddof=1))
            sem = sd / np.sqrt(n)
            t_crit = float(sp_stats.t.ppf(0.975, n - 1))
            half = float(t_crit * sem)
            lo, hi = mean - half, mean + half
        else:
            lo = hi = mean
        out[label] = (mean, lo, hi)
    return out

def compute_global_p95(data_dict: Dict[str, List[float]]) -> float:
    all_vals: List[float] = []
    for vals in data_dict.values():
        all_vals.extend([float(v) for v in vals if v is not None and np.isfinite(v)])
    arr = _safe_np_list(all_vals)
    if arr.size == 0:
        return 1.0
    return float(np.percentile(arr, 95))

def normalize_stats_by_scalar(stats_dict: Dict[str, Tuple[float, float, float]], scalar: float) -> Dict[str, Tuple[float, float, float]]:
    if scalar <= 0 or not stats_dict:
        return {}
    return {k: (m / scalar, lo / scalar, hi / scalar) for k, (m, lo, hi) in stats_dict.items()}

def _auto_fig_width(n_groups: int, show_legend: bool) -> float:
    n_groups = max(1, int(n_groups))
    base = 4.0
    step = 2.3
    w = base + (n_groups - 1) * step
    if show_legend:
        w += 0.6
    return float(max(6.0, min(w, 18.0)))  # Allow a wider figure for additional metrics

def plot_bar_metrics(
        metrics: List[Tuple[Dict[str, Tuple[float, float, float]], str]],
        labels: List[str],
        output_file_png: str,
        output_file_pdf: str,
        show_legend: bool,
        show_ci: bool,
        ylabel: str,
) -> None:
    n_labels = len(labels)
    if n_labels == 0:
        print("No labels to plot.", file=sys.stderr)
        raise SystemExit(1)

    n_groups = len(metrics)
    fig_w, fig_h = FIGURE_SIZES["wide_bar"]
    fig, ax = plt.subplots(figsize=(fig_w, fig_h))

    colors = (BASE_COLORS * ((n_labels + 7) // 8))[:n_labels]
    hatches = (BASE_HATCHES * ((n_labels + 7) // 8))[:n_labels]

    group_names = [name for _, name in metrics]
    group_centers = np.arange(n_groups, dtype=float) * 1.1
    group_width = 1.20
    slot_width = group_width / n_labels
    bar_width = slot_width * 0.76
    bar_group_width = bar_width * n_labels

    y_max_seen = 0.0

    for g_idx, (stats_dict, _) in enumerate(metrics):
        gc = group_centers[g_idx]
        for l_idx, lab in enumerate(labels):
            if lab not in stats_dict:
                continue
            mean, lo, hi = stats_dict[lab]
            x_pos = gc - bar_group_width / 2 + (l_idx + 0.5) * bar_width

            if show_ci and np.isfinite(hi):
                y_max_seen = max(y_max_seen, float(hi))
            elif np.isfinite(mean):
                y_max_seen = max(y_max_seen, float(mean))

            color, hatch, _white_bg = _get_style_for_label(lab, l_idx, colors, hatches)

            if hatch == '':
                ax.bar(x_pos, mean, bar_width,
                       facecolor=color, edgecolor='black',
                       linewidth=1.4, alpha=0.85)
            else:
                ax.bar(x_pos, mean, bar_width,
                       facecolor='white', edgecolor=color,
                       hatch=hatch, linewidth=1.4, alpha=0.9)
                ax.bar(x_pos, mean, bar_width,
                       facecolor='none', edgecolor='black', linewidth=1.4)

            if show_ci:
                yerr_lower = max(0.0, mean - lo)
                yerr_upper = max(0.0, hi - mean)
                ax.errorbar(
                    x_pos, mean,
                    yerr=[[yerr_lower], [yerr_upper]],
                    fmt='none', ecolor='black',
                    capsize=8, linewidth=1.5, capthick=1.5
                )

    ax.tick_params(
        axis='x', which='major', labelsize=DENSE_XTICK_FONTSIZE
    )
    ax.tick_params(axis='y', which='major', labelsize=YTICK_FONTSIZE)
    ax.set_ylabel(ylabel, fontsize=AXIS_LABEL_FONTSIZE)

    y_top = (
        0.05
        if not np.isfinite(y_max_seen) or y_max_seen <= 0
        else y_max_seen + 0.20
    )
    ax.set_ylim(0, y_top)

    ax.set_xlim(group_centers[0] - 0.6, group_centers[-1] + 0.6)
    ax.set_xticks(group_centers)
    ax.set_xticklabels(group_names, fontsize=DENSE_XTICK_FONTSIZE)
    ax.grid(axis='y', linestyle='-', alpha=0.3, linewidth=0.8)
    ax.set_axisbelow(True)
    for spine in ax.spines.values():
        spine.set_visible(True)
        spine.set_linewidth(1.2)
        spine.set_color('black')

    if show_legend:
        legend_elements: List[Patch] = []
        for i, lab in enumerate(labels):
            color, hatch, white_bg = _get_style_for_label(lab, i, colors, hatches)
            display_label = algorithm_name(lab)
            if (not white_bg) and hatch == "":
                patch = Patch(facecolor=color, edgecolor='black',
                              label=display_label, linewidth=1.2, alpha=0.85)
            else:
                patch = Patch(facecolor='white', edgecolor=color,
                              hatch=hatch, label=display_label, linewidth=1.2, alpha=0.9)
            legend_elements.append(patch)

        ax.legend(
            handles=legend_elements,
            ncol=min(len(labels), 6),
            loc='upper center',
            bbox_to_anchor=(0.5, 0.98),
            fontsize=WIDE_BAR_LEGEND_FONTSIZE, frameon=False,
            handlelength=1.5, handletextpad=0.5,
            columnspacing=0.6, borderaxespad=0.0,
        )

    apply_fixed_layout(fig, "wide_bar")

    # save PNG + PDF
    os.makedirs(os.path.dirname(output_file_png) or ".", exist_ok=True)
    fig.savefig(output_file_png, dpi=600, facecolor='white', edgecolor='none')
    print(f"[BAR] Saved PNG: {output_file_png}")

    os.makedirs(os.path.dirname(output_file_pdf) or ".", exist_ok=True)
    fig.savefig(output_file_pdf, facecolor='white', edgecolor='none')
    print(f"[BAR] Saved PDF: {output_file_pdf}")

    plt.close(fig)

def _print_mean_ci(title: str, stats_dict: Dict[str, Tuple[float, float, float]], order: List[str]) -> None:
    print(f"\n=== {title} ===")
    width = max([len("test_name"), *(len(lb) for lb in order)])
    print(f"{'test_name':<{width}}  {'mean ± 95%CI':>25}")
    for lb in order:
        if lb not in stats_dict:
            continue
        m, lo, hi = stats_dict[lb]
        cell = f"{_fmt(m, 6)} ± {_fmt((hi - lo) / 2.0, 6)}"
        print(f"{lb:<{width}}  {cell:>25}")


# =========================
# Name aliasing (shared)
# =========================
name_alias = {
    "AMPHI": "Amphi",
    "Amphi": "Amphi",
    "DA-S": "DA-S",
    "DA-M": "Dashlet-MinRTT",
    "DA-X": "Dashlet-XLINK",
    "DE-S": "DE-S",
    "DE-M": "DeLoad-MinRTT",
    "DE-X": "DeLoad-XLINK",
    "OR-S": "OR-S",
    "OR-M": "OR-M",
    "OR-X": "OR-X",
    "GA-M": "Gamora-MinRTT",
    "GA-X": "Gamora-XLINK",
    "DA-C": "Dashlet-Chorus",
    "DE-C": "DeLoad-Chorus",
    "OR-C": "OR-C",
    "GA-C": "Gamora-Chorus",
    "Dashlet-MinRTT": "Dashlet-MinRTT",
    "Dashlet-XLINK": "Dashlet-XLINK",
    "Dashlet-Chorus": "Dashlet-Chorus",
    "DeLoad-MinRTT": "DeLoad-MinRTT",
    "DeLoad-XLINK": "DeLoad-XLINK",
    "DeLoad-Chorus": "DeLoad-Chorus",
    "Gamora-MinRTT": "Gamora-MinRTT",
    "Gamora-XLINK": "Gamora-XLINK",
    "Gamora-Chorus": "Gamora-Chorus",
    "S-S": "SS-SP",
    "S-M": "SS-MinRTT",
    "S-X": "SS-XLINK",
    "R-S": "RR-SP",
    "R-M": "RR-MinRTT",
    "R-X": "RR-XLINK",
    "P-S": "PO-SP",
    "P-M": "PO-MinRTT",
    "P-X": "PO-XLINK",
}
name_alias_casefold = {
    alias.casefold(): canonical for alias, canonical in name_alias.items()
}

DEFAULT_PRINT_GROUPS = [
    "Dashlet-XLINK",
    "DeLoad-XLINK",
    "Gamora-XLINK",
    "Amphi",
]

def _alias_series(s: pd.Series) -> pd.Series:
    def _map_one(x: Any) -> str:
        key = str(x).strip()
        return name_alias_casefold.get(key.casefold(), key)
    return s.astype(str).map(_map_one)


# =========================
# Breakdown extraction (7 metrics, with optional VMAF for legacy inputs)
# =========================
def extract_performance_breakdown(
        df: pd.DataFrame,
        name_col: str,
        groups_keep: List[str],
) -> Tuple[
    Dict[str, List[float]],  # bitrate
    Dict[str, List[float]],  # vmaf
    Dict[str, List[float]],  # switch
    Dict[str, List[float]],  # ttff
    Dict[str, List[float]],  # rebuf
    Dict[str, List[float]],  # qoe
    Dict[str, List[float]],  # waste
]:
    need_cols = [
        "avg_bitrate",
        "switch_pen",
        "ttff",
        "rebuffering_time",
        "qoe",
        "waste_rate",
    ]
    for c in need_cols:
        if c not in df.columns:
            raise KeyError(f"missing column for --performance-breakdown: {c}")

    labels = _alias_series(df[name_col])
    keep_set = set(groups_keep)

    bitrate_data: Dict[str, List[float]] = defaultdict(list)
    vmaf_data: Dict[str, List[float]] = defaultdict(list)
    switch_data: Dict[str, List[float]] = defaultdict(list)
    ttff_data: Dict[str, List[float]] = defaultdict(list)
    rebuf_data: Dict[str, List[float]] = defaultdict(list)
    qoe_data: Dict[str, List[float]] = defaultdict(list)
    waste_data: Dict[str, List[float]] = defaultdict(list)

    br = pd.to_numeric(df["avg_bitrate"], errors="coerce").to_numpy(dtype=np.float64)
    vm = (
        pd.to_numeric(df["avg_vmaf"], errors="coerce").to_numpy(dtype=np.float64)
        if "avg_vmaf" in df.columns
        else np.full(len(df), np.nan, dtype=np.float64)
    )
    sw = pd.to_numeric(df["switch_pen"], errors="coerce").to_numpy(dtype=np.float64)
    tt = pd.to_numeric(df["ttff"], errors="coerce").to_numpy(dtype=np.float64)
    rb = pd.to_numeric(df["rebuffering_time"], errors="coerce").to_numpy(dtype=np.float64)
    qo = pd.to_numeric(df["qoe"], errors="coerce").to_numpy(dtype=np.float64)
    wa = pd.to_numeric(df["waste_rate"], errors="coerce").to_numpy(dtype=np.float64)

    for lab, vbr, vvm, vsw, vtt, vrb, vq, vw in zip(
        labels.to_list(), br, vm, sw, tt, rb, qo, wa
    ):
        if lab not in keep_set:
            continue
        if np.isfinite(vbr):
            bitrate_data[lab].append(float(vbr))
        if np.isfinite(vvm):
            vmaf_data[lab].append(float(vvm))
        if np.isfinite(vsw):
            switch_data[lab].append(float(vsw))
        if np.isfinite(vtt):
            ttff_data[lab].append(float(vtt))
        if np.isfinite(vrb):
            rebuf_data[lab].append(float(vrb))
        if np.isfinite(vq):
            qoe_data[lab].append(float(vq))
        if np.isfinite(vw):
            # clamp to [0,1] like your other script
            fv = float(vw)
            if fv < 0.0:
                fv = 0.0
            if fv > 1.0:
                fv = 1.0
            waste_data[lab].append(fv)

    present = (
        set(bitrate_data)
        | set(vmaf_data)
        | set(switch_data)
        | set(ttff_data)
        | set(rebuf_data)
        | set(qoe_data)
        | set(waste_data)
    )
    ordered = [g for g in groups_keep if g in present]

    bitrate_data = {k: bitrate_data.get(k, []) for k in ordered}
    vmaf_data    = {k: vmaf_data.get(k, []) for k in ordered}
    switch_data  = {k: switch_data.get(k, []) for k in ordered}
    ttff_data    = {k: ttff_data.get(k, []) for k in ordered}
    rebuf_data   = {k: rebuf_data.get(k, []) for k in ordered}
    qoe_data     = {k: qoe_data.get(k, []) for k in ordered}
    waste_data   = {k: waste_data.get(k, []) for k in ordered}
    return (
        bitrate_data,
        vmaf_data,
        switch_data,
        ttff_data,
        rebuf_data,
        qoe_data,
        waste_data,
    )


def build_all_groups_dict(df: pd.DataFrame, name_col: str, col: str, clamp01: bool = False) -> Dict[str, List[float]]:
    labels_all = _alias_series(df[name_col]).astype(str)
    vals = pd.to_numeric(df[col], errors="coerce").to_numpy(dtype=np.float64)
    out: Dict[str, List[float]] = defaultdict(list)
    for lab, v in zip(labels_all.to_list(), vals):
        if not np.isfinite(v):
            continue
        fv = float(v)
        if clamp01:
            if fv < 0.0: fv = 0.0
            if fv > 1.0: fv = 1.0
        out[lab].append(fv)
    return out


# =========================
# Scatter styles (original)
# =========================
style_scatter = {
    name: overall_scatter_style(name)
    for name in CUSTOM_STYLE
}


def split_out_basename(out_path: str) -> Tuple[str, str, str]:
    """
    For breakdown mode:
      --out can be:
        - something.png / something.pdf -> basename = something
        - something (no ext)           -> basename = something
    Returns: (basename, png_path, pdf_path)
    """
    out_path = out_path.strip()
    root, ext = os.path.splitext(out_path)
    ext = ext.lower()
    if ext in (".png", ".pdf"):
        base = root
    else:
        base = out_path
    png_path = base + ".png"
    pdf_path = base + ".pdf"
    return base, png_path, pdf_path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input", help="input legacy csv or split result directory")
    ap.add_argument("--name-col", default="test_name", help="name column (default test_name)")

    # scatter cols
    ap.add_argument("--xcol", default="waste_rate", help="x column (default waste_rate)")
    ap.add_argument("--ycol", default="qoe", help="y column (default qoe)")
    ap.add_argument("--rep", choices=["mean", "median"], default="mean", help="representative point (default mean)")

    ap.add_argument("--ci-method", choices=["t", "z", "bootstrap"], default="t",
                    help="CI method for mean (default t)")
    ap.add_argument("--ci-level", type=float, default=0.95, help="CI level (default 0.95)")
    ap.add_argument("--no-ci", action="store_true",
                    help="do not draw CI error bars in scatter or breakdown plots")
    ap.add_argument("--min-n", type=int, default=4, help="min samples per test_name (default 4)")
    ap.add_argument("--bootstrap-B", type=int, default=2000)
    ap.add_argument("--bootstrap-seed", type=int, default=1)

    ap.add_argument("--alpha", type=float, default=0.85, help="marker alpha (default 0.85)")
    ap.add_argument("--ms", type=float, default=SCATTER_MARKER_SIZE, help="marker size")
    ap.add_argument("--eline", type=float, default=SCATTER_ERRORBAR_WIDTH, help="errorbar line width")
    ap.add_argument("--capsize", type=float, default=SCATTER_CAPSIZE, help="errorbar cap size")
    ap.add_argument("--capthick", type=float, default=SCATTER_ERRORBAR_WIDTH, help="errorbar cap thickness")

    ap.add_argument("--legend-bbox-x", type=float, default=1.02, help="legend bbox x (default 1.02)")
    ap.add_argument("--legend-bbox-y", type=float, default=1.00, help="legend bbox y (default 1.00)")
    ap.add_argument("--legend-loc", default="upper left", help="legend loc (default upper left)")

    ap.add_argument("--out", default="overall_performance.png",
                    help="output basename or .png/.pdf path; both PNG and PDF are always written")

    ap.add_argument("--dpi", type=int, default=600,
                    help="scatter PNG DPI (default 600)")

    ap.add_argument("--also-png", action="store_true",
                    help="deprecated compatibility option; PNG is always written")
    ap.add_argument("--png-out", default="",
                    help="optional scatter PNG path override")
    ap.add_argument("--png-dpi", type=int, default=None,
                    help="optional scatter PNG DPI override; defaults to --dpi")

    ap.add_argument("--x-nticks", type=int, default=6,
                    help="(scatter) target number of x ticks (default 6). smaller -> sparser ticks")

    # NEW: breakdown
    ap.add_argument("--performance-breakdown", action="store_true",
                    help="draw BAR chart of Bitrate/Switch Penalty/Rebuffering/QoE/Waste Rate and print stats; save both PNG+PDF then exit")
    ap.add_argument("--groups", default="",
                    help="comma-separated groups to print/plot in breakdown mode (default: DEFAULT_PRINT_GROUPS)")
    ap.add_argument("--quiet", action="store_true", help="Only write figures.")

    args = ap.parse_args()
    enable_quiet_mode(args.quiet)

    df = load_result_dataframe(args.input)
    if args.name_col not in df.columns:
        raise KeyError(f"missing column: {args.name_col}")

    # ----------------------------
    # BREAKDOWN MODE (BAR) and exit
    # ----------------------------
    if args.performance_breakdown:
        if args.groups.strip():
            groups_keep = [x.strip() for x in args.groups.split(",") if x.strip()]
        else:
            groups_keep = list(DEFAULT_PRINT_GROUPS)
        (
            bitrate_data,
            vmaf_data,
            switch_data,
            ttff_data,
            rebuf_data,
            qoe_data,
            waste_data,
        ) = extract_performance_breakdown(
            df=df,
            name_col=args.name_col,
            groups_keep=groups_keep,
        )

        # raw stats (selected groups)
        br_raw = calculate_statistics(bitrate_data)
        vm_raw = calculate_statistics(vmaf_data)
        sw_raw = calculate_statistics(switch_data)
        tt_raw = calculate_statistics(ttff_data)
        rb_raw = calculate_statistics(rebuf_data)
        qo_raw = calculate_statistics(qoe_data)
        wa_raw = calculate_statistics(waste_data)

        # normalization baselines (global p95 over ALL groups)
        br_all = build_all_groups_dict(df, args.name_col, "avg_bitrate", clamp01=False)
        vm_all = (
            build_all_groups_dict(
                df, args.name_col, "avg_vmaf", clamp01=False
            )
            if "avg_vmaf" in df.columns
            else {}
        )
        sw_all = build_all_groups_dict(df, args.name_col, "switch_pen", clamp01=False)
        tt_all = build_all_groups_dict(df, args.name_col, "ttff", clamp01=False)
        rb_all = build_all_groups_dict(df, args.name_col, "rebuffering_time", clamp01=False)
        qo_all = build_all_groups_dict(df, args.name_col, "qoe", clamp01=False)

        br_p95 = compute_global_p95(br_all)
        vm_p95 = compute_global_p95(vm_all)
        sw_p95 = compute_global_p95(sw_all)
        tt_p95 = compute_global_p95(tt_all)
        rb_p95 = compute_global_p95(rb_all)
        qo_p95 = compute_global_p95(qo_all)

        br_norm = normalize_stats_by_scalar(br_raw, br_p95)
        vm_norm = normalize_stats_by_scalar(vm_raw, vm_p95)
        sw_norm = normalize_stats_by_scalar(sw_raw, sw_p95)
        tt_norm = normalize_stats_by_scalar(tt_raw, tt_p95)
        rb_norm = normalize_stats_by_scalar(rb_raw, rb_p95)
        qo_norm = normalize_stats_by_scalar(qo_raw, qo_p95)
        # Waste Rate stays RAW (clamped)

        labels_plot = [g for g in groups_keep if (g in br_norm or g in vm_norm or g in sw_norm or g in tt_norm or g in rb_norm or g in qo_norm or g in wa_raw)]
        if not labels_plot:
            raise SystemExit("No valid groups to plot in breakdown mode (after aliasing & filtering).")

        print("=== --performance-breakdown: Global p95 (normalization baselines) ===")
        print(f"Bitrate p95:         {br_p95:.6f}")
        if vm_raw:
            print(f"VMAF p95:            {vm_p95:.6f}")
        print(f"Switch Penalty p95:  {sw_p95:.6f}")
        print(f"TTFF p95:            {tt_p95:.6f}")
        print(f"Rebuffering p95:     {rb_p95:.6f}")
        print(f"QoE p95:             {qo_p95:.6f}")
        print("Waste Rate:          RAW (clamped to [0,1])")

        print("\nGroups to print/plot:")
        for g in labels_plot:
            print(f"  - {g}")

        _print_mean_ci("Bitrate (raw)", br_raw, labels_plot)
        if vm_raw:
            _print_mean_ci("VMAF (raw)", vm_raw, labels_plot)
        _print_mean_ci("Switch Penalty (raw)", sw_raw, labels_plot)
        _print_mean_ci("TTFF (raw)", tt_raw, labels_plot)
        _print_mean_ci("Rebuffering (raw)", rb_raw, labels_plot)
        _print_mean_ci("QoE (raw)", qo_raw, labels_plot)
        _print_mean_ci("Waste Rate (raw, clamped)", wa_raw, labels_plot)

        _print_mean_ci("Bitrate (normalized by global p95)", br_norm, labels_plot)
        if vm_norm:
            _print_mean_ci("VMAF (normalized by global p95)", vm_norm, labels_plot)
        _print_mean_ci("Switch Penalty (normalized by global p95)", sw_norm, labels_plot)
        _print_mean_ci("TTFF (normalized by global p95)", tt_norm, labels_plot)
        _print_mean_ci("Rebuffering (normalized by global p95)", rb_norm, labels_plot)
        _print_mean_ci("QoE (normalized by global p95)", qo_norm, labels_plot)

        metrics_to_plot = [
            (qo_norm, "QoE"),
            (br_norm, "Bitrate"),
        ]
        if vm_norm:
            metrics_to_plot.append((vm_norm, "VMAF"))
        metrics_to_plot.extend([
            (sw_norm, "Bitrate Switch"),
            (tt_norm, "TTFF"),
            (rb_norm, "Rebuffering"),
            (wa_raw,  "Waste Rate"),
        ])

        _base, out_png, out_pdf = split_out_basename(args.out)
        plot_bar_metrics(
            metrics=metrics_to_plot,
            labels=labels_plot,
            output_file_png=out_png,
            output_file_pdf=out_pdf,
            show_legend=True,
            show_ci=not args.no_ci,
            ylabel="Normalized Avg.",
        )
        return

    # ----------------------------
    # SCATTER MODE (original)
    # ----------------------------
    for c in (args.xcol, args.ycol):
        if c not in df.columns:
            raise KeyError(f"missing column: {c}")

    df = df.dropna(subset=[args.name_col, args.xcol, args.ycol])
    if df.empty:
        raise SystemExit("No valid rows after dropna.")

    pts = compute_points(
        df=df,
        name_col=args.name_col,
        xcol=args.xcol,
        ycol=args.ycol,
        rep=args.rep,
        ci_method=args.ci_method,
        ci_level=args.ci_level,
        min_n=args.min_n,
        bootstrap_B=args.bootstrap_B,
        bootstrap_seed=args.bootstrap_seed,
    )
    if not pts:
        raise SystemExit("No points produced. Try lowering --min-n.")

    AMPHI_MS = args.ms * OVERALL_AMPHI_MARKER_SIZE / SCATTER_MARKER_SIZE
    AMPHI_ELINE = args.eline * 1.25
    AMPHI_CAPTHICK = args.capthick * 1.25
    AMPHI_CAPSIZE = args.capsize * 1.25
    AMPHI_MEW = SCATTER_MARKER_EDGE_WIDTH * 1.25
    OTHER_MEW = SCATTER_MARKER_EDGE_WIDTH

    # relabel points
    pts2: List[Pt] = []
    for p in pts:
        raw_name = str(p.name).strip()
        key = name_alias_casefold.get(raw_name.casefold(), raw_name)
        pts2.append(Pt(key, p.n, p.x, p.y, p.xerr, p.yerr))

    present = {p.name for p in pts2}
    ordered_names = [name for name in DEFAULT_PRINT_GROUPS if name in present]
    ordered_names.extend(sorted(present - set(ordered_names)))

    # Recompute aliased groups from raw samples so means and CIs stay correct
    # even when both legacy and full method names appear in one input.
    summary_name_col = "__summary_test_name"
    summary_df = df.copy()
    summary_df[summary_name_col] = _alias_series(summary_df[args.name_col])
    summary_points = compute_points(
        df=summary_df,
        name_col=summary_name_col,
        xcol=args.xcol,
        ycol=args.ycol,
        rep="mean",
        ci_method=args.ci_method,
        ci_level=args.ci_level,
        min_n=args.min_n,
        bootstrap_B=args.bootstrap_B,
        bootstrap_seed=args.bootstrap_seed,
    )
    print_pareto_frontier(summary_points, args.ci_level)
    summary_by_name = {p.name: p for p in summary_points}
    rep_xy = {
        name: (p.x, p.y, p.n)
        for name, p in summary_by_name.items()
    }

    # ---- print Amphi vs baselines mean improvements (NO CI) ----
    if "Amphi" in rep_xy:
        am_x, am_y, am_n = rep_xy["Amphi"]
        print("\n=== Amphi vs baselines (MEAN ONLY; NO CI) ===")
        print("QoE uses baseline-relative improvement:")
        print("  QoEImp% = 100 * (A - B) / |B|")
        print("Waste uses reduction percent (+ means less waste):")
        print("  WasteRed% = 100 * (B - A) / |B|")
        print(f"Amphi: n={am_n}  waste={am_x:.6g}  qoe={am_y:.6g}")

        qoe_improvements: List[Tuple[float, str]] = []
        waste_reductions: List[Tuple[float, str]] = []
        for name in ordered_names:
            if name == "Amphi":
                continue
            if name not in rep_xy:
                continue
            b_x, b_y, b_n = rep_xy[name]
            qoe_imp = qoe_improvement_percent(am_y, b_y)
            waste_mean = waste_reduction_percent(am_x, b_x)

            qoe_imp_s = "nan" if not np.isfinite(qoe_imp) else f"{qoe_imp:+.2f}%"
            wr_s = "nan" if not np.isfinite(waste_mean) else f"{waste_mean:+.2f}%"
            if np.isfinite(qoe_imp):
                qoe_improvements.append((float(qoe_imp), name))
            if np.isfinite(waste_mean):
                waste_reductions.append((float(waste_mean), name))

            print(
                f"  vs {name:10s} (n={b_n:4d}): "
                f"QoEImp {qoe_imp_s}   WasteRed {wr_s}   "
                f"(base waste={b_x:.6g} qoe={b_y:.6g})"
            )

        print("\n=== Improvement range across all baselines ===")
        if qoe_improvements:
            qoe_min, qoe_min_name = min(qoe_improvements)
            qoe_max, qoe_max_name = max(qoe_improvements)
            print(
                f"  {'QoEImp':<10} [{qoe_min:+.2f}%, {qoe_max:+.2f}%]  "
                f"min={qoe_min_name}, max={qoe_max_name}"
            )
        if waste_reductions:
            waste_min, waste_min_name = min(waste_reductions)
            waste_max, waste_max_name = max(waste_reductions)
            print(
                f"  {'WasteRed':<10} [{waste_min:+.2f}%, {waste_max:+.2f}%]  "
                f"min={waste_min_name}, max={waste_max_name}"
            )

        print_scheduler_improvement_ranges(summary_points, args.ci_level)

        baseline_points = [
            summary_by_name[name]
            for name in ordered_names
            if name != "Amphi" and name in summary_by_name
        ]
        if baseline_points:
            amphi_point = summary_by_name["Amphi"]
            best_qoe = max(baseline_points, key=lambda p: p.y)
            best_waste = min(baseline_points, key=lambda p: p.x)
            waste_vs_best_qoe = waste_reduction_percent(
                amphi_point.x, best_qoe.x
            )
            qoe_vs_best_waste = qoe_improvement_percent(
                amphi_point.y, best_waste.y
            )
            ci_percent = 100.0 * args.ci_level
            ci_text = f"{ci_percent:g}%CI"

            def mean_ci(mean: float, halfwidth: float, digits: int) -> str:
                return f"{mean:.{digits}f} ± {halfwidth:.{digits}f}"

            def percent(value: float) -> str:
                return "nan" if not np.isfinite(value) else f"{value:+.2f}%"

            print("\n=== Amphi improvement over best baselines ===")
            print("Select each baseline by its best metric, then report the cross-metric improvement.")
            print_aligned_table(
                [
                    "Selected by",
                    "Best baseline",
                    "Compared metric",
                    f"Amphi mean ± {ci_text}",
                    f"Baseline mean ± {ci_text}",
                    "Improvement",
                ],
                [
                    [
                        "Best QoE",
                        best_qoe.name,
                        "Waste Rate",
                        mean_ci(amphi_point.x, amphi_point.xerr, 4),
                        mean_ci(best_qoe.x, best_qoe.xerr, 4),
                        percent(waste_vs_best_qoe),
                    ],
                    [
                        "Best Waste Rate",
                        best_waste.name,
                        "QoE",
                        mean_ci(amphi_point.y, amphi_point.yerr, 3),
                        mean_ci(best_waste.y, best_waste.yerr, 3),
                        percent(qoe_vs_best_waste),
                    ],
                ],
            )
    else:
        print("\n[WARN] No 'Amphi' point found after aliasing; skip improvement print.")

    # ---- plot scatter ----
    configure_scatter_style()
    fig, ax = plt.subplots(figsize=FIGURE_SIZES["wide_scatter"])

    for name in ordered_names:
        ps = [p for p in pts2 if p.name == name]
        if not ps:
            continue
        for p in ps:
            st = style_scatter.get(name, dict(marker="o", color="C0"))

            if name == "Amphi":
                ms = AMPHI_MS
                eline = AMPHI_ELINE
                capthick = AMPHI_CAPTHICK
                capsize = AMPHI_CAPSIZE
                mew = AMPHI_MEW
                alpha = 1.0
            else:
                ms = args.ms
                eline = args.eline
                capthick = args.capthick
                capsize = args.capsize
                mew = OTHER_MEW
                alpha = 0.9

            ax.errorbar(
                p.x, p.y,
                xerr=None if args.no_ci else p.xerr,
                yerr=None if args.no_ci else p.yerr,
                fmt=st["marker"],
                markersize=ms,
                markerfacecolor=st["color"],
                markeredgecolor=st["color"],
                markeredgewidth=mew,
                color=st["color"],
                ecolor=st["color"],
                elinewidth=eline,
                capsize=capsize,
                capthick=capthick,
                alpha=alpha,
                zorder=3,
            )

    ax.set_xlabel("Waste Rate", fontsize=SCATTER_AXIS_LABEL_FONTSIZE)
    ax.set_ylabel("QoE", fontsize=SCATTER_AXIS_LABEL_FONTSIZE)

    ax.grid(True, linestyle=":", linewidth=2.5, alpha=0.35)
    ax.yaxis.set_major_locator(mticker.MaxNLocator(6))
    ax.yaxis.set_label_coords(-0.1, 0.5)

    # sparse x ticks with nice step + step-decimals formatting
    reserve_lower_right_space(ax)
    x0, x1 = ax.get_xlim()
    span = max(float(x1 - x0), 1e-9)
    nt = max(int(args.x_nticks), 3)
    raw = span / float(nt - 1)
    step = nice_step(raw)
    dec = decimals_for_step(step)

    ax.xaxis.set_major_locator(mticker.MultipleLocator(step))
    ax.xaxis.set_major_formatter(mticker.FuncFormatter(lambda x, pos: fmt_by_decimals(x, dec)))

    add_better_arrow(ax, 2, "Better")

    # legend
    handles: List[Line2D] = []
    labels: List[str] = []
    # Alphabetize only the legend; preserve point and summary order.
    for name in sorted(ordered_names, key=str.casefold):
        st = style_scatter.get(name, dict(marker="o", color="C0"))
        if name == "Amphi":
            ms = AMPHI_MS
            mew = AMPHI_MEW
        else:
            ms = args.ms
            mew = OTHER_MEW

        h = Line2D(
            [0], [0],
            marker=st["marker"],
            linestyle="None",
            markerfacecolor=st["color"],
            markeredgecolor=st["color"],
            markeredgewidth=mew,
            color=st["color"],
            markersize=ms,
            alpha=0.9,
        )
        handles.append(h)
        labels.append(name)

    ax.legend(
        handles, labels,
        ncol=1,
        loc=args.legend_loc,
        bbox_to_anchor=(args.legend_bbox_x, args.legend_bbox_y),
        frameon=True,
        framealpha=1.0,
        facecolor="white",
        edgecolor="#dddddd",
        fontsize=SCATTER_LEGEND_FONTSIZE,
        borderaxespad=0.0,
        handletextpad=0.6,
        labelspacing=0.3,
    )

    apply_fixed_layout(fig, "wide_scatter")

    _base, out_png, out_pdf = split_out_basename(args.out)
    if args.png_out.strip():
        out_png = args.png_out.strip()
    png_dpi = args.dpi if args.png_dpi is None else args.png_dpi

    os.makedirs(os.path.dirname(out_png) or ".", exist_ok=True)
    fig.savefig(out_png, dpi=int(png_dpi))
    print(f"[OK] Saved: {out_png} (dpi={int(png_dpi)})")

    os.makedirs(os.path.dirname(out_pdf) or ".", exist_ok=True)
    fig.savefig(out_pdf)
    print(f"[OK] Saved: {out_pdf}")

    plt.close(fig)


if __name__ == "__main__":
    main()
