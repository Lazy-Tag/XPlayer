#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
# -*- coding: utf-8 -*-

"""Compare per-video and all-video prior QoE/waste performance.

Accept one current cold-start stats directory containing both prior variants,
or a legacy result root with separate overall and cold-start directories.

The standalone plot follows the real-world scatter style. Modes are paired by
preload scheme after selecting the same transport scheduler. Per-video Prior
uses hollow markers without CI bars; Global Prior uses solid CI bars and filled
markers. The two conditions are not connected by lines. Confidence intervals
for both conditions are always printed; ``--no-ci`` hides Global Prior CI bars.
"""

from __future__ import annotations

import argparse
import math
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
from scipy import stats as sp_stats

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
        reserve_lower_right_space,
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
        reserve_lower_right_space,
        scatter_style,
    )


EXP_ROOT = Path(__file__).resolve().parents[2] / "result"
DEFAULT_RESULT_ROOT = EXP_ROOT
DEFAULT_PRELOADS = ("Dashlet", "DeLoad", "Gamora", "Amphi")

SCATTER_AXIS_LABEL_FONTSIZE = AXIS_LABEL_FONTSIZE
SCATTER_AXIS_TICK_FONTSIZE = XTICK_FONTSIZE
SCATTER_LEGEND_FONTSIZE = LEGEND_FONTSIZE
SCATTER_FIGSIZE = FIGURE_SIZES["scatter"]
SOLID_MARKER_SIZE = 18.0
SOLID_MARKER_EDGE_WIDTH = 5.5

STYLE_SCATTER = {
    name: scatter_style(name)
    for name in DEFAULT_PRELOADS
}

CONDITIONS = (
    ("per_video", (0, (3, 2)), False),
    ("all_video", "-", True),
)

RESULT_KEY_COLUMNS = (
    "test_name", "group", "scene", "resource", "horizon",
    "avg_smdp_cost_ms", "loss_rate", "link_buf", "recv_win", "I",
    "lambda", "K", "smdp_k", "amphi_min_play_prob", "cold_start",
    "user_ops", "cca", "repeat",
)


def normalize_cold_start(values: pd.Series) -> pd.Series:
    labels = values.astype(str).str.strip().str.lower().replace({
        "1": "all_video", "1.0": "all_video", "true": "all_video",
        "0": "per_video", "0.0": "per_video", "false": "per_video",
    })
    invalid = sorted(set(labels) - {"all_video", "per_video"})
    if invalid:
        raise ValueError(f"unsupported cold_start values: {invalid}")
    return labels


@dataclass(frozen=True)
class Point:
    preload: str
    condition: str
    mode: str
    n: int
    waste: float
    qoe: float
    waste_ci: float
    qoe_ci: float


def configure_scatter_style() -> None:
    apply_plot_style()


def ci_halfwidth_mean_t(values: np.ndarray, alpha: float) -> float:
    finite = np.asarray(values, dtype=np.float64)
    finite = finite[np.isfinite(finite)]
    n = int(finite.size)
    if n <= 1:
        return 0.0
    sem = float(np.std(finite, ddof=1)) / np.sqrt(n)
    critical = float(sp_stats.t.ppf(1.0 - alpha / 2.0, n - 1))
    return critical * sem


def nice_step(raw: float) -> float:
    if not np.isfinite(raw) or raw <= 0:
        return 1.0
    magnitude = 10.0 ** math.floor(math.log10(raw))
    fraction = raw / magnitude
    if fraction <= 1.0:
        rounded = 1.0
    elif fraction <= 2.0:
        rounded = 2.0
    elif fraction <= 2.5:
        rounded = 2.5
    elif fraction <= 5.0:
        rounded = 5.0
    else:
        rounded = 10.0
    return rounded * magnitude


def decimals_for_step(step: float, max_decimals: int = 6) -> int:
    if not np.isfinite(step) or step <= 0:
        return 0
    for decimals in range(max_decimals + 1):
        scaled = step * (10 ** decimals)
        if abs(scaled - round(scaled)) < 1e-9:
            return decimals
    return max_decimals


