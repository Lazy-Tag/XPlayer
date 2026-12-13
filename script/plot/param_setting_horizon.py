#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
"""Plot Amphi QoE or score and SMDP runtime across planning horizons.

This is the split-result adapter for
``amphi_plot/sensitivity_analyze/param_setting_horizon_new.py``. It preserves
the reference aggregation and visual style while reading current
``run_test.py`` result directories.
"""

from __future__ import annotations

import argparse
import math
import warnings
from pathlib import Path
from typing import Iterable, List, Sequence, Tuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np
import pandas as pd
from matplotlib import font_manager
from mpl_toolkits.axes_grid1.inset_locator import inset_axes
from scipy import stats as scipy_stats

try:
    from plot_config import (
        ANNOTATION_FONTSIZE,
        AXIS_LABEL_FONTSIZE,
        FIGURE_SIZES,
        apply_fixed_layout,
        INSET_TICK_FONTSIZE,
        INSET_TITLE_FONTSIZE,
        PARAMETER_LINEWIDTH,
        PARAMETER_MARKER_SIZE,
        PARAMETER_STAR_SIZE,
        XTICK_FONTSIZE,
        apply_plot_style,
        enable_quiet_mode,
    )
except ImportError:
    from .plot_config import (
        ANNOTATION_FONTSIZE,
        AXIS_LABEL_FONTSIZE,
        FIGURE_SIZES,
        apply_fixed_layout,
        INSET_TICK_FONTSIZE,
        INSET_TITLE_FONTSIZE,
        PARAMETER_LINEWIDTH,
        PARAMETER_MARKER_SIZE,
        PARAMETER_STAR_SIZE,
        XTICK_FONTSIZE,
        apply_plot_style,
        enable_quiet_mode,
    )


EXP_ROOT = Path(__file__).resolve().parents[2] / "result"
DEFAULT_STATS_DIR = (
    EXP_ROOT / "sensitivity_analyze" / "smdp_horizon"
)

COLOR_LINE = "#305089"
COLOR_STAR = "#A43337"
COLOR_INSET = "#7373B9"
REFERENCE_FONT_FAMILY = "Calibri"
FALLBACK_FONT_FAMILY = "Arial"
REFERENCE_FONT_PATH = Path.home() / "Library" / "Fonts" / "Calibri Regular.ttf"
EPS = 1e-12

KEY_COLUMNS: Sequence[str] = (
    "test_name",
    "group",
    "scene",
    "horizon",
    "amphi_min_play_prob",
    "repeat",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Plot QoE or score and SMDP runtime across horizons from current "
            "run_test.py split results."
        )
    )
    parser.add_argument(
        "stats_dir",
        nargs="?",
        default=str(DEFAULT_STATS_DIR),
        help="directory containing qoe.csv and waste_rate.csv",
    )
    parser.add_argument(
        "--scene-col",
        default="group",
        help="column used as the equal-weight network group, default group",
    )
    parser.add_argument(
        "--test-name",
        default="Amphi",
        help="test_name filter, default Amphi; use 'all' to disable",
    )
    parser.add_argument(
        "--max-group",
        type=int,
        default=None,
        help="only include rows with group <= MAX_GROUP",
    )
    parser.add_argument(
        "--with-ci",
        action="store_true",
        help="draw 95%% confidence-interval error bars",
    )
    parser.add_argument(
        "--metric",
        choices=("qoe", "score"),
        default="qoe",
        help="metric plotted on the y-axis, default qoe",
    )
    parser.add_argument(
        "--norm-qoe",
        choices=("none", "max", "p99", "p95"),
        default="none",
        help="normalize row-level QoE by a global reference before scoring",
    )
    parser.add_argument(
        "--norm-score",
        choices=("none", "max", "p99", "p95"),
        default="none",
        help="normalize row-level score by a global reference",
    )
    parser.add_argument("--dpi", type=int, default=600)
    parser.add_argument(
        "-o",
        "--out",
        default=None,
        help=(
            "output prefix or .png/.pdf path; default is "
            "script/param_setting_horizon"
        ),
    )
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args()


