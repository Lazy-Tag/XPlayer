#!/usr/bin/env python3
"""Plot QoE breakdown bars from current qoe_test.py split result tables.

Input can be a stats directory produced by qoe_test.py, a merged CSV, or a glob.
For split stats directories, qoe.csv and waste_rate.csv are enough for this plot;
transport.csv and others.csv are merged when present so the loader also accepts
complete result directories.

Only canonical test names ending in ``-XLINK``, names in the ``Amphi``
family, and the single-path baselines ``DA-S``, ``DE-S``, and ``GA-S`` are
printed and plotted.
"""

from __future__ import annotations

import argparse
import glob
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
        enable_quiet_mode,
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
        enable_quiet_mode,
    )


SPLIT_RESULT_TABLES = ("qoe", "waste_rate", "transport", "others")
INPUT_SOURCE_COLUMN = "_input_source"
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
    "repeat",
]

REPEAT_MEDIAN_KEY_COLUMNS = [
    INPUT_SOURCE_COLUMN,
    *[
        col for col in RESULT_KEY_COLUMNS
        if col not in {"avg_smdp_cost_ms", "repeat"}
    ],
]

DEFAULT_GROUPS = [
    "Dashlet-XLINK",
    "DeLoad-XLINK",
    "Gamora-XLINK",
    "Amphi",
]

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