def format_tick(value: float, decimals: int) -> str:
    text = f"{value:.{decimals}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def print_aligned_table(headers: List[str], rows: List[List[str]]) -> None:
    widths = [
        max(len(str(row[index])) for row in [headers] + rows)
        for index in range(len(headers))
    ]

    def format_row(row: List[str]) -> str:
        cells = []
        for index, value in enumerate(row):
            text = str(value)
            cells.append(
                text.ljust(widths[index])
                if index < 2 else text.rjust(widths[index])
            )
        return "  ".join(cells)

    print(format_row(headers))
    print(format_row(["-" * width for width in widths]))
    for row in rows:
        print(format_row(row))


def split_output_paths(output: str) -> Tuple[Path, Path]:
    path = Path(output)
    base = path.with_suffix("") if path.suffix.lower() in {".png", ".pdf"} else path
    return base.with_suffix(".png"), base.with_suffix(".pdf")


def add_better_arrow(ax: plt.Axes) -> None:
    add_shared_better_arrow(ax, "qoe_waste")


def load_metrics(result_dir: Path) -> pd.DataFrame:
    qoe_path = result_dir / "qoe.csv"
    waste_path = result_dir / "waste_rate.csv"
    for path in (qoe_path, waste_path):
        if not path.is_file():
            raise FileNotFoundError(f"missing result table: {path}")

    qoe = pd.read_csv(qoe_path)
    waste = pd.read_csv(waste_path)
    qoe_col = "avg_qoe" if "avg_qoe" in qoe.columns else "qoe"
    waste_col = (
        "avg_waste_rate" if "avg_waste_rate" in waste.columns
        else "waste_rate"
    )
    required_qoe = {"test_name", "group", qoe_col}
    required_waste = {"test_name", "group", waste_col}
    if missing := required_qoe - set(qoe.columns):
        raise KeyError(f"{qoe_path} missing columns: {sorted(missing)}")
    if missing := required_waste - set(waste.columns):
        raise KeyError(f"{waste_path} missing columns: {sorted(missing)}")

    if "cold_start" in qoe.columns or "cold_start" in waste.columns:
        for frame, path in ((qoe, qoe_path), (waste, waste_path)):
            if "cold_start" not in frame:
                raise KeyError(f"{path} missing cold_start column")
            frame["cold_start"] = normalize_cold_start(frame["cold_start"])
    keys = [column for column in RESULT_KEY_COLUMNS
            if column in qoe.columns and column in waste.columns]
    if qoe.duplicated(keys).any():
        raise ValueError(f"duplicate QoE keys in {qoe_path}: {keys}")
    if waste.duplicated(keys).any():
        raise ValueError(f"duplicate waste-rate keys in {waste_path}: {keys}")

    merged = qoe[keys + [qoe_col]].merge(
        waste[keys + [waste_col]],
        on=keys,
        how="inner",
        validate="one_to_one",
    )
    if merged.empty:
        raise ValueError(f"no matching QoE/waste rows under {result_dir}")
    return merged.rename(columns={qoe_col: "qoe", waste_col: "waste_rate"})