def setup_style() -> None:
    apply_plot_style()


def mean_ci95(values: Iterable[float]) -> Tuple[float, float, int]:
    data = np.asarray(list(values), dtype=np.float64)
    data = data[np.isfinite(data)]
    n = int(data.size)
    if n == 0:
        return math.nan, math.nan, 0
    mean = float(data.mean())
    if n == 1:
        return mean, 0.0, n
    sem = float(data.std(ddof=1)) / math.sqrt(n)
    ci95 = float(scipy_stats.t.ppf(0.975, n - 1)) * sem
    return mean, ci95, n


def global_ref(values: np.ndarray, mode: str) -> float:
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return math.nan
    if mode == "max":
        return float(np.max(finite))
    if mode == "p99":
        return float(np.percentile(finite, 99))
    if mode == "p95":
        return float(np.percentile(finite, 95))
    raise ValueError(f"unsupported normalization mode: {mode}")


def output_paths(output: str | Path) -> Tuple[Path, Path]:
    path = Path(output)
    if path.suffix.lower() in {".png", ".pdf"}:
        path = path.with_suffix("")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path.with_suffix(".png"), path.with_suffix(".pdf")


def resolve_stats_dir(path: Path) -> Path:
    candidates = (
        path,
        path / "sensitivity_analyze" / "smdp_horizon",
    )
    for candidate in candidates:
        if ((candidate / "qoe.csv").is_file()
                and (candidate / "waste_rate.csv").is_file()):
            return candidate
    raise FileNotFoundError(
        f"cannot find qoe.csv and waste_rate.csv under {path} or its "
        "sensitivity_analyze/smdp_horizon directory"
    )


def load_results(stats_dir: Path) -> pd.DataFrame:
    qoe_path = stats_dir / "qoe.csv"
    waste_path = stats_dir / "waste_rate.csv"
    for path in (qoe_path, waste_path):
        if not path.is_file():
            raise FileNotFoundError(f"missing result table: {path}")

    qoe = pd.read_csv(qoe_path)
    waste = pd.read_csv(waste_path)
    qoe_required = {
        "test_name",
        "group",
        "horizon",
        "avg_qoe",
        "avg_smdp_cost_ms",
    }
    waste_required = {
        "test_name",
        "group",
        "horizon",
        "avg_waste_rate",
    }
    if missing := qoe_required - set(qoe.columns):
        raise KeyError(f"{qoe_path} missing columns: {sorted(missing)}")
    if missing := waste_required - set(waste.columns):
        raise KeyError(f"{waste_path} missing columns: {sorted(missing)}")

    keys = [
        column for column in KEY_COLUMNS
        if column in qoe.columns and column in waste.columns
    ]
    if qoe.duplicated(keys).any():
        raise ValueError(f"{qoe_path} has duplicate rows for keys {keys}")
    if waste.duplicated(keys).any():
        raise ValueError(f"{waste_path} has duplicate rows for keys {keys}")

    merged = qoe[keys + ["avg_qoe", "avg_smdp_cost_ms"]].merge(
        waste[keys + ["avg_waste_rate"]],
        on=keys,
        how="inner",
        validate="one_to_one",
    )
    if merged.empty:
        raise ValueError("qoe.csv and waste_rate.csv have no matching rows")

    for column in (
        "group",
        "horizon",
        "avg_qoe",
        "avg_waste_rate",
        "avg_smdp_cost_ms",
    ):
        merged[column] = pd.to_numeric(merged[column], errors="coerce")
    merged["avg_waste_rate"] = merged["avg_waste_rate"].clip(0.0, 1.0)
    return merged


