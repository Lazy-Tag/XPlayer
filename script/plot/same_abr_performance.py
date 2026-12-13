#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
# -*- coding: utf-8 -*-

"""Plot Same/Default-ABR QoE/waste and bitrate/rebuffering scatter figures."""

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

AXIS_TICK_FONTSIZE = XTICK_FONTSIZE
FIGSIZE = FIGURE_SIZES["scatter"]
MARKER_SIZE = SCATTER_MARKER_SIZE
MARKER_EDGE_WIDTH = SCATTER_MARKER_EDGE_WIDTH
ERRORBAR_WIDTH = SCATTER_ERRORBAR_WIDTH
CAPSIZE = SCATTER_CAPSIZE
AXIS_PADDING = SCATTER_PADDING

PLOT_STYLE = {name: scatter_style(name) for name in DEFAULT_PRELOADS}
ABR_LABELS = {"throughput": "Same ABR", "default": "Default ABR"}


@dataclass(frozen=True)
class Point:
    preload: str
    mode: str
    n: int
    qoe: float
    qoe_ci: float
    waste: float
    waste_ci: float
    bitrate: float
    bitrate_ci: float
    rebuffer: float
    rebuffer_ci: float
    abr_mode: str = "throughput"


def configure_style() -> None:
    apply_plot_style()


def ci_halfwidth_mean_t(values: np.ndarray, ci_level: float) -> float:
    finite = np.asarray(values, dtype=np.float64)
    finite = finite[np.isfinite(finite)]
    n = int(finite.size)
    if n <= 1:
        return 0.0
    sem = float(np.std(finite, ddof=1)) / np.sqrt(n)
    critical = float(sp_stats.t.ppf(0.5 + ci_level / 2.0, n - 1))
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
            cell = str(value)
            cells.append(
                cell.ljust(widths[index])
                if index < 3 else cell.rjust(widths[index])
            )
        return "  ".join(cells)

    print(format_row(headers))
    print(format_row(["-" * width for width in widths]))
    for row in rows:
        print(format_row(row))


def output_paths(output: Path) -> Tuple[Path, Path]:
    base = (
        output.with_suffix("")
        if output.suffix.lower() in {".png", ".pdf"}
        else output
    )
    return base.with_suffix(".png"), base.with_suffix(".pdf")


def load_comparison(result_dir: Path) -> pd.DataFrame:
    """Read either a combined table pair or separate runs for each ABR policy."""
    if not any((result_dir / mode).is_dir() for mode in ABR_LABELS):
        return load_metrics(result_dir)
    if any((result_dir / name).exists() for name in ("qoe.csv", "waste_rate.csv")):
        raise ValueError(f"found both combined and separate ABR results in {result_dir}")

    frames = []
    for mode in ABR_LABELS:
        metrics = load_metrics(result_dir / mode)
        if "abr_mode" in metrics and not metrics["abr_mode"].eq(mode).all():
            raise ValueError(f"unexpected ABR labels in {result_dir / mode}")
        frames.append(metrics.assign(abr_mode=mode))
    return pd.concat(frames, ignore_index=True)


