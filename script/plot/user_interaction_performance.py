#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
# -*- coding: utf-8 -*-

"""Plot user-interaction QoE/waste points with filled/hollow condition markers."""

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
LEGEND_TITLE_FONTSIZE = LEGEND_FONTSIZE
FIGSIZE = FIGURE_SIZES["scatter"]
MARKER_SIZE = SCATTER_MARKER_SIZE
MARKER_EDGE_WIDTH = SCATTER_MARKER_EDGE_WIDTH
ERRORBAR_WIDTH = SCATTER_ERRORBAR_WIDTH
CAPSIZE = SCATTER_CAPSIZE
AXIS_PADDING = SCATTER_PADDING
OVERALL_LINESTYLE = (0, (3, 2))

PLOT_STYLE = {name: scatter_style(name) for name in DEFAULT_PRELOADS}

# A group can contain several video resources, repeats, or sweep settings.
# Match split tables by the shared experiment identity, never by row order.
RESULT_KEY_COLUMNS = (
    "test_name", "group", "scene", "resource", "horizon",
    "avg_smdp_cost_ms", "loss_rate", "link_buf", "recv_win", "I",
    "lambda", "K", "smdp_k", "amphi_min_play_prob", "cold_start",
    "user_ops", "cca", "repeat",
)


@dataclass(frozen=True)
class Point:
    preload: str
    mode: str
    n: int
    qoe: float
    qoe_ci: float
    waste: float
    waste_ci: float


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
                if index < 2 else cell.rjust(widths[index])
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


def load_metrics(result_dir: Path, *, interaction: bool = False) -> pd.DataFrame:
    qoe_path = result_dir / "qoe.csv"
    waste_path = result_dir / "waste_rate.csv"
    for path in (qoe_path, waste_path):
        if not path.is_file():
            raise FileNotFoundError(f"missing result table: {path}")

    qoe = pd.read_csv(qoe_path)
    waste = pd.read_csv(waste_path)
    if interaction and "resource" in qoe and "user_ops" not in qoe:
        raise ValueError(f"{qoe_path} contains a video source sweep, expected --user-ops results")
    qoe_column = "avg_qoe" if "avg_qoe" in qoe.columns else "qoe"
    waste_column = (
        "avg_waste_rate"
        if "avg_waste_rate" in waste.columns
        else "waste_rate"
    )
    required_qoe = {"test_name", "group", qoe_column}
    required_waste = {"test_name", "group", waste_column}
    if missing := required_qoe - set(qoe.columns):
        raise KeyError(f"{qoe_path} missing columns: {sorted(missing)}")
    if missing := required_waste - set(waste.columns):
        raise KeyError(f"{waste_path} missing columns: {sorted(missing)}")

    keys = [column for column in RESULT_KEY_COLUMNS
            if column in qoe.columns and column in waste.columns]
    if qoe.duplicated(keys).any():
        raise ValueError(f"duplicate QoE keys in {qoe_path}: {keys}")
    if waste.duplicated(keys).any():
        raise ValueError(f"duplicate waste-rate keys in {waste_path}: {keys}")

    merged = qoe[keys + [qoe_column]].merge(
        waste[keys + [waste_column]],
        on=keys,
        how="inner",
        validate="one_to_one",
    )
    if merged.empty:
        raise ValueError(f"no matching QoE/waste rows under {result_dir}")
    return merged.rename(columns={qoe_column: "qoe", waste_column: "waste"})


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
    mode: str,
    ci_level: float,
) -> Point:
    selected = df[df["test_name"].astype(str) == mode]
    qoe = pd.to_numeric(selected["qoe"], errors="coerce").to_numpy(float)
    waste = pd.to_numeric(selected["waste"], errors="coerce").to_numpy(float)
    valid = np.isfinite(qoe) & np.isfinite(waste)
    qoe = qoe[valid]
    waste = waste[valid]
    if qoe.size == 0:
        raise ValueError(f"no valid samples for {mode}")
    return Point(
        preload=preload,
        mode=mode,
        n=int(qoe.size),
        qoe=float(np.mean(qoe)),
        qoe_ci=ci_halfwidth_mean_t(qoe, ci_level),
        waste=float(np.mean(waste)),
        waste_ci=ci_halfwidth_mean_t(waste, ci_level),
    )


