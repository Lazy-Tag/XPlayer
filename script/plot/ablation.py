#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
"""Plot RU/Equal/MS/DS/AS Amphi ablations with current run_test.py results.

The script accepts split result directories or merged CSV files. It compares:

1. MS against RU
2. MS+DS against MS
3. MS+AS against MS
4. MS+DS+AS against MS+DS
5. MS+DS+AS against MS+AS

By default it plots normalized QoE and raw waste rate. Pass
``--qoe-breakdown`` to plot normalized bitrate, rebuffering, and switch penalty.
The default plot also includes a ``Baseline`` entry selected by the highest
mean QoE among XLINK baselines by default. Both its QoE and waste rate come
from that same baseline method. If no matching baseline data is available,
the remaining ablation methods are still printed and plotted.
Pass ``--repeat N`` or ``--repeat 1,2`` to pool selected repeats, including
baseline and MS+AS inputs.
Without this option, all repeats are pooled.
Both PNG and PDF are always written.
Equal remains in the statistics but is hidden from plots, legends, and printed summaries.
MS+AS is also hidden by default; pass ``--show-ms-as`` to display it.
"""

from __future__ import annotations

import argparse
import glob
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Mapping, Sequence, Tuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.offsetbox import (
    AnchoredOffsetbox,
    DrawingArea,
    HPacker,
    TextArea,
    VPacker,
)
from matplotlib.patches import Rectangle

try:
    from plot_config import (
        AXIS_LABEL_FONTSIZE,
        FIGURE_SIZES,
        apply_fixed_layout,
        HATCH_LINEWIDTH,
        LEGEND_FONTSIZE,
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
        XTICK_FONTSIZE,
        YTICK_FONTSIZE,
        apply_plot_style,
        bar_style,
        enable_quiet_mode,
    )

try:
    from scipy import stats as scipy_stats
except Exception:  # pragma: no cover - scipy is optional for plotting.
    scipy_stats = None

try:
    from qoe_breakdown import (
        apply_video_range as apply_detail_video_range,
        parse_video_range,
    )
except ImportError:
    from .qoe_breakdown import (
        apply_video_range as apply_detail_video_range,
        parse_video_range,
    )


MS_AS_METHOD = "MS+AS"


class NoMatchingResults(ValueError):
    """No usable observations exist for the requested input or filters."""


BASELINE_LABEL = "Baseline"
METHOD_ORDER = ["Equal", "MS", "MS+DS", MS_AS_METHOD, "MS+DS+AS"]
# Retain Equal's historical identity; it is not a label alias for RU.
ALL_METHOD_ORDER = ["RU", *METHOD_ORDER]
DEFAULT_BASELINE_INPUT = (
    (Path(__file__).resolve().parents[2] / "result")
    / "overall_performance"
)

METHOD_ALIASES = {
    "SS": "MS",
    "SS+DS": "MS+DS",
    "SS+AS": MS_AS_METHOD,
    "SS+DS+AS": "MS+DS+AS",
}

METRIC_SPECS = [
    ("qoe", "QoE", False, False),
    ("avg_bitrate", "Bitrate", False, False),
    ("rebuffering_time", "Rebuffering", False, True),
    ("switch_pen", "Switch", False, True),
    ("waste_rate", "Waste Rate", True, True),
]

DEFAULT_PLOT_METRICS = ["qoe", "waste_rate"]
BREAKDOWN_PLOT_METRICS = ["avg_bitrate", "rebuffering_time", "switch_pen"]

METHOD_STYLES = {
    method: bar_style(method)
    for method in (BASELINE_LABEL, *ALL_METHOD_ORDER)
}

EPS = 1e-12
FIGURE_WIDTH, FIGURE_HEIGHT = FIGURE_SIZES["narrow_bar"]
LEGEND_HANDLE_WIDTH = 18
LEGEND_HANDLE_HEIGHT = 15
Y_HEADROOM = 0.15
apply_plot_style()


@dataclass(frozen=True)
class MetricStats:
    mean: float
    low: float
    high: float
    n: int


@dataclass(frozen=True)
class SelectedBaseline:
    method: str
    stats: MetricStats
    values: np.ndarray