def load_metrics(result_dir: Path) -> pd.DataFrame:
    qoe_path = result_dir / "qoe.csv"
    waste_path = result_dir / "waste_rate.csv"
    for path in (qoe_path, waste_path):
        if not path.is_file():
            raise FileNotFoundError(f"missing result table: {path}")

    qoe = pd.read_csv(qoe_path)
    waste = pd.read_csv(waste_path)
    qoe_columns = {
        "qoe": "avg_qoe" if "avg_qoe" in qoe.columns else "qoe",
        "bitrate": (
            "avg_bitrate" if "avg_bitrate" in qoe.columns else "bitrate"
        ),
        "rebuffer": (
            "rebuffering_time"
            if "rebuffering_time" in qoe.columns
            else "rebuffer"
        ),
    }
    waste_column = (
        "avg_waste_rate"
        if "avg_waste_rate" in waste.columns
        else "waste_rate"
    )
    required_qoe = {"test_name", "group", *qoe_columns.values()}
    required_waste = {"test_name", "group", waste_column}
    if missing := required_qoe - set(qoe.columns):
        raise KeyError(f"{qoe_path} missing columns: {sorted(missing)}")
    if missing := required_waste - set(waste.columns):
        raise KeyError(f"{waste_path} missing columns: {sorted(missing)}")

    keys = ["test_name", "group"]
    if "scene" in qoe.columns and "scene" in waste.columns:
        keys.append("scene")
    if "abr_mode" in qoe.columns or "abr_mode" in waste.columns:
        for frame, path in ((qoe, qoe_path), (waste, waste_path)):
            if "abr_mode" not in frame.columns:
                raise KeyError(f"{path} missing abr_mode column")
            frame["abr_mode"] = frame["abr_mode"].astype(str).str.strip().str.lower()
            invalid = sorted(set(frame["abr_mode"]) - set(ABR_LABELS))
            if invalid:
                raise ValueError(f"unsupported abr_mode values in {path}: {invalid}")
        keys.append("abr_mode")
    if qoe.duplicated(keys).any():
        raise ValueError(f"duplicate QoE keys in {qoe_path}: {keys}")
    if waste.duplicated(keys).any():
        raise ValueError(f"duplicate waste-rate keys in {waste_path}: {keys}")

    merged = qoe[keys + list(qoe_columns.values())].merge(
        waste[keys + [waste_column]],
        on=keys,
        how="inner",
        validate="one_to_one",
    )
    if merged.empty:
        raise ValueError(f"no matching QoE/waste rows under {result_dir}")
    rename = {source: target for target, source in qoe_columns.items()}
    rename[waste_column] = "waste"
    return merged.rename(columns=rename)


def resolve_same_abr_dir(result_root: Path, same_abr_dir: Path | None = None) -> Path:
    if same_abr_dir is not None:
        return same_abr_dir
    if (result_root / "qoe.csv").is_file():
        return result_root
    return result_root / "sensitivity_analyze" / "same_abr"


def select_abr_mode(metrics: pd.DataFrame, abr_mode: str) -> pd.DataFrame:
    if abr_mode not in ABR_LABELS:
        raise ValueError(f"unsupported abr_mode: {abr_mode}")
    if "abr_mode" not in metrics.columns:
        if abr_mode == "throughput":
            return metrics
        raise ValueError("default ABR requires results with an abr_mode column")
    selected = metrics[metrics["abr_mode"] == abr_mode].copy()
    if selected.empty:
        raise ValueError(f"no {abr_mode} ABR rows found")
    return selected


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
    suffix = str(test_name).strip().rsplit("-", 1)[-1].lower()
    return {
        "m": "MinRTT",
        "minrtt": "MinRTT",
        "x": "XLINK",
        "xlink": "XLINK",
        "c": "Chorus",
        "chorus": "Chorus",
    }.get(suffix)


def select_mode(df: pd.DataFrame, preload: str, scheduler: str) -> str:
    names = sorted({
        str(name)
        for name in df["test_name"].dropna().astype(str)
        if preload_name(name) == preload
    })
    if not names:
        raise ValueError(f"no {preload} rows found")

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
    mode: str,
    ci_level: float,
    abr_mode: str = "throughput",
) -> Point:
    selected = df[df["test_name"].astype(str) == mode]
    metrics: Dict[str, np.ndarray] = {
        name: pd.to_numeric(selected[name], errors="coerce").to_numpy(float)
        for name in ("qoe", "waste", "bitrate", "rebuffer")
    }
    valid = np.logical_and.reduce([
        np.isfinite(values) for values in metrics.values()
    ])
    metrics = {name: values[valid] for name, values in metrics.items()}
    n = int(metrics["qoe"].size)
    if n == 0:
        raise ValueError(f"no valid samples for {mode}")
    return Point(
        preload=preload,
        mode=mode,
        n=n,
        qoe=float(np.mean(metrics["qoe"])),
        qoe_ci=ci_halfwidth_mean_t(metrics["qoe"], ci_level),
        waste=float(np.mean(metrics["waste"])),
        waste_ci=ci_halfwidth_mean_t(metrics["waste"], ci_level),
        bitrate=float(np.mean(metrics["bitrate"])),
        bitrate_ci=ci_halfwidth_mean_t(metrics["bitrate"], ci_level),
        rebuffer=float(np.mean(metrics["rebuffer"])),
        rebuffer_ci=ci_halfwidth_mean_t(metrics["rebuffer"], ci_level),
        abr_mode=abr_mode,
    )