def prepare_rows(frame: pd.DataFrame, args: argparse.Namespace) -> pd.DataFrame:
    data = frame.copy()
    if args.test_name.lower() != "all":
        data = data[data["test_name"].astype(str) == args.test_name].copy()
        if data.empty:
            raise ValueError(f"no rows found for test_name={args.test_name!r}")

    if args.scene_col not in data.columns:
        raise KeyError(f"missing scene/group column: {args.scene_col}")
    if args.max_group is not None:
        data = data[data["group"] <= args.max_group].copy()
        if data.empty:
            raise ValueError(f"no rows found with group <= {args.max_group}")

    data["plot_group"] = data[args.scene_col].astype(str)
    data["horizon_val"] = pd.to_numeric(data["horizon"], errors="coerce")
    data["qoe_val"] = pd.to_numeric(data["avg_qoe"], errors="coerce")
    data["waste_val"] = pd.to_numeric(
        data["avg_waste_rate"], errors="coerce"
    )
    data["time_val"] = pd.to_numeric(
        data["avg_smdp_cost_ms"], errors="coerce"
    )
    data = data.dropna(
        subset=(
            "plot_group",
            "horizon_val",
            "qoe_val",
            "waste_val",
            "time_val",
        )
    ).copy()
    if data.empty:
        raise ValueError("no valid group/horizon/QoE/waste/runtime rows")

    qoe_used = data["qoe_val"].to_numpy(dtype=np.float64)
    if args.norm_qoe != "none":
        ref = global_ref(qoe_used, args.norm_qoe)
        if not math.isfinite(ref) or abs(ref) < EPS:
            raise ValueError(f"invalid QoE normalization reference: {ref}")
        qoe_used = qoe_used / ref

    waste = data["waste_val"].to_numpy(dtype=np.float64)
    data["score"] = qoe_used * np.where(
        qoe_used > 0.0,
        1.0 - waste,
        1.0 + waste,
    )
    data = data[np.isfinite(data["score"].to_numpy(dtype=np.float64))].copy()
    if data.empty:
        raise ValueError("no finite scores after row-level calculation")

    if args.norm_score != "none":
        ref = global_ref(data["score"].to_numpy(dtype=np.float64),
                         args.norm_score)
        if not math.isfinite(ref) or abs(ref) < EPS:
            raise ValueError(f"invalid score normalization reference: {ref}")
        data["score"] = data["score"] / ref
    return data


def aggregate_rows(data: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame]:
    grouped = data.groupby(
        ["plot_group", "horizon_val"], as_index=False
    ).agg(
        score=("score", "mean"),
        qoe=("qoe_val", "mean"),
        waste=("waste_val", "mean"),
        runtime=("time_val", "mean"),
        n_runs=("score", "count"),
    )
    if grouped.empty:
        raise ValueError("(group, horizon) aggregation produced no rows")

    rows = []
    for horizon, subset in grouped.groupby("horizon_val", sort=True):
        score_mean, score_ci, n_group = mean_ci95(subset["score"])
        qoe_mean, qoe_ci, _ = mean_ci95(subset["qoe"])
        waste_mean, waste_ci, _ = mean_ci95(subset["waste"])
        runtime_mean, runtime_ci, _ = mean_ci95(subset["runtime"])
        rows.append({
            "horizon": float(horizon),
            "n_group": n_group,
            "score_mean": score_mean,
            "score_ci95": score_ci,
            "qoe_mean": qoe_mean,
            "qoe_ci95": qoe_ci,
            "waste_mean": waste_mean,
            "waste_ci95": waste_ci,
            "runtime_mean": runtime_mean,
            "runtime_ci95": runtime_ci,
        })
    summary = pd.DataFrame(rows).sort_values("horizon")
    if summary.empty:
        raise ValueError("cross-group horizon aggregation produced no rows")
    return grouped, summary