def normalize_result_columns(frame: pd.DataFrame) -> pd.DataFrame:
    aliases = {
        "avg_qoe": "qoe",
        "avg_waste_rate": "waste_rate",
    }
    renames = {
        old: new
        for old, new in aliases.items()
        if old in frame.columns and new not in frame.columns
    }
    return frame.rename(columns=renames)


def discover_result_sources(inputs: Sequence[str]) -> Tuple[List[Path], List[Path]]:
    result_dirs = set()
    merged_files = set()
    split_names = {"qoe.csv", "waste_rate.csv"}

    for pattern in inputs:
        matches = [Path(path) for path in glob.glob(pattern, recursive=True)]
        literal = Path(pattern)
        if not matches and literal.exists():
            matches = [literal]

        for match in matches:
            path = match.resolve()
            if path.is_dir():
                if any((path / name).is_file() for name in split_names):
                    result_dirs.add(path)
                    continue
                for name in split_names:
                    result_dirs.update(
                        table.parent.resolve()
                        for table in path.rglob(name)
                        if table.is_file()
                    )
            elif path.is_file():
                if path.name in split_names:
                    result_dirs.add(path.parent)
                elif path.suffix.lower() == ".csv":
                    merged_files.add(path)

    return sorted(result_dirs), sorted(merged_files)


def load_split_result_directory(path: Path) -> pd.DataFrame:
    tables: List[pd.DataFrame] = []
    for filename in ("qoe.csv", "waste_rate.csv"):
        table_path = path / filename
        if not table_path.is_file():
            continue
        frame = normalize_result_columns(pd.read_csv(table_path))
        if "details" in frame.columns:
            frame = frame.rename(
                columns={"details": f"{table_path.stem}_details"}
            )
        tables.append(frame)

    if not tables:
        raise ValueError(f"{path} contains no qoe.csv or waste_rate.csv")
    if len(tables) == 1:
        return tables[0]

    merged = tables[0]
    for table in tables[1:]:
        merge_keys = [
            column
            for column in merged.columns
            if column in table.columns
        ]
        if "test_name" not in merge_keys or "group" not in merge_keys:
            raise ValueError(
                f"{path} split tables do not share test_name and group"
            )
        try:
            merged = merged.merge(
                table,
                on=merge_keys,
                how="outer",
                validate="one_to_one",
            )
        except pd.errors.MergeError as exc:
            raise ValueError(
                f"{path} has duplicate rows for merge keys {merge_keys}"
            ) from exc
    return merged


def load_results(inputs: Sequence[str]) -> pd.DataFrame:
    result_dirs, merged_files = discover_result_sources(inputs)
    frames = [
        load_split_result_directory(path)
        for path in result_dirs
    ]
    for path in merged_files:
        frame = normalize_result_columns(pd.read_csv(path))
        if "details" in frame.columns and "qoe_details" not in frame.columns:
            frame = frame.rename(columns={"details": "qoe_details"})
        frames.append(frame)
    if not frames:
        joined = ", ".join(inputs)
        raise NoMatchingResults(f"no result tables found under: {joined}")
    return pd.concat(frames, ignore_index=True, sort=False)


def filter_max_group(
    frame: pd.DataFrame,
    max_group: int | None,
) -> pd.DataFrame:
    if max_group is None:
        return frame
    if "group" not in frame.columns:
        raise KeyError("input data must contain group for --max-group")
    groups = pd.to_numeric(frame["group"], errors="coerce")
    return frame[groups <= max_group].copy()


def parse_repeat(value: str) -> int | Tuple[int, ...]:
    try:
        repeats = tuple(sorted({int(item.strip()) for item in value.split(",")}))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "--repeat must contain positive integers, e.g. 1 or 1,2"
        ) from exc
    if not repeats or any(item < 1 for item in repeats):
        raise argparse.ArgumentTypeError("--repeat must contain positive integers")
    return repeats[0] if len(repeats) == 1 else repeats


def repeat_label(repeat: int | Sequence[int] | None) -> str:
    if repeat is None:
        return "all"
    return str(repeat) if isinstance(repeat, int) else ",".join(map(str, repeat))


