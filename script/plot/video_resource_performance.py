#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Plot QoE or score across video resources.

The visual style and command-line behavior follow ``cca_performance.py``.
Split ``qoe_test.py`` result tables are loaded directly, and PNG/PDF are
always written.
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
from scipy import stats as scipy_stats


EXP_ROOT = Path(__file__).resolve().parents[1]

RESOURCE_ORDER = ("BBB", "Daily", "Charge", "Coffee")
METHOD_ORDER = ("Dashlet", "DeLoad", "Gamora", "Amphi")

METHOD_ALIASES = {
    "Dashlet": "Dashlet",
    "DA-X": "Dashlet",
    "Dashlet-XLINK": "Dashlet",
    "DA-C": "Dashlet",
    "Dashlet-Chorus": "Dashlet",
    "DeLoad": "DeLoad",
    "DE-X": "DeLoad",
    "DeLoad-XLINK": "DeLoad",
    "DE-C": "DeLoad",
    "DeLoad-Chorus": "DeLoad",
    "Gamora": "Gamora",
    "GA-X": "Gamora",
    "Gamora-XLINK": "Gamora",
    "GA-C": "Gamora",
    "Gamora-Chorus": "Gamora",
    "Amphi": "Amphi",
    "Amphi-S": "Amphi",
}
METHOD_ALIASES_CASEFOLD = {
    alias.casefold(): canonical for alias, canonical in METHOD_ALIASES.items()
}

METHOD_STYLES = {
    "Dashlet": {"marker": "X", "color": "#305089"},
    "DeLoad": {"marker": "s", "color": "#7373B9"},
    "Gamora": {"marker": ">", "color": "#F4B664"},
    "Amphi": {"marker": "o", "color": "#A43337"},
}

FIGURE_SIZE = (5.0, 4.0)
AXIS_LABEL_SIZE = 24
TICK_LABEL_SIZE = 16
LINE_WIDTH = 5.0
MARKER_SIZE = 18
AMPHI_MARKER_SIZE = 18
ERR_LINE_WIDTH = LINE_WIDTH
ERR_CAP_SIZE = 6
ERR_CAP_THICK = LINE_WIDTH
SPINE_WIDTH = 1.2
GRID_LINE_WIDTH = 1.5
COLOR_ERR = "black"
FONT_FAMILY = "DejaVu Sans"

KEY_COLUMNS = (
    "test_name",
    "group",
    "scene",
    "horizon",
    "avg_smdp_cost_ms",
    "loss_rate",
    "link_buf",
    "recv_win",
    "I",
    "K",
    "smdp_k",
    "amphi_min_play_prob",
    "cold_start",
    "cca",
    "resource",
    "repeat",
)


@dataclass(frozen=True)
class Summary:
    method: str
    resource: str
    n: int
    qoe: float
    qoe_ci: float
    waste: float
    waste_ci: float
    score: float
    score_ci: float


def has_video_resource_results(path: Path) -> bool:
    qoe_path = path / "qoe.csv"
    waste_path = path / "waste_rate.csv"
    if not qoe_path.is_file() or not waste_path.is_file():
        return False
    try:
        qoe_columns = pd.read_csv(qoe_path, nrows=0).columns
        waste_columns = pd.read_csv(waste_path, nrows=0).columns
    except (OSError, pd.errors.ParserError):
        return False
    return "resource" in qoe_columns and "resource" in waste_columns


def latest_video_resource_stats_dir() -> Path:
    for path in sorted(EXP_ROOT.glob("stats_*"), reverse=True):
        if path.is_dir() and has_video_resource_results(path):
            return path
    raise FileNotFoundError(
        "no script/stats_* directory with video-resource results found"
    )


def resolve_stats_dir(path: Path | None) -> Path:
    stats_dir = path if path is not None else latest_video_resource_stats_dir()
    if not has_video_resource_results(stats_dir):
        raise FileNotFoundError(
            f"{stats_dir} must contain qoe.csv and waste_rate.csv with a "
            "resource column"
        )
    return stats_dir


