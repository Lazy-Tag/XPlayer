#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
# -*- coding: utf-8 -*-

"""Plot QoE or score across video chunk durations.

The visual style and command-line behavior follow ``cca_performance.py``.
Current ``run_test.py`` results are read from one split result directory and
grouped by its ``resource`` column. Legacy layouts with child directories such
as ``1s`` and ``3s`` remain supported.
"""

from __future__ import annotations

import argparse
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np
import pandas as pd
from matplotlib.lines import Line2D
from scipy import stats as scipy_stats

try:
    from plot_config import (
        AXIS_LABEL_FONTSIZE,
        FIGURE_SIZES,
        apply_fixed_layout,
        LEGEND_FONTSIZE,
        SCATTER_MARKER_SIZE,
        XTICK_FONTSIZE,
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
        SCATTER_MARKER_SIZE,
        XTICK_FONTSIZE,
        apply_plot_style,
        enable_quiet_mode,
        scatter_style,
    )


EXP_ROOT = Path(__file__).resolve().parents[2] / "result"
DEFAULT_STATS_DIR = (
    EXP_ROOT / "sensitivity_analyze" / "chunk_duration"
)

CHUNK_DURATION_ORDER = (1.0, 2.0, 3.0, 4.0, 5.0)
METHOD_ORDER = ("Dashlet", "DeLoad", "Gamora", "Amphi")

METHOD_ALIASES = {
    "DA-X": "Dashlet",
    "Dashlet-XLINK": "Dashlet",
    "Dashlet-Chorus": "Dashlet",
    "DE-X": "DeLoad",
    "DeLoad-XLINK": "DeLoad",
    "DeLoad-Chorus": "DeLoad",
    "GA-X": "Gamora",
    "Gamora-XLINK": "Gamora",
    "Gamora-Chorus": "Gamora",
    "Amphi": "Amphi",
    "Amphi-S": "Amphi",
}
METHOD_ALIASES_CASEFOLD = {
    alias.casefold(): canonical for alias, canonical in METHOD_ALIASES.items()
}

METHOD_STYLES = {name: scatter_style(name) for name in METHOD_ORDER}

FIGURE_SIZE = FIGURE_SIZES["line"]
AXIS_LABEL_SIZE = AXIS_LABEL_FONTSIZE
TICK_LABEL_SIZE = XTICK_FONTSIZE
LEGEND_SIZE = LEGEND_FONTSIZE
LINE_WIDTH = 5.0
MARKER_SIZE = SCATTER_MARKER_SIZE
AMPHI_MARKER_SIZE = SCATTER_MARKER_SIZE
ERR_LINE_WIDTH = LINE_WIDTH
ERR_CAP_SIZE = 6
ERR_CAP_THICK = LINE_WIDTH
SPINE_WIDTH = 1.2
GRID_LINE_WIDTH = 1.5

KEY_COLUMNS = (
    "test_name",
    "group",
    "scene",
    "amphi_min_play_prob",
    "resource",
    "repeat",
)


@dataclass(frozen=True)
class Summary:
    method: str
    chunk_duration_s: float
    n: int
    qoe: float
    qoe_ci: float
    waste: float
    waste_ci: float
    score: float
    score_ci: float


def mean_ci95(values: Iterable[float]) -> Tuple[float, float, int]:
    array = np.asarray(list(values), dtype=np.float64)
    array = array[np.isfinite(array)]
    n = int(array.size)
    if n == 0:
        return math.nan, math.nan, 0
    mean = float(array.mean())
    if n == 1:
        return mean, 0.0, n
    sem = float(array.std(ddof=1)) / math.sqrt(n)
    halfwidth = float(scipy_stats.t.ppf(0.975, n - 1)) * sem
    return mean, halfwidth, n


def score_rows(qoe: np.ndarray, waste: np.ndarray) -> np.ndarray:
    return qoe * np.where(qoe >= 0.0, 1.0 - waste, 1.0 + waste)


def format_chunk_duration(chunk_duration_s: float, suffix: bool = False) -> str:
    value = f"{chunk_duration_s:g}"
    return f"{value}s" if suffix else value


def chunk_duration_dir(stats_dir: Path, chunk_duration_s: float) -> Path:
    return stats_dir / format_chunk_duration(chunk_duration_s, suffix=True)