def load_conditions(
    result_root: Path,
    overall_dir: Path | None = None,
    cold_start_dir: Path | None = None,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    if cold_start_dir is None:
        cold_start_dir = (
            result_root if (result_root / "qoe.csv").is_file()
            else result_root / "sensitivity_analyze" / "cold_start"
        )
    cold = load_metrics(cold_start_dir)
    if "cold_start" in cold:
        per_video = cold[cold["cold_start"] == "per_video"].copy()
        all_video = cold[cold["cold_start"] == "all_video"].copy()
    else:
        # Historical cold-start-only tables predate the condition column.
        per_video = cold.iloc[:0].copy()
        all_video = cold
    if all_video.empty:
        raise ValueError(f"no all_video rows under {cold_start_dir}")
    if overall_dir is not None or per_video.empty:
        per_video_dir = overall_dir or result_root / "overall_performance"
        if not (per_video_dir / "qoe.csv").is_file():
            raise ValueError(
                "no per_video rows in the cold-start results; "
                "provide legacy per-video results with --overall-dir"
            )
        per_video = load_metrics(per_video_dir)
        if "cold_start" in per_video:
            per_video = per_video[per_video["cold_start"] == "per_video"].copy()
        if per_video.empty:
            raise ValueError(f"no per_video rows under {per_video_dir}")
    return per_video, all_video


def filter_max_group(df: pd.DataFrame, max_group: int | None) -> pd.DataFrame:
    if max_group is None:
        return df
    groups = pd.to_numeric(df["group"], errors="coerce")
    filtered = df[groups <= max_group].copy()
    if filtered.empty:
        raise ValueError(f"no rows found with group <= {max_group}")
    return filtered


def preload_name(test_name: str) -> str | None:
    prefix = str(test_name).strip().split("-", 1)[0].lower()
    return {
        "da": "Dashlet",
        "dashlet": "Dashlet",
        "de": "DeLoad",
        "deload": "DeLoad",
        "ga": "Gamora",
        "gamora": "Gamora",
        "amphi": "Amphi",
    }.get(prefix)


def scheduler_name(test_name: str) -> str | None:
    name = str(test_name).strip()
    suffix = name.rsplit("-", 1)[-1].lower()
    return {
        "m": "MinRTT",
        "minrtt": "MinRTT",
        "x": "XLINK",
        "xlink": "XLINK",
        "c": "Chorus",
        "chorus": "Chorus",
    }.get(suffix)


def select_mode(
    df: pd.DataFrame,
    preload: str,
    scheduler: str,
    preferred_mode: str | None = None,
) -> str:
    names = sorted({
        str(name)
        for name in df["test_name"].dropna().astype(str)
        if preload_name(name) == preload
    })
    if not names:
        raise ValueError(f"no {preload} rows found")
    if preferred_mode in names:
        return str(preferred_mode)

    canonical = preload if preload == "Amphi" else f"{preload}-{scheduler}"
    if canonical in names:
        return canonical

    if preload == "Amphi":
        exact = [name for name in names if name.lower() in {"amphi", "amphi-s"}]
        if len(exact) == 1:
            return exact[0]
    else:
        matching = [name for name in names if scheduler_name(name) == scheduler]
        if len(matching) == 1:
            return matching[0]

    if len(names) == 1:
        return names[0]
    raise ValueError(
        f"ambiguous {preload} modes for scheduler {scheduler}: {names}"
    )


def summarize(
    df: pd.DataFrame,
    preload: str,
    condition: str,
    mode: str,
    ci_level: float,
) -> Point:
    selected = df[df["test_name"].astype(str) == mode]
    waste = pd.to_numeric(selected["waste_rate"], errors="coerce").to_numpy(float)
    qoe = pd.to_numeric(selected["qoe"], errors="coerce").to_numpy(float)
    valid = np.isfinite(waste) & np.isfinite(qoe)
    waste = waste[valid]
    qoe = qoe[valid]
    if waste.size == 0:
        raise ValueError(f"no valid samples for {condition} {mode}")

    alpha = 1.0 - ci_level
    return Point(
        preload=preload,
        condition=condition,
        mode=mode,
        n=int(waste.size),
        waste=float(np.mean(waste)),
        qoe=float(np.mean(qoe)),
        waste_ci=ci_halfwidth_mean_t(waste, alpha),
        qoe_ci=ci_halfwidth_mean_t(qoe, alpha),
    )


def build_points(
    overall: pd.DataFrame,
    cold_start: pd.DataFrame,
    preloads: Sequence[str],
    scheduler: str,
    ci_level: float,
) -> Tuple[Dict[str, Dict[str, Point]], List[List[str]]]:
    points: Dict[str, Dict[str, Point]] = {}
    matching_rows: List[List[str]] = []
    for preload in preloads:
        cold_mode = select_mode(cold_start, preload, scheduler)
        overall_mode = select_mode(
            overall,
            preload,
            scheduler,
            preferred_mode=cold_mode,
        )
        points[preload] = {
            "per_video": summarize(
                overall, preload, "per_video", overall_mode, ci_level
            ),
            "all_video": summarize(
                cold_start, preload, "all_video", cold_mode, ci_level
            ),
        }
        matching_rows.append([preload, overall_mode, cold_mode])
    return points, matching_rows


def draw_point(
    ax: plt.Axes,
    point: Point,
    color: str,
    marker: str,
    show_ci: bool,
    alpha: float,
) -> None:
    show_ci = show_ci and point.condition == "all_video"
    linestyle = next(
        style for name, style, _filled in CONDITIONS
        if name == point.condition
    )
    filled = next(
        filled for name, _style, filled in CONDITIONS
        if name == point.condition
    )
    marker_size = SOLID_MARKER_SIZE if filled else SCATTER_MARKER_SIZE
    marker_edge_width = (
        SOLID_MARKER_EDGE_WIDTH if filled else SCATTER_MARKER_EDGE_WIDTH
    )
    container = ax.errorbar(
        point.waste,
        point.qoe,
        xerr=None if not show_ci else point.waste_ci,
        yerr=None if not show_ci else point.qoe_ci,
        fmt=marker,
        linestyle="none",
        markersize=marker_size,
        markerfacecolor=color if filled else "white",
        markeredgecolor=color,
        markeredgewidth=marker_edge_width,
        color=color,
        ecolor=color,
        elinewidth=SCATTER_ERRORBAR_WIDTH,
        capsize=SCATTER_CAPSIZE,
        capthick=SCATTER_ERRORBAR_WIDTH,
        alpha=alpha,
        zorder=3 if filled else 4,
    )
    for cap in container.lines[1]:
        cap.set_linestyle(linestyle)
    for barline in container.lines[2]:
        barline.set_linestyle(linestyle)


def plot_pairs(
    points: Dict[str, Dict[str, Point]],
    preloads: Sequence[str],
    output: str,
    show_ci: bool,
    legend_inside: bool,
    legend_loc: str | None,
    legend_bbox_x: float,
    legend_bbox_y: float,
    dpi: int,
    x_nticks: int,
    overall_alpha: float,
) -> Tuple[Path, Path]:
    configure_scatter_style()
    fig, ax = plt.subplots(figsize=SCATTER_FIGSIZE)

    for preload in preloads:
        overall = points[preload]["per_video"]
        cold_start = points[preload]["all_video"]
        plot_style = STYLE_SCATTER.get(
            preload, {"marker": "o", "color": "C0"}
        )
        color = plot_style["color"]
        marker = plot_style["marker"]
        draw_point(
            ax, overall, color, marker, show_ci, overall_alpha
        )
        draw_point(
            ax, cold_start, color, marker, show_ci, 1.0
        )

    plotted_points = [
        points[preload][condition]
        for preload in preloads
        for condition, _linestyle, _filled in CONDITIONS
    ]
    def ci_scale(point: Point) -> float:
        # Hidden per-video CIs must not stretch the axes beyond visible data.
        return 1.0 if show_ci and point.condition == "all_video" else 0.0

    x_low = min(point.waste - ci_scale(point) * point.waste_ci
                for point in plotted_points)
    x_high = max(point.waste + ci_scale(point) * point.waste_ci
                 for point in plotted_points)
    y_low = min(point.qoe - ci_scale(point) * point.qoe_ci
                for point in plotted_points)
    y_high = max(point.qoe + ci_scale(point) * point.qoe_ci
                 for point in plotted_points)
    x_span = max(
        x_high - x_low,
        max(abs(x_low), abs(x_high), 1.0) * 0.05,
    )
    y_span = max(
        y_high - y_low,
        max(abs(y_low), abs(y_high), 1.0) * 0.05,
    )
    ax.set_xlim(
        x_low - SCATTER_PADDING * x_span,
        x_high + SCATTER_PADDING * x_span,
    )
    ax.set_ylim(
        y_low - SCATTER_PADDING * y_span,
        y_high + SCATTER_PADDING * y_span,
    )
    reserve_lower_right_space(ax)
    x0, x1 = ax.get_xlim()
    raw_step = max(x1 - x0, 1e-9) / max(
        int(x_nticks) - 1, 2
    )
    step = nice_step(raw_step)
    decimals = min(decimals_for_step(step), 3)
    ax.set_xlabel("Waste Rate", fontsize=SCATTER_AXIS_LABEL_FONTSIZE)
    ax.set_ylabel("QoE", fontsize=SCATTER_AXIS_LABEL_FONTSIZE)
    ax.grid(True, linestyle="--", linewidth=0.6, alpha=0.35, zorder=0)
    ax.yaxis.set_major_locator(mticker.MaxNLocator(6))
    ax.xaxis.set_major_locator(mticker.MultipleLocator(step))
    ax.xaxis.set_major_formatter(mticker.FuncFormatter(
        lambda value, _position: format_tick(value, decimals)
    ))
    add_better_arrow(ax)

    selected_legend_loc = legend_loc
    if selected_legend_loc is None:
        selected_legend_loc = "upper right" if legend_inside else "upper left"
    legend_color = "#555555"
    legend_handles = [
        Line2D(
            [0], [0], color=legend_color, linestyle="none", marker="o",
            markersize=10.0, markeredgewidth=1.8,
            markerfacecolor=legend_color if filled else "white",
            alpha=1.0,
        )
        for filled in (True, False)
    ]
    legend_labels = ["All-video", "Per-video"]
    legend_kwargs = {
        "ncol": 1,
        "frameon": True,
        "framealpha": 0.7,
        "facecolor": "white",
        "edgecolor": "#dddddd",
        "fontsize": SCATTER_LEGEND_FONTSIZE,
        "handlelength": 1.0,
        "handletextpad": 0.4,
        "labelspacing": 0.4,
        "borderpad": 0.3,
    }
    if legend_inside:
        inside_legend = ax.legend(
            legend_handles,
            legend_labels,
            loc=selected_legend_loc,
            borderaxespad=0.25,
            **legend_kwargs,
        )
        inside_legend.set_zorder(5)
    else:
        ax.legend(
            legend_handles,
            legend_labels,
            loc=selected_legend_loc,
            bbox_to_anchor=(legend_bbox_x, legend_bbox_y),
            borderaxespad=0.0,
            **legend_kwargs,
        )
    apply_fixed_layout(fig, "scatter")

    png_path, pdf_path = split_output_paths(output)
    png_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    save_kwargs = {} if legend_inside else {"bbox_inches": "tight"}
    fig.savefig(png_path, dpi=dpi, **save_kwargs)
    fig.savefig(pdf_path, **save_kwargs)
    plt.close(fig)
    return png_path, pdf_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Plot per_video versus all_video prior QoE/waste performance."
    )
    parser.add_argument(
        "result_root",
        nargs="?",
        type=Path,
        default=DEFAULT_RESULT_ROOT,
        help="paired cold-start stats directory, or legacy result_nsdi27 root",
    )
    parser.add_argument(
        "--overall-dir",
        type=Path,
        default=None,
        help="override per-video results (legacy default: result_root/overall_performance)",
    )
    parser.add_argument(
        "--cold-start-dir",
        type=Path,
        default=None,
        help="override paired or legacy cold-start results directory",
    )
    parser.add_argument(
        "--preloads",
        default=None,
        help="comma-separated preload schemes; default: schemes present in both conditions",
    )
    parser.add_argument(
        "--scheduler",
        choices=("MinRTT", "XLINK", "Chorus"),
        default="XLINK",
        help="transport scheduler used to select corresponding baselines",
    )
    parser.add_argument("--max-group", type=int, default=None)
    parser.add_argument("--ci-level", type=float, default=0.95)
    ci_group = parser.add_mutually_exclusive_group()
    ci_group.add_argument(
        "--with-ci",
        dest="show_ci",
        action="store_true",
        help="draw all-video CI error bars (default); per-video stays marker-only",
    )
    ci_group.add_argument(
        "--no-ci",
        dest="show_ci",
        action="store_false",
        help="do not draw CI error bars",
    )
    parser.set_defaults(show_ci=True)
    legend_group = parser.add_mutually_exclusive_group()
    legend_group.add_argument(
        "--legend-inside",
        dest="legend_inside",
        action="store_true",
        help="place the legend inside the axes (default)",
    )
    legend_group.add_argument(
        "--legend-outside",
        dest="legend_inside",
        action="store_false",
        help="place the legend outside the axes",
    )
    parser.set_defaults(legend_inside=True)
    parser.add_argument("--legend-loc", default=None)
    parser.add_argument("--legend-bbox-x", type=float, default=1.02)
    parser.add_argument("--legend-bbox-y", type=float, default=1.00)
    parser.add_argument("--x-nticks", type=int, default=6)
    parser.add_argument("--dpi", type=int, default=PNG_DPI)
    parser.add_argument(
        "--overall-alpha",
        type=float,
        default=0.4,
        help="Per-video Prior marker opacity in [0,1] (default: %(default)s)",
    )
    parser.add_argument("--out", default="cold_start_performance")
    parser.add_argument("--quiet", action="store_true", help="Only write figures.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    enable_quiet_mode(args.quiet)
    if not 0.0 < args.ci_level < 1.0:
        raise ValueError("--ci-level must be between 0 and 1")
    if not 0.0 <= args.overall_alpha <= 1.0:
        raise ValueError("--overall-alpha must be between 0 and 1")
    overall, cold_start = load_conditions(
        args.result_root, args.overall_dir, args.cold_start_dir
    )
    overall = filter_max_group(overall, args.max_group)
    cold_start = filter_max_group(cold_start, args.max_group)
    if args.preloads is None:
        available = (
            set(overall["test_name"].map(preload_name))
            & set(cold_start["test_name"].map(preload_name))
        )
        preloads = [name for name in DEFAULT_PRELOADS if name in available]
    else:
        preloads = [name.strip() for name in args.preloads.split(",") if name.strip()]
    if not preloads:
        raise ValueError("no preload schemes selected or present in both conditions")
    points, matching_rows = build_points(
        overall,
        cold_start,
        preloads,
        args.scheduler,
        args.ci_level,
    )

    print("[cold_start_performance] matched modes")
    print_aligned_table(
        ["Preload", "per_video test_name", "all_video test_name"],
        matching_rows,
    )
    ci_text = f"{100.0 * args.ci_level:g}%CI"
    summary_rows: List[List[str]] = []
    for condition, _linestyle, _filled in CONDITIONS:
        for preload in preloads:
            point = points[preload][condition]
            summary_rows.append([
                condition,
                preload,
                str(point.n),
                f"{point.qoe:.3f} ± {point.qoe_ci:.3f}",
                f"{point.waste:.4f} ± {point.waste_ci:.4f}",
            ])
    print(f"[cold_start_performance] mean ± {ci_text}")
    print_aligned_table(
        ["Condition", "Preload", "n", "QoE", "Waste Rate"],
        summary_rows,
    )
    print(
        "[cold_start_performance] CI visibility: "
        f"All-video={'shown' if args.show_ci else 'hidden'}, Per-video=hidden; "
        f"no connecting lines (per-video marker alpha={args.overall_alpha:g})"
    )

    png_path, pdf_path = plot_pairs(
        points=points,
        preloads=preloads,
        output=args.out,
        show_ci=args.show_ci,
        legend_inside=args.legend_inside,
        legend_loc=args.legend_loc,
        legend_bbox_x=args.legend_bbox_x,
        legend_bbox_y=args.legend_bbox_y,
        dpi=args.dpi,
        x_nticks=args.x_nticks,
        overall_alpha=args.overall_alpha,
    )
    print(f"[cold_start_performance] wrote {png_path}")
    print(f"[cold_start_performance] wrote {pdf_path}")


if __name__ == "__main__":
    main()