def filter_repeat(frame: pd.DataFrame, repeat: int | Sequence[int] | None) -> pd.DataFrame:
    if repeat is None:
        return frame
    requested = [repeat] if isinstance(repeat, int) else list(repeat)
    if not requested or any(item < 1 for item in requested):
        raise ValueError("--repeat must contain positive integers")
    if "repeat" not in frame.columns:
        raise KeyError("input data must contain repeat for --repeat")
    repeats = pd.to_numeric(frame["repeat"], errors="coerce")
    selected = frame[repeats.isin(requested)].copy()
    if selected.empty:
        raise NoMatchingResults(f"input data contains no rows for repeat {repeat_label(repeat)}")
    return selected


def apply_video_range(
    frame: pd.DataFrame,
    video_range: Tuple[int, int | None] | None,
    require_waste_details: bool,
) -> pd.DataFrame:
    if (
        video_range is not None
        and require_waste_details
        and "waste_rate_details" not in frame.columns
    ):
        raise KeyError("--video-range requires waste_rate_details")
    return apply_detail_video_range(frame, video_range)


def output_paths(output: str) -> Tuple[Path, Path]:
    path = Path(output)
    if path.suffix.lower() in {".png", ".pdf"}:
        path = path.with_suffix("")
    png_path = path.with_suffix(".png")
    pdf_path = path.with_suffix(".pdf")
    png_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    return png_path, pdf_path


def canonical_method(value: object) -> str:
    name = str(value)
    return METHOD_ALIASES.get(name, name)


def normalize_method_names(df: pd.DataFrame) -> pd.DataFrame:
    if "test_name" not in df.columns:
        raise KeyError("input data must contain test_name")
    out = df.copy()
    out["test_name"] = out["test_name"].map(canonical_method)
    return out


def load_selected_results(
    inputs: Sequence[str],
    ms_as_inputs: Sequence[str] | None,
    max_group: int | None,
    repeat: int | Sequence[int] | None = None,
) -> pd.DataFrame:
    main = normalize_method_names(load_results(inputs))
    main = filter_repeat(main, repeat)
    main = filter_max_group(main, max_group)
    main = main[main["test_name"].isin(ALL_METHOD_ORDER)].copy()

    if ms_as_inputs:
        ms_as = normalize_method_names(load_results(ms_as_inputs))
        ms_as = filter_repeat(ms_as, repeat)
        ms_as = filter_max_group(ms_as, max_group)
        ms_as = ms_as[ms_as["test_name"] == MS_AS_METHOD].copy()
        if ms_as.empty:
            raise ValueError(
                f"MS+AS input has no rows for test_name={MS_AS_METHOD!r}"
            )
        main = main[main["test_name"] != MS_AS_METHOD]
        main = pd.concat([main, ms_as], ignore_index=True, sort=False)

    if main.empty:
        raise ValueError(
            "no RU, Equal, MS, MS+DS, MS+AS, or MS+DS+AS rows were found"
        )
    return main


def finite_values(df: pd.DataFrame, column: str, clamp01: bool) -> np.ndarray:
    if column not in df.columns:
        return np.asarray([], dtype=float)
    values = pd.to_numeric(df[column], errors="coerce").to_numpy(dtype=float)
    values = values[np.isfinite(values)]
    if clamp01:
        values = np.clip(values, 0.0, 1.0)
    return values


def mean_ci95(values: np.ndarray) -> MetricStats:
    values = values[np.isfinite(values)]
    n = int(values.size)
    if n == 0:
        return MetricStats(math.nan, math.nan, math.nan, 0)

    mean = float(values.mean())
    if n == 1:
        return MetricStats(mean, mean, mean, n)

    sem = float(values.std(ddof=1) / math.sqrt(n))
    if scipy_stats is not None:
        critical = float(scipy_stats.t.ppf(0.975, n - 1))
    else:
        critical = 1.96
    half = critical * sem
    return MetricStats(mean, mean - half, mean + half, n)