def mean_ci95(values: Iterable[float]) -> Tuple[float, float, int]:
    array = np.asarray(list(values), dtype=np.float64)
    array = array[np.isfinite(array)]
    count = int(array.size)
    if count == 0:
        return math.nan, math.nan, 0
    mean = float(array.mean())
    if count == 1:
        return mean, 0.0, count
    sem = float(array.std(ddof=1)) / math.sqrt(count)
    halfwidth = float(scipy_stats.t.ppf(0.975, count - 1)) * sem
    return mean, halfwidth, count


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
    required_qoe = {"test_name", "group", "resource", "avg_qoe"}
    required_waste = {
        "test_name",
        "group",
        "resource",
        "avg_waste_rate",
    }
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
    merged["resource"] = merged["resource"].astype(str).str.strip()
    merged["group"] = pd.to_numeric(merged["group"], errors="coerce")
    merged["qoe"] = pd.to_numeric(merged["avg_qoe"], errors="coerce")
    merged["waste"] = pd.to_numeric(
        merged["avg_waste_rate"], errors="coerce"
    ).clip(0.0, 1.0)
    merged = merged.dropna(subset=["method", "group", "qoe", "waste"])
    merged = merged[
        (merged["resource"] != "")
        & (merged["resource"].str.lower() != "nan")
    ].copy()
    merged["score"] = score_rows(
        merged["qoe"].to_numpy(dtype=np.float64),
        merged["waste"].to_numpy(dtype=np.float64),
    )
    return merged


def summarize(
    results: pd.DataFrame,
    resource_order: Sequence[str],
) -> List[Summary]:
    summaries: List[Summary] = []
    for (method, resource), group in results.groupby(
        ["method", "resource"], sort=False
    ):
        qoe, qoe_ci, count = mean_ci95(group["qoe"])
        waste, waste_ci, _ = mean_ci95(group["waste"])
        score, score_ci, _ = mean_ci95(group["score"])
        summaries.append(Summary(
            method=str(method),
            resource=str(resource),
            n=count,
            qoe=qoe,
            qoe_ci=qoe_ci,
            waste=waste,
            waste_ci=waste_ci,
            score=score,
            score_ci=score_ci,
        ))

    method_rank = {name: index for index, name in enumerate(METHOD_ORDER)}
    resource_rank = {name: index for index, name in enumerate(resource_order)}
    summaries.sort(key=lambda item: (
        resource_rank.get(item.resource, len(resource_rank)),
        item.resource.lower(),
        method_rank.get(item.method, len(method_rank)),
        item.method.lower(),
    ))
    return summaries


def print_aligned_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
) -> None:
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
        item.resource,
        item.method,
        str(item.n),
        f"{item.qoe:.3f} ± {item.qoe_ci:.3f}",
        f"{item.waste:.3f} ± {item.waste_ci:.3f}",
        f"{item.score:.3f} ± {item.score_ci:.3f}",
    ] for item in summaries]
    print("[video_resource_performance] mean ± 95%CI")
    print_aligned_table(
        ["Resource", "Method", "n", "QoE", "Waste Rate", "Score"],
        rows,
    )


def resource_tick_label(resource: str) -> str:
    if resource.lower() == "bbb":
        return "BBB"
    if resource.lower() == "mix":
        return "Mix"
    if ":" not in resource:
        return "\n".join(part.title() for part in resource.split("-"))
    catalog, video_id = resource.split(":", 1)
    catalog_label = "4K" if catalog.lower() == "4k" else catalog.upper()
    video_label = "\n".join(part.title() for part in video_id.split("-"))
    return f"{video_label}\n({catalog_label})"


def output_paths(output: str) -> Tuple[Path, Path]:
    path = Path(output)
    base = path.with_suffix("") if path.suffix.lower() in {".png", ".pdf"} else path
    return base.with_suffix(".png"), base.with_suffix(".pdf")