def build_points(
    metrics: pd.DataFrame,
    preloads: Sequence[str],
    scheduler: str,
    ci_level: float,
    abr_mode: str = "auto",
) -> List[Point]:
    if abr_mode == "auto":
        available = (
            set(metrics["abr_mode"])
            if "abr_mode" in metrics.columns else {"throughput"}
        )
        conditions = [name for name in ABR_LABELS if name in available]
    elif abr_mode == "both":
        conditions = list(ABR_LABELS)
    else:
        conditions = [abr_mode]
    if not conditions:
        raise ValueError("no ABR conditions found")
    frames = {name: select_abr_mode(metrics, name) for name in conditions}
    points = []
    for preload in preloads:
        # Compare the exact same scheduler/method across ABR conditions.
        mode = select_mode(frames[conditions[0]], preload, scheduler)
        for condition, frame in frames.items():
            points.append(summarize(frame, preload, mode, ci_level, condition))
    return points


def add_better_arrow(ax: plt.Axes) -> None:
    add_shared_better_arrow(ax, "same_abr_bitrate_rebuffer")


def axis_bounds(
    points: Sequence[Point],
    value_name: str,
    ci_name: str,
    show_ci: bool,
) -> Tuple[float, float]:
    def ci_scale(point: Point) -> float:
        return 1.0 if show_ci and point.abr_mode == "throughput" else 0.0

    low = min(
        getattr(point, value_name) - ci_scale(point) * getattr(point, ci_name)
        for point in points
    )
    high = max(
        getattr(point, value_name) + ci_scale(point) * getattr(point, ci_name)
        for point in points
    )
    span = max(high - low, max(abs(low), abs(high), 1.0) * 0.05)
    return low - AXIS_PADDING * span, high + AXIS_PADDING * span