def collect_statistics(
    df: pd.DataFrame,
    methods: Sequence[str],
) -> Tuple[Dict[str, Dict[str, MetricStats]], Dict[str, float]]:
    stats: Dict[str, Dict[str, MetricStats]] = {}
    normalizers: Dict[str, float] = {}

    for column, _display, clamp01, _lower_is_better in METRIC_SPECS:
        all_values = finite_values(df, column, clamp01)
        if all_values.size == 0:
            continue
        p95 = float(np.percentile(np.abs(all_values), 95))
        normalizers[column] = p95 if p95 > EPS else 1.0
        stats[column] = {
            method: mean_ci95(
                finite_values(df[df["test_name"] == method], column, clamp01)
            )
            for method in methods
        }
    return stats, normalizers


def is_baseline_candidate(method: str, scheduler: str = "XLINK") -> bool:
    lowered = method.lower()
    suffixes = {
        "XLINK": {"xlink", "x"},
        "Chorus": {"chorus", "c"},
        "MinRTT": {"minrtt", "m"},
    }
    return (
        method not in ALL_METHOD_ORDER
        and lowered != BASELINE_LABEL.lower()
        and not lowered.startswith("amphi")
        and (scheduler == "all" or lowered.rsplit("-", 1)[-1] in suffixes[scheduler])
    )


def select_baseline_metrics(
    inputs: Sequence[str],
    max_group: int | None,
    video_range: Tuple[int, int | None] | None,
    scheduler: str = "XLINK",
    repeat: int | Sequence[int] | None = None,
) -> Dict[str, SelectedBaseline]:
    baseline_df = normalize_method_names(load_results(inputs))
    if repeat is not None and "repeat" not in baseline_df.columns:
        raise NoMatchingResults("baseline input has no repeat column for --repeat")
    baseline_df = filter_repeat(baseline_df, repeat)
    baseline_df = filter_max_group(baseline_df, max_group)
    baseline_df = apply_video_range(
        baseline_df,
        video_range,
        require_waste_details=True,
    )
    baseline_df = baseline_df[
        baseline_df["test_name"].map(lambda method: is_baseline_candidate(method, scheduler))
    ].copy()
    if baseline_df.empty:
        raise NoMatchingResults(f"baseline input contains no baseline methods for scheduler {scheduler}")

    qoe_candidates: List[SelectedBaseline] = []
    for method in sorted(baseline_df["test_name"].unique()):
        values = finite_values(
            baseline_df[baseline_df["test_name"] == method],
            "qoe",
            False,
        )
        item = mean_ci95(values)
        if item.n > 0 and np.isfinite(item.mean):
            qoe_candidates.append(SelectedBaseline(method, item, values))
    if not qoe_candidates:
        raise NoMatchingResults("baseline input contains no finite values for qoe")

    qoe_candidates.sort(key=lambda item: (-item.stats.mean, item.method))
    best_method = qoe_candidates[0].method
    selected: Dict[str, SelectedBaseline] = {}
    for column, _display, clamp01, _lower_is_better in METRIC_SPECS:
        values = finite_values(
            baseline_df[baseline_df["test_name"] == best_method],
            column,
            clamp01,
        )
        item = mean_ci95(values)
        if item.n <= 0 or not np.isfinite(item.mean):
            if column not in DEFAULT_PLOT_METRICS:
                continue
            raise NoMatchingResults(
                f"best-QoE baseline {best_method!r} has no finite {column} values"
            )
        selected[column] = SelectedBaseline(best_method, item, values)
    return selected


def add_selected_baseline(
    df: pd.DataFrame,
    stats: Dict[str, Dict[str, MetricStats]],
    normalizers: Dict[str, float],
    selected: Mapping[str, SelectedBaseline],
) -> None:
    clamp_by_column = {
        column: clamp01 for column, _display, clamp01, _lower in METRIC_SPECS
    }
    for column, baseline in selected.items():
        stats.setdefault(column, {})[BASELINE_LABEL] = baseline.stats
        values = np.concatenate([
            finite_values(df, column, clamp_by_column[column]),
            baseline.values,
        ])
        p95 = float(np.percentile(np.abs(values), 95))
        normalizers[column] = p95 if p95 > EPS else 1.0


def format_metric_cell(item: MetricStats) -> str:
    if item.n <= 0 or not all(
        np.isfinite(value) for value in (item.mean, item.low, item.high)
    ):
        return "-"
    half = max(0.0, (item.high - item.low) / 2.0)
    return f"{item.mean:.3f} ± {half:.3f}"