def load_result_tables(
    result_dir: Path,
    require_resource: bool = False,
) -> pd.DataFrame:
    qoe_path = result_dir / "qoe.csv"
    waste_path = result_dir / "waste_rate.csv"
    for path in (qoe_path, waste_path):
        if not path.is_file():
            raise FileNotFoundError(f"missing result table: {path}")

    qoe = pd.read_csv(qoe_path)
    waste = pd.read_csv(waste_path)
    required_qoe = {"test_name", "group", "avg_qoe"}
    required_waste = {"test_name", "group", "avg_waste_rate"}
    if require_resource:
        required_qoe.add("resource")
        required_waste.add("resource")
    if missing := required_qoe - set(qoe.columns):
        raise KeyError(f"{qoe_path} missing columns: {sorted(missing)}")
    if missing := required_waste - set(waste.columns):
        raise KeyError(f"{waste_path} missing columns: {sorted(missing)}")

    keys = [column for column in KEY_COLUMNS if column in qoe and column in waste]
    if qoe.duplicated(keys).any():
        raise ValueError(f"duplicate {qoe_path.name} keys in {result_dir}: {keys}")
    if waste.duplicated(keys).any():
        raise ValueError(
            f"duplicate {waste_path.name} keys in {result_dir}: {keys}"
        )

    merged = qoe[keys + ["avg_qoe"]].merge(
        waste[keys + ["avg_waste_rate"]],
        on=keys,
        how="inner",
        validate="one_to_one",
    )
    merged["method"] = (
        merged["test_name"].astype(str).str.strip().str.casefold()
        .map(METHOD_ALIASES_CASEFOLD)
    )
    merged["group"] = pd.to_numeric(merged["group"], errors="coerce")
    merged["qoe"] = pd.to_numeric(merged["avg_qoe"], errors="coerce")
    merged["waste"] = pd.to_numeric(
        merged["avg_waste_rate"], errors="coerce"
    ).clip(0.0, 1.0)
    merged = merged.dropna(subset=["method", "group", "qoe", "waste"])
    merged["score"] = score_rows(
        merged["qoe"].to_numpy(dtype=np.float64),
        merged["waste"].to_numpy(dtype=np.float64),
    )
    return merged


def load_chunk_results(stats_dir: Path, chunk_duration_s: float) -> pd.DataFrame:
    result_dir = chunk_duration_dir(stats_dir, chunk_duration_s)
    merged = load_result_tables(result_dir)
    merged["chunk_duration_s"] = float(chunk_duration_s)
    return merged


def load_resource_results(
    stats_dir: Path,
    chunk_durations: Sequence[float],
) -> pd.DataFrame:
    results = load_result_tables(stats_dir, require_resource=True)
    duration_by_resource = {
        format_chunk_duration(duration, suffix=True).casefold(): duration
        for duration in chunk_durations
    }
    resource = results["resource"].astype(str).str.strip().str.casefold()
    results["chunk_duration_s"] = resource.map(duration_by_resource)
    return results.dropna(subset=["chunk_duration_s"]).copy()


def load_results(
    stats_dir: Path,
    chunk_durations: Sequence[float],
) -> pd.DataFrame:
    root_tables = (stats_dir / "qoe.csv", stats_dir / "waste_rate.csv")
    if any(path.exists() for path in root_tables):
        return load_resource_results(stats_dir, chunk_durations)

    frames = [
        load_chunk_results(stats_dir, duration)
        for duration in chunk_durations
    ]
    return pd.concat(frames, ignore_index=True)


def summarize(results: pd.DataFrame) -> List[Summary]:
    summaries: List[Summary] = []
    grouped = results.groupby(["method", "chunk_duration_s"], sort=False)
    for (method, chunk_duration_s), group in grouped:
        qoe, qoe_ci, n = mean_ci95(group["qoe"])
        waste, waste_ci, _ = mean_ci95(group["waste"])
        score, score_ci, _ = mean_ci95(group["score"])
        summaries.append(Summary(
            method=str(method),
            chunk_duration_s=float(chunk_duration_s),
            n=n,
            qoe=qoe,
            qoe_ci=qoe_ci,
            waste=waste,
            waste_ci=waste_ci,
            score=score,
            score_ci=score_ci,
        ))

    method_rank = {name: index for index, name in enumerate(METHOD_ORDER)}
    summaries.sort(key=lambda item: (
        item.chunk_duration_s,
        method_rank.get(item.method, len(method_rank)),
        item.method.lower(),
    ))
    return summaries


def print_aligned_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    widths = [
        max(len(str(row[index])) for row in [headers, *rows])
        for index in range(len(headers))
    ]

    def format_row(row: Sequence[str]) -> str:
        cells = [
            str(row[0]).ljust(widths[0]),
            str(row[1]).ljust(widths[1]),
        ]
        cells.extend(
            str(row[index]).rjust(widths[index])
            for index in range(2, len(headers))
        )
        return "  ".join(cells)

    print(format_row(headers))
    print(format_row(["-" * width for width in widths]))
    for row in rows:
        print(format_row(row))