def build_points(
    overall: pd.DataFrame,
    user_interaction: pd.DataFrame,
    preloads: Sequence[str],
    scheduler: str,
    ci_level: float,
) -> Tuple[Dict[str, Dict[str, Point]], List[List[str]]]:
    points: Dict[str, Dict[str, Point]] = {}
    matching_rows: List[List[str]] = []
    for preload in preloads:
        interaction_mode = select_mode(user_interaction, preload, scheduler)
        overall_mode = select_mode(
            overall,
            preload,
            scheduler,
            preferred_mode=interaction_mode,
        )
        points[preload] = {
            "Overall": summarize(
                overall, preload, overall_mode, ci_level
            ),
            "User Interaction": summarize(
                user_interaction, preload, interaction_mode, ci_level
            ),
        }
        matching_rows.append([preload, overall_mode, interaction_mode])
    return points, matching_rows


def axis_bounds(
    points: Sequence[Point],
    value_name: str,
    ci_name: str,
    show_ci: bool,
    ci_points: Sequence[Point] | None = None,
) -> Tuple[float, float]:
    values = [getattr(point, value_name) for point in points]
    if show_ci:
        for point in points if ci_points is None else ci_points:
            values.extend((
                getattr(point, value_name) - getattr(point, ci_name),
                getattr(point, value_name) + getattr(point, ci_name),
            ))
    low, high = min(values), max(values)
    span = max(high - low, max(abs(low), abs(high), 1.0) * 0.05)
    return low - AXIS_PADDING * span, high + AXIS_PADDING * span


def add_better_arrow(ax: plt.Axes) -> None:
    add_shared_better_arrow(ax, "qoe_waste")