def print_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    left_columns: int = 1,
) -> None:
    widths = [
        max(len(str(row[index])) for row in [headers, *rows])
        for index in range(len(headers))
    ]

    def format_row(row: Sequence[str]) -> str:
        cells = []
        for index, value in enumerate(row):
            text = str(value)
            if index < left_columns:
                cells.append(text.ljust(widths[index]))
            else:
                cells.append(text.rjust(widths[index]))
        return "  ".join(cells)

    print(format_row(headers))
    print(format_row(["-" * width for width in widths]))
    for row in rows:
        print(format_row(row))


def print_raw_summary(
    df: pd.DataFrame,
    methods: Sequence[str],
    stats: Mapping[str, Mapping[str, MetricStats]],
) -> None:
    metrics = [spec for spec in METRIC_SPECS if spec[0] in stats]
    headers = [
        "test_name",
        "n",
        *[f"{display}(mean ± 95%CI)" for _column, display, _clamp, _lower in metrics],
    ]
    rows: List[List[str]] = []
    missing = MetricStats(math.nan, math.nan, math.nan, 0)
    for method in methods:
        counts = [
            stats[column].get(method, missing).n
            for column, *_rest in metrics
        ]
        rows.append([
            method,
            str(max(counts) if counts else 0),
            *[
                format_metric_cell(stats[column].get(method, missing))
                for column, *_rest in metrics
            ],
        ])

    print(f"[deep_dive_ablation] rows={len(df)} methods={', '.join(methods)}")
    print("[deep_dive_ablation] raw metric means")
    print_table(headers, rows)


def print_baseline_selection(
    selected: Mapping[str, SelectedBaseline],
) -> None:
    display_by_column = {
        column: display for column, display, *_rest in METRIC_SPECS
    }
    rows = [
        [
            display_by_column[column],
            selected[column].method,
            format_metric_cell(selected[column].stats),
        ]
        for column in DEFAULT_PLOT_METRICS
    ]
    print("[deep_dive_ablation] selected baseline metrics")
    print_table(
        ["Metric", "Selected baseline", "mean ± 95%CI"],
        rows,
        left_columns=2,
    )


def symmetric_qoe_improvement(a: float, b: float) -> float:
    denominator = abs(a) + abs(b)
    if not (np.isfinite(a) and np.isfinite(b)) or denominator < EPS:
        return math.nan
    return 200.0 * (a - b) / denominator


def baseline_relative_improvement(
    a: float,
    b: float,
    lower_is_better: bool,
) -> float:
    if not (np.isfinite(a) and np.isfinite(b)) or abs(b) < EPS:
        return math.nan
    if lower_is_better:
        return 100.0 * (b - a) / abs(b)
    return 100.0 * (a - b) / abs(b)


def print_ablation_comparisons(
    methods: Sequence[str],
    stats: Mapping[str, Mapping[str, MetricStats]],
) -> None:
    available = set(methods)
    pairs = [
        ("RU", BASELINE_LABEL),
        ("MS", "RU"),
        ("Equal", BASELINE_LABEL),
        ("MS", "Equal"),
        ("MS+DS", "MS"),
        (MS_AS_METHOD, "MS"),
        ("MS+DS+AS", "MS+DS"),
        ("MS+DS+AS", MS_AS_METHOD),
    ]
    rows: List[List[str]] = []

    for current, previous in pairs:
        if current not in available or previous not in available:
            continue
        comparison = f"{current} vs {previous}"
        for column, display, _clamp01, lower_is_better in METRIC_SPECS:
            if column not in DEFAULT_PLOT_METRICS:
                continue
            if column not in stats:
                continue
            current_item = stats[column][current]
            previous_item = stats[column][previous]
            if column == "qoe":
                improvement = symmetric_qoe_improvement(
                    current_item.mean, previous_item.mean
                )
            else:
                improvement = baseline_relative_improvement(
                    current_item.mean,
                    previous_item.mean,
                    lower_is_better,
                )
            rows.append([
                comparison,
                display,
                format_metric_cell(current_item),
                format_metric_cell(previous_item),
                "-" if not np.isfinite(improvement) else f"{improvement:+.2f}%",
            ])

    if not rows:
        print("[deep_dive_ablation] no complete ablation comparison pair found")
        return

    print("[deep_dive_ablation] raw-mean ablation improvements")
    print("QoE uses symmetric improvement; positive values mean the current stage is better.")
    print_table(
        [
            "Comparison",
            "Metric",
            "Current mean ± 95%CI",
            "Previous mean ± 95%CI",
            "Improvement",
        ],
        rows,
        left_columns=2,
    )