def print_summaries(summaries: Sequence[Summary]) -> None:
    rows = [[
        format_chunk_duration(item.chunk_duration_s, suffix=True),
        item.method,
        str(item.n),
        f"{item.qoe:.3f} ± {item.qoe_ci:.3f}",
        f"{item.waste:.3f} ± {item.waste_ci:.3f}",
        f"{item.score:.3f} ± {item.score_ci:.3f}",
    ] for item in summaries]
    print("[chunk_duration_performance] mean ± 95%CI")
    print_aligned_table(
        ["Chunk Duration", "Method", "n", "QoE", "Waste Rate", "Score"],
        rows,
    )


def output_paths(output: str) -> Tuple[Path, Path]:
    path = Path(output)
    base = path.with_suffix("") if path.suffix.lower() in {".png", ".pdf"} else path
    return base.with_suffix(".png"), base.with_suffix(".pdf")


def plot(
    summaries: Sequence[Summary],
    chunk_durations: Sequence[float],
    methods: Sequence[str],
    metric: str,
    output: str,
    show_ci: Optional[bool],
    dpi: int,
) -> Tuple[Path, Path]:
    apply_plot_style()

    lookup: Dict[Tuple[str, float], Summary] = {
        (item.method, item.chunk_duration_s): item for item in summaries
    }
    x = np.arange(len(chunk_durations), dtype=float)
    fig, ax = plt.subplots(figsize=FIGURE_SIZE)
    legend_handles: List[Line2D] = []
    value_attr = metric
    ci_attr = f"{metric}_ci"

    plotted_values: List[float] = []
    plotted_upper: List[float] = []
    plotted_lower: List[float] = []
    for method in methods:
        style = METHOD_STYLES.get(method, {"marker": "o", "color": "C0"})
        available = [
            lookup.get((method, duration))
            for duration in chunk_durations
        ]
        valid_indices = [index for index, item in enumerate(available) if item]
        if not valid_indices:
            continue
        x_valid = x[valid_indices]
        items = [available[index] for index in valid_indices]
        y = np.asarray([getattr(item, value_attr) for item in items], dtype=float)
        yerr = np.asarray([getattr(item, ci_attr) for item in items], dtype=float)
        marker_size = AMPHI_MARKER_SIZE if method == "Amphi" else MARKER_SIZE
        draw_ci = method == "Amphi" if show_ci is None else show_ci

        ax.plot(
            x_valid,
            y,
            color=style["color"],
            linewidth=LINE_WIDTH,
            marker=style["marker"],
            markersize=marker_size,
            markerfacecolor=style["color"],
            markeredgecolor=style["color"],
            markeredgewidth=1.5,
            zorder=3,
        )
        if draw_ci:
            ax.errorbar(
                x_valid,
                y,
                yerr=yerr,
                fmt="none",
                ecolor=style["color"],
                elinewidth=ERR_LINE_WIDTH,
                capsize=ERR_CAP_SIZE,
                capthick=ERR_CAP_THICK,
                zorder=2,
            )

        plotted_values.extend(y.tolist())
        plotted_lower.extend((y - yerr if draw_ci else y).tolist())
        plotted_upper.extend((y + yerr if draw_ci else y).tolist())
        legend_handles.append(Line2D(
            [0], [0],
            color=style["color"],
            linewidth=LINE_WIDTH,
            marker=style["marker"],
            markersize=marker_size,
            markerfacecolor=style["color"],
            markeredgecolor=style["color"],
            label=method,
        ))

    if not plotted_values:
        raise ValueError("no matching method/chunk-duration points to plot")

    y_min = min(plotted_lower)
    y_max = max(plotted_upper)
    y_span = max(y_max - y_min, 1e-6)
    ax.set_ylim(y_min - 0.12 * y_span, y_max + 0.14 * y_span)
    ax.yaxis.set_major_locator(mticker.MaxNLocator(nbins=5))

    ax.set_xlabel("Chunk Duration (s)", fontsize=AXIS_LABEL_SIZE, labelpad=6)
    metric_labels = {
        "qoe": "QoE",
        "waste": "Waste Rate",
        "score": "Score",
    }
    ax.set_ylabel(
        metric_labels[metric], fontsize=AXIS_LABEL_SIZE, labelpad=6
    )
    ax.set_xticks(x)
    ax.set_xticklabels(
        [format_chunk_duration(duration) for duration in chunk_durations],
        fontsize=TICK_LABEL_SIZE,
    )
    ax.tick_params(axis="y", labelsize=TICK_LABEL_SIZE, width=2.0, length=8)
    ax.tick_params(axis="x", width=2.0, length=8)
    ax.grid(
        axis="y",
        linestyle="--",
        alpha=0.55,
        linewidth=GRID_LINE_WIDTH,
    )
    ax.set_axisbelow(True)
    ax.set_xlim(-0.35, len(chunk_durations) - 0.65)
    for spine in ax.spines.values():
        spine.set_linewidth(SPINE_WIDTH)
        spine.set_color("black")

    if metric == "waste":
        legend_by_rows = legend_handles
        if len(legend_handles) == 4:
            legend_by_rows = [
                legend_handles[0],
                legend_handles[2],
                legend_handles[1],
                legend_handles[3],
            ]
        ax.legend(
            handles=legend_by_rows,
            loc="lower right",
            ncol=2,
            frameon=False,
            fontsize=LEGEND_SIZE,
            handlelength=1.3,
            handletextpad=0.4,
            columnspacing=0.7,
            labelspacing=0.3,
            borderaxespad=0.25,
        )
    apply_fixed_layout(fig, "line")

    png_path, pdf_path = output_paths(output)
    png_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(png_path, dpi=dpi)
    fig.savefig(pdf_path)
    plt.close(fig)
    return png_path, pdf_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Plot QoE or QoE/waste score across video chunk durations."
    )
    parser.add_argument(
        "stats_dir",
        nargs="?",
        type=Path,
        default=DEFAULT_STATS_DIR,
        help=(
            "directory containing per-duration result subdirectories "
            "(for example 1s)"
        ),
    )
    parser.add_argument(
        "--methods",
        default=",".join(METHOD_ORDER),
        help="comma-separated method names in plot order",
    )
    parser.add_argument(
        "--chunk-durations",
        default=",".join(
            format_chunk_duration(duration)
            for duration in CHUNK_DURATION_ORDER
        ),
        help="comma-separated chunk durations in seconds and plot order",
    )
    parser.add_argument(
        "--max-group",
        type=int,
        default=None,
        help="only include rows with group <= MAX_GROUP",
    )
    parser.add_argument(
        "--metric",
        choices=("qoe", "waste", "score"),
        default=None,
        help=(
            "plot only one metric; by default separate QoE and waste-rate "
            "figures are generated"
        ),
    )
    ci_group = parser.add_mutually_exclusive_group()
    ci_group.add_argument(
        "--with-ci",
        dest="show_ci",
        action="store_true",
        help="draw 95%% CI error bars for every method",
    )
    ci_group.add_argument(
        "--no-ci",
        dest="show_ci",
        action="store_false",
        help="do not draw CI error bars",
    )
    parser.set_defaults(show_ci=None)
    parser.add_argument("--dpi", type=int, default=600)
    parser.add_argument("--out", default="chunk_duration_performance")
    parser.add_argument("--quiet", action="store_true", help="Only write figures.")
    return parser.parse_args()