def plot(summary: pd.DataFrame,
         output: str | Path,
         dpi: int,
         with_ci: bool,
         metric: str) -> Tuple[Path, Path]:
    summary = summary[
        np.abs(summary["horizon"].to_numpy(dtype=float) - 0.7) > 1e-9
    ].copy()
    if summary.empty:
        raise ValueError("no horizon points remain after filtering h=0.7")

    x = summary["horizon"].to_numpy(dtype=float)
    metric_values = summary[f"{metric}_mean"].to_numpy(dtype=float)
    metric_ci = summary[f"{metric}_ci95"].to_numpy(dtype=float)
    runtime = summary["runtime_mean"].to_numpy(dtype=float)
    runtime_ci = summary["runtime_ci95"].to_numpy(dtype=float)

    fig, axis = plt.subplots(figsize=FIGURE_SIZES["parameter"])
    axis.plot(
        x,
        metric_values,
        color=COLOR_LINE,
        linewidth=PARAMETER_LINEWIDTH,
        marker="o",
        markersize=PARAMETER_MARKER_SIZE,
        markerfacecolor=COLOR_LINE,
        markeredgecolor=COLOR_LINE,
        zorder=3,
    )
    if with_ci:
        axis.errorbar(
            x,
            metric_values,
            yerr=metric_ci,
            fmt="none",
            ecolor="black",
            elinewidth=3.0,
            capsize=6,
            capthick=3.0,
            zorder=2,
        )

    target_horizon = 3.0
    target_index = int(np.argmin(np.abs(x - target_horizon)))
    if abs(x[target_index] - target_horizon) < 1e-6:
        target_x = float(x[target_index])
        target_y = float(metric_values[target_index])
        axis.scatter(
            [target_x],
            [target_y],
            marker="*",
            s=PARAMETER_STAR_SIZE,
            color=COLOR_STAR,
            edgecolor=COLOR_STAR,
            zorder=5,
        )
        axis.text(
            0.05,
            0.94,
            "h=3",
            transform=axis.transAxes,
            color=COLOR_STAR,
            fontsize=ANNOTATION_FONTSIZE,
            ha="left",
            va="top",
            zorder=6,
        )

    axis.set_xlabel("h", fontsize=AXIS_LABEL_FONTSIZE, labelpad=8)
    axis.set_ylabel(
        "QoE" if metric == "qoe" else "Score",
        fontsize=AXIS_LABEL_FONTSIZE,
        labelpad=8,
    )
    axis.tick_params(
        axis="both", labelsize=XTICK_FONTSIZE, width=1.5, length=6
    )
    axis.xaxis.set_major_locator(mticker.MaxNLocator(integer=True))
    axis.yaxis.set_major_locator(mticker.MaxNLocator(nbins=5))
    axis.grid(
        linestyle="--",
        alpha=0.55,
        which="major",
        axis="y",
        linewidth=1.5,
    )

    inset = inset_axes(
        axis,
        width="40%",
        height="36%",
        loc="lower left",
        bbox_to_anchor=(0.17, 0.08, 1.0, 0.9),
        bbox_transform=axis.transAxes,
        borderpad=1.0,
    )
    inset.plot(x, runtime, color=COLOR_INSET, linewidth=2.0, zorder=2)
    inset.scatter(x, runtime, color=COLOR_INSET, s=55, zorder=3)
    if with_ci:
        inset.errorbar(
            x,
            runtime,
            yerr=runtime_ci,
            fmt="none",
            ecolor=COLOR_INSET,
            elinewidth=1.6,
            capsize=3,
            capthick=1.6,
            zorder=2,
        )
    inset.set_yscale("log", base=10)
    inset.yaxis.set_major_locator(mticker.FixedLocator([1, 10.0, 100.0]))
    inset.yaxis.set_major_formatter(mticker.LogFormatterMathtext(base=10))
    inset.yaxis.set_minor_locator(mticker.NullLocator())
    inset.set_title("Runtime (ms)", fontsize=INSET_TITLE_FONTSIZE, pad=6)
    inset.tick_params(
        axis="both", labelsize=INSET_TICK_FONTSIZE, width=1.2, length=4
    )
    for tick_label in inset.get_yticklabels():
        tick_label.set_horizontalalignment("left")
        tick_label.set_x(-0.36)
    inset.xaxis.set_major_locator(mticker.MaxNLocator(integer=True))
    inset.grid(
        linestyle="--",
        alpha=0.35,
        which="major",
        axis="y",
        linewidth=1.2,
    )

    axis.set_xlim(float(np.min(x)) - 0.2, float(np.max(x)) + 0.2)
    metric_lower = metric_values - metric_ci if with_ci else metric_values
    metric_upper = metric_values + metric_ci if with_ci else metric_values
    metric_min = float(np.nanmin(metric_lower))
    metric_max = float(np.nanmax(metric_upper))
    metric_span = max(metric_max - metric_min, EPS)
    axis.set_ylim(
        metric_min - 0.15 * metric_span,
        metric_max + 0.15 * metric_span,
    )

    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore",
            message="This figure includes Axes that are not compatible",
        )
        apply_fixed_layout(fig, "parameter")
    png_path, pdf_path = output_paths(output)
    fig.savefig(png_path, dpi=dpi)
    fig.savefig(pdf_path)
    plt.close(fig)
    return png_path, pdf_path