def normalized_stats(item: MetricStats, factor: float) -> MetricStats:
    return MetricStats(
        item.mean / factor,
        item.low / factor,
        item.high / factor,
        item.n,
    )


def make_legend_item(method: str, fontsize: float = LEGEND_FONTSIZE) -> HPacker:
    color, hatch = METHOD_STYLES[method]
    handle = DrawingArea(
        LEGEND_HANDLE_WIDTH,
        LEGEND_HANDLE_HEIGHT + 2,
        0,
        0,
    )
    if hatch:
        handle.add_artist(Rectangle(
            (0, 1),
            LEGEND_HANDLE_WIDTH,
            LEGEND_HANDLE_HEIGHT,
            facecolor="white",
            edgecolor=color,
            hatch=hatch,
            linewidth=1.2,
        ))
        handle.add_artist(Rectangle(
            (0, 1),
            LEGEND_HANDLE_WIDTH,
            LEGEND_HANDLE_HEIGHT,
            facecolor="none",
            edgecolor="black",
            linewidth=1.2,
        ))
    else:
        handle.add_artist(Rectangle(
            (0, 1),
            LEGEND_HANDLE_WIDTH,
            LEGEND_HANDLE_HEIGHT,
            facecolor=color,
            edgecolor="black",
            linewidth=1.2,
        ))
    label = TextArea(method, textprops={"fontsize": fontsize})
    return HPacker(
        children=[handle, label],
        align="center",
        pad=0,
        sep=3,
    )


class EqualWidthLegendRows(VPacker):
    """Distribute each row across the widest row, measured at render time."""

    def _get_bbox_and_child_offsets(self, renderer):
        rows = self.get_visible_children()
        # Re-measure natural widths for each renderer: PNG and PDF use
        # different DPI, so a width cached when creating the legend is wrong.
        for row in rows:
            row.set_width(None)
            row.mode = "fixed"
        self.set_width(max((row.get_bbox(renderer).width for row in rows), default=0))
        for row in rows:
            row.mode = "expand"
        return super()._get_bbox_and_child_offsets(renderer)


def add_compact_legend(ax: plt.Axes, methods: Sequence[str]) -> None:
    # Six entries retain the two-row legend on the existing 5-inch canvas.
    fontsize = LEGEND_FONTSIZE - 2 if len(methods) > 5 else LEGEND_FONTSIZE
    item_gap = 3 if len(methods) > 5 else 6
    first_row_count = 3 if len(methods) >= 5 else min(2, len(methods))
    method_rows = [methods[:first_row_count], methods[first_row_count:]]
    variant = "RU" if "RU" in methods else "Equal"
    if set(methods) == {BASELINE_LABEL, variant, "MS", "MS+DS", MS_AS_METHOD, "MS+DS+AS"}:
        # Balance long/short labels without changing the bar ordering.
        method_rows = [
            [BASELINE_LABEL, variant, "MS+DS"],
            ["MS", MS_AS_METHOD, "MS+DS+AS"],
        ]
    elif set(methods) == {BASELINE_LABEL, *ALL_METHOD_ORDER}:
        # Mixed archives can contain both historical Equal and new RU runs.
        method_rows = [
            [BASELINE_LABEL, "RU", "Equal", "MS"],
            ["MS+DS", MS_AS_METHOD, "MS+DS+AS"],
        ]
    rows = [
        HPacker(
            children=[make_legend_item(method, fontsize) for method in row],
            align="center",
            pad=0,
            sep=item_gap,
        )
        for row in method_rows
        if row
    ]
    contents = EqualWidthLegendRows(children=rows, align="left", pad=0, sep=3)
    legend = AnchoredOffsetbox(
        loc="upper center",
        child=contents,
        bbox_to_anchor=(0.5, 0.99),
        bbox_transform=ax.transAxes,
        borderpad=0.08,
        frameon=True,
        pad=0.25,
    )
    legend.patch.set_alpha(0.7)
    legend.patch.set_edgecolor("#C8C8C8")
    ax.add_artist(legend)


