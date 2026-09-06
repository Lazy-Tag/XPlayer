#!/usr/bin/env python3
"""Plot ACK OWD for the available baseline/AS method pair.

Use --repeat N to select one repeat for both run averages and raw samples.
Without this option, all repeats are included.
"""

from __future__ import annotations

import argparse
import glob
import math
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib import ticker
from matplotlib.legend_handler import HandlerTuple
from matplotlib.patches import Patch
from scipy import stats

try:
    from plot_config import (
        ANNOTATION_FONTSIZE,
        AXIS_LABEL_FONTSIZE,
        CDF_LEGEND_HANDLE_LENGTH,
        CDF_LEGEND_FONTSIZE,
        FIGURE_SIZES,
        apply_fixed_layout,
        HATCH_LINEWIDTH,
        PNG_DPI,
        XTICK_FONTSIZE,
        add_named_better_arrow as add_shared_better_arrow,
        apply_plot_style,
        bar_style,
        enable_quiet_mode,
    )
except ImportError:
    from .plot_config import (
        ANNOTATION_FONTSIZE,
        AXIS_LABEL_FONTSIZE,
        CDF_LEGEND_HANDLE_LENGTH,
        CDF_LEGEND_FONTSIZE,
        FIGURE_SIZES,
        apply_fixed_layout,
        HATCH_LINEWIDTH,
        PNG_DPI,
        XTICK_FONTSIZE,
        add_named_better_arrow as add_shared_better_arrow,
        apply_plot_style,
        bar_style,
        enable_quiet_mode,
    )


SUMMARY_METHODS = ("MS", "MS+DS", "MS+AS", "MS+DS+AS")
TARGET_METHODS = ("MS", "MS+AS")
FALLBACK_METHODS = ("MS+DS", "MS+DS+AS")
ACK_OWD_COLUMN = "avg_ack_owd"
ACK_OWD_SAMPLES_COLUMN = "ack_owd"
ALLOCATION_DELAY_COLUMN = "avg_allocation_ack_delay"
METHOD_ALIASES = {
    "SS": "MS",
    "SS+DS": "MS+DS",
    "SS+AS": "MS+AS",
    "SS+DS+AS": "MS+DS+AS",
}
METHOD_STYLES = {
    method: dict(zip(("color", "hatch"), bar_style(method)))
    for method in SUMMARY_METHODS
}
DEFAULT_INPUT = (
    Path(__file__).resolve().parents[1]
    / "result_nsdi27"
    / "ablation_study"
)

YLABEL_FONTSIZE = AXIS_LABEL_FONTSIZE
TICK_FONTSIZE = XTICK_FONTSIZE
MEDIAN_LINEWIDTH = 3.0
MEDIAN_COLOR = "#A43337"
EPS = 1e-12

apply_plot_style()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            f"Plot {ACK_OWD_COLUMN} boxplots for the available methods. "
            "Both PNG and PDF are written."
        )
    )
    parser.add_argument(
        "inputs",
        nargs="*",
        default=[str(DEFAULT_INPUT)],
        help=(
            "transport.csv/glob, result directory, or parent directory; "
            f"default: {DEFAULT_INPUT}"
        ),
    )
    parser.add_argument(
        "-o",
        "--out",
        default="ack_owd.png",
        help="Boxplot basename or .png/.pdf path; both formats are written.",
    )
    parser.add_argument(
        "--cdf-out",
        default=None,
        help=(
            "CDF basename or .png/.pdf path; default derives "
            "<out>_cdf from --out."
        ),
    )
    parser.add_argument(
        "-p",
        "--percentile",
        type=float,
        default=90.0,
        help="CDF percentile to annotate (default: 90).",
    )
    parser.add_argument(
        "--group",
        default=None,
        help="Only include the specified group.",
    )
    parser.add_argument(
        "--max-group",
        type=int,
        default=None,
        help="Only include groups up to this value.",
    )
    parser.add_argument(
        "--repeat", type=int, default=None,
        help="Only include this repeat for all metrics and plots (default: all repeats).",
    )
    parser.add_argument(
        "--no-legend",
        action="store_true",
        help="Do not draw the legend.",
    )
    parser.add_argument("--quiet", action="store_true", help="Only write figures.")
    args = parser.parse_args()
    if args.repeat is not None and args.repeat < 1:
        parser.error("--repeat must be a positive integer")
    return args