def plot_points(
    points: Dict[str, Dict[str, Point]],
    preloads: Sequence[str],
    output: Path,
    show_ci: bool,
    dpi: int,
    x_nticks: int,
    overall_alpha: float,
) -> Tuple[Path, Path]:
    configure_style()
    fig, ax = plt.subplots(figsize=FIGSIZE)
    for preload in preloads:
        overall = points[preload]["Overall"]
        interaction = points[preload]["User Interaction"]
        style = PLOT_STYLE[preload]
        for point, linestyle, filled, alpha in (
            (overall, OVERALL_LINESTYLE, False, overall_alpha),
            (interaction, "-", True, 1.0),
        ):
            point_show_ci = show_ci and filled
            container = ax.errorbar(
                point.waste,
                point.qoe,
                xerr=point.waste_ci if point_show_ci else None,
                yerr=point.qoe_ci if point_show_ci else None,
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
                alpha=alpha,
                zorder=3 if filled else 4,
            )
            for cap in container.lines[1]:
                cap.set_linestyle(linestyle)
            for barline in container.lines[2]:
                barline.set_linestyle(linestyle)

    all_points = [
        points[preload][condition]
        for preload in preloads
        for condition in ("Overall", "User Interaction")
    ]
    # Hidden W/O CIs must not expand the axes beyond the visible data.
    ci_points = [points[preload]["User Interaction"] for preload in preloads]
    ax.set_xlim(axis_bounds(all_points, "waste", "waste_ci", show_ci, ci_points))
    ax.set_ylim(axis_bounds(all_points, "qoe", "qoe_ci", show_ci, ci_points))
    reserve_lower_right_space(ax)
    x0, x1 = ax.get_xlim()
    step = nice_step(max(x1 - x0, 1e-9) / max(x_nticks - 1, 2))
    decimals = min(decimals_for_step(step), 3)
    ax.xaxis.set_major_locator(mticker.MultipleLocator(step))
    ax.xaxis.set_major_formatter(mticker.FuncFormatter(
        lambda value, _position: format_tick(value, decimals)
    ))
    ax.yaxis.set_major_locator(mticker.MaxNLocator(6))
    ax.set_xlabel("Waste Rate", fontsize=AXIS_LABEL_FONTSIZE)
    ax.set_ylabel("QoE", fontsize=AXIS_LABEL_FONTSIZE)
    ax.grid(True, linestyle="--", linewidth=0.6, alpha=0.35, zorder=0)
    add_better_arrow(ax)
    legend = ax.legend(
        handles=[
            Line2D(
                [0], [0], color="#555555", linestyle="none", marker="o",
                markersize=10.0, markeredgewidth=1.8,
                markerfacecolor="#555555" if filled else "white",
                alpha=1.0,
            )
            for filled in (True, False)
        ],
        labels=["With", "W/O"],
        title="Interaction",
        loc="upper right",
        ncol=1,
        frameon=True,
        framealpha=0.7,
        facecolor="white",
        edgecolor="#dddddd",
        fontsize=LEGEND_FONTSIZE,
        title_fontsize=LEGEND_TITLE_FONTSIZE,
        handlelength=1.0,
        handletextpad=0.4,
        labelspacing=0.4,
        borderpad=0.3,
        borderaxespad=0.25,
    )
    legend.set_zorder(5)
    apply_fixed_layout(fig, "scatter")

    png_path, pdf_path = output_paths(output)
    png_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(png_path, dpi=dpi)
    fig.savefig(pdf_path)
    plt.close(fig)
    return png_path, pdf_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Plot user-interaction QoE versus waste rate."
    )
    parser.add_argument(
        "result_root",
        nargs="?",
        type=Path,
        default=DEFAULT_RESULT_ROOT,
        help="experiment root, e.g. archive/",
    )
    parser.add_argument(
        "--overall-dir",
        type=Path,
        default=None,
        help="override result_root/overall_performance",
    )
    parser.add_argument(
        "--user-interaction-dir",
        type=Path,
        default=None,
        help="override result_root/sensitivity_analyze/user_interaction",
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
    parser.add_argument("--max-group", type=int, default=None)
    parser.add_argument("--ci-level", type=float, default=0.95)
    ci_group = parser.add_mutually_exclusive_group()
    ci_group.add_argument(
        "--with-ci",
        dest="show_ci",
        action="store_true",
        help="draw With Interaction confidence intervals only (default)",
    )
    ci_group.add_argument(
        "--no-ci",
        dest="show_ci",
        action="store_false",
        help="do not draw confidence intervals for either condition",
    )
    parser.set_defaults(show_ci=True)
    parser.add_argument(
        "--out",
        type=Path,
        default=EXP_ROOT / "user_interaction_performance",
        help="output basename; PNG and PDF are written",
    )
    parser.add_argument("--x-nticks", type=int, default=5)
    parser.add_argument("--dpi", type=int, default=600)
    parser.add_argument(
        "--overall-alpha",
        type=float,
        default=0.4,
        help="opacity of the W/O Interaction hollow markers",
    )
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

    overall_dir = args.overall_dir or args.result_root / "overall_performance"
    interaction_dir = args.user_interaction_dir or (
        args.result_root / "sensitivity_analyze" / "user_interaction"
    )
    overall = filter_max_group(load_metrics(overall_dir), args.max_group)
    interaction = filter_max_group(load_metrics(interaction_dir, interaction=True), args.max_group)
    points, matching_rows = build_points(
        overall,
        interaction,
        preloads,
        args.scheduler,
        args.ci_level,
    )

    ci_percent = int(round(args.ci_level * 100.0))
    print("[user_interaction_performance] matched modes")
    print_aligned_table(
        ["Preload", "Overall test_name", "User Interaction test_name"],
        matching_rows,
    )
    rows: List[List[str]] = []
    for condition in ("Overall", "User Interaction"):
        for preload in preloads:
            point = points[preload][condition]
            rows.append([
                condition,
                preload,
                str(point.n),
                f"{point.qoe:.3f} ± {point.qoe_ci:.3f}",
                f"{point.waste:.4f} ± {point.waste_ci:.4f}",
            ])
    print(f"[user_interaction_performance] mean ± {ci_percent}%CI")
    print_aligned_table(
        [
            "Condition",
            "Preload",
            "n",
            "QoE",
            "Waste Rate",
        ],
        rows,
    )
    png_path, pdf_path = plot_points(
        points,
        preloads=preloads,
        output=args.out,
        show_ci=args.show_ci,
        dpi=args.dpi,
        x_nticks=args.x_nticks,
        overall_alpha=args.overall_alpha,
    )
    print(f"Wrote {png_path}")
    print(f"Wrote {pdf_path}")


if __name__ == "__main__":
    main()
