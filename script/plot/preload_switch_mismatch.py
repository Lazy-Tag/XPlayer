#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
"""Plot the per-test preload-switch mismatch-rate CDF."""

from __future__ import annotations

import argparse
import math
from pathlib import Path
from typing import Any, List, Sequence, Tuple

import matplotlib as mpl

mpl.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib import ticker
from scipy import stats

try:
    from plot_config import (
        ANNOTATION_FONTSIZE,
        AXIS_LABEL_FONTSIZE,
        FIGURE_SIZES,
        PNG_DPI,
        XTICK_FONTSIZE,
        add_named_better_arrow as add_shared_better_arrow,
        apply_fixed_layout,
        apply_plot_style,
        enable_quiet_mode,
    )
except ImportError:
    from .plot_config import (
        ANNOTATION_FONTSIZE,
        AXIS_LABEL_FONTSIZE,
        FIGURE_SIZES,
        PNG_DPI,
        XTICK_FONTSIZE,
        add_named_better_arrow as add_shared_better_arrow,
        apply_fixed_layout,
        apply_plot_style,
        enable_quiet_mode,
    )


DEFAULT_INPUT = (
    (Path(__file__).resolve().parents[2] / "result")
    / "motivation"
    / "preload_switch_replay.csv"
)

LINE_WIDTH = 7.0
CDF_COLOR = "#A43337"
GRID_COLOR = "#DDDDDD"

apply_plot_style()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Plot one CDF sample per replayed test log, where each sample is "
            "that test's preload-switch mismatch rate."
        )
    )
    parser.add_argument(
        "input",
        nargs="?",
        type=Path,
        default=DEFAULT_INPUT,
        help=f"preload replay events CSV; default: {DEFAULT_INPUT}",
    )
    parser.add_argument(
        "-o",
        "--out",
        type=Path,
        default=None,
        help=(
            "output basename or .png/.pdf path; default writes "
            "preload_switch_mismatch beside the input CSV"
        ),
    )
    parser.add_argument(
        "-p",
        "--percentile",
        type=float,
        default=90.0,
        help="CDF percentile to mark and print; default: 90",
    )
    parser.add_argument(
        "--better-arrow",
        action="store_true",
        help="draw the optional Better arrow; disabled by default",
    )
    parser.add_argument("--quiet", action="store_true", help="Only write figures.")
    return parser.parse_args()


def load_per_test_mismatch_rates(path: Path) -> Tuple[np.ndarray, int, int]:
    frame = pd.read_csv(path)
    required = {"log", "mismatch"}
    missing = required.difference(frame.columns)
    if missing:
        raise KeyError(f"{path} missing columns: {sorted(missing)}")

    total_tests = int(frame["log"].nunique())
    mismatch = pd.to_numeric(frame["mismatch"], errors="coerce")
    comparable = frame.assign(_mismatch=mismatch).dropna(
        subset=["_mismatch"]
    )
    invalid = comparable[
        (comparable["_mismatch"] < 0.0)
        | (comparable["_mismatch"] > 1.0)
    ]
    if not invalid.empty:
        raise ValueError("mismatch values must be in [0, 1]")

    per_test = comparable.groupby("log", sort=False)["_mismatch"].mean()
    values = per_test.to_numpy(dtype=float)
    values = values[np.isfinite(values)]
    excluded_tests = total_tests - int(values.size)
    return values, total_tests, excluded_tests


def mean_ci95(values: np.ndarray) -> Tuple[float, float]:
    if values.size == 0:
        return math.nan, math.nan
    mean = float(values.mean())
    if values.size == 1:
        return mean, 0.0
    sem = float(values.std(ddof=1) / math.sqrt(values.size))
    critical = float(stats.t.ppf(0.975, values.size - 1))
    return mean, critical * sem


def print_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    widths = [
        max(len(str(row[index])) for row in [headers, *rows])
        for index in range(len(headers))
    ]

    def format_row(row: Sequence[str]) -> str:
        cells = [str(row[0]).ljust(widths[0])]
        cells.extend(
            str(row[index]).rjust(widths[index])
            for index in range(1, len(row))
        )
        return "  ".join(cells)

    print(format_row(headers))
    print(format_row(["-" * width for width in widths]))
    for row in rows:
        print(format_row(row))


def print_summary(
    values: np.ndarray,
    total_tests: int,
    excluded_tests: int,
    percentile: float,
) -> None:
    mean, ci95 = mean_ci95(values)
    median = float(np.percentile(values, 50))
    percentile_value = float(np.percentile(values, percentile))
    print("\nPer-test preload mismatch rate:")
    print_table(
        [
            "samples",
            "excluded",
            "mean ± 95%CI",
            "median",
            f"p{percentile:g}",
        ],
        [[
            f"{values.size}/{total_tests}",
            str(excluded_tests),
            f"{100.0 * mean:.2f}% ± {100.0 * ci95:.2f}%",
            f"{100.0 * median:.2f}%",
            f"{100.0 * percentile_value:.2f}%",
        ]],
    )