def resolve_transport_paths(inputs: Sequence[str]) -> List[str]:
    paths = set()
    for pattern in inputs:
        matches = glob.glob(pattern)
        if not matches and os.path.exists(pattern):
            matches = [pattern]

        for path in matches:
            if os.path.isdir(path):
                direct = os.path.join(path, "transport.csv")
                if os.path.isfile(direct):
                    paths.add(direct)
                    continue
                paths.update(
                    child
                    for child in glob.glob(
                        os.path.join(path, "*", "transport.csv")
                    )
                    if os.path.isfile(child)
                )
            elif os.path.isfile(path):
                paths.add(path)
    return sorted(paths)


def filter_group_rows(
    frame: pd.DataFrame,
    group: str | None,
    max_group: int | None,
    path: str,
    repeat: int | None = None,
) -> pd.DataFrame:
    if group is None and max_group is None and repeat is None:
        return frame
    if (group is not None or max_group is not None) and "group" not in frame.columns:
        raise KeyError(f"{path} missing required column: group")

    keep = pd.Series(True, index=frame.index)
    if group is not None or max_group is not None:
        group_values = pd.to_numeric(frame["group"], errors="coerce")
    if group is not None:
        try:
            keep &= group_values == float(group)
        except ValueError:
            keep &= frame["group"].astype(str) == str(group)
    if max_group is not None:
        keep &= group_values <= max_group
    if repeat is not None:
        if repeat < 1:
            raise ValueError("--repeat must be a positive integer")
        if "repeat" not in frame.columns:
            raise KeyError(f"{path} missing required column: repeat")
        keep &= pd.to_numeric(frame["repeat"], errors="coerce") == repeat
    return frame[keep].copy()


def load_avg_metric(
    paths: Sequence[str],
    group: str | None,
    max_group: int | None,
    column: str,
    repeat: int | None = None,
) -> Dict[str, List[float]]:
    values: Dict[str, List[float]] = defaultdict(list)
    for path in paths:
        try:
            frame = pd.read_csv(path)
        except Exception as exc:
            print(f"[WARN] failed to read {path}: {exc}", file=sys.stderr)
            continue

        required = {"test_name", column}
        missing = required.difference(frame.columns)
        if missing:
            print(
                f"[WARN] {path} missing columns: {sorted(missing)}",
                file=sys.stderr,
            )
            continue

        frame = filter_group_rows(frame, group, max_group, path, repeat)
        labels = (
            frame["test_name"]
            .astype(str)
            .map(lambda name: METHOD_ALIASES.get(name, name))
        )
        metric_values = pd.to_numeric(frame[column], errors="coerce")
        for label, value in zip(labels, metric_values):
            if label not in SUMMARY_METHODS or not np.isfinite(value):
                continue
            values[label].append(float(value))

    return {
        method: values[method]
        for method in SUMMARY_METHODS
        if values.get(method)
    }


def load_ack_owd_samples(
    paths: Sequence[str],
    group: str | None,
    max_group: int | None,
    repeat: int | None = None,
) -> Dict[str, List[float]]:
    values: Dict[str, List[float]] = defaultdict(list)
    for path in paths:
        try:
            frame = pd.read_csv(
                path,
                usecols=lambda column: column in {
                    "test_name", "group", "repeat", ACK_OWD_SAMPLES_COLUMN,
                },
            )
        except Exception as exc:
            print(f"[WARN] failed to read {path}: {exc}", file=sys.stderr)
            continue

        required = {"test_name", "group", ACK_OWD_SAMPLES_COLUMN}
        missing = required.difference(frame.columns)
        if missing:
            print(f"[WARN] {path} missing columns: {sorted(missing)}", file=sys.stderr)
            continue
        frame = filter_group_rows(frame, group, max_group, path, repeat)
        labels = (
            frame["test_name"]
            .astype(str)
            .map(lambda name: METHOD_ALIASES.get(name, name))
        )
        for label, samples in zip(labels, frame[ACK_OWD_SAMPLES_COLUMN]):
            if label not in SUMMARY_METHODS or pd.isna(samples):
                continue
            for sample in str(samples).split():
                try:
                    value = float(sample)
                except ValueError:
                    continue
                if np.isfinite(value) and value > 0:
                    values[label].append(value)

    return {
        method: values[method]
        for method in SUMMARY_METHODS
        if values.get(method)
    }


