#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
# -*- coding: utf-8 -*-

"""Plot QoE or score across congestion-control algorithms.

The visual style follows ``amphi_plot/sensitivity_analyze/cubic_bbr_BDP.py``.
The original Link Buffer/BDP categories are replaced with CCA names. Split
run_test.py result tables are loaded directly, and PNG/PDF are always written.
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
from scipy import stats as scipy_stats

try:
    from plot_config import (
        AXIS_LABEL_FONTSIZE,
        DENSE_XTICK_FONTSIZE,
        FIGURE_SIZES,
        apply_fixed_layout,
        SCATTER_MARKER_SIZE,
        YTICK_FONTSIZE,
        apply_plot_style,
        enable_quiet_mode,
        scatter_style,
    )
except ImportError:
    from .plot_config import (
        AXIS_LABEL_FONTSIZE,
        DENSE_XTICK_FONTSIZE,
        FIGURE_SIZES,
        apply_fixed_layout,
        SCATTER_MARKER_SIZE,
        YTICK_FONTSIZE,
        apply_plot_style,
        enable_quiet_mode,
        scatter_style,
    )


EXP_ROOT = Path(__file__).resolve().parents[2] / "result"
DEFAULT_STATS_DIR = EXP_ROOT / "sensitivity_analyze" / "ccas"

CCA_ORDER = ("BBR", "BBRv2", "CUBIC", "Reno", "Copa")
METHOD_ORDER = (
    "Dashlet",
    "Dashlet-Chorus",
    "DeLoad",
    "DeLoad-Chorus",
    "Gamora",
    "Gamora-Chorus",
    "Amphi",
)
DEFAULT_METHODS = ("Dashlet", "DeLoad", "Gamora", "Amphi")

METHOD_ALIASES = {
    "Dashlet": "Dashlet",
    "DA-X": "Dashlet",
    "Dashlet-XLINK": "Dashlet",
    "DA-C": "Dashlet-Chorus",
    "Dashlet-Chorus": "Dashlet-Chorus",
    "DeLoad": "DeLoad",
    "DE-X": "DeLoad",
    "DeLoad-XLINK": "DeLoad",
    "DE-C": "DeLoad-Chorus",
    "DeLoad-Chorus": "DeLoad-Chorus",
    "Gamora": "Gamora",
    "GA-X": "Gamora",
    "Gamora-XLINK": "Gamora",
    "GA-C": "Gamora-Chorus",
    "Gamora-Chorus": "Gamora-Chorus",
    "Amphi": "Amphi",
    "Amphi-S": "Amphi",
}
METHOD_ALIASES_CASEFOLD = {
    alias.casefold(): canonical for alias, canonical in METHOD_ALIASES.items()
}

METHOD_STYLES = {name: scatter_style(name) for name in METHOD_ORDER}

FIGURE_SIZE = FIGURE_SIZES["line"]
AXIS_LABEL_SIZE = AXIS_LABEL_FONTSIZE
TICK_LABEL_SIZE = YTICK_FONTSIZE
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
    "cca",
    "amphi_min_play_prob",
    "repeat",
)


@dataclass(frozen=True)
class Summary:
    method: str
    cca: str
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


def load_results(stats_dir: Path) -> pd.DataFrame:
    qoe_path = stats_dir / "qoe.csv"
    waste_path = stats_dir / "waste_rate.csv"
    for path in (qoe_path, waste_path):
        if not path.is_file():
            raise FileNotFoundError(f"missing result table: {path}")

    qoe = pd.read_csv(qoe_path)
    waste = pd.read_csv(waste_path)
    required_qoe = {"test_name", "group", "cca", "avg_qoe"}
    required_waste = {"test_name", "group", "cca", "avg_waste_rate"}
    if missing := required_qoe - set(qoe.columns):
        raise KeyError(f"{qoe_path} missing columns: {sorted(missing)}")
    if missing := required_waste - set(waste.columns):
        raise KeyError(f"{waste_path} missing columns: {sorted(missing)}")

    keys = [column for column in KEY_COLUMNS if column in qoe and column in waste]
    if qoe.duplicated(keys).any():
        raise ValueError(f"duplicate qoe.csv keys: {keys}")
    if waste.duplicated(keys).any():
        raise ValueError(f"duplicate waste_rate.csv keys: {keys}")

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
    merged["cca"] = merged["cca"].astype(str).str.strip()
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


def summarize(results: pd.DataFrame) -> List[Summary]:
    summaries: List[Summary] = []
    for (method, cca), group in results.groupby(["method", "cca"], sort=False):
        qoe, qoe_ci, n = mean_ci95(group["qoe"])
        waste, waste_ci, _ = mean_ci95(group["waste"])
        score, score_ci, _ = mean_ci95(group["score"])
        summaries.append(Summary(
            method=str(method),
            cca=str(cca),
            n=n,
            qoe=qoe,
            qoe_ci=qoe_ci,
            waste=waste,
            waste_ci=waste_ci,
            score=score,
            score_ci=score_ci,
        ))

    method_rank = {name: index for index, name in enumerate(METHOD_ORDER)}
    cca_rank = {name: index for index, name in enumerate(CCA_ORDER)}
    summaries.sort(key=lambda item: (
        cca_rank.get(item.cca, len(cca_rank)),
        item.cca.lower(),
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
        item.cca,
        item.method,
        str(item.n),
        f"{item.qoe:.3f} ± {item.qoe_ci:.3f}",
        f"{item.waste:.3f} ± {item.waste_ci:.3f}",
        f"{item.score:.3f} ± {item.score_ci:.3f}",
    ] for item in summaries]
    print("[cca_performance] mean ± 95%CI")
    print_aligned_table(
        ["CCA", "Method", "n", "QoE", "Waste Rate", "Score"],
        rows,
    )


def output_paths(output: str) -> Tuple[Path, Path]:
    path = Path(output)
    base = path.with_suffix("") if path.suffix.lower() in {".png", ".pdf"} else path
    return base.with_suffix(".png"), base.with_suffix(".pdf")


def plot(
    summaries: Sequence[Summary],
    cca_order: Sequence[str],
    methods: Sequence[str],
    metric: str,
    output: str,
    show_ci: Optional[bool],
    dpi: int,
) -> Tuple[Path, Path]:
    apply_plot_style()

    lookup: Dict[Tuple[str, str], Summary] = {
        (item.method, item.cca): item for item in summaries
    }
    x = np.arange(len(cca_order), dtype=float)
    fig, ax = plt.subplots(figsize=FIGURE_SIZE)
    value_attr = metric
    ci_attr = f"{metric}_ci"

    plotted_values: List[float] = []
    plotted_upper: List[float] = []
    plotted_lower: List[float] = []
    for method in methods:
        style = METHOD_STYLES.get(method, {"marker": "o", "color": "C0"})
        available = [lookup.get((method, cca)) for cca in cca_order]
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
    if not plotted_values:
        raise ValueError("no matching method/CCA points to plot")

    y_min = min(plotted_lower)
    y_max = max(plotted_upper)
    y_span = max(y_max - y_min, 1e-6)
    ax.set_ylim(y_min - 0.12 * y_span, y_max + 0.14 * y_span)
    ax.yaxis.set_major_locator(mticker.MaxNLocator(nbins=5))
    if metric == "waste":
        ax.yaxis.set_major_formatter(mticker.FormatStrFormatter("%.2f"))

    ax.set_xlabel(
        "Congestion Controllers",
        fontsize=AXIS_LABEL_SIZE,
        labelpad=6,
    )
    metric_labels = {
        "qoe": "QoE",
        "waste": "Waste Rate",
        "score": "Score",
    }
    ax.set_ylabel(metric_labels[metric],
                  fontsize=AXIS_LABEL_SIZE, labelpad=6)
    ax.set_xticks(x)
    ax.set_xticklabels(cca_order, fontsize=DENSE_XTICK_FONTSIZE)
    ax.tick_params(axis="y", labelsize=TICK_LABEL_SIZE, width=2.0, length=8)
    ax.tick_params(axis="x", width=2.0, length=8)
    ax.grid(
        axis="y", linestyle="--", alpha=0.55,
        linewidth=GRID_LINE_WIDTH,
    )
    ax.set_axisbelow(True)
    ax.set_xlim(-0.35, len(cca_order) - 0.65)
    for spine in ax.spines.values():
        spine.set_linewidth(SPINE_WIDTH)
        spine.set_color("black")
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
        description="Plot QoE or QoE/waste score across congestion-control algorithms."
    )
    parser.add_argument(
        "stats_dir",
        nargs="?",
        type=Path,
        default=DEFAULT_STATS_DIR,
        help="split CCA result directory",
    )
    parser.add_argument(
        "--methods",
        default=",".join(DEFAULT_METHODS),
        help="comma-separated method names in plot order (default: XLINK baselines and Amphi)",
    )
    parser.add_argument(
        "--ccas",
        default=",".join(CCA_ORDER),
        help="comma-separated CCA names in plot order",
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
    parser.add_argument("--out", default="cca_performance")
    parser.add_argument("--quiet", action="store_true", help="Only write figures.")
    return parser.parse_args()


def split_names(value: str, option: str) -> List[str]:
    names = [item.strip() for item in value.split(",") if item.strip()]
    if not names:
        raise ValueError(f"{option} must contain at least one name")
    return names


def main() -> None:
    args = parse_args()
    enable_quiet_mode(args.quiet)
    methods = split_names(args.methods, "--methods")
    ccas = split_names(args.ccas, "--ccas")
    results = load_results(args.stats_dir)
    if args.max_group is not None:
        results = results[results["group"] <= args.max_group].copy()
    results = results[
        results["method"].isin(methods) & results["cca"].isin(ccas)
    ].copy()
    if results.empty:
        raise SystemExit("no matching CCA result rows")

    summaries = summarize(results)
    print(f"[cca_performance] stats_dir={args.stats_dir}")
    print(f"[cca_performance] CCA order={', '.join(ccas)}")
    metrics = (args.metric,) if args.metric else ("qoe", "waste")
    print(f"[cca_performance] metrics={','.join(metrics)}")
    ci_mode = (
        "amphi" if args.show_ci is None
        else "all" if args.show_ci
        else "none"
    )
    print(f"[cca_performance] plot_ci={ci_mode}")
    print_summaries(summaries)
    for metric in metrics:
        output = args.out if args.metric else f"{args.out}_{metric}"
        png_path, pdf_path = plot(
            summaries=summaries,
            cca_order=ccas,
            methods=methods,
            metric=metric,
            output=output,
            show_ci=args.show_ci,
            dpi=args.dpi,
        )
        print(f"[cca_performance] wrote {png_path}")
        print(f"[cca_performance] wrote {pdf_path}")


if __name__ == "__main__":
    main()