def output_paths(input_path: Path, output: Path | None) -> Tuple[Path, Path]:
    path = output or input_path.with_name("preload_switch_mismatch")
    if path.suffix.lower() in {".png", ".pdf"}:
        path = path.with_suffix("")
    return path.with_suffix(".png"), path.with_suffix(".pdf")


def add_better_arrow(ax: Any) -> None:
    add_shared_better_arrow(ax, "preload_switch_mismatch")


def plot_cdf(
    values: np.ndarray,
    percentile: float,
    png_path: Path,
    pdf_path: Path,
    show_better_arrow: bool,
) -> float:
    sorted_pct = np.sort(values) * 100.0
    y = np.arange(1, sorted_pct.size + 1) / sorted_pct.size
    y_percentile = float(np.clip(percentile / 100.0, 0.0, 1.0))
    x_percentile = float(np.percentile(sorted_pct, percentile))

    fig, ax = plt.subplots(figsize=FIGURE_SIZES["cdf"])
    ax.step(
        sorted_pct,
        y,
        where="post",
        linewidth=LINE_WIDTH,
        color=CDF_COLOR,
    )
    ax.plot(
        x_percentile,
        y_percentile,
        marker="s",
        markersize=15,
        color=CDF_COLOR,
        zorder=5,
    )
    ax.annotate(
        f"{x_percentile:.1f}%",
        xy=(x_percentile, y_percentile),
        xytext=(
            min(88.0, x_percentile + 18.0),
            max(0.05, y_percentile - 0.20),
        ),
        textcoords="data",
        ha="center",
        va="bottom",
        fontsize=ANNOTATION_FONTSIZE,
        color=CDF_COLOR,
        arrowprops=dict(
            arrowstyle="->",
            color=CDF_COLOR,
            lw=2.6,
            shrinkA=0,
            shrinkB=6,
        ),
        zorder=6,
    )

    ax.axhline(
        y_percentile,
        linestyle="--",
        linewidth=3.4,
        color="#696969",
    )
    ax.text(
        1.5,
        max(0.05, y_percentile - 0.03),
        f"{percentile:g}%",
        va="top",
        ha="left",
        fontsize=ANNOTATION_FONTSIZE,
        color="#000000",
        zorder=3,
    )

    ax.set_xlim(0.0, 105.0)
    ax.set_ylim(0.0, 1.0)
    ax.xaxis.set_major_locator(ticker.FixedLocator([0, 20, 40, 60, 80, 100]))
    ax.xaxis.set_major_formatter(ticker.FormatStrFormatter("%.0f"))
    ax.yaxis.set_major_locator(
        ticker.FixedLocator([0.0, 0.2, 0.4, 0.6, 0.8, 1.0])
    )
    ax.yaxis.set_major_formatter(ticker.FormatStrFormatter("%.1f"))
    ax.tick_params(axis="both", which="major", labelsize=XTICK_FONTSIZE)
    ax.grid(
        True,
        which="major",
        axis="both",
        linestyle="-",
        linewidth=1.0,
        color=GRID_COLOR,
        alpha=1.0,
    )
    ax.set_axisbelow(True)
    ax.set_xlabel("Preload Mismatch Rate (%)", fontsize=AXIS_LABEL_FONTSIZE, x=0.40)
    ax.set_ylabel("CDF", fontsize=AXIS_LABEL_FONTSIZE)
    if show_better_arrow:
        add_better_arrow(ax)

    apply_fixed_layout(fig, "cdf")
    png_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(png_path, dpi=PNG_DPI)
    fig.savefig(pdf_path)
    plt.close(fig)
    return x_percentile


def main() -> None:
    args = parse_args()
    enable_quiet_mode(args.quiet)
    if not 0.0 <= args.percentile <= 100.0:
        raise ValueError("--percentile must be in [0, 100]")
    input_path = args.input.resolve()
    if not input_path.is_file():
        raise FileNotFoundError(input_path)

    values, total_tests, excluded_tests = load_per_test_mismatch_rates(
        input_path
    )
    if values.size == 0:
        raise ValueError("no tests contain comparable mismatch decisions")

    print_summary(values, total_tests, excluded_tests, args.percentile)
    png_path, pdf_path = output_paths(input_path, args.out)
    percentile_value = plot_cdf(
        values,
        args.percentile,
        png_path,
        pdf_path,
        show_better_arrow=args.better_arrow,
    )
    print(f"\np{args.percentile:g}: {percentile_value:.2f}%")
    print(f"Saved preload mismatch PNG: {png_path}")
    print(f"Saved preload mismatch PDF: {pdf_path}")


if __name__ == "__main__":
    main()
