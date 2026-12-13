#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
"""Plot Amphi and three baselines across random per-path loss rates."""

from __future__ import annotations

import argparse
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np
import pandas as pd
from scipy import stats as scipy_stats

try:
    from plot_config import (
        AXIS_LABEL_FONTSIZE,
        FIGURE_SIZES,
        apply_fixed_layout,
        PNG_DPI,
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
        PNG_DPI,
        SCATTER_MARKER_SIZE,
        XTICK_FONTSIZE,
        apply_plot_style,
        enable_quiet_mode,
        scatter_style,
    )


EXP_ROOT = Path(__file__).resolve().parents[2] / "result"
DEFAULT_STATS_DIR = (
    EXP_ROOT / "sensitivity_analyze" / "loss_rate"
)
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
KEY_COLUMNS = (
    "test_name",
    "group",
    "scene",
    "resource",
    "loss_rate",
    "repeat",
)

FIGURE_SIZE = FIGURE_SIZES["line"]
LINE_WIDTH = 5.0
MARKER_SIZE = SCATTER_MARKER_SIZE
AMPHI_MARKER_SIZE = SCATTER_MARKER_SIZE
ERR_LINE_WIDTH = LINE_WIDTH
ERR_CAP_SIZE = 6
ERR_CAP_THICK = LINE_WIDTH
SPINE_WIDTH = 1.2
GRID_LINE_WIDTH = 1.5

apply_plot_style()


@dataclass(frozen=True)
class Summary:
    method: str
    loss_rate: float
    n: int
    qoe: float
    qoe_ci: float
    waste: float
    waste_ci: float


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


def load_results(stats_dir: Path) -> pd.DataFrame:
    qoe_path = stats_dir / "qoe.csv"
    waste_path = stats_dir / "waste_rate.csv"
    for path in (qoe_path, waste_path):
        if not path.is_file():
            raise FileNotFoundError(f"missing result table: {path}")

    qoe = pd.read_csv(qoe_path)
    waste = pd.read_csv(waste_path)
    required_qoe = {"test_name", "group", "loss_rate", "avg_qoe"}
    required_waste = {
        "test_name", "group", "loss_rate", "avg_waste_rate"
    }
    if missing := required_qoe - set(qoe.columns):
        raise KeyError(f"{qoe_path} missing columns: {sorted(missing)}")
    if missing := required_waste - set(waste.columns):
        raise KeyError(f"{waste_path} missing columns: {sorted(missing)}")

    keys = [column for column in KEY_COLUMNS if column in qoe and column in waste]
    if qoe.duplicated(keys).any():
        raise ValueError(f"duplicate {qoe_path.name} keys: {keys}")
    if waste.duplicated(keys).any():
        raise ValueError(f"duplicate {waste_path.name} keys: {keys}")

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
    merged["loss_rate"] = pd.to_numeric(
        merged["loss_rate"], errors="coerce"
    )
    merged["qoe"] = pd.to_numeric(merged["avg_qoe"], errors="coerce")
    merged["waste"] = pd.to_numeric(
        merged["avg_waste_rate"], errors="coerce"
    ).clip(0.0, 1.0)
    return merged.dropna(
        subset=["method", "group", "loss_rate", "qoe", "waste"]
    ).copy()


def summarize(results: pd.DataFrame) -> List[Summary]:
    summaries: List[Summary] = []
    grouped = results.groupby(["method", "loss_rate"], sort=False)
    for (method, loss_rate), group in grouped:
        qoe, qoe_ci, n = mean_ci95(group["qoe"])
        waste, waste_ci, _ = mean_ci95(group["waste"])
        summaries.append(Summary(
            method=str(method),
            loss_rate=float(loss_rate),
            n=n,
            qoe=qoe,
            qoe_ci=qoe_ci,
            waste=waste,
            waste_ci=waste_ci,
        ))

    rank = {name: index for index, name in enumerate(METHOD_ORDER)}
    summaries.sort(key=lambda item: (
        item.loss_rate,
        rank.get(item.method, len(rank)),
        item.method,
    ))
    return summaries


def print_aligned_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    widths = [
        max(len(str(row[index])) for row in [headers, *rows])
        for index in range(len(headers))
    ]

    def format_row(row: Sequence[str]) -> str:
        cells = [str(row[0]).rjust(widths[0]), str(row[1]).ljust(widths[1])]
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
        f"{item.loss_rate * 100:g}%",
        item.method,
        str(item.n),
        f"{item.qoe:.3f} ± {item.qoe_ci:.3f}",
        f"{item.waste:.3f} ± {item.waste_ci:.3f}",
    ] for item in summaries]
    print("[loss_rate_performance] mean ± 95%CI")
    print_aligned_table(
        ["Loss Rate", "Method", "n", "QoE", "Waste Rate"], rows
    )