def select_plot_methods(
    avg_values: Dict[str, List[float]],
    sample_values: Dict[str, List[float]],
) -> Tuple[str, ...]:
    available = {
        method
        for method in SUMMARY_METHODS
        if finite_values(avg_values.get(method, [])).size
        and finite_values(sample_values.get(method, [])).size
    }
    for pair in (TARGET_METHODS, FALLBACK_METHODS):
        if all(method in available for method in pair):
            return pair
    return tuple(method for method in SUMMARY_METHODS if method in available)


def finite_values(values: Sequence[float]) -> np.ndarray:
    array = np.asarray(values, dtype=float)
    return array[np.isfinite(array)]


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
    ack_owd_values: Dict[str, List[float]],
    allocation_delay_values: Dict[str, List[float]],
    comparison_methods: Sequence[str] = TARGET_METHODS,
) -> None:
    metrics = (
        ("ACK OWD", ack_owd_values),
        ("Allocation delay", allocation_delay_values),
    )
    display_methods = [
        method
        for method in SUMMARY_METHODS
        if any(finite_values(values.get(method, [])).size for _, values in metrics)
    ]
    summary_rows: List[List[str]] = []
    metric_stats: Dict[str, Dict[str, Dict[str, float]]] = {}
    for metric_name, values in metrics:
        row = [metric_name]
        metric_stats[metric_name] = {}
        for method in display_methods:
            array = finite_values(values.get(method, []))
            if array.size == 0:
                row.extend(["0", "-"])
                continue
            mean, ci95 = mean_ci95(array)
            metric_stats[metric_name][method] = {
                "Mean": mean,
                "P90": float(np.percentile(array, 90)),
            }
            row.extend([str(array.size), f"{mean:.3f} ± {ci95:.3f}"])
        summary_rows.append(row)

    headers = ["metric"]
    for method in display_methods:
        headers.extend([f"{method} n", f"{method} mean ± 95%CI"])

    print("\nACK OWD and allocation delay summary (ms):")
    print_table(headers, summary_rows)

    if len(comparison_methods) != 2:
        return
    baseline_method, improved_method = comparison_methods
    reduction_rows: List[List[str]] = []
    for metric_name, _ in metrics:
        baseline = metric_stats[metric_name].get(baseline_method)
        improved = metric_stats[metric_name].get(improved_method)
        if baseline is None or improved is None:
            continue
        for statistic in ("Mean", "P90"):
            base_value = baseline[statistic]
            new_value = improved[statistic]
            reduction = (
                math.nan
                if abs(base_value) < EPS
                else (base_value - new_value) / base_value * 100.0
            )
            reduction_rows.append([
                f"{metric_name} {statistic}",
                f"{base_value:.3f}",
                f"{new_value:.3f}",
                f"{reduction:.2f}%" if np.isfinite(reduction) else "nan",
            ])

    if not reduction_rows:
        return

    print(f"\n{improved_method} reduction versus {baseline_method}:")
    print_table(
        [
            "metric",
            f"{baseline_method} (ms)",
            f"{improved_method} (ms)",
            "reduction",
        ],
        reduction_rows,
    )


def output_paths(output: str) -> Tuple[Path, Path]:
    path = Path(output)
    if path.suffix.lower() in {".png", ".pdf"}:
        path = path.with_suffix("")
    return path.with_suffix(".png"), path.with_suffix(".pdf")


def derived_cdf_output(output: str) -> str:
    path = Path(output)
    if path.suffix.lower() in {".png", ".pdf"}:
        path = path.with_suffix("")
    return str(path.with_name(f"{path.name}_cdf"))


