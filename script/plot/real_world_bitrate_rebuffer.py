#!/usr/bin/env python3
"""Plot real-world bitrate versus rebuffering for each network condition."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np
import pandas as pd
from matplotlib.lines import Line2D

import qoe_breakdown as breakdown
import real_world_qoe_breakdown as real_world
try:
    from plot_config import (
        AXIS_LABEL_FONTSIZE,
        FIGURE_SIZES,
        apply_fixed_layout,
        LEGEND_FONTSIZE,
        PNG_DPI,
        SCATTER_CAPSIZE,
        SCATTER_ERRORBAR_WIDTH,
        SCATTER_MARKER_EDGE_WIDTH,
        SCATTER_MARKER_SIZE,
        SCATTER_PADDING,
        XTICK_FONTSIZE,
        add_named_better_arrow as add_shared_better_arrow,
        apply_plot_style,
        enable_quiet_mode,
        scatter_style,
    )
except ImportError:
    from .plot_config import (
        AXIS_LABEL_FONTSIZE,
        FIGURE_SIZES,
        apply_fixed_layout,
        LEGEND_FONTSIZE,
        PNG_DPI,
        SCATTER_CAPSIZE,
        SCATTER_ERRORBAR_WIDTH,
        SCATTER_MARKER_EDGE_WIDTH,
        SCATTER_MARKER_SIZE,
        SCATTER_PADDING,
        XTICK_FONTSIZE,
        add_named_better_arrow as add_shared_better_arrow,
        apply_plot_style,
        enable_quiet_mode,
        scatter_style,
    )


DEFAULT_OUTPUT = Path(__file__).resolve().parents[1] / "real_world_bitrate_rebuffer"
DEFAULT_CONDITIONS = ("normal", "weak")

ALGORITHM_STYLES = {
    name: scatter_style(name)
    for name in real_world.DEFAULT_ALGORITHMS
}

CONDITION_LABELS = {
    "normal": "Normal",
    "weak": "Weak",
}

AXIS_TICK_FONTSIZE = XTICK_FONTSIZE
FIGURE_SIZE = FIGURE_SIZES["scatter"]


@dataclass(frozen=True)
class Point:
    condition: str
    algorithm: str
    sample_count: int
    rebuffer: float
    rebuffer_ci: float
    bitrate: float
    bitrate_ci: float


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Plot separate real-world Bitrate-Rebuffer scatter figures for "
            "each network condition."
        )
    )
    parser.add_argument(
        "inputs",
        nargs="*",
        default=[str(real_world.DEFAULT_INPUT)],
        help="Real-world result CSV files.",
    )
    parser.add_argument(
        "-o",
        "--out",
        default=str(DEFAULT_OUTPUT),
        help=(
            "Output prefix. The condition and .png/.pdf suffixes are added "
            "automatically."
        ),
    )
    parser.add_argument(
        "--profile",
        default=None,
        help="Comma-separated Media_Source_Profile values.",
    )
    parser.add_argument(
        "--no-4k",
        action="store_true",
        help="Exclude rows whose Media_Source_Profile is 4k.",
    )
    parser.add_argument(
        "--algorithms",
        default=",".join(real_world.DEFAULT_ALGORITHMS),
        help="Comma-separated algorithm order.",
    )
    parser.add_argument(
        "--conditions",
        default=",".join(DEFAULT_CONDITIONS),
        help="Comma-separated Network_Condition values.",
    )
    parser.add_argument(
        "--no-ci",
        action="store_true",
        help="Do not draw 95%% confidence intervals.",
    )
    parser.add_argument("--dpi", type=int, default=PNG_DPI)
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Do not print the mean and 95%%CI summary table.",
    )
    return parser.parse_args()


def configure_style() -> None:
    apply_plot_style()


def normalize_condition(value: object) -> str:
    return str(value).strip().lower()


def select_conditions(dataframe: pd.DataFrame, raw_conditions: str) -> List[str]:
    requested = [
        normalize_condition(value)
        for value in real_world.comma_separated_values(raw_conditions)
    ]
    if not requested:
        raise ValueError("--conditions must contain at least one value")

    available = set(dataframe["network_condition"].dropna().astype(str))
    selected = [condition for condition in requested if condition in available]
    missing = [condition for condition in requested if condition not in available]
    if missing:
        raise ValueError(
            "unknown network conditions: "
            + ", ".join(missing)
            + "; available conditions: "
            + ", ".join(sorted(available))
        )
    return selected


def paired_metric_values(
    dataframe: pd.DataFrame,
) -> Tuple[np.ndarray, np.ndarray]:
    rebuffer = pd.to_numeric(
        dataframe["rebuffering_time"], errors="coerce"
    ).to_numpy(dtype=float)
    bitrate = pd.to_numeric(
        dataframe["avg_bitrate"], errors="coerce"
    ).to_numpy(dtype=float)
    valid = np.isfinite(rebuffer) & np.isfinite(bitrate)
    return rebuffer[valid], bitrate[valid]


def ci_summary(values: np.ndarray) -> Tuple[float, float]:
    mean, lower, upper = breakdown.ci95(values)
    return mean, max(0.0, (upper - lower) / 2.0)


def cumulative_ci_summary(values: np.ndarray) -> Tuple[float, float]:
    mean, ci = ci_summary(values)
    sample_count = len(values)
    return mean * sample_count, ci * sample_count


def collect_points(
    dataframe: pd.DataFrame,
    algorithms: Sequence[str],
    conditions: Sequence[str],
) -> Dict[str, List[Point]]:
    points: Dict[str, List[Point]] = {}
    for condition in conditions:
        condition_points: List[Point] = []
        condition_rows = dataframe[
            dataframe["network_condition"] == condition
        ]
        for algorithm in algorithms:
            algorithm_rows = condition_rows[
                condition_rows["test_name"] == algorithm
            ]
            rebuffer, bitrate = paired_metric_values(algorithm_rows)
            if len(rebuffer) == 0:
                continue
            rebuffer_total, rebuffer_ci = cumulative_ci_summary(rebuffer)
            bitrate_mean, bitrate_ci = ci_summary(bitrate)
            condition_points.append(
                Point(
                    condition=condition,
                    algorithm=algorithm,
                    sample_count=len(rebuffer),
                    rebuffer=rebuffer_total,
                    rebuffer_ci=rebuffer_ci,
                    bitrate=bitrate_mean,
                    bitrate_ci=bitrate_ci,
                )
            )
        if not condition_points:
            raise ValueError(f"no valid samples for condition {condition}")
        points[condition] = condition_points
    return points


def add_better_arrow(axis: plt.Axes) -> None:
    add_shared_better_arrow(axis, "bitrate_rebuffer")


def output_paths(output: str, condition: str) -> Tuple[Path, Path]:
    path = Path(output)
    base = path.with_suffix("") if path.suffix.lower() in {".png", ".pdf"} else path
    condition_base = base.parent / f"{base.name}_{condition}"
    condition_base.parent.mkdir(parents=True, exist_ok=True)
    return condition_base.with_suffix(".png"), condition_base.with_suffix(".pdf")


def plot_condition(
    condition: str,
    points: Sequence[Point],
    output: str,
    show_ci: bool,
    show_legend: bool,
    dpi: int,
) -> Tuple[Path, Path]:
    configure_style()
    figure, axis = plt.subplots(figsize=FIGURE_SIZE)

    for point in points:
        style = ALGORITHM_STYLES.get(
            point.algorithm,
            {"marker": "o", "color": "C0"},
        )
        is_amphi = point.algorithm == "Amphi"
        axis.errorbar(
            point.rebuffer,
            point.bitrate,
            xerr=None if not show_ci else point.rebuffer_ci,
            yerr=None if not show_ci else point.bitrate_ci,
            fmt=style["marker"],
            markersize=SCATTER_MARKER_SIZE,
            markerfacecolor=style["color"],
            markeredgecolor=style["color"],
            markeredgewidth=SCATTER_MARKER_EDGE_WIDTH,
            color=style["color"],
            ecolor=style["color"],
            elinewidth=SCATTER_ERRORBAR_WIDTH,
            capsize=SCATTER_CAPSIZE,
            capthick=SCATTER_ERRORBAR_WIDTH,
            alpha=1.0 if is_amphi else 0.9,
            zorder=4 if is_amphi else 3,
        )

    ci_scale = 1.0 if show_ci else 0.0
    x_low = min(point.rebuffer - ci_scale * point.rebuffer_ci for point in points)
    x_high = max(point.rebuffer + ci_scale * point.rebuffer_ci for point in points)
    y_low = min(point.bitrate - ci_scale * point.bitrate_ci for point in points)
    y_high = max(point.bitrate + ci_scale * point.bitrate_ci for point in points)
    x_span = max(x_high - x_low, max(abs(x_low), abs(x_high), 1.0) * 0.05)
    y_span = max(y_high - y_low, max(abs(y_low), abs(y_high), 1.0) * 0.05)
    axis.set_xlim(
        max(0.0, x_low - SCATTER_PADDING * x_span),
        x_high + SCATTER_PADDING * x_span,
    )
    axis.set_ylim(
        y_low - SCATTER_PADDING * y_span,
        y_high + SCATTER_PADDING * y_span,
    )
    axis.set_xlabel("Rebuffering Time (s)", fontsize=AXIS_LABEL_FONTSIZE)
    axis.set_ylabel("Bitrate (Mbps)", fontsize=AXIS_LABEL_FONTSIZE)
    axis.grid(True, linestyle="--", linewidth=0.6, alpha=0.35, zorder=0)
    axis.xaxis.set_major_locator(mticker.MaxNLocator(5))
    axis.xaxis.set_major_formatter(
        mticker.FuncFormatter(
            lambda value, _position: f"{value:.3f}".rstrip("0").rstrip(".")
        )
    )
    axis.yaxis.set_major_locator(mticker.MaxNLocator(5))
    axis.tick_params(axis="both", which="major", labelsize=AXIS_TICK_FONTSIZE)
    add_better_arrow(axis)

    if show_legend:
        legend_handles = []
        legend_labels = []
        for point in points:
            style = ALGORITHM_STYLES.get(
                point.algorithm,
                {"marker": "o", "color": "C0"},
            )
            legend_handles.append(
                Line2D(
                    [0],
                    [0],
                    marker=style["marker"],
                    linestyle="None",
                    markerfacecolor=style["color"],
                    markeredgecolor=style["color"],
                    markersize=SCATTER_MARKER_SIZE,
                )
            )
            legend_labels.append(point.algorithm)
        axis.legend(
            legend_handles,
            legend_labels,
            loc="upper right",
            ncol=2,
            frameon=True,
            framealpha=0.7,
            facecolor="white",
            edgecolor="#DDDDDD",
            fontsize=LEGEND_FONTSIZE,
            handlelength=0.6,
            handletextpad=0.4,
            labelspacing=0.4,
            columnspacing=0.6,
            borderpad=0.3,
            borderaxespad=0.25,
        )

    apply_fixed_layout(figure, "scatter")
    png_path, pdf_path = output_paths(output, condition)
    figure.savefig(png_path, dpi=dpi)
    figure.savefig(pdf_path)
    plt.close(figure)
    return png_path, pdf_path


def print_summary(
    conditions: Sequence[str],
    points: Dict[str, List[Point]],
) -> None:
    headers = [
        "Condition",
        "Algorithm",
        "n",
        "Rebuffer total (sum ± 95%CI)",
        "Bitrate (mean ± 95%CI)",
    ]
    rows: List[List[str]] = []
    for condition in conditions:
        for point in points[condition]:
            rows.append(
                [
                    CONDITION_LABELS.get(condition, condition.title()),
                    point.algorithm,
                    str(point.sample_count),
                    f"{point.rebuffer:.4f} ± {point.rebuffer_ci:.4f}",
                    f"{point.bitrate:.3f} ± {point.bitrate_ci:.3f}",
                ]
            )
    widths = [
        max(len(str(row[index])) for row in [headers] + rows)
        for index in range(len(headers))
    ]

    def format_row(row: Sequence[str]) -> str:
        return "  ".join(
            str(value).ljust(widths[index]) if index < 2
            else str(value).rjust(widths[index])
            for index, value in enumerate(row)
        )

    print("[real_world_bitrate_rebuffer] raw metric means")
    print(format_row(headers))
    print(format_row(["-" * width for width in widths]))
    for row in rows:
        print(format_row(row))

    improvement_headers = [
        "Condition",
        "Metric",
        "Better",
        "Amphi mean ± 95%CI",
        "Improvement range",
        "Min vs",
        "Max vs",
    ]
    improvement_rows: List[List[str]] = []
    metric_specs = [
        ("Bitrate", "Higher", "bitrate", "bitrate_ci", True),
        ("Rebuffer total", "Lower", "rebuffer", "rebuffer_ci", False),
    ]
    for condition in conditions:
        condition_points = {
            point.algorithm: point for point in points[condition]
        }
        amphi = condition_points.get("Amphi")
        if amphi is None:
            continue
        baselines = [
            point
            for algorithm, point in condition_points.items()
            if algorithm != "Amphi"
        ]
        for metric, better, attribute, ci_attribute, higher_is_better in metric_specs:
            amphi_value = float(getattr(amphi, attribute))
            amphi_ci = float(getattr(amphi, ci_attribute))
            improvements: List[Tuple[float, str]] = []
            for baseline in baselines:
                baseline_value = float(getattr(baseline, attribute))
                if abs(baseline_value) < 1e-12:
                    continue
                delta = amphi_value - baseline_value
                if not higher_is_better:
                    delta = -delta
                improvement = 100.0 * delta / abs(baseline_value)
                if np.isfinite(improvement):
                    improvements.append((float(improvement), baseline.algorithm))
            if not improvements:
                continue
            min_improvement, min_baseline = min(improvements)
            max_improvement, max_baseline = max(improvements)
            improvement_rows.append(
                [
                    CONDITION_LABELS.get(condition, condition.title()),
                    metric,
                    better,
                    f"{amphi_value:.3f} ± {amphi_ci:.3f}",
                    f"[{min_improvement:+.2f}%, {max_improvement:+.2f}%]",
                    min_baseline,
                    max_baseline,
                ]
            )

    if not improvement_rows:
        return
    improvement_widths = [
        max(len(str(row[index])) for row in [improvement_headers] + improvement_rows)
        for index in range(len(improvement_headers))
    ]

    def format_improvement_row(row: Sequence[str]) -> str:
        return "  ".join(
            str(value).ljust(improvement_widths[index]) if index < 3
            else str(value).rjust(improvement_widths[index])
            for index, value in enumerate(row)
        )

    print("[real_world_bitrate_rebuffer] Amphi improvement range across baselines")
    print(format_improvement_row(improvement_headers))
    print(
        format_improvement_row(
            ["-" * width for width in improvement_widths]
        )
    )
    for row in improvement_rows:
        print(format_improvement_row(row))


def main() -> None:
    args = parse_args()
    enable_quiet_mode(args.quiet)
    profiles = real_world.comma_separated_values(args.profile)
    dataframe = real_world.load_results(args.inputs, profiles)
    if args.no_4k:
        dataframe = dataframe[
            dataframe["media_source_profile"].str.lower() != "4k"
        ].copy()
        if dataframe.empty:
            raise ValueError("--no-4k removed all input rows")
    if "Network_Condition" not in dataframe.columns:
        raise KeyError("input is missing column: Network_Condition")
    dataframe["network_condition"] = dataframe["Network_Condition"].map(
        normalize_condition
    )
    algorithms = real_world.select_algorithms(dataframe, args.algorithms)
    conditions = select_conditions(dataframe, args.conditions)
    points = collect_points(dataframe, algorithms, conditions)

    if not args.quiet:
        print_summary(conditions, points)

    for condition in conditions:
        png_path, pdf_path = plot_condition(
            condition,
            points[condition],
            args.out,
            show_ci=not args.no_ci,
            show_legend=condition == "normal",
            dpi=args.dpi,
        )
        print(f"[real_world_bitrate_rebuffer] wrote {png_path}")
        print(f"[real_world_bitrate_rebuffer] wrote {pdf_path}")


if __name__ == "__main__":
    main()