def plot_ablation(
    stats: Mapping[str, Mapping[str, MetricStats]],
    normalizers: Mapping[str, float],
    methods: Sequence[str],
    metric_columns: Sequence[str],
    output: str,
    show_legend: bool,
    show_ci: bool,
) -> Tuple[Path, Path]:
    display_by_column = {column: display for column, display, *_rest in METRIC_SPECS}
    metrics = [column for column in metric_columns if column in stats]
    if not metrics:
        raise ValueError("none of the requested metrics were found")

    figure_type = "narrow_bar" if len(metrics) <= 2 else "ablation_breakdown"
    fig, ax = plt.subplots(figsize=FIGURE_SIZES[figure_type])
    group_step = 0.95 if len(metrics) <= 2 else 1.35
    centers = np.arange(len(metrics), dtype=float) * group_step
    cluster_width = 0.90 if len(metrics) <= 2 else 1.20
    slot_width = cluster_width / max(1, len(methods))
    bar_width = slot_width
    y_max = 0.0

    for metric_index, column in enumerate(metrics):
        normalize = column != "waste_rate"
        factor = normalizers[column] if normalize else 1.0
        center = centers[metric_index]
        for method_index, method in enumerate(methods):
            item = normalized_stats(stats[column][method], factor)
            if item.n <= 0 or not np.isfinite(item.mean):
                continue
            x_pos = (
                center
                - cluster_width / 2.0
                + (method_index + 0.5) * slot_width
            )
            color, hatch = METHOD_STYLES[method]
            if hatch:
                ax.bar(
                    x_pos,
                    item.mean,
                    bar_width,
                    facecolor="white",
                    edgecolor=color,
                    hatch=hatch,
                    linewidth=1.4,
                )
                ax.bar(
                    x_pos,
                    item.mean,
                    bar_width,
                    facecolor="none",
                    edgecolor="black",
                    linewidth=1.4,
                )
            else:
                ax.bar(
                    x_pos,
                    item.mean,
                    bar_width,
                    facecolor=color,
                    edgecolor="black",
                    linewidth=1.4,
                )

            item_top = (
                item.high
                if show_ci and np.isfinite(item.high)
                else item.mean
            )
            y_max = max(y_max, item_top)
            if show_ci and np.isfinite(item.low) and np.isfinite(item.high):
                ax.errorbar(
                    x_pos,
                    item.mean,
                    yerr=[
                        [max(0.0, item.mean - item.low)],
                        [max(0.0, item.high - item.mean)],
                    ],
                    fmt="none",
                    ecolor="black",
                    capsize=6,
                    linewidth=1.5,
                    capthick=1.5,
                )

    ax.set_ylim(0.0, max(0.05, y_max + Y_HEADROOM))
    left_edges = centers - cluster_width / 2.0
    right_edges = centers + cluster_width / 2.0
    ax.set_xlim(float(left_edges[0] - 0.15), float(right_edges[-1] + 0.05))
    ax.set_xticks(centers)
    ax.set_xticklabels(
        [display_by_column[column] for column in metrics],
        fontsize=XTICK_FONTSIZE,
    )
    ax.tick_params(axis="y", labelsize=YTICK_FONTSIZE)
    ax.set_ylabel("Normalized Avg.", fontsize=AXIS_LABEL_FONTSIZE)
    ax.grid(axis="y", linestyle="-", alpha=0.3, linewidth=0.8)
    ax.set_axisbelow(True)

    if show_legend:
        add_compact_legend(ax, methods)

    apply_fixed_layout(fig, figure_type)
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


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Plot the RU/Equal/MS/DS/AS Amphi ablation from current results."
    )
    parser.add_argument(
        "inputs",
        nargs="+",
        help="Ablation result directories, merged CSVs, or glob patterns.",
    )
    parser.add_argument(
        "--ms-as-input",
        "--ss-as-input",
        dest="ms_as_input",
        nargs="+",
        default=None,
        help="Result input containing MS+AS; replaces any MS+AS rows in inputs.",
    )
    parser.add_argument(
        "--show-ms-as",
        action="store_true",
        help="Include MS+AS in plots, legends, and terminal summaries (default: hidden).",
    )
    parser.add_argument(
        "--baseline-input",
        nargs="+",
        default=[str(DEFAULT_BASELINE_INPUT)],
        help=(
            "Baseline result inputs used to select the highest-QoE method "
            "for both metrics in the default plot "
            f"(default: {DEFAULT_BASELINE_INPUT})."
        ),
    )
    parser.add_argument(
        "--baseline-scheduler",
        choices=("XLINK", "Chorus", "MinRTT", "all"),
        default="XLINK",
        help="restrict best-QoE baseline selection to this scheduler (default: %(default)s)",
    )
    parser.add_argument(
        "-o",
        "--out",
        default="deep_dive_ablation",
        help="Output basename or .png/.pdf path; both formats are written.",
    )
    parser.add_argument(
        "--qoe-breakdown",
        action="store_true",
        help="Plot normalized Bitrate/Rebuffering/Switch instead of QoE/Waste Rate.",
    )
    parser.add_argument("--max-group", type=int, default=None)
    parser.add_argument(
        "--repeat",
        type=parse_repeat,
        default=None,
        metavar="N[,N...]",
        help="pool selected repeats for all ablation and baseline inputs, e.g. 1,2 (default: all repeats)",
    )
    parser.add_argument(
        "--video-range",
        type=parse_video_range,
        default=None,
        metavar="START-END",
        help=(
            "Only aggregate zero-based per-video details in this inclusive "
            "range, e.g. 0-9, 3-, or 5."
        ),
    )
    parser.add_argument("--no-ci", action="store_true", help="Do not draw error bars.")
    parser.add_argument("--no-legend", action="store_true")
    parser.add_argument("--quiet", action="store_true", help="Suppress terminal tables.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    enable_quiet_mode(args.quiet)
    df = load_selected_results(
        args.inputs,
        args.ms_as_input,
        args.max_group,
        args.repeat,
    )
    df = apply_video_range(
        df,
        args.video_range,
        require_waste_details=not args.qoe_breakdown,
    )
    methods = [
        method for method in ALL_METHOD_ORDER
        if bool((df["test_name"] == method).any())
    ]
    stats, normalizers = collect_statistics(df, methods)
    plot_methods = methods
    selected_baselines: Dict[str, SelectedBaseline] | None = None
    if not args.qoe_breakdown:
        try:
            selected_baselines = select_baseline_metrics(
                args.baseline_input,
                args.max_group,
                args.video_range,
                args.baseline_scheduler,
                args.repeat,
            )
        except NoMatchingResults as exc:
            if not args.quiet:
                print(f"[deep_dive_ablation] skipping baseline: {exc}")
        else:
            add_selected_baseline(df, stats, normalizers, selected_baselines)
            plot_methods = [BASELINE_LABEL, *methods]

    plot_methods = [
        method for method in plot_methods
        if method != "Equal" and (args.show_ms_as or method != MS_AS_METHOD)
    ]
    if not args.quiet:
        print(f"[deep_dive_ablation] repeat: {repeat_label(args.repeat)}")
        if selected_baselines is not None:
            print_baseline_selection(selected_baselines)
        print_raw_summary(df[df["test_name"].isin(plot_methods)], plot_methods, stats)
        print_ablation_comparisons(plot_methods, stats)

    metric_columns = (
        BREAKDOWN_PLOT_METRICS
        if args.qoe_breakdown
        else DEFAULT_PLOT_METRICS
    )
    png_path, pdf_path = plot_ablation(
        stats,
        normalizers,
        plot_methods,
        metric_columns,
        args.out,
        show_legend=not args.no_legend,
        show_ci=not args.no_ci,
    )
    print(f"[deep_dive_ablation] wrote {png_path}")
    print(f"[deep_dive_ablation] wrote {pdf_path}")


if __name__ == "__main__":
    main()