def split_names(value: str, option: str) -> List[str]:
    names = [item.strip() for item in value.split(",") if item.strip()]
    if not names:
        raise ValueError(f"{option} must contain at least one name")
    return names


def parse_chunk_durations(value: str) -> List[float]:
    durations: List[float] = []
    for item in split_names(value, "--chunk-durations"):
        normalized = item[:-1] if item.lower().endswith("s") else item
        try:
            duration = float(normalized)
        except ValueError as exc:
            raise ValueError(f"invalid chunk duration: {item}") from exc
        if not math.isfinite(duration) or duration <= 0.0:
            raise ValueError(f"chunk duration must be positive: {item}")
        if duration in durations:
            raise ValueError(f"duplicate chunk duration: {item}")
        durations.append(duration)
    return durations


def main() -> None:
    args = parse_args()
    enable_quiet_mode(args.quiet)
    methods = split_names(args.methods, "--methods")
    chunk_durations = parse_chunk_durations(args.chunk_durations)
    results = load_results(args.stats_dir, chunk_durations)
    if args.max_group is not None:
        results = results[results["group"] <= args.max_group].copy()
    results = results[results["method"].isin(methods)].copy()
    if results.empty:
        raise SystemExit("no matching chunk-duration result rows")

    summaries = summarize(results)
    print(f"[chunk_duration_performance] stats_dir={args.stats_dir}")
    print(
        "[chunk_duration_performance] chunk durations="
        + ", ".join(
            format_chunk_duration(duration, suffix=True)
            for duration in chunk_durations
        )
    )
    metrics = (args.metric,) if args.metric else ("qoe", "waste")
    print(f"[chunk_duration_performance] metrics={','.join(metrics)}")
    ci_mode = (
        "amphi" if args.show_ci is None
        else "all" if args.show_ci
        else "none"
    )
    print(f"[chunk_duration_performance] plot_ci={ci_mode}")
    print_summaries(summaries)
    for metric in metrics:
        output = args.out if args.metric else f"{args.out}_{metric}"
        png_path, pdf_path = plot(
            summaries=summaries,
            chunk_durations=chunk_durations,
            methods=methods,
            metric=metric,
            output=output,
            show_ci=args.show_ci,
            dpi=args.dpi,
        )
        print(f"[chunk_duration_performance] wrote {png_path}")
        print(f"[chunk_duration_performance] wrote {pdf_path}")


if __name__ == "__main__":
    main()
