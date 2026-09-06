#!/usr/bin/env python3
"""Visualize the measured old-choice ERB improvement distribution."""

from __future__ import annotations

import argparse
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Sequence

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

try:
    from plot_config import (
        AXIS_LABEL_FONTSIZE,
        COLORS,
        DENSE_XTICK_FONTSIZE,
        FIGURE_SIZES,
        GRID_ALPHA,
        GRID_COLOR,
        GRID_LINEWIDTH,
        LEGEND_FONTSIZE,
        XTICK_FONTSIZE,
        YTICK_FONTSIZE,
        apply_plot_style,
        enable_quiet_mode,
        save_figure,
    )
except ImportError:
    from .plot_config import (
        AXIS_LABEL_FONTSIZE,
        COLORS,
        DENSE_XTICK_FONTSIZE,
        FIGURE_SIZES,
        GRID_ALPHA,
        GRID_COLOR,
        GRID_LINEWIDTH,
        LEGEND_FONTSIZE,
        XTICK_FONTSIZE,
        YTICK_FONTSIZE,
        apply_plot_style,
        enable_quiet_mode,
        save_figure,
    )


DEFAULT_INPUT = (
    Path(__file__).resolve().parents[1]
    / "stats_erb_improvement_20260825_220246"
    / "erb_improvement_samples.csv"
)
DEFAULT_OUTPUT = DEFAULT_INPUT.parent / "erb_improvement_visualization"
THRESHOLD = 0.20
EPS = 1e-9
LINEWIDTH = 3.2
BAR_COLOR = COLORS["Amphi"]
SAMPLE_COLOR = COLORS["MS"]
CONTEXT_COLOR = COLORS["MS+DS"]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Plot the changed-candidate ERB improvement CDF and per-group "
            "threshold-hit rates. Both PNG and PDF are written."
        )
    )
    parser.add_argument(
        "input",
        nargs="?",
        default=str(DEFAULT_INPUT),
        help=f"ERB sample CSV; default: {DEFAULT_INPUT}",
    )
    parser.add_argument(
        "-o",
        "--out",
        default=str(DEFAULT_OUTPUT),
        help="Output basename or .png/.pdf path.",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=THRESHOLD,
        help="Strict relative-improvement threshold; default: 0.2.",
    )
    parser.add_argument("--quiet", action="store_true", help="Only write figures.")
    return parser.parse_args()


def load_samples(path: Path) -> pd.DataFrame:
    frame = pd.read_csv(path)
    required = {
        "group",
        "version",
        "streams",
        "improvement",
        "best_delta",
    }
    missing = required.difference(frame.columns)
    if missing:
        raise KeyError(f"{path} missing columns: {sorted(missing)}")

    for column in required:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.dropna(subset=list(required)).copy()
    frame = frame[np.isfinite(frame["improvement"])].copy()
    return frame


def changed_candidates(frame: pd.DataFrame) -> pd.DataFrame:
    return frame[frame["best_delta"] > EPS].copy()