def plot(
    summaries: Sequence[Summary],
    resource_order: Sequence[str],
    methods: Sequence[str],
    metric: str,
    output: str,
    show_ci: bool,
    dpi: int,
) -> Tuple[Path, Path]:
    plt.rcParams["font.family"] = FONT_FAMILY
    plt.rcParams["axes.unicode_minus"] = False

    lookup: Dict[Tuple[str, str], Summary] = {
        (item.method, item.resource): item for item in summaries
    }
    x = np.arange(len(resource_order), dtype=float)
    fig, ax = plt.subplots(figsize=FIGURE_SIZE)
    value_attr = metric
    ci_attr = f"{metric}_ci"

    plotted_values: List[float] = []
    plotted_upper: List[float] = []
    plotted_lower: List[float] = []
    for method in methods:
        style = METHOD_STYLES.get(method, {"marker": "o", "color": "C0"})
        available = [lookup.get((method, resource)) for resource in resource_order]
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

    if not plotted_values:
        raise ValueError("no matching method/video-resource points to plot")

    y_min = min(plotted_lower)
    y_max = max(plotted_upper)
    y_span = max(y_max - y_min, 1e-6)
    ax.set_ylim(y_min - 0.12 * y_span, y_max + 0.24 * y_span)
    ax.yaxis.set_major_locator(mticker.MaxNLocator(nbins=5))

    ax.set_xlabel("Video Source", fontsize=AXIS_LABEL_SIZE, labelpad=6)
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
        [resource_tick_label(resource) for resource in resource_order],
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
    ax.set_xlim(-0.35, len(resource_order) - 0.65)
    for spine in ax.spines.values():
        spine.set_linewidth(SPINE_WIDTH)
        spine.set_color("black")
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
        description="Plot QoE or QoE/waste score across video resources."
    )
    parser.add_argument(
        "stats_dir",
        nargs="?",
        type=Path,
        help=(
            "split result directory; default: latest script/stats_* directory "
            "with video-resource results"
        ),
    )
    parser.add_argument(
        "--methods",
        default=",".join(METHOD_ORDER),
        help="comma-separated method names in plot order",
    )
    parser.add_argument(
        "--resources",
        default=None,
        help=(
            "comma-separated resource labels in plot order; default: order "
            "detected from the result tables"
        ),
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
    parser.add_argument("--out", default="video_resource_performance")
    return parser.parse_args()


def split_names(value: str, option: str) -> List[str]:
    names = [item.strip() for item in value.split(",") if item.strip()]
    if not names:
        raise ValueError(f"{option} must contain at least one name")
    if len(names) != len(set(names)):
        raise ValueError(f"{option} contains duplicate names")
    return names


def main() -> None:
    args = parse_args()
    stats_dir = resolve_stats_dir(args.stats_dir)
    methods = split_names(args.methods, "--methods")
    results = load_results(stats_dir)
    detected_resources = results["resource"].drop_duplicates().tolist()
    default_resources = [
        resource for resource in RESOURCE_ORDER
        if resource in detected_resources
    ]
    default_resources.extend(
        resource for resource in detected_resources
        if resource not in default_resources
    )
    resources = (
        split_names(args.resources, "--resources")
        if args.resources is not None
        else default_resources
    )
    if args.max_group is not None:
        results = results[results["group"] <= args.max_group].copy()
    results = results[
        results["method"].isin(methods)
        & results["resource"].isin(resources)
    ].copy()
    if results.empty:
        raise SystemExit("no matching video-resource result rows")

    summaries = summarize(results, resources)
    print(f"[video_resource_performance] stats_dir={stats_dir}")
    print(
        "[video_resource_performance] resources="
        + ", ".join(resources)
    )
    metrics = (args.metric,) if args.metric else ("qoe", "waste")
    print(f"[video_resource_performance] metrics={','.join(metrics)}")
    print(f"[video_resource_performance] plot_ci={int(args.show_ci)}")
    print_summaries(summaries)
    for metric in metrics:
        output = args.out if args.metric else f"{args.out}_{metric}"
        png_path, pdf_path = plot(
            summaries=summaries,
            resource_order=resources,
            methods=methods,
            metric=metric,
            output=output,
            show_ci=args.show_ci,
            dpi=args.dpi,
        )
        print(f"[video_resource_performance] wrote {png_path}")
        print(f"[video_resource_performance] wrote {pdf_path}")


if __name__ == "__main__":
    main()
