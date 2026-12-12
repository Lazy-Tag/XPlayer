"""Shared QoE statistics and plotting helpers for ablation and real-world figures."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Sequence, Tuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.patches import Patch

try:
    from scipy import stats as scipy_stats
except Exception:  # pragma: no cover - scipy is optional for plotting.
    scipy_stats = None

try:
    from plot_config import (
        AXIS_LABEL_FONTSIZE,
        FIGURE_SIZES,
        apply_fixed_layout,
        HATCH_LINEWIDTH,
        LEGEND_FONTSIZE,
        WIDE_BAR_LEGEND_FONTSIZE,
        XTICK_FONTSIZE,
        YTICK_FONTSIZE,
        apply_plot_style,
        bar_style,
    )
except ImportError:
    from .plot_config import (
        AXIS_LABEL_FONTSIZE,
        FIGURE_SIZES,
        apply_fixed_layout,
        HATCH_LINEWIDTH,
        LEGEND_FONTSIZE,
        WIDE_BAR_LEGEND_FONTSIZE,
        XTICK_FONTSIZE,
        YTICK_FONTSIZE,
        apply_plot_style,
        bar_style,
    )


SINGLE_PATH_BASELINE_GROUPS = ("DA-S", "DE-S", "GA-S")

METRIC_SPECS = [
    ("qoe", "QoE", False, True),
    ("avg_bitrate", "Bitrate", False, True),
    ("avg_vmaf", "VMAF", False, True),
    ("switch_pen", "Bitrate Switch", False, True),
    ("rebuffering_time", "Rebuffering", False, True),
    ("ttff", "TTFF", False, True),
    ("waste_rate", "Waste Rate", True, False),
]

HIGHER_IS_BETTER_METRICS = {"qoe", "avg_bitrate", "avg_vmaf"}

QOE_DETAIL_METRIC_KEYS = {
    "qoe": "qoe",
    "avg_bitrate": "bitrate",
    "avg_vmaf": "vmaf",
    "switch_pen": "switch",
    "rebuffering_time": "rebuffering",
    "ttff": "ttff",
}

apply_plot_style()

BASE_COLORS = [
    "#FF6B6B",
    "#FFD93D",
    "#6BCF7F",
    "#4ECDC4",
    "#45B7D1",
    "#96CEB4",
    "#FFEAA7",
    "#DDA0DD",
]
BASE_HATCHES = ["", "///", "...", "xxx", "\\\\\\", "+++", "ooo", "|||"]

# Uses the palette and hatch treatment from the reference breakdown plot while
# assigning distinct styles to the test names produced by the current runner.
GROUP_STYLES = {
    name: bar_style(name)
    for name in (
        "Dashlet-XLINK",
        "DeLoad-XLINK",
        "Gamora-XLINK",
        "Amphi",
        "Amphi-S",
        "DA-S",
        "DE-S",
        "GA-S",
    )
}


def is_baseline_group(group: str) -> bool:
    return (
        group.endswith("-XLINK")
        or group in SINGLE_PATH_BASELINE_GROUPS
    )


def parse_video_range(raw: str | None) -> Tuple[int, int | None] | None:
    if raw is None:
        return None

    token = str(raw).strip()
    if not token:
        raise argparse.ArgumentTypeError("--video-range cannot be empty")

    sep = "-" if "-" in token else ":" if ":" in token else None
    try:
        if sep is None:
            start = end = int(token)
        else:
            left, right = token.split(sep, 1)
            start = int(left) if left.strip() else 0
            end = int(right) if right.strip() else None
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "--video-range must be START-END, START:, START-, or a single index"
        ) from exc

    if start < 0:
        raise argparse.ArgumentTypeError("--video-range start must be >= 0")
    if end is not None and end < start:
        raise argparse.ArgumentTypeError("--video-range end must be >= start")
    return start, end


def video_range_label(video_range: Tuple[int, int | None]) -> str:
    start, end = video_range
    return f"{start}-" if end is None else f"{start}-{end}"


def video_in_range(video: int, video_range: Tuple[int, int | None]) -> bool:
    start, end = video_range
    if video < start:
        return False
    return end is None or video <= end


def parse_detail_items(cell: object) -> List[Mapping[str, object]]:
    if cell is None:
        return []
    if isinstance(cell, float) and pd.isna(cell):
        return []

    try:
        items = json.loads(str(cell))
    except Exception:
        return []

    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


def filtered_detail_items(
    cell: object,
    video_range: Tuple[int, int | None],
) -> List[Mapping[str, object]]:
    out: List[Mapping[str, object]] = []
    for item in parse_detail_items(cell):
        try:
            video = int(item.get("video"))
        except Exception:
            continue
        if video_in_range(video, video_range):
            out.append(item)
    return out


def finite_detail_values(
    items: Iterable[Mapping[str, object]],
    key: str,
) -> List[float]:
    values: List[float] = []
    for item in items:
        if key not in item:
            continue
        try:
            value = float(item[key])
        except Exception:
            continue
        if np.isfinite(value):
            values.append(value)
    return values


def mean_or_nan(values: Sequence[float]) -> float:
    return float(np.mean(values)) if values else math.nan


def apply_video_range(df: pd.DataFrame,
                      video_range: Tuple[int, int | None] | None) -> pd.DataFrame:
    if video_range is None:
        return df

    qoe_details_col = "qoe_details" if "qoe_details" in df.columns else (
        "details" if "details" in df.columns else None
    )
    if qoe_details_col is None:
        raise KeyError("--video-range requires qoe_details or details column")

    out = df.copy()
    for idx, cell in out[qoe_details_col].items():
        items = filtered_detail_items(cell, video_range)
        for column, detail_key in QOE_DETAIL_METRIC_KEYS.items():
            if column in {"avg_bitrate", "avg_vmaf"} and items and all(
                "played_time" in item and detail_key in item for item in items
            ):
                total_time = sum(float(item["played_time"]) for item in items)
                out.at[idx, column] = (
                    sum(float(item[detail_key]) * float(item["played_time"])
                        for item in items) / total_time if total_time > 0 else 0.0
                )
                continue
            out.at[idx, column] = mean_or_nan(
                finite_detail_values(items, detail_key)
            )

    if "waste_rate_details" in out.columns:
        for idx, cell in out["waste_rate_details"].items():
            items = filtered_detail_items(cell, video_range)
            out.at[idx, "waste_rate"] = mean_or_nan(
                finite_detail_values(items, "waste_rate")
            )

    return out


def numeric_values(df: pd.DataFrame, column: str, clamp01: bool = False) -> np.ndarray:
    if column not in df.columns:
        return np.asarray([], dtype=float)

    values = pd.to_numeric(df[column], errors="coerce").dropna().to_numpy(dtype=float)
    values = values[np.isfinite(values)]
    if clamp01:
        values = np.clip(values, 0.0, 1.0)
    return values


def ci95(values: np.ndarray) -> Tuple[float, float, float]:
    values = values[np.isfinite(values)]
    if len(values) == 0:
        return math.nan, math.nan, math.nan
    if len(values) == 1:
        mean = float(values[0])
        return mean, mean, mean

    mean = float(np.mean(values))
    sem = float(np.std(values, ddof=1) / math.sqrt(len(values)))
    if scipy_stats is not None:
        half = float(scipy_stats.t.ppf(0.975, len(values) - 1) * sem)
    else:
        half = 1.96 * sem
    return mean, mean - half, mean + half


def global_p95(df: pd.DataFrame, column: str, clamp01: bool = False) -> float:
    values = numeric_values(df, column, clamp01=clamp01)
    if len(values) == 0:
        return 1.0
    p95 = float(np.percentile(np.abs(values), 95))
    return p95 if p95 > 0 else 1.0


def collect_stats(
    df: pd.DataFrame,
    groups: Sequence[str],
) -> Tuple[Dict[str, Dict[str, Mapping[str, float]]], Dict[str, float]]:
    stats: Dict[str, Dict[str, Mapping[str, float]]] = {}
    norm_factors: Dict[str, float] = {}

    for column, _display, clamp01, normalize in METRIC_SPECS:
        if column not in df.columns:
            continue

        if len(numeric_values(df, column, clamp01=clamp01)) == 0:
            continue

        factor = global_p95(df, column, clamp01=clamp01) if normalize else 1.0
        norm_factors[column] = factor
        metric_stats: Dict[str, Mapping[str, float]] = {}

        for group in groups:
            subset = df[df["test_name"] == group]
            raw_values = numeric_values(subset, column, clamp01=clamp01)
            raw_mean, raw_lo, raw_hi = ci95(raw_values)

            metric_stats[group] = {
                "raw_mean": raw_mean,
                "raw_lo": raw_lo,
                "raw_hi": raw_hi,
                "plot_mean": raw_mean / factor if normalize else raw_mean,
                "plot_lo": raw_lo / factor if normalize else raw_lo,
                "plot_hi": raw_hi / factor if normalize else raw_hi,
                "n": float(len(raw_values)),
            }

        stats[column] = metric_stats
    return stats, norm_factors


def output_paths(output: str) -> Tuple[Path, Path]:
    path = Path(output)
    if path.suffix.lower() in {".png", ".pdf"}:
        base = path.with_suffix("")
    else:
        base = path
    base.parent.mkdir(parents=True, exist_ok=True)
    return base.with_suffix(".png"), base.with_suffix(".pdf")


def group_style(group: str, index: int) -> Tuple[str, str]:
    if group in GROUP_STYLES:
        return GROUP_STYLES[group]
    return BASE_COLORS[index % len(BASE_COLORS)], BASE_HATCHES[index % len(BASE_HATCHES)]


def auto_figure_width(metric_count: int) -> float:
    width = 4.0 + (max(1, metric_count) - 1) * 2.3 + 0.6
    return float(max(6.0, min(width, 19.0)))


def plot_breakdown(
    stats: Mapping[str, Mapping[str, Mapping[str, float]]],
    groups: Sequence[str],
    output: str,
    title: str | None = None,
    y_headroom: float = 0.05,
    figure_width: float | None = None,
    xtick_fontsize: float | None = None,
    bar_width_scale: float = 0.80,
    metric_order: Sequence[str] | None = None,
) -> Tuple[Path, Path]:
    metrics = [spec for spec in METRIC_SPECS if spec[0] in stats]
    if not metrics:
        raise ValueError("none of the QoE breakdown columns were found")
    if metric_order is not None:
        order_index = {column: index for index, column in enumerate(metric_order)}
        metrics.sort(key=lambda spec: order_index.get(spec[0], len(order_index)))

    metric_centers = np.arange(len(metrics), dtype=float) * 1.1
    group_width = 1.20
    slot_width = group_width / max(1, len(groups))
    bar_width = slot_width * bar_width_scale
    bar_group_width = bar_width * len(groups)
    width = auto_figure_width(len(metrics)) if figure_width is None else figure_width
    fig, ax = plt.subplots(figsize=(width, FIGURE_SIZES["wide_bar"][1]))
    y_max_seen = 0.0

    for metric_index, (column, _display, _clamp01, _normalize) in enumerate(metrics):
        center = metric_centers[metric_index]
        for group_index, group in enumerate(groups):
            item = stats[column][group]
            mean = item["plot_mean"]
            lo = item["plot_lo"]
            hi = item["plot_hi"]
            if not np.isfinite(mean):
                continue

            x_pos = center - bar_group_width / 2 + (group_index + 0.5) * bar_width
            if np.isfinite(hi):
                y_max_seen = max(y_max_seen, float(hi))
            else:
                y_max_seen = max(y_max_seen, float(mean))

            color, hatch = group_style(group, group_index)
            if hatch:
                ax.bar(
                    x_pos,
                    mean,
                    bar_width,
                    facecolor="white",
                    edgecolor=color,
                    hatch=hatch,
                    linewidth=1.4,
                )
                ax.bar(
                    x_pos,
                    mean,
                    bar_width,
                    facecolor="none",
                    edgecolor="black",
                    linewidth=1.4,
                )
            else:
                ax.bar(
                    x_pos,
                    mean,
                    bar_width,
                    facecolor=color,
                    edgecolor="black",
                    linewidth=1.4,
                )

            if np.isfinite(lo) and np.isfinite(hi):
                ax.errorbar(
                    x_pos,
                    mean,
                    yerr=[[max(0.0, mean - lo)], [max(0.0, hi - mean)]],
                    fmt="none",
                    ecolor="black",
                    capsize=8,
                    linewidth=1.5,
                    capthick=1.5,
                )

    y_top = y_headroom if y_max_seen <= 0.0 else y_max_seen + y_headroom
    # Keep the legend clear of the tallest bar and its confidence interval.
    legend_rows = math.ceil(len(groups) / 6)
    y_top = max(y_top, y_max_seen / max(0.5, 1.0 - 0.14 * legend_rows))
    ax.set_ylim(0.0, y_top)
    ax.set_xlim(metric_centers[0] - 0.6, metric_centers[-1] + 0.6)
    ax.set_xticks(metric_centers)
    tick_fontsize = XTICK_FONTSIZE if xtick_fontsize is None else xtick_fontsize
    ax.set_xticklabels(
        [display for _column, display, _clamp, _norm in metrics],
        fontsize=tick_fontsize,
    )
    ax.tick_params(axis="both", which="major", labelsize=YTICK_FONTSIZE)
    ax.set_ylabel("Normalized Avg.", fontsize=AXIS_LABEL_FONTSIZE)
    if title:
        ax.set_title(title, fontsize=AXIS_LABEL_FONTSIZE, pad=12)
    ax.grid(axis="y", linestyle="-", alpha=0.3, linewidth=0.8)
    ax.set_axisbelow(True)

    legend_handles: List[Patch] = []
    for group_index, group in enumerate(groups):
        color, hatch = group_style(group, group_index)
        if hatch:
            handle = Patch(
                facecolor="white",
                edgecolor=color,
                hatch=hatch,
                label=group,
                linewidth=1.2,
            )
        else:
            handle = Patch(
                facecolor=color,
                edgecolor="black",
                label=group,
                linewidth=1.2,
            )
        legend_handles.append(handle)

    ax.legend(
        handles=legend_handles,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.98),
        ncol=min(6, max(1, len(groups))),
        frameon=False,
        fontsize=WIDE_BAR_LEGEND_FONTSIZE,
        handlelength=1.5,
        handletextpad=0.5,
        columnspacing=0.6,
        borderaxespad=0.0,
    )

    if np.isclose(width, FIGURE_SIZES["rw_wide_bar"][0]):
        apply_fixed_layout(fig, "rw_wide_bar")
    elif np.isclose(width, FIGURE_SIZES["wide_bar"][0]):
        apply_fixed_layout(fig, "wide_bar")
    else:
        fig.tight_layout()
    png_path, pdf_path = output_paths(output)
    fig.savefig(
        png_path,
        dpi=600,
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


def print_summary(
    df: pd.DataFrame,
    groups: Sequence[str],
    stats: Mapping[str, Mapping[str, Mapping[str, float]]],
    norm_factors: Mapping[str, float],
    max_group: int | None = None,
    video_range: Tuple[int, int | None] | None = None,
) -> None:
    del norm_factors
    print(f"[qoe_breakdown] rows={len(df)} groups={', '.join(groups)}")
    if max_group is not None:
        print(f"[qoe_breakdown] max_group={max_group}")
    if video_range is not None:
        print(f"[qoe_breakdown] video_range={video_range_label(video_range)}")

    metrics = [spec for spec in METRIC_SPECS if spec[0] in stats]
    if not metrics:
        print("[qoe_breakdown] no printable metrics")
        return

    def metric_cell(item: Mapping[str, float]) -> str:
        if item["n"] <= 0:
            return "-"
        mean = item["raw_mean"]
        lo = item["raw_lo"]
        hi = item["raw_hi"]
        if not (np.isfinite(mean) and np.isfinite(lo) and np.isfinite(hi)):
            return "-"
        ci = max(0.0, (hi - lo) / 2.0)
        return f"{mean:.3f} ± {ci:.3f}"

    headers = [
        "test_name",
        "n",
        *[f"{display}(mean ± 95%CI)" for _col, display, _clamp, _norm in metrics],
    ]
    rows: List[List[str]] = []
    for group in groups:
        n_values = [
            int(stats[column][group]["n"])
            for column, _display, _clamp01, _normalize in metrics
            if stats[column][group]["n"] > 0
        ]
        row = [group, str(max(n_values) if n_values else 0)]
        for column, display, _clamp01, _normalize in metrics:
            item = stats[column][group]
            row.append(metric_cell(item))
        rows.append(row)

    widths = [
        max(len(str(row[i])) for row in [headers] + rows)
        for i in range(len(headers))
    ]

    def fmt_row(row: Sequence[str]) -> str:
        cells = [str(row[0]).ljust(widths[0])]
        cells.extend(str(row[i]).rjust(widths[i]) for i in range(1, len(row)))
        return "  ".join(cells)

    print("[qoe_breakdown] raw metric means")
    print(fmt_row(headers))
    print(fmt_row(["-" * width for width in widths]))
    for row in rows:
        print(fmt_row(row))

    if "Amphi" not in groups:
        print("[qoe_breakdown] Amphi is absent; skipping improvement summary")
        return

    baseline_groups = [group for group in groups if is_baseline_group(group)]
    improvement_rows: List[List[str]] = []
    improvement_matrix: Dict[str, Dict[str, float]] = {
        group: {} for group in baseline_groups
    }
    for column, display, _clamp01, _normalize in metrics:
        amphi_item = stats[column]["Amphi"]
        amphi_mean = amphi_item["raw_mean"]
        candidates = [
            (group, stats[column][group])
            for group in baseline_groups
            if stats[column][group]["n"] > 0
            and np.isfinite(stats[column][group]["raw_mean"])
        ]
        if not candidates or not np.isfinite(amphi_mean):
            continue

        higher_is_better = column in HIGHER_IS_BETTER_METRICS
        improvements: List[Tuple[float, str]] = []
        for baseline_group, baseline_item in candidates:
            baseline_mean = baseline_item["raw_mean"]
            if column == "avg_vmaf":
                improvement = amphi_mean - baseline_mean
            elif abs(baseline_mean) < 1e-12:
                continue
            elif higher_is_better:
                improvement = (
                    100.0 * (amphi_mean - baseline_mean) / abs(baseline_mean)
                )
            else:
                improvement = (
                    100.0 * (baseline_mean - amphi_mean) / abs(baseline_mean)
                )
            if np.isfinite(improvement):
                improvements.append((float(improvement), baseline_group))
                improvement_matrix[baseline_group][column] = float(improvement)

        if not improvements:
            continue
        min_improvement, min_group = min(improvements)
        max_improvement, max_group_name = max(improvements)

        improvement_rows.append([
            display,
            "Higher" if higher_is_better else "Lower",
            metric_cell(amphi_item),
            (f"[{min_improvement:+.2f}, {max_improvement:+.2f}] points"
             if column == "avg_vmaf" else
             f"[{min_improvement:+.2f}%, {max_improvement:+.2f}%]"),
            min_group,
            max_group_name,
        ])

    if improvement_rows:
        improvement_headers = [
            "Metric",
            "Better",
            "Amphi mean ± 95%CI",
            "Improvement range",
            "Min vs",
            "Max vs",
        ]
        improvement_widths = [
            max(len(str(row[i])) for row in [improvement_headers] + improvement_rows)
            for i in range(len(improvement_headers))
        ]

        def fmt_improvement_row(row: Sequence[str]) -> str:
            cells = [str(row[i]).ljust(improvement_widths[i]) for i in range(2)]
            cells.extend(
                str(row[i]).rjust(improvement_widths[i])
                for i in range(2, len(row))
            )
            return "  ".join(cells)

        print("[qoe_breakdown] Amphi improvement range across baselines")
        print(fmt_improvement_row(improvement_headers))
        print(fmt_improvement_row(["-" * width for width in improvement_widths]))
        for row in improvement_rows:
            print(fmt_improvement_row(row))

        matrix_headers = [
            "Baseline",
            *[display for _column, display, _clamp, _norm in metrics],
        ]
        matrix_rows: List[List[str]] = []
        for baseline_group in baseline_groups:
            row = [baseline_group]
            for column, _display, _clamp, _norm in metrics:
                value = improvement_matrix[baseline_group].get(column)
                unit = " points" if column == "avg_vmaf" else "%"
                row.append("-" if value is None else f"{value:+.2f}{unit}")
            matrix_rows.append(row)

        matrix_widths = [
            max(len(str(row[i])) for row in [matrix_headers] + matrix_rows)
            for i in range(len(matrix_headers))
        ]

        def fmt_matrix_row(row: Sequence[str]) -> str:
            cells = [str(row[0]).ljust(matrix_widths[0])]
            cells.extend(
                str(row[i]).rjust(matrix_widths[i])
                for i in range(1, len(row))
            )
            return "  ".join(cells)

        print("[qoe_breakdown] Amphi improvement versus each baseline")
        print("Positive means Amphi is better for the corresponding metric.")
        print(fmt_matrix_row(matrix_headers))
        print(fmt_matrix_row(["-" * width for width in matrix_widths]))
        for row in matrix_rows:
            print(fmt_matrix_row(row))