def plot_ack_owd_cdf(
    values: Dict[str, List[float]],
    methods: Sequence[str],
    percentile: float,
    output: str,
    show_legend: bool,
) -> Tuple[Path, Path]:
    fig, ax = plt.subplots(figsize=FIGURE_SIZES["cdf"])
    percentile_y = np.clip(percentile / 100.0, 0.0, 1.0)
    plotted_samples: List[np.ndarray] = []

    for index, method in enumerate(methods):
        samples = np.sort(finite_values(values.get(method, [])))
        if samples.size == 0:
            continue
        plotted_samples.append(samples)
        cdf = np.arange(1, samples.size + 1) / samples.size
        color = METHOD_STYLES[method]["color"]
        linestyle = "--" if index == 0 else "-"
        marker = "o" if index == 0 else "s"
        ax.step(
            samples,
            cdf,
            where="post",
            linewidth=7,
            label=method,
            linestyle=linestyle,
            color=color,
        )

        percentile_x = float(np.percentile(samples, percentile))
        ax.plot(
            percentile_x,
            percentile_y,
            marker=marker,
            markersize=15,
            color=color,
            zorder=5,
        )
        if index == 0:
            ax.annotate(
                f"{percentile_x:.0f}",
                xy=(percentile_x, percentile_y),
                xytext=(8, -18),
                textcoords="offset points",
                ha="left",
                va="top",
                fontsize=ANNOTATION_FONTSIZE,
                color=color,
                zorder=6,
                bbox={"facecolor": "white", "edgecolor": "none", "pad": 0.05},
            )
        else:
            ax.annotate(
                f"{percentile_x:.0f}",
                xy=(percentile_x, percentile_y),
                xycoords="data",
                xytext=(-8, -18),
                textcoords="offset points",
                ha="right",
                va="top",
                fontsize=ANNOTATION_FONTSIZE,
                color=color,
                zorder=6,
                bbox={"facecolor": "white", "edgecolor": "none", "pad": 0.05},
            )

    x_limit = max(float(np.percentile(samples, 99)) for samples in plotted_samples)
    ax.set_xlim(0.0, x_limit * 1.1)
    ax.xaxis.set_major_locator(ticker.MaxNLocator(nbins=5))
    ax.tick_params(axis="both", which="major", labelsize=XTICK_FONTSIZE)
    ax.grid(
        True,
        which="major",
        axis="both",
        linestyle="-",
        linewidth=1.0,
        color="#DDDDDD",
        alpha=1.0,
    )
    ax.set_ylim(0.0, 1.0)
    ax.yaxis.set_major_locator(
        ticker.FixedLocator([0.0, 0.2, 0.4, 0.6, 0.8, 1.0])
    )
    ax.yaxis.set_major_formatter(ticker.FormatStrFormatter("%.1f"))

    add_shared_better_arrow(ax, "ack_owd")
    ax.axhline(percentile_y, linestyle="--", linewidth=3.4, color="#696969")
    ax.text(
        0.01,
        max(0.05, percentile_y - 0.03),
        f"{percentile:g}%",
        transform=ax.transAxes,
        va="top",
        ha="left",
        fontsize=ANNOTATION_FONTSIZE,
        color="#000000",
        zorder=6,
        bbox={"facecolor": "white", "edgecolor": "none", "pad": 0.05},
    )
    if show_legend:
        legend = ax.legend(
            loc="lower right",
            fontsize=CDF_LEGEND_FONTSIZE,
            handlelength=CDF_LEGEND_HANDLE_LENGTH,
            frameon=True,
            framealpha=1.0,
            facecolor="white",
            borderaxespad=0.25,
        )
        legend.set_zorder(10)
    ax.set_xlabel("ACK OWD (ms)", fontsize=AXIS_LABEL_FONTSIZE)
    ax.set_ylabel("CDF", fontsize=AXIS_LABEL_FONTSIZE)

    apply_fixed_layout(fig, "cdf")
    png_path, pdf_path = output_paths(output)
    png_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(png_path, dpi=PNG_DPI)
    fig.savefig(pdf_path)
    plt.close(fig)
    return png_path, pdf_path