def draw_metric_plot(
    points: Sequence[Point],
    x_name: str,
    x_ci_name: str,
    x_label: str,
    y_name: str,
    y_ci_name: str,
    y_label: str,
    output: Path,
    show_ci: bool,
    show_legend: bool,
    legend_inside: bool,
    dpi: int,
    x_nticks: int,
    y_decimals: int | None = None,
    y_step: float | None = None,
    overall_alpha: float = 1.0,
    legend_kind: str = "auto",
) -> Tuple[Path, Path]:
    configure_style()
    fig, ax = plt.subplots(figsize=FIGSIZE)

    for point in points:
        style = PLOT_STYLE.get(point.preload, {"marker": "o", "color": "C0"})
        filled = point.abr_mode == "throughput"
        draw_ci = show_ci and filled
        ax.errorbar(
            getattr(point, x_name),
            getattr(point, y_name),
            xerr=getattr(point, x_ci_name) if draw_ci else None,
            yerr=getattr(point, y_ci_name) if draw_ci else None,
            fmt=style["marker"],
            linestyle="none",
            markersize=MARKER_SIZE,
            markerfacecolor=style["color"] if filled else "white",
            markeredgecolor=style["color"],
            markeredgewidth=MARKER_EDGE_WIDTH,
            ecolor=style["color"],
            elinewidth=ERRORBAR_WIDTH,
            capsize=CAPSIZE,
            capthick=ERRORBAR_WIDTH,
            color=style["color"],
            alpha=1.0 if filled else overall_alpha,
            zorder=3 if filled else 4,
        )

    ax.set_xlim(axis_bounds(points, x_name, x_ci_name, show_ci))
    ax.set_ylim(axis_bounds(points, y_name, y_ci_name, show_ci))
    reserve_lower_right_space(ax)
    x0, x1 = ax.get_xlim()
    step = nice_step(max(x1 - x0, 1e-9) / max(x_nticks - 1, 2))
    decimals = min(decimals_for_step(step), 3)
    ax.xaxis.set_major_locator(mticker.MultipleLocator(step))
    ax.xaxis.set_major_formatter(mticker.FuncFormatter(
        lambda value, _position: format_tick(value, decimals)
    ))
    if y_step is None:
        ax.yaxis.set_major_locator(mticker.MaxNLocator(6))
    else:
        ax.yaxis.set_major_locator(mticker.MultipleLocator(y_step))
    if y_decimals is not None:
        ax.yaxis.set_major_formatter(mticker.FormatStrFormatter(
            f"%.{y_decimals}f"
        ))
    ax.set_xlabel(x_label, fontsize=AXIS_LABEL_FONTSIZE)
    ax.set_ylabel(y_label, fontsize=AXIS_LABEL_FONTSIZE)
    ax.tick_params(axis="both", which="major", labelsize=AXIS_TICK_FONTSIZE)
    ax.grid(True, linestyle="--", linewidth=0.6, alpha=0.35, zorder=0)
    add_better_arrow(ax)

    if show_legend:
        legend_preloads = list(dict.fromkeys(point.preload for point in points))
        handles = [
            Line2D(
                [0],
                [0],
                marker=PLOT_STYLE[preload]["marker"],
                linestyle="none",
                markersize=MARKER_SIZE,
                markerfacecolor=PLOT_STYLE[preload]["color"],
                markeredgecolor=PLOT_STYLE[preload]["color"],
            )
            for preload in legend_preloads
        ]
        labels = legend_preloads
        paired = len({point.abr_mode for point in points}) > 1
        condition_legend = paired and legend_kind != "methods"
        if condition_legend:
            condition_handles = [
                Line2D(
                    [0], [0], color="#555555", linestyle="none", marker="o",
                    markersize=10.0, markeredgewidth=1.8,
                    markerfacecolor="#555555" if mode == "throughput" else "white",
                )
                for mode in ABR_LABELS
            ]
            if legend_kind == "combined":
                # Matplotlib fills columns first; keep the ABR key in the last row.
                split = (len(handles) + 1) // 2
                handles = (
                    handles[:split] + condition_handles[:1]
                    + handles[split:] + condition_handles[1:]
                )
                labels = (
                    labels[:split] + [ABR_LABELS["throughput"]]
                    + labels[split:] + [ABR_LABELS["default"]]
                )
            else:
                handles = condition_handles
                labels = list(ABR_LABELS.values())
        elif not paired and points[0].abr_mode == "default":
            for handle in handles:
                handle.set_markerfacecolor("white")
        legend_kwargs = {
            "handles": handles,
            "labels": labels,
            "ncol": 2 if paired and legend_kind in {"methods", "combined"} else 1,
            "frameon": True,
            "framealpha": 0.7,
            "facecolor": "white",
            "edgecolor": "#dddddd",
            "fontsize": LEGEND_FONTSIZE,
            "handlelength": 0.6,
            "handletextpad": 0.3 if paired else 0.7,
            "labelspacing": 0.25,
            "columnspacing": 0.2 if legend_kind == "combined" else 0.6,
            "borderpad": 0.25,
        }
        if legend_inside:
            legend = ax.legend(
                loc="upper right", borderaxespad=0.25, **legend_kwargs
            )
            legend.set_zorder(5)
        else:
            ax.legend(
                loc="upper left",
                bbox_to_anchor=(1.01, 1.0),
                borderaxespad=0.0,
                **legend_kwargs,
            )

    apply_fixed_layout(fig, "scatter")
    if show_legend and legend_inside and legend_kind in {"methods", "combined"}:
        # Reserve vertical space so the legend cannot hide the plotted points.
        fig.canvas.draw()
        legend_height = ax.get_legend().get_window_extent().height / ax.bbox.height
        reserved = min(legend_height + 0.04, 0.5)
        y0, y1 = ax.get_ylim()
        upper = y0 + (y1 - y0) / (1.0 - reserved)
        # Headroom compresses data vertically: keep the lowest marker inside the axes.
        marker_radius = (MARKER_SIZE + MARKER_EDGE_WIDTH) * fig.dpi / 144.0
        bottom_margin = (marker_radius + 2.0) / ax.bbox.height
        visible_low = min(
            getattr(point, y_name) - (
                getattr(point, y_ci_name)
                if show_ci and point.abr_mode == "throughput" else 0.0
            )
            for point in points
        )
        lower = min(y0, (visible_low - bottom_margin * upper) / (1.0 - bottom_margin))
        ax.set_ylim(lower, upper)
    png_path, pdf_path = output_paths(output)
    png_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    save_kwargs = {} if legend_inside else {"bbox_inches": "tight"}
    fig.savefig(png_path, dpi=dpi, **save_kwargs)
    fig.savefig(pdf_path, **save_kwargs)
    plt.close(fig)
    return png_path, pdf_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Plot Same/Default-ABR QoE/waste and bitrate/rebuffering as two figures."
        )
    )
    parser.add_argument(
        "result_root",
        nargs="?",
        type=Path,
        default=DEFAULT_RESULT_ROOT,
        help="result root or a stats directory containing qoe.csv and waste_rate.csv",
    )
    parser.add_argument(
        "--same-abr-dir",
        type=Path,
        default=None,
        help="override result_root/sensitivity_analyze/same_abr",
    )
    parser.add_argument(
        "--preloads",
        default=",".join(DEFAULT_PRELOADS),
        help="comma-separated preload schemes in plot order",
    )
    parser.add_argument(
        "--scheduler",
        choices=("MinRTT", "XLINK", "Chorus"),
        default="XLINK",
        help="scheduler used to select baseline modes (default: %(default)s)",
    )
    parser.add_argument(
        "--abr-mode",
        choices=("auto", "both", *ABR_LABELS),
        default="throughput",
        help="default plots Same ABR only; auto/both explicitly include Default ABR",
    )
    parser.add_argument(
        "--overall-alpha",
        type=float,
        default=1.0,
        help="Default ABR hollow-marker opacity in [0,1] (default: %(default)s)",
    )
    parser.add_argument("--max-group", type=int, default=None)
    parser.add_argument("--ci-level", type=float, default=0.95)
    ci_group = parser.add_mutually_exclusive_group()
    ci_group.add_argument(
        "--with-ci",
        dest="show_ci",
        action="store_true",
        help="draw confidence intervals for Same ABR only (default)",
    )
    ci_group.add_argument(
        "--no-ci",
        dest="show_ci",
        action="store_false",
        help="do not draw confidence intervals",
    )
    parser.set_defaults(show_ci=True)
    legend_group = parser.add_mutually_exclusive_group()
    legend_group.add_argument(
        "--legend-inside",
        dest="legend_inside",
        action="store_true",
        help="place legends inside the axes (default)",
    )
    legend_group.add_argument(
        "--legend-outside",
        dest="legend_inside",
        action="store_false",
        help="place legends outside the axes",
    )
    parser.set_defaults(legend_inside=True)
    parser.add_argument(
        "--qoe-waste-out",
        type=Path,
        default=EXP_ROOT / "same_abr_qoe_waste",
        help="QoE/waste output basename; PNG and PDF are written",
    )
    parser.add_argument(
        "--bitrate-rebuffer-out",
        type=Path,
        default=EXP_ROOT / "same_abr_bitrate_rebuffer",
        help="bitrate/rebuffering output basename; PNG and PDF are written",
    )
    parser.add_argument("--x-nticks", type=int, default=5)
    parser.add_argument("--dpi", type=int, default=600)
    parser.add_argument("--quiet", action="store_true", help="Only write figures.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    enable_quiet_mode(args.quiet)
    if not 0.0 < args.ci_level < 1.0:
        raise ValueError("--ci-level must be between 0 and 1")
    if not 0.0 <= args.overall_alpha <= 1.0:
        raise ValueError("--overall-alpha must be between 0 and 1")

    preloads = [item.strip() for item in args.preloads.split(",") if item.strip()]
    if not preloads:
        raise ValueError("--preloads cannot be empty")
    unknown = [preload for preload in preloads if preload not in PLOT_STYLE]
    if unknown:
        raise ValueError(f"unsupported preload schemes: {unknown}")

    result_dir = resolve_same_abr_dir(args.result_root, args.same_abr_dir)
    metrics = filter_max_group(load_comparison(result_dir), args.max_group)
    points = build_points(
        metrics, preloads, args.scheduler, args.ci_level, args.abr_mode
    )
    paired = len({point.abr_mode for point in points}) > 1

    ci_percent = int(round(args.ci_level * 100.0))
    rows = [
        [
            ABR_LABELS[point.abr_mode],
            point.preload,
            point.mode,
            str(point.n),
            f"{point.qoe:.3f} ± {point.qoe_ci:.3f}",
            f"{point.waste:.4f} ± {point.waste_ci:.4f}",
            f"{point.bitrate:.3f} ± {point.bitrate_ci:.3f}",
            f"{point.rebuffer:.2f} ± {point.rebuffer_ci:.2f}",
        ]
        for point in points
    ]
    print(f"ABR results: {result_dir}")
    print_aligned_table(
        [
            "Condition",
            "Preload",
            "test_name",
            "n",
            f"QoE (mean ± {ci_percent}%CI)",
            f"Waste Rate (mean ± {ci_percent}%CI)",
            f"Bitrate (mean ± {ci_percent}%CI)",
            f"Rebuffer (mean ± {ci_percent}%CI)",
        ],
        rows,
    )

    qoe_png, qoe_pdf = draw_metric_plot(
        points,
        x_name="waste",
        x_ci_name="waste_ci",
        x_label="Waste Rate",
        y_name="qoe",
        y_ci_name="qoe_ci",
        y_label="QoE",
        output=args.qoe_waste_out,
        show_ci=args.show_ci,
        show_legend=False,
        legend_inside=args.legend_inside,
        dpi=args.dpi,
        x_nticks=args.x_nticks,
        overall_alpha=args.overall_alpha,
    )
    bitrate_png, bitrate_pdf = draw_metric_plot(
        points,
        x_name="rebuffer",
        x_ci_name="rebuffer_ci",
        x_label="Rebuffering Time (s)",
        y_name="bitrate",
        y_ci_name="bitrate_ci",
        y_label="Bitrate (Mbps)",
        output=args.bitrate_rebuffer_out,
        show_ci=args.show_ci,
        show_legend=True,
        legend_inside=args.legend_inside,
        dpi=args.dpi,
        x_nticks=args.x_nticks,
        overall_alpha=args.overall_alpha,
        legend_kind="combined" if paired else "auto",
    )
    print(f"Wrote {qoe_png}")
    print(f"Wrote {qoe_pdf}")
    print(f"Wrote {bitrate_png}")
    print(f"Wrote {bitrate_pdf}")


if __name__ == "__main__":
    main()