def fmt_value(value: float) -> str:
    if math.isfinite(value) and abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:g}"


def fmt_mean_ci(mean: float, ci: float, digits: int) -> str:
    return f"{mean:.{digits}f} ± {ci:.{digits}f}"


def print_table(headers: List[str], rows: List[List[str]]) -> None:
    widths = [
        max(len(str(row[index])) for row in [headers] + rows)
        for index in range(len(headers))
    ]

    def format_row(row: List[str]) -> str:
        cells = [str(row[0]).ljust(widths[0])]
        cells.extend(
            str(row[index]).rjust(widths[index])
            for index in range(1, len(row))
        )
        return "  ".join(cells)

    print(format_row(headers))
    print(format_row(["-" * width for width in widths]))
    for row in rows:
        print(format_row(row))


def print_summary(args: argparse.Namespace,
                  data: pd.DataFrame,
                  grouped: pd.DataFrame,
                  summary: pd.DataFrame) -> None:
    print(f"stats_dir: {args.stats_dir}")
    print(f"test_name: {args.test_name}")
    print(f"rows: {len(data)}")
    print(f"groups: {data['plot_group'].nunique()}")
    print(f"(group,horizon) points: {len(grouped)}")
    if args.max_group is not None:
        print(f"max_group: {args.max_group}")
    print(f"with_ci: {int(args.with_ci)}")
    print(f"metric: {args.metric}")
    if args.norm_qoe != "none":
        print(f"norm_qoe: {args.norm_qoe}")
    if args.norm_score != "none":
        print(f"norm_score: {args.norm_score}")

    headers = [
        "Horizon",
        "n_group",
        "Score (mean ± 95%CI)",
        "QoE (mean ± 95%CI)",
        "Waste (mean ± 95%CI)",
        "Runtime ms (mean ± 95%CI)",
    ]
    rows: List[List[str]] = []
    for row in summary.itertuples(index=False):
        rows.append([
            fmt_value(float(row.horizon)),
            str(int(row.n_group)),
            fmt_mean_ci(float(row.score_mean), float(row.score_ci95), 4),
            fmt_mean_ci(float(row.qoe_mean), float(row.qoe_ci95), 3),
            fmt_mean_ci(float(row.waste_mean), float(row.waste_ci95), 3),
            fmt_mean_ci(
                float(row.runtime_mean), float(row.runtime_ci95), 3
            ),
        ])
    print_table(headers, rows)

    metric_mean_col = f"{args.metric}_mean"
    best_index = int(np.nanargmax(summary[metric_mean_col].to_numpy(dtype=float)))
    best = summary.iloc[best_index]
    print(
        "best: "
        f"h={fmt_value(float(best['horizon']))}, "
        f"{args.metric}={float(best[metric_mean_col]):.4f}"
    )


def main() -> None:
    args = parse_args()
    enable_quiet_mode(args.quiet)
    setup_style()
    stats_dir = resolve_stats_dir(Path(args.stats_dir))
    args.stats_dir = str(stats_dir)
    output = args.out or str(EXP_ROOT / "result_horizon")

    data = prepare_rows(load_results(stats_dir), args)
    grouped, summary = aggregate_rows(data)
    png_path, pdf_path = plot(
        summary, output, args.dpi, args.with_ci, args.metric
    )

    if not args.quiet:
        print_summary(args, data, grouped, summary)
    print(f"Saved PNG: {png_path}")
    print(f"Saved PDF: {pdf_path}")


if __name__ == "__main__":
    main()