def plot_ack_owd(
    values: Dict[str, List[float]],
    methods: Sequence[str],
    output: str,
    show_legend: bool,
) -> Tuple[Path, Path]:
    labels = [
        method
        for method in methods
        if finite_values(values.get(method, [])).size
    ]
    if not labels:
        raise ValueError(f"no valid {ACK_OWD_COLUMN} data")

    data = [finite_values(values[label]) for label in labels]
    positions = [1.0 + 0.8 * index for index in range(len(labels))]
    fig, ax = plt.subplots(figsize=FIGURE_SIZES["box"])

    base = ax.boxplot(
        data,
        positions=positions,
        widths=0.45,
        patch_artist=True,
        showfliers=False,
        whis=1.5,
    )
    borders = ax.boxplot(
        data,
        positions=positions,
        widths=0.45,
        patch_artist=True,
        showfliers=False,
        whis=1.5,
    )

    for element in ("whiskers", "caps"):
        for line in base[element]:
            line.set_color("black")
            line.set_linewidth(2.0)
        for line in borders[element]:
            line.set_alpha(0.0)

    for line in base["medians"]:
        line.set_color(MEDIAN_COLOR)
        line.set_linewidth(MEDIAN_LINEWIDTH)
    for line in borders["medians"]:
        line.set_alpha(0.0)

    legend_handles: List[Any] = []
    for index, label in enumerate(labels):
        style = METHOD_STYLES[label]
        color = style["color"]
        hatch = style["hatch"]

        box = base["boxes"][index]
        box.set_facecolor("white" if hatch else color)
        box.set_edgecolor(color if hatch else "black")
        box.set_hatch(hatch)
        box.set_linewidth(HATCH_LINEWIDTH)

        border = borders["boxes"][index]
        border.set_facecolor("none")
        border.set_edgecolor("black")
        border.set_hatch("")
        border.set_linewidth(2.0)

        hatch_patch = Patch(
            facecolor="white" if hatch else color,
            edgecolor=color if hatch else "black",
            hatch=hatch,
        )
        border_patch = Patch(
            facecolor="none",
            edgecolor="black",
        )
        legend_handles.append((hatch_patch, border_patch))

    ax.set_ylabel("Feedback Delay (ms)", fontsize=YLABEL_FONTSIZE)
    ax.yaxis.label.set_y(0.385)
    ax.set_xticks([])
    ax.tick_params(axis="both", which="major", labelsize=TICK_FONTSIZE)
    ax.grid(
        axis="y",
        linestyle="-",
        linewidth=1.0,
        color="#DDDDDD",
        alpha=1.0,
    )
    ax.set_axisbelow(True)
    y_min, y_max = ax.get_ylim()
    ax.set_ylim(y_min, y_max + 0.18 * (y_max - y_min))

    if show_legend:
        ax.legend(
            handles=legend_handles,
            labels=labels,
            ncol=len(labels),
            loc="upper center",
            fontsize=CDF_LEGEND_FONTSIZE,
            frameon=True,
            borderaxespad=0.25,
            handlelength=1.2,
            handletextpad=0.5,
            columnspacing=0.6,
            handler_map={tuple: HandlerTuple(ndivide=1)},
        )

    apply_fixed_layout(fig, "box")

    png_path, pdf_path = output_paths(output)
    png_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(
        png_path,
        dpi=PNG_DPI,
        facecolor="white",
        edgecolor="none",
    )
    fig.savefig(
        pdf_path,
        facecolor="white",
        edgecolor="none",
    )
    plt.close(fig)
    return png_path, pdf_path


def main() -> None:
    args = parse_args()
    enable_quiet_mode(args.quiet)
    paths = resolve_transport_paths(args.inputs)
    if not paths:
        raise SystemExit("no transport.csv files matched")

    values = load_avg_metric(
        paths,
        group=args.group,
        max_group=args.max_group,
        column=ACK_OWD_COLUMN,
        repeat=args.repeat,
    )
    if not values:
        raise SystemExit(f"no valid {ACK_OWD_COLUMN} values found")
    allocation_delay_values = load_avg_metric(
        paths,
        group=args.group,
        max_group=args.max_group,
        column=ALLOCATION_DELAY_COLUMN,
        repeat=args.repeat,
    )
    sample_values = load_ack_owd_samples(
        paths,
        group=args.group,
        max_group=args.max_group,
        repeat=args.repeat,
    )
    if not sample_values:
        print_summary(values, allocation_delay_values)
        raise SystemExit(f"no valid {ACK_OWD_SAMPLES_COLUMN} values found")

    plot_methods = select_plot_methods(values, sample_values)
    if not plot_methods:
        print_summary(values, allocation_delay_values)
        raise SystemExit("no methods contain both average and sample ACK OWD data")

    print_summary(
        values,
        allocation_delay_values,
        comparison_methods=plot_methods,
    )
    png_path, pdf_path = plot_ack_owd(
        values,
        methods=plot_methods,
        output=args.out,
        show_legend=not args.no_legend,
    )
    print(f"\nSaved allocation delay PNG: {png_path}")
    print(f"Saved allocation delay PDF: {pdf_path}")
    cdf_png_path, cdf_pdf_path = plot_ack_owd_cdf(
        sample_values,
        methods=plot_methods,
        percentile=args.percentile,
        output=args.cdf_out or derived_cdf_output(args.out),
        show_legend=not args.no_legend,
    )
    print(f"Saved ACK OWD CDF PNG: {cdf_png_path}")
    print(f"Saved ACK OWD CDF PDF: {cdf_pdf_path}")


if __name__ == "__main__":
    main()
