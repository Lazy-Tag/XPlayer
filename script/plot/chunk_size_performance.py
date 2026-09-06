#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Plot QoE or score across video chunk sizes.

The visual style and command-line behavior follow ``cca_performance.py``.
Each chunk-size result is read from a child directory such as ``1s`` or
``3s`` containing the split ``qoe_test.py`` result tables.
"""

from __future__ import annotations

import argparse
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Sequence, Tuple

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
        LEGEND_FONTSIZE,
        SCATTER_MARKER_SIZE,
        XTICK_FONTSIZE,
        apply_plot_style,
        enable_quiet_mode,
        scatter_style,
    )


EXP_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATS_DIR = (
    EXP_ROOT / "result_nsdi27" / "sensitivity_analyze" / "chunk_size"
)

CHUNK_SIZE_ORDER = (1.0, 2.0, 3.0, 4.0, 5.0)
METHOD_ORDER = ("Dashlet", "Deload", "Gamora", "Amphi")

METHOD_ALIASES = {
    "DA-X": "Dashlet",
    "Dashlet-XLINK": "Dashlet",
    "Dashlet-Chorus": "Dashlet",
    "DE-X": "Deload",
    "Deload-XLINK": "Deload",
    "Deload-Chorus": "Deload",
    "GA-X": "Gamora",
    "Gamora-XLINK": "Gamora",
    "Gamora-Chorus": "Gamora",
    "Amphi": "Amphi",
    "Amphi-S": "Amphi",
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
COLOR_ERR = "black"

KEY_COLUMNS = (
    "test_name",
    "group",
    "scene",
    "amphi_min_play_prob",
    "repeat",
)


@dataclass(frozen=True)
class Summary:
    method: str
    chunk_size_s: float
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


def format_chunk_size(chunk_size_s: float, suffix: bool = False) -> str:
    value = f"{chunk_size_s:g}"
    return f"{value}s" if suffix else value


def chunk_size_dir(stats_dir: Path, chunk_size_s: float) -> Path:
    return stats_dir / format_chunk_size(chunk_size_s, suffix=True)


def load_chunk_results(stats_dir: Path, chunk_size_s: float) -> pd.DataFrame:
    result_dir = chunk_size_dir(stats_dir, chunk_size_s)
    qoe_path = result_dir / "qoe.csv"
    waste_path = result_dir / "waste_rate.csv"
    for path in (qoe_path, waste_path):
        if not path.is_file():
            raise FileNotFoundError(f"missing result table: {path}")

    qoe = pd.read_csv(qoe_path)
    waste = pd.read_csv(waste_path)
    required_qoe = {"test_name", "group", "avg_qoe"}
    required_waste = {"test_name", "group", "avg_waste_rate"}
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
    merged["method"] = merged["test_name"].astype(str).map(METHOD_ALIASES)
    merged["group"] = pd.to_numeric(merged["group"], errors="coerce")
    merged["qoe"] = pd.to_numeric(merged["avg_qoe"], errors="coerce")
    merged["waste"] = pd.to_numeric(
        merged["avg_waste_rate"], errors="coerce"
    ).clip(0.0, 1.0)
    merged = merged.dropna(subset=["method", "group", "qoe", "waste"])
    merged["chunk_size_s"] = float(chunk_size_s)
    merged["score"] = score_rows(
        merged["qoe"].to_numpy(dtype=np.float64),
        merged["waste"].to_numpy(dtype=np.float64),
    )
    return merged


def load_results(stats_dir: Path, chunk_sizes: Sequence[float]) -> pd.DataFrame:
    frames = [load_chunk_results(stats_dir, size) for size in chunk_sizes]
    return pd.concat(frames, ignore_index=True)


def summarize(results: pd.DataFrame) -> List[Summary]:
    summaries: List[Summary] = []
    grouped = results.groupby(["method", "chunk_size_s"], sort=False)
    for (method, chunk_size_s), group in grouped:
        qoe, qoe_ci, n = mean_ci95(group["qoe"])
        waste, waste_ci, _ = mean_ci95(group["waste"])
        score, score_ci, _ = mean_ci95(group["score"])
        summaries.append(Summary(
            method=str(method),
            chunk_size_s=float(chunk_size_s),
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
        item.chunk_size_s,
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
        format_chunk_size(item.chunk_size_s, suffix=True),
        item.method,
        str(item.n),
        f"{item.qoe:.3f} ± {item.qoe_ci:.3f}",
        f"{item.waste:.3f} ± {item.waste_ci:.3f}",
        f"{item.score:.3f} ± {item.score_ci:.3f}",
    ] for item in summaries]
    print("[chunk_size_performance] mean ± 95%CI")
    print_aligned_table(
        ["Chunk Size", "Method", "n", "QoE", "Waste Rate", "Score"],
        rows,
    )


def output_paths(output: str) -> Tuple[Path, Path]:
    path = Path(output)
    base = path.with_suffix("") if path.suffix.lower() in {".png", ".pdf"} else path
    return base.with_suffix(".png"), base.with_suffix(".pdf")


def plot(
    summaries: Sequence[Summary],
    chunk_sizes: Sequence[float],
    methods: Sequence[str],
    metric: str,
    output: str,
    show_ci: bool,
    dpi: int,
) -> Tuple[Path, Path]:
    apply_plot_style()

    lookup: Dict[Tuple[str, float], Summary] = {
        (item.method, item.chunk_size_s): item for item in summaries
    }
    x = np.arange(len(chunk_sizes), dtype=float)
    fig, ax = plt.subplots(figsize=FIGURE_SIZE)
    legend_handles: List[Line2D] = []
    value_attr = metric
    ci_attr = f"{metric}_ci"

    plotted_values: List[float] = []
    plotted_upper: List[float] = []
    plotted_lower: List[float] = []
    for method in methods:
        style = METHOD_STYLES.get(method, {"marker": "o", "color": "C0"})
        available = [lookup.get((method, size)) for size in chunk_sizes]
        valid_indices = [index for index, item in enumerate(available) if item]
        if not valid_indices:
            continue
        x_valid = x[valid_indices]
        items = [available[index] for index in valid_indices]
        y = np.asarray([getattr(item, value_attr) for item in items], dtype=float)
        yerr = np.asarray([getattr(item, ci_attr) for item in items], dtype=float)
        marker_size = AMPHI_MARKER_SIZE if method == "Amphi" else MARKER_SIZE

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
        if show_ci:
            ax.errorbar(
                x_valid,
                y,
                yerr=yerr,
                fmt="none",
                ecolor=COLOR_ERR,
                elinewidth=ERR_LINE_WIDTH,
                capsize=ERR_CAP_SIZE,
                capthick=ERR_CAP_THICK,
                zorder=2,
            )

        plotted_values.extend(y.tolist())
        plotted_lower.extend((y - yerr if show_ci else y).tolist())
        plotted_upper.extend((y + yerr if show_ci else y).tolist())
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
        raise ValueError("no matching method/chunk-size points to plot")

    y_min = min(plotted_lower)
    y_max = max(plotted_upper)
    y_span = max(y_max - y_min, 1e-6)
    ax.set_ylim(y_min - 0.12 * y_span, y_max + 0.14 * y_span)
    ax.yaxis.set_major_locator(mticker.MaxNLocator(nbins=5))

    ax.set_xlabel("Chunk Size (s)", fontsize=AXIS_LABEL_SIZE, labelpad=6)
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
        [format_chunk_size(size) for size in chunk_sizes],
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
    ax.set_xlim(-0.35, len(chunk_sizes) - 0.65)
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
    fig.tight_layout()

    png_path, pdf_path = output_paths(output)
    png_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(png_path, dpi=dpi)
    fig.savefig(pdf_path)
    plt.close(fig)
    return png_path, pdf_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Plot QoE or QoE/waste score across video chunk sizes."
    )
    parser.add_argument(
        "stats_dir",
        nargs="?",
        type=Path,
        default=DEFAULT_STATS_DIR,
        help="directory containing per-size result subdirectories (for example 1s)",
    )
    parser.add_argument(
        "--methods",
        default=",".join(METHOD_ORDER),
        help="comma-separated method names in plot order",
    )
    parser.add_argument(
        "--chunk-sizes",
        default=",".join(format_chunk_size(size) for size in CHUNK_SIZE_ORDER),
        help="comma-separated chunk sizes in seconds and plot order",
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
        help="draw 95%% CI error bars",
    )
    ci_group.add_argument(
        "--no-ci",
        dest="show_ci",
        action="store_false",
        help="do not draw CI error bars (default)",
    )
    parser.set_defaults(show_ci=False)
    parser.add_argument("--dpi", type=int, default=600)
    parser.add_argument("--out", default="chunk_size_performance")
    parser.add_argument("--quiet", action="store_true", help="Only write figures.")
    return parser.parse_args()


def split_names(value: str, option: str) -> List[str]:
    names = [item.strip() for item in value.split(",") if item.strip()]
    if not names:
        raise ValueError(f"{option} must contain at least one name")
    return names


def parse_chunk_sizes(value: str) -> List[float]:
    sizes: List[float] = []
    for item in split_names(value, "--chunk-sizes"):
        normalized = item[:-1] if item.lower().endswith("s") else item
        try:
            size = float(normalized)
        except ValueError as exc:
            raise ValueError(f"invalid chunk size: {item}") from exc
        if not math.isfinite(size) or size <= 0.0:
            raise ValueError(f"chunk size must be positive: {item}")
        if size in sizes:
            raise ValueError(f"duplicate chunk size: {item}")
        sizes.append(size)
    return sizes


def main() -> None:
    args = parse_args()
    enable_quiet_mode(args.quiet)
    methods = split_names(args.methods, "--methods")
    chunk_sizes = parse_chunk_sizes(args.chunk_sizes)
    results = load_results(args.stats_dir, chunk_sizes)
    if args.max_group is not None:
        results = results[results["group"] <= args.max_group].copy()
    results = results[results["method"].isin(methods)].copy()
    if results.empty:
        raise SystemExit("no matching chunk-size result rows")

    summaries = summarize(results)
    print(f"[chunk_size_performance] stats_dir={args.stats_dir}")
    print(
        "[chunk_size_performance] chunk sizes="
        + ", ".join(format_chunk_size(size, suffix=True) for size in chunk_sizes)
    )
    metrics = (args.metric,) if args.metric else ("qoe", "waste")
    print(f"[chunk_size_performance] metrics={','.join(metrics)}")
    print(f"[chunk_size_performance] plot_ci={int(args.show_ci)}")
    print_summaries(summaries)
    for metric in metrics:
        output = args.out if args.metric else f"{args.out}_{metric}"
        png_path, pdf_path = plot(
            summaries=summaries,
            chunk_sizes=chunk_sizes,
            methods=methods,
            metric=metric,
            output=output,
            show_ci=args.show_ci,
            dpi=args.dpi,
        )
        print(f"[chunk_size_performance] wrote {png_path}")
        print(f"[chunk_size_performance] wrote {pdf_path}")


if __name__ == "__main__":
    main()