def output_paths(output: str) -> Tuple[Path, Path]:
    path = Path(output)
    base = path.with_suffix("") if path.suffix.lower() in {".png", ".pdf"} else path
    base.parent.mkdir(parents=True, exist_ok=True)
    return base.with_suffix(".png"), base.with_suffix(".pdf")


def plot_metric(
    summaries: Sequence[Summary],
    metric: str,
    ylabel: str,
    output: str,
    show_ci: Optional[bool],
) -> None:
    loss_rates = sorted({item.loss_rate for item in summaries})
    lookup = {
        (item.method, item.loss_rate): item for item in summaries
    }
    x = np.arange(len(loss_rates), dtype=float)
    fig, ax = plt.subplots(figsize=FIGURE_SIZE)
    plotted_values: List[float] = []
    plotted_upper: List[float] = []
    plotted_lower: List[float] = []
    for method in METHOD_ORDER:
        available = [
            lookup.get((method, loss_rate))
            for loss_rate in loss_rates
        ]
        valid_indices = [
            index for index, item in enumerate(available) if item is not None
        ]
        if not valid_indices:
            continue
        x_valid = x[valid_indices]
        points = [available[index] for index in valid_indices]
        y = np.asarray([getattr(item, metric) for item in points], dtype=float)
        yerr = np.asarray(
            [getattr(item, f"{metric}_ci") for item in points],
            dtype=float,
        )
        style = METHOD_STYLES[method]
        marker_size = AMPHI_MARKER_SIZE if method == "Amphi" else MARKER_SIZE
        draw_ci = method == "Amphi" if show_ci is None else show_ci
        ax.plot(
            x_valid,
            y,
            color=style["color"],
            marker=style["marker"],
            linewidth=LINE_WIDTH,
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

    if not plotted_values:
        raise ValueError("no matching method/loss-rate points to plot")
    y_min = min(plotted_lower)
    y_max = max(plotted_upper)
    y_span = max(y_max - y_min, 1e-6)
    ax.set_ylim(y_min - 0.12 * y_span, y_max + 0.14 * y_span)
    ax.yaxis.set_major_locator(mticker.MaxNLocator(nbins=5))
    if metric == "waste":
        ax.yaxis.set_major_formatter(mticker.FormatStrFormatter("%.2f"))

    ax.set_xlabel("Loss Rate (%)", fontsize=AXIS_LABEL_FONTSIZE, labelpad=6)
    ax.set_ylabel(ylabel, fontsize=AXIS_LABEL_FONTSIZE, labelpad=6)
    ax.set_xticks(x)
    ax.set_xticklabels(
        [f"{loss_rate * 100:g}" for loss_rate in loss_rates],
        fontsize=XTICK_FONTSIZE,
    )
    ax.tick_params(
        axis="y", labelsize=XTICK_FONTSIZE, width=2.0, length=8
    )
    ax.tick_params(axis="x", width=2.0, length=8)
    ax.grid(
        axis="y",
        linestyle="--",
        alpha=0.55,
        linewidth=GRID_LINE_WIDTH,
    )
    ax.set_axisbelow(True)
    ax.set_xlim(-0.35, len(loss_rates) - 0.65)
    for spine in ax.spines.values():
        spine.set_linewidth(SPINE_WIDTH)
        spine.set_color("black")

    apply_fixed_layout(fig, "line")

    png_path, pdf_path = output_paths(output)
    fig.savefig(png_path, dpi=PNG_DPI)
    fig.savefig(pdf_path)
    plt.close(fig)
    print(f"[loss_rate_performance] wrote {png_path} and {pdf_path}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Plot Dashlet, DeLoad, Gamora, and Amphi QoE/waste across "
            "loss rates."
        )
    )
    parser.add_argument(
        "stats_dir",
        nargs="?",
        default=str(DEFAULT_STATS_DIR),
        help=f"directory containing qoe.csv and waste_rate.csv; default: {DEFAULT_STATS_DIR}",
    )
    parser.add_argument(
        "-o", "--out", default="loss_rate_performance",
        help="output prefix; _qoe and _waste are appended",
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
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    enable_quiet_mode(args.quiet)
    results = load_results(Path(args.stats_dir))
    summaries = summarize(results)
    if not summaries:
        raise ValueError(f"no supported method rows found in {args.stats_dir}")
    ci_mode = (
        "amphi" if args.show_ci is None
        else "all" if args.show_ci
        else "none"
    )
    print(f"[loss_rate_performance] plot_ci={ci_mode}")
    print_summaries(summaries)
    plot_metric(
        summaries, "qoe", "QoE", f"{args.out}_qoe", args.show_ci
    )
    plot_metric(
        summaries,
        "waste",
        "Waste Rate",
        f"{args.out}_waste",
        args.show_ci,
    )


if __name__ == "__main__":
    main()