LABEL_ALIASES = {
    "AMPHI": "Amphi",
    "amphi": "Amphi",
    "Amphi": "Amphi",
    "AMPHI-S": "Amphi-S",
    "amphi-s": "Amphi-S",
    "S-S": "DA-S",
    "L-S": "DE-S",
    "DA-M": "Dashlet-MinRTT",
    "DA-X": "Dashlet-XLINK",
    "DA-C": "Dashlet-XLINK",
    "DE-M": "DeLoad-MinRTT",
    "DE-X": "DeLoad-XLINK",
    "DE-C": "DeLoad-XLINK",
    "GA-M": "Gamora-MinRTT",
    "GA-X": "Gamora-XLINK",
    "GA-C": "Gamora-XLINK",
    "S-M": "Dashlet-MinRTT",
    "L-M": "DeLoad-MinRTT",
    "S-X": "Dashlet-XLINK",
    "L-X": "DeLoad-XLINK",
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


def is_breakdown_group(group: str) -> bool:
    return (
        group.endswith("-XLINK")
        or group.startswith("Amphi")
        or group in SINGLE_PATH_BASELINE_GROUPS
    )


def is_baseline_group(group: str) -> bool:
    return (
        group.endswith("-XLINK")
        or group in SINGLE_PATH_BASELINE_GROUPS
    )


def expand_input_paths(paths: Sequence[str]) -> List[Path]:
    expanded: List[Path] = []
    for item in paths:
        matches = [Path(p) for p in glob.glob(item)]
        if matches:
            expanded.extend(matches)
        else:
            expanded.append(Path(item))

    seen = set()
    unique: List[Path] = []
    for path in expanded:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(path)
    return unique


def normalize_result_columns(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    if "avg_qoe" in df.columns and "qoe" not in df.columns:
        df["qoe"] = df["avg_qoe"]
    if "avg_waste_rate" in df.columns and "waste_rate" not in df.columns:
        df["waste_rate"] = df["avg_waste_rate"]
    if "test_name" in df.columns:
        df["test_name"] = df["test_name"].map(canonical_label)
    return df


def read_result_table(path: Path, table_name: str) -> pd.DataFrame | None:
    file_path = path / f"{table_name}.csv"
    if not file_path.exists():
        return None

    df = pd.read_csv(file_path)
    if "details" in df.columns:
        df = df.rename(columns={"details": f"{table_name}_details"})
    return normalize_result_columns(df)


def merge_result_tables(frames: Sequence[pd.DataFrame]) -> pd.DataFrame:
    if not frames:
        raise ValueError("no result tables found")

    merged = frames[0]
    for frame in frames[1:]:
        keys = [col for col in RESULT_KEY_COLUMNS if col in merged.columns and col in frame.columns]
        if not keys:
            keys = ["test_name"]

        overlap = [col for col in frame.columns if col in merged.columns and col not in keys]
        frame = frame.drop(columns=overlap)
        merged = pd.merge(merged, frame, on=keys, how="outer")
    return normalize_result_columns(merged)


def load_result_dataframe(input_path: Path) -> pd.DataFrame:
    if input_path.is_dir():
        frames = [
            frame
            for table in SPLIT_RESULT_TABLES
            if (frame := read_result_table(input_path, table)) is not None
        ]
        return merge_result_tables(frames)

    if input_path.suffix.lower() == ".csv":
        return normalize_result_columns(pd.read_csv(input_path))

    raise ValueError(f"unsupported input path: {input_path}")


def load_results(paths: Sequence[str]) -> pd.DataFrame:
    frames: List[pd.DataFrame] = []
    for path in expand_input_paths(paths):
        frame = load_result_dataframe(path).copy()
        frame[INPUT_SOURCE_COLUMN] = str(path.resolve())
        frames.append(frame)

    if not frames:
        raise ValueError("no input data loaded")
    return normalize_result_columns(pd.concat(frames, ignore_index=True, sort=False))


def filter_max_group(df: pd.DataFrame, max_group: int | None) -> pd.DataFrame:
    if max_group is None:
        return df
    if "group" not in df.columns:
        raise KeyError("--max-group requires a group column")

    group_values = pd.to_numeric(df["group"], errors="coerce")
    out = df[group_values <= max_group].copy()
    if out.empty:
        raise ValueError(f"no rows found with group <= {max_group}")
    return out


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


def collapse_repeat_median(df: pd.DataFrame) -> pd.DataFrame:
    if "repeat" not in df.columns:
        return df.copy()

    keys = [col for col in REPEAT_MEDIAN_KEY_COLUMNS if col in df.columns]
    if not keys:
        raise ValueError("--repeat-median requires at least one grouping column")

    rows: List[Dict[str, object]] = []
    for _key, subset in df.groupby(keys, dropna=False, sort=False):
        row: Dict[str, object] = {}
        for col in df.columns:
            if col == "repeat":
                continue

            if col in keys:
                row[col] = subset[col].iloc[0]
                continue

            numeric = pd.to_numeric(subset[col], errors="coerce")
            if numeric.notna().any():
                row[col] = float(numeric.median())
                continue

            non_na = subset[col].dropna()
            row[col] = non_na.iloc[0] if len(non_na) else np.nan

        rows.append(row)

    if not rows:
        return df.drop(columns=["repeat"]).copy()
    return normalize_result_columns(pd.DataFrame(rows))


def canonical_label(label: object) -> object:
    if not isinstance(label, str):
        return label
    normalized = label.strip()
    if normalized in LABEL_ALIASES:
        return LABEL_ALIASES[normalized]
    lowered = normalized.casefold()
    if lowered.startswith("deload"):
        return f"DeLoad{normalized[6:]}"
    if lowered.startswith("amphi"):
        return f"Amphi{normalized[5:]}"
    return normalized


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


def present_groups(df: pd.DataFrame, requested: Sequence[str]) -> List[str]:
    available = set(df["test_name"].dropna().astype(str))
    return [
        canonical_label(group)
        for group in requested
        if is_breakdown_group(canonical_label(group))
        and canonical_label(group) in available
    ]


def available_groups_in_order(df: pd.DataFrame) -> List[str]:
    available = {
        group
        for group in df["test_name"].dropna().astype(str)
        if is_breakdown_group(group)
    }
    known_XLINK = [
        group for group in DEFAULT_GROUPS
        if group.endswith("-XLINK") and group in available
    ]
    extra_XLINK = sorted(
        group for group in available
        if group.endswith("-XLINK") and group not in known_XLINK
    )
    ordered = known_XLINK + extra_XLINK
    if "Amphi" in available:
        ordered.append("Amphi")
    ordered.extend(sorted(
        group for group in available
        if group.startswith("Amphi") and group != "Amphi"
    ))
    ordered.extend(
        group for group in SINGLE_PATH_BASELINE_GROUPS
        if group in available
    )
    return ordered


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
        *[f"{display}(mean)" for _col, display, _clamp, _norm in metrics],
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
            if abs(baseline_mean) < 1e-12:
                continue
            if higher_is_better:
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
            f"[{min_improvement:+.2f}%, {max_improvement:+.2f}%]",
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
                row.append("-" if value is None else f"{value:+.2f}%")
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


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Plot Amphi-style QoE breakdown from current qoe_test.py results."
    )
    parser.add_argument(
        "inputs",
        nargs="+",
        help="Stats directories, merged CSVs, or glob patterns.",
    )
    parser.add_argument(
        "-o",
        "--out",
        default="performance_breakdown",
        help="Output path prefix or .png/.pdf path. Both PNG and PDF are written.",
    )
    parser.add_argument(
        "--groups",
        default=None,
        help=(
            "Optional comma-separated test_name order; only names ending in "
            "-XLINK, names in the Amphi family, and DA-S/DE-S/GA-S are retained. "
            "By default all matching names in the input are plotted."
        ),
    )
    parser.add_argument("--title", default=None, help="Optional plot title.")
    parser.add_argument(
        "--max-group",
        type=int,
        default=None,
        help="Only include rows with group <= MAX_GROUP.",
    )
    parser.add_argument(
        "--video-range",
        type=parse_video_range,
        default=None,
        metavar="START-END",
        help="Only aggregate per-video details in the zero-based inclusive video range, e.g. 0-9, 3-, or 5.",
    )
    parser.add_argument(
        "--repeat-median",
        "--median-repeat",
        action="store_true",
        help=(
            "Collapse repeated runs by median within each input's "
            "test/group/parameter key before plotting."
        ),
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Do not print per-group metric summaries.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    enable_quiet_mode(args.quiet)
    df = load_results(args.inputs)
    df = filter_max_group(df, args.max_group)
    df = apply_video_range(df, args.video_range)
    if args.repeat_median:
        before_rows = len(df)
        had_repeat = "repeat" in df.columns
        df = collapse_repeat_median(df)
        if not args.quiet:
            if had_repeat:
                print(
                    f"[qoe_breakdown] repeat_median rows={before_rows}->{len(df)}"
                )
            else:
                print("[qoe_breakdown] repeat_median requested but no repeat column found")

    if "test_name" not in df.columns:
        raise ValueError("input data must contain test_name")

    if args.groups:
        requested_groups = [g.strip() for g in args.groups.split(",") if g.strip()]
        groups = present_groups(df, requested_groups)
    else:
        groups = available_groups_in_order(df)
    if not groups:
        raise ValueError(
            "no supported -XLINK, Amphi-family, or DA-S/DE-S/GA-S test_name "
            "was found in the input data"
        )

    stats, norm_factors = collect_stats(df, groups)
    png_path, pdf_path = plot_breakdown(stats, groups, args.out, title=args.title)

    if not args.quiet:
        print_summary(
            df, groups, stats, norm_factors, max_group=args.max_group,
            video_range=args.video_range,
        )
    print(f"[qoe_breakdown] wrote {png_path}")
    print(f"[qoe_breakdown] wrote {pdf_path}")


if __name__ == "__main__":
    main()