def context_maxima(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty:
        return frame.copy()
    keys = ["group", "version", "streams"]
    indices = frame.groupby(keys, sort=True)["improvement"].idxmax()
    return frame.loc[indices].sort_values(keys).reset_index(drop=True)


def ecdf(values: Sequence[float]) -> tuple[np.ndarray, np.ndarray]:
    array = np.sort(np.asarray(values, dtype=float))
    if array.size == 0:
        return array, array
    cumulative = np.arange(1, array.size + 1, dtype=float) / array.size
    return array, cumulative


def style_axis(axis: plt.Axes) -> None:
    axis.grid(
        True,
        color=GRID_COLOR,
        linewidth=GRID_LINEWIDTH,
        alpha=GRID_ALPHA,
        linestyle="--",
        zorder=0,
    )
    axis.tick_params(axis="x", labelsize=XTICK_FONTSIZE)
    axis.tick_params(axis="y", labelsize=YTICK_FONTSIZE)


def plot_cdf(
    axis: plt.Axes,
    changed: pd.DataFrame,
    contexts: pd.DataFrame,
    threshold: float,
) -> None:
    sample_x, sample_y = ecdf(changed["improvement"] * 100.0)
    context_x, context_y = ecdf(contexts["improvement"] * 100.0)
    sample_hit_rate = float((changed["improvement"] > threshold).mean())
    context_hit_rate = float((contexts["improvement"] > threshold).mean())

    axis.step(
        sample_x,
        sample_y,
        where="post",
        linewidth=LINEWIDTH,
        color=SAMPLE_COLOR,
        label=f"20 ms samples ({sample_hit_rate:.1%} pass)",
        zorder=3,
    )
    axis.step(
        context_x,
        context_y,
        where="post",
        linewidth=LINEWIDTH,
        color=CONTEXT_COLOR,
        label=f"Allocation contexts ({context_hit_rate:.1%} pass)",
        zorder=3,
    )
    axis.axvline(
        threshold * 100.0,
        color=BAR_COLOR,
        linewidth=LINEWIDTH,
        linestyle="--",
        label=f"Threshold = {threshold:.0%}",
        zorder=2,
    )
    axis.set_xlim(0.0, 100.0)
    axis.set_ylim(0.0, 1.0)
    axis.set_xlabel("ERB Improvement (%)", fontsize=AXIS_LABEL_FONTSIZE)
    axis.set_ylabel("CDF", fontsize=AXIS_LABEL_FONTSIZE)
    axis.legend(
        loc="lower right",
        frameon=True,
        fontsize=LEGEND_FONTSIZE,
        handlelength=2.1,
        borderpad=0.4,
        labelspacing=0.25,
    )
    style_axis(axis)


def group_hit_rates(
    changed: pd.DataFrame,
    threshold: float,
) -> Dict[int, float]:
    rates: Dict[int, float] = {}
    for group, selected in changed.groupby("group", sort=True):
        rates[int(group)] = float((selected["improvement"] > threshold).mean())
    return rates


def plot_group_rates(
    axis: plt.Axes,
    changed: pd.DataFrame,
    threshold: float,
) -> None:
    rates = group_hit_rates(changed, threshold)
    groups = list(range(1, 11))
    values = [rates.get(group, 0.0) * 100.0 for group in groups]
    overall = float((changed["improvement"] > threshold).mean()) * 100.0

    axis.bar(
        groups,
        values,
        width=0.62,
        color=BAR_COLOR,
        edgecolor="black",
        linewidth=1.0,
        zorder=3,
    )
    axis.axhline(
        overall,
        color=SAMPLE_COLOR,
        linewidth=LINEWIDTH,
        linestyle="--",
        label=f"Overall = {overall:.1f}%",
        zorder=2,
    )
    axis.set_xticks(groups)
    axis.set_xlabel("Group", fontsize=AXIS_LABEL_FONTSIZE)
    axis.set_ylabel("Candidates Passing (%)", fontsize=AXIS_LABEL_FONTSIZE)
    upper = max(values + [overall])
    axis.set_ylim(0.0, max(30.0, upper * 1.18))
    axis.legend(
        loc="upper right",
        frameon=True,
        fontsize=LEGEND_FONTSIZE,
        handlelength=2.1,
        borderpad=0.4,
        labelspacing=0.25,
    )
    style_axis(axis)
    axis.tick_params(axis="x", labelsize=DENSE_XTICK_FONTSIZE)


def print_summary(
    changed: pd.DataFrame,
    contexts: pd.DataFrame,
    threshold: float,
) -> None:
    rows: List[List[str]] = []
    for label, selected in [
        ("20 ms samples", changed),
        ("Allocation contexts", contexts),
    ]:
        values = selected["improvement"].to_numpy(dtype=float)
        rows.append([
            label,
            str(len(values)),
            f"{np.mean(values):.3%}",
            f"{np.percentile(values, 50):.3%}",
            f"{np.percentile(values, 75):.3%}",
            f"{np.mean(values > threshold):.3%}",
        ])

    headers = ["Scope", "N", "Mean", "P50", "P75", f">{threshold:.0%}"]
    widths = [
        max(len(row[index]) for row in [headers, *rows])
        for index in range(len(headers))
    ]
    format_row = lambda row: "  ".join(
        value.ljust(widths[index]) for index, value in enumerate(row)
    )
    print("[erb_improvement] changed-candidate summary")
    print(format_row(headers))
    print(format_row(["-" * width for width in widths]))
    for row in rows:
        print(format_row(row))


def main() -> None:
    args = parse_args()
    enable_quiet_mode(args.quiet)
    apply_plot_style()

    frame = load_samples(Path(args.input))
    changed = changed_candidates(frame)
    contexts = context_maxima(changed)
    if changed.empty or contexts.empty:
        raise RuntimeError("no changed-candidate ERB samples found")

    figure, axes = plt.subplots(
        1,
        2,
        figsize=FIGURE_SIZES["wide_scatter"],
        gridspec_kw={"width_ratios": [1.08, 0.92]},
    )
    plot_cdf(axes[0], changed, contexts, args.threshold)
    plot_group_rates(axes[1], changed, args.threshold)
    figure.subplots_adjust(wspace=0.34)

    png_path, pdf_path = save_figure(figure, args.out)
    plt.close(figure)
    print_summary(changed, contexts, args.threshold)
    print(f"[erb_improvement] wrote {png_path}")
    print(f"[erb_improvement] wrote {pdf_path}")


if __name__ == "__main__":
    main()
