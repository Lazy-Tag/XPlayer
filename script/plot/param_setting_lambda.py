#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
# -*- coding: utf-8 -*-
"""Plot score or QoE vs ACK-scheduler lambda for result directories.

This is the current split-result adapter for
``amphi_plot/sensitivity_analyze/param_setting_K_new.py``. Legacy result
tables that still use the ``K`` column remain available through ``--icol K``.
The score semantics remain:

    score = qoe * (1 - waste) if qoe > 0 else qoe * (1 + waste)

By default, each row score is computed from row-level QoE and waste columns.
With --per-video-score, each paired video in qoe_details and
waste_rate_details gets its own score first, then those video scores are
averaged per row. Rows are then averaged within (input source, group, lambda),
and the plot reports an equal-weight mean across those test points for each
lambda value. Matching group values from different inputs remain separate test
points.
"""

from __future__ import annotations

import argparse
import glob
import json
import math
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np
import pandas as pd

try:
    from plot_config import (
        ANNOTATION_FONTSIZE,
        AXIS_LABEL_FONTSIZE,
        FIGURE_SIZES,
        apply_fixed_layout,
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
        PARAMETER_LINEWIDTH,
        PARAMETER_MARKER_SIZE,
        PARAMETER_STAR_SIZE,
        XTICK_FONTSIZE,
        apply_plot_style,
        enable_quiet_mode,
    )

try:
    from scipy import stats as scipy_stats
except Exception:  # pragma: no cover - scipy is optional for plotting.
    scipy_stats = None

try:
    from matplotlib import font_manager
except Exception:  # pragma: no cover - matplotlib always provides it normally.
    font_manager = None


RESULT_KEY_COLUMNS = [
    "test_name",
    "group",
    "scene",
    "horizon",
    "avg_smdp_cost_ms",
    "loss_rate",
    "link_buf",
    "recv_win",
    "I",
    "lambda",
    "K",
    "smdp_k",
    "smdp_run_interval_ms",
    "amphi_min_play_prob",
    "cold_start",
    "repeat",
]

LABELS: Dict[str, str] = {
    "K": "λ",
    "score": "Score",
    "qoe": "QoE",
    "waste_rate": "Waste Rate",
}

COLOR = "#305089"
STAR = "#A43337"
EPS = 1e-12
INPUT_SOURCE_COLUMN = "_input_source"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Plot score vs ACK-scheduler lambda from run_test.py results, "
            "compatible with param_setting_K_new.py semantics."
        )
    )
    parser.add_argument(
        "inputs",
        nargs="+",
        help="stats_* directories, merged CSVs, qoe.csv files, or glob patterns.",
    )
    parser.add_argument(
        "--scene-col",
        default="group",
        help="Column used as the network-trace/group key, default group.",
    )
    parser.add_argument(
        "--icol",
        default="lambda",
        help="lambda sweep column name, default lambda; legacy data can use K",
    )
    parser.add_argument(
        "--qcol",
        default=None,
        help="QoE column. Default auto-detects qoe or avg_qoe.",
    )
    parser.add_argument(
        "--wcol",
        default=None,
        help="Waste column. Default auto-detects waste_rate or avg_waste_rate.",
    )
    parser.add_argument(
        "--test-name",
        default="Amphi",
        help="Filter test_name, default Amphi; use 'all' to disable.",
    )
    parser.add_argument(
        "--metric",
        choices=("score", "qoe"),
        default="qoe",
        help="Metric plotted on the y-axis, default qoe.",
    )
    parser.add_argument(
        "--max-group",
        type=int,
        default=None,
        help="Only include rows with group <= MAX_GROUP.",
    )
    parser.add_argument(
        "--norm-qoe",
        default="none",
        choices=["none", "max", "p99", "p95"],
        help="Normalize per-row QoE by a global reference before scoring.",
    )
    parser.add_argument(
        "--norm-score",
        default="none",
        choices=["none", "max", "p99", "p95"],
        help="Normalize per-row score by a global reference after scoring.",
    )
    parser.add_argument(
        "--per-video-score",
        action="store_true",
        help=(
            "compute score for each paired video in qoe_details and "
            "waste_rate_details, then average those video scores per row"
        ),
    )
    parser.add_argument(
        "--xlog",
        action="store_true",
        help="Use a log10 x-axis.",
    )
    parser.add_argument(
        "--ylim",
        default=None,
        help="Optional y-axis limits as MIN,MAX.",
    )
    parser.add_argument("--dpi", type=int, default=600)
    parser.add_argument(
        "-o",
        "--out",
        default="result_lambda.png",
        help="Output PNG/PDF path prefix or .png/.pdf path.",
    )
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args()


def setup_style() -> None:
    apply_plot_style()


def expand_inputs(inputs: Sequence[str]) -> List[Path]:
    paths: List[Path] = []
    for item in inputs:
        matches = [Path(p) for p in glob.glob(item)]
        paths.extend(matches if matches else [Path(item)])

    seen = set()
    out: List[Path] = []
    for path in paths:
        key = path.resolve()
        if key in seen:
            continue
        seen.add(key)
        out.append(path)
    return out


def normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    if "avg_qoe" in df.columns and "qoe" not in df.columns:
        df["qoe"] = df["avg_qoe"]
    if "avg_waste_rate" in df.columns and "waste_rate" not in df.columns:
        df["waste_rate"] = df["avg_waste_rate"]
    return df


def read_csv_table(path: Path, table_name: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    if "details" in df.columns:
        df = df.rename(columns={"details": f"{table_name}_details"})
    return normalize_columns(df)


def merge_result_tables(left: pd.DataFrame,
                        right: pd.DataFrame) -> pd.DataFrame:
    keys = [
        col for col in RESULT_KEY_COLUMNS
        if col in left.columns and col in right.columns
    ]
    if not keys:
        raise KeyError("result tables have no shared result keys")

    left_cols = keys + [col for col in left.columns if col not in keys]
    right_cols = keys + [col for col in right.columns if col not in keys]
    left = left[left_cols]
    right = right[right_cols]

    overlap = [
        col for col in right.columns
        if col in left.columns and col not in keys
    ]
    right = right.drop(columns=overlap)
    return normalize_columns(pd.merge(left, right, on=keys, how="inner"))


def merge_qoe_waste(qoe: pd.DataFrame, waste: pd.DataFrame) -> pd.DataFrame:
    return merge_result_tables(qoe, waste)


def load_result_path(path: Path) -> pd.DataFrame:
    if path.is_dir():
        qoe_path = path / "qoe.csv"
        waste_path = path / "waste_rate.csv"
        if not qoe_path.exists() or not waste_path.exists():
            raise FileNotFoundError(f"{path} must contain qoe.csv and waste_rate.csv")
        merged = merge_qoe_waste(
            read_csv_table(qoe_path, "qoe"),
            read_csv_table(waste_path, "waste_rate"),
        )
        transport_path = path / "transport.csv"
        if transport_path.exists():
            merged = merge_result_tables(
                merged,
                read_csv_table(transport_path, "transport"),
            )
        return merged

    if path.suffix.lower() != ".csv":
        raise ValueError(f"unsupported input path: {path}")

    if path.name == "qoe.csv" and (path.parent / "waste_rate.csv").exists():
        merged = merge_qoe_waste(
            read_csv_table(path, "qoe"),
            read_csv_table(path.parent / "waste_rate.csv", "waste_rate"),
        )
        transport_path = path.parent / "transport.csv"
        if transport_path.exists():
            merged = merge_result_tables(
                merged,
                read_csv_table(transport_path, "transport"),
            )
        return merged

    return normalize_columns(pd.read_csv(path))


def load_results(inputs: Sequence[str]) -> pd.DataFrame:
    frames: List[pd.DataFrame] = []
    for path in expand_inputs(inputs):
        frame = load_result_path(path).copy()
        frame[INPUT_SOURCE_COLUMN] = str(path.resolve())
        frames.append(frame)
    if not frames:
        raise ValueError("no input data loaded")
    return normalize_columns(pd.concat(frames, ignore_index=True, sort=False))


def pick_column(df: pd.DataFrame,
                requested: Optional[str],
                candidates: Sequence[str],
                label: str) -> str:
    if requested:
        if requested not in df.columns:
            raise KeyError(f"missing {label} column: {requested}")
        return requested

    for col in candidates:
        if col in df.columns:
            return col
    raise KeyError(f"missing {label} column; tried {', '.join(candidates)}")


def filter_max_group(df: pd.DataFrame, max_group: int | None) -> pd.DataFrame:
    if max_group is None:
        return df
    if "group" not in df.columns:
        raise KeyError("--max-group requires a group column")

    groups = pd.to_numeric(df["group"], errors="coerce")
    out = df[groups <= max_group].copy()
    if out.empty:
        raise ValueError(f"no rows found with group <= {max_group}")
    return out


def to_float_series(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce")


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
    raise ValueError(f"bad normalization mode: {mode}")


def detect_detail_column(df: pd.DataFrame,
                         candidates: Sequence[str],
                         label: str) -> str:
    for col in candidates:
        if col in df.columns:
            return col
    raise KeyError(
        f"--per-video-score requires {label} details column; "
        f"tried {', '.join(candidates)}"
    )


def parse_detail_items(cell: object) -> List[Dict[str, object]]:
    if cell is None:
        return []
    if isinstance(cell, float) and pd.isna(cell):
        return []
    try:
        items = json.loads(str(cell))
    except Exception:
        return []
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


def finite_float(value: object) -> Optional[float]:
    try:
        out = float(value)
    except Exception:
        return None
    return out if math.isfinite(out) else None


def serialized_numeric_mean(cell: object) -> float:
    if cell is None:
        return math.nan
    if isinstance(cell, float) and math.isnan(cell):
        return math.nan
    if isinstance(cell, (list, tuple, np.ndarray)):
        raw_values = cell
    else:
        text = str(cell).strip().strip("[]")
        raw_values = text.replace(",", " ").split()

    values = [
        value
        for raw_value in raw_values
        if (value := finite_float(raw_value)) is not None
    ]
    return float(np.mean(values)) if values else math.nan


def keyed_detail_values(items: List[Dict[str, object]],
                        value_key: str) -> Dict[object, float]:
    values: Dict[object, float] = {}
    for pos, item in enumerate(items):
        value = finite_float(item.get(value_key))
        if value is None:
            continue
        key = item.get("video", pos)
        values[key] = value
    return values


def paired_video_values(qoe_cell: object,
                        waste_cell: object) -> List[Tuple[float, float]]:
    q_items = parse_detail_items(qoe_cell)
    w_items = parse_detail_items(waste_cell)
    q_by_video = keyed_detail_values(q_items, "qoe")
    w_by_video = keyed_detail_values(w_items, "waste_rate")
    pairs: List[Tuple[float, float]] = []
    for key in q_by_video.keys() & w_by_video.keys():
        pairs.append((q_by_video[key], w_by_video[key]))
    return pairs


def score_values(qoe_values: np.ndarray, waste_values: np.ndarray) -> np.ndarray:
    return qoe_values * np.where(qoe_values > 0.0, 1.0 - waste_values,
                                 1.0 + waste_values)


def mean_ci95(values: Iterable[float]) -> Tuple[float, float, int]:
    arr = np.asarray(list(values), dtype=float)
    arr = arr[np.isfinite(arr)]
    n = int(arr.size)
    if n == 0:
        return math.nan, math.nan, 0
    mean = float(np.mean(arr))
    if n <= 1:
        return mean, 0.0, n
    sem = float(np.std(arr, ddof=1)) / math.sqrt(n)
    if scipy_stats is not None:
        half = float(scipy_stats.t.ppf(0.975, n - 1) * sem)
    else:
        half = 1.96 * sem
    return mean, half, n


def fmt_value(value: object) -> str:
    try:
        x = float(value)
    except Exception:
        return str(value)
    if math.isfinite(x) and abs(x - round(x)) < 1e-9:
        return str(int(round(x)))
    return f"{x:g}"


def fmt_mean_ci(mean: float, ci: float, nd: int = 4) -> str:
    if not (math.isfinite(mean) and math.isfinite(ci)):
        return "-"
    return f"{mean:.{nd}f} ± {ci:.{nd}f}"


def print_table(headers: List[str], rows: List[List[str]]) -> None:
    widths = [
        max(len(str(row[i])) for row in [headers] + rows)
        for i in range(len(headers))
    ]

    def fmt_row(row: List[str]) -> str:
        cells = [str(row[0]).ljust(widths[0])]
        cells.extend(str(row[i]).rjust(widths[i]) for i in range(1, len(row)))
        return "  ".join(cells)

    print(fmt_row(headers))
    print(fmt_row(["-" * width for width in widths]))
    for row in rows:
        print(fmt_row(row))


def build_score_dataframe(
    args: argparse.Namespace,
) -> Tuple[pd.DataFrame, str, str, Optional[str]]:
    df = load_results(args.inputs)
    df = filter_max_group(df, args.max_group)

    if args.test_name.lower() != "all":
        if "test_name" not in df.columns:
            raise KeyError("--test-name requires a test_name column")
        df = df[df["test_name"].astype(str) == args.test_name].copy()
        if df.empty:
            raise ValueError(f"no rows found for test_name={args.test_name!r}")

    if args.scene_col not in df.columns:
        raise KeyError(f"missing scene/group column: {args.scene_col}")
    if args.icol == "lambda" and args.icol not in df.columns and "K" in df.columns:
        args.icol = "K"
    if args.icol not in df.columns:
        raise KeyError(f"missing lambda column: {args.icol}")

    qcol = pick_column(df, args.qcol, ("qoe", "avg_qoe"), "QoE")
    wcol = pick_column(
        df, args.wcol, ("waste_rate", "avg_waste_rate", "waste", "wasteRate"),
        "waste",
    )
    ack_owd_col = next(
        (column for column in ("ack_owd", "ack owd") if column in df.columns),
        None,
    )

    out = df.copy()
    out["plot_group"] = out[args.scene_col].astype(str)
    out["K_val"] = to_float_series(out[args.icol])
    out["qoe_val"] = to_float_series(out[qcol])
    out["waste_val"] = to_float_series(out[wcol])
    out["ack_owd_val"] = (
        out[ack_owd_col].map(serialized_numeric_mean)
        if ack_owd_col is not None
        else np.nan
    )
    out = out.dropna(subset=["plot_group", "K_val", "qoe_val", "waste_val"])
    if out.empty:
        raise ValueError(
            "no valid rows after cleaning group/lambda/QoE/waste columns"
        )

    if args.per_video_score:
        qdetail_col = detect_detail_column(
            out, ("qoe_details", "details"), "QoE")
        wdetail_col = detect_detail_column(
            out, ("waste_rate_details", "waste_details"), "waste-rate")

        paired_by_row: Dict[int, List[Tuple[float, float]]] = {}
        all_video_qoes: List[float] = []
        for idx, row in out.iterrows():
            pairs = paired_video_values(row[qdetail_col], row[wdetail_col])
            if not pairs:
                continue
            paired_by_row[idx] = pairs
            all_video_qoes.extend(q for q, _w in pairs)

        if not paired_by_row:
            raise ValueError(
                "no paired qoe_details/waste_rate_details videos found for "
                "--per-video-score"
            )

        if args.norm_qoe != "none":
            ref = global_ref(np.asarray(all_video_qoes, dtype=float),
                             args.norm_qoe)
            if not math.isfinite(ref) or abs(ref) < EPS:
                raise ValueError(f"invalid QoE normalization reference: {ref}")
        else:
            ref = 1.0

        row_scores: Dict[int, float] = {}
        row_video_counts: Dict[int, int] = {}
        row_qoes: Dict[int, float] = {}
        row_wastes: Dict[int, float] = {}
        for idx, pairs in paired_by_row.items():
            q_raw = np.asarray([v[0] for v in pairs], dtype=float)
            w = np.asarray([v[1] for v in pairs], dtype=float)
            q = q_raw / ref
            valid = np.isfinite(q_raw) & np.isfinite(w)
            q_raw = q_raw[valid]
            q = q[valid]
            w = w[valid]
            scores = score_values(q, w)
            scores = scores[np.isfinite(scores)]
            if scores.size == 0:
                continue
            row_scores[idx] = float(np.mean(scores))
            row_video_counts[idx] = int(scores.size)
            row_qoes[idx] = float(np.mean(q_raw))
            row_wastes[idx] = float(np.mean(w))

        out = out.loc[list(row_scores.keys())].copy()
        out["score"] = pd.Series(row_scores)
        out["video_score_n"] = pd.Series(row_video_counts)
        out["qoe_val"] = pd.Series(row_qoes)
        out["waste_val"] = pd.Series(row_wastes)
    else:
        if args.norm_qoe != "none":
            ref = global_ref(out["qoe_val"].to_numpy(dtype=float),
                             args.norm_qoe)
            if not math.isfinite(ref) or abs(ref) < EPS:
                raise ValueError(f"invalid QoE normalization reference: {ref}")
            q = out["qoe_val"].to_numpy(dtype=float) / ref
        else:
            q = out["qoe_val"].to_numpy(dtype=float)

        w = out["waste_val"].to_numpy(dtype=float)
        out["score"] = score_values(q, w)

    out = out[np.isfinite(out["score"].to_numpy(dtype=float))].copy()
    if out.empty:
        raise ValueError("no valid rows after score calculation")

    if args.norm_score != "none":
        ref = global_ref(out["score"].to_numpy(dtype=float), args.norm_score)
        if not math.isfinite(ref) or abs(ref) < EPS:
            raise ValueError(f"invalid score normalization reference: {ref}")
        out["score"] = out["score"] / ref

    return out, qcol, wcol, ack_owd_col


def aggregate_for_plot(df: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame]:
    point_keys = ["plot_group", "K_val"]
    if INPUT_SOURCE_COLUMN in df.columns:
        point_keys.insert(0, INPUT_SOURCE_COLUMN)

    df_gk = df.groupby(point_keys, as_index=False).agg(
        score=("score", "mean"),
        qoe=("qoe_val", "mean"),
        waste=("waste_val", "mean"),
        ack_owd=("ack_owd_val", "mean"),
        n_runs=("score", "count"),
    )
    if df_gk.empty:
        raise ValueError("(input, group, lambda) aggregation produced no rows")

    rows: List[Dict[str, float]] = []
    for k_val, subset in df_gk.groupby("K_val", sort=True):
        score_mean, score_ci, n_point = mean_ci95(subset["score"])
        qoe_mean, qoe_ci, _ = mean_ci95(subset["qoe"])
        waste_mean, waste_ci, _ = mean_ci95(subset["waste"])
        ack_owd_mean, ack_owd_ci, _ = mean_ci95(subset["ack_owd"])
        rows.append({
            "K_val": float(k_val),
            "score_mean": score_mean,
            "score_ci95": score_ci,
            "qoe_mean": qoe_mean,
            "qoe_ci95": qoe_ci,
            "waste_mean": waste_mean,
            "waste_ci95": waste_ci,
            "ack_owd_mean": ack_owd_mean,
            "ack_owd_ci95": ack_owd_ci,
            # Keep the historical internal column name for callers that use
            # aggregate_for_plot(); it now counts source-qualified points.
            "n_group": float(n_point),
        })

    df_plot = pd.DataFrame(rows).sort_values("K_val")
    if df_plot.empty:
        raise ValueError("final lambda aggregation produced no rows")
    return df_gk, df_plot


def output_paths(output: str) -> Tuple[Path, Path]:
    path = Path(output)
    if path.suffix.lower() in {".png", ".pdf"}:
        base = path.with_suffix("")
    else:
        base = path
    base.parent.mkdir(parents=True, exist_ok=True)
    return base.with_suffix(".png"), base.with_suffix(".pdf")


def parse_ylim(raw: str | None) -> Tuple[float, float] | None:
    if not raw:
        return None
    parts = [p.strip() for p in raw.split(",", 1)]
    if len(parts) != 2:
        raise ValueError("--ylim must be MIN,MAX")
    lo, hi = float(parts[0]), float(parts[1])
    if not hi > lo:
        raise ValueError("--ylim MAX must be greater than MIN")
    return lo, hi


def plot_score(df_plot: pd.DataFrame,
               args: argparse.Namespace,
               ylim: Tuple[float, float] | None) -> Tuple[Path, Path]:
    x = df_plot["K_val"].to_numpy(dtype=float)
    metric_mean_col = f"{args.metric}_mean"
    y = df_plot[metric_mean_col].to_numpy(dtype=float)
    if x.size == 0 or y.size == 0:
        raise ValueError("no data to plot")

    idx_star = int(np.nanargmax(y))

    fig, ax = plt.subplots(figsize=FIGURE_SIZES["parameter"])
    ax.plot(
        x,
        y,
        color=COLOR,
        linewidth=PARAMETER_LINEWIDTH,
        marker="o",
        markersize=PARAMETER_MARKER_SIZE,
        markerfacecolor=COLOR,
        markeredgecolor=COLOR,
        zorder=2,
    )
    ax.scatter(
        x[idx_star], y[idx_star], color=STAR, marker="*",
        s=PARAMETER_STAR_SIZE, zorder=3,
    )

    ax.text(
        0.05,
        0.94,
        f"λ={fmt_value(x[idx_star])}",
        transform=ax.transAxes,
        fontsize=ANNOTATION_FONTSIZE,
        ha="left",
        va="top",
        color=STAR,
        zorder=4,
    )

    ax.set_xlabel("λ", fontsize=AXIS_LABEL_FONTSIZE, labelpad=8)
    ax.set_ylabel(
        LABELS[args.metric], fontsize=AXIS_LABEL_FONTSIZE, labelpad=8
    )
    if args.xlog:
        ax.set_xscale("log", base=10)
        ax.xaxis.set_minor_locator(mticker.NullLocator())
        ax.tick_params(axis="x", which="minor", bottom=False, top=False)
        ax.xaxis.set_major_locator(
            mticker.LogLocator(base=10.0, subs=(1.0,), numticks=12)
        )
        ax.xaxis.set_major_formatter(
            mticker.LogFormatter(base=10.0, labelOnlyBase=True)
        )
    else:
        ax.grid(linestyle="--", alpha=0.8, which="both")
        ax.xaxis.set_major_locator(mticker.MaxNLocator(4))

    ax.yaxis.set_major_locator(mticker.MaxNLocator(4))
    if ylim is not None:
        ax.set_ylim(*ylim)
    ax.tick_params(
        axis="both", labelsize=XTICK_FONTSIZE, width=1.5, length=6
    )

    apply_fixed_layout(fig, "parameter")
    png_path, pdf_path = output_paths(args.out)
    fig.savefig(png_path, dpi=args.dpi)
    fig.savefig(pdf_path)
    plt.close(fig)
    return png_path, pdf_path


def print_summary(args: argparse.Namespace,
                  df: pd.DataFrame,
                  df_gk: pd.DataFrame,
                  df_plot: pd.DataFrame,
                  qcol: str,
                  wcol: str,
                  ack_owd_col: Optional[str]) -> None:
    label = args.test_name if args.test_name.lower() != "all" else "all"
    print(f"metric={args.metric} vs lambda")
    if args.metric == "score":
        print("score=qoe*(1±waste)")
    print(f"inputs: {', '.join(args.inputs)}")
    print(f"test_name: {label}")
    print(
        f"columns: group={args.scene_col}, lambda={args.icol}, "
        f"qoe={qcol}, waste={wcol}, ack_owd={ack_owd_col or 'missing'}"
    )
    print(
        "score_basis: "
        + ("per-video details" if args.per_video_score else "row averages")
    )
    print(f"rows: {len(df)}")
    if args.per_video_score and "video_score_n" in df.columns:
        print(f"video_scores: {int(df['video_score_n'].sum())}")
    print(f"group IDs: {df['plot_group'].nunique()}")
    source_count = (
        df[INPUT_SOURCE_COLUMN].nunique()
        if INPUT_SOURCE_COLUMN in df.columns
        else 1
    )
    print(f"input sources: {source_count}")
    print(f"(input,group,lambda) test points: {len(df_gk)}")
    if args.max_group is not None:
        print(f"max_group: {args.max_group}")
    if args.norm_qoe != "none":
        print(f"norm_qoe: {args.norm_qoe}")
    if args.norm_score != "none":
        print(f"norm_score: {args.norm_score}")

    headers = [
        "Lambda",
        "n_point",
        "Score(mean ± 95%CI)",
        "QoE(mean ± 95%CI)",
        "Waste(mean ± 95%CI)",
        "ACK OWD (ms, mean ± 95%CI)",
    ]
    rows: List[List[str]] = []
    for _, row in df_plot.iterrows():
        rows.append([
            fmt_value(row["K_val"]),
            str(int(row["n_group"])),
            fmt_mean_ci(float(row["score_mean"]), float(row["score_ci95"])),
            fmt_mean_ci(float(row["qoe_mean"]), float(row["qoe_ci95"]), nd=3),
            fmt_mean_ci(float(row["waste_mean"]), float(row["waste_ci95"]), nd=3),
            fmt_mean_ci(
                float(row["ack_owd_mean"]),
                float(row["ack_owd_ci95"]),
                nd=3,
            ),
        ])
    print_table(headers, rows)

    metric_mean_col = f"{args.metric}_mean"
    best = df_plot.iloc[
        int(np.nanargmax(df_plot[metric_mean_col].to_numpy(dtype=float)))
    ]
    print(
        f"best: lambda={fmt_value(best['K_val'])}, "
        f"{args.metric}={float(best[metric_mean_col]):.4f}"
    )


def main() -> None:
    args = parse_args()
    enable_quiet_mode(args.quiet)
    setup_style()

    df, qcol, wcol, ack_owd_col = build_score_dataframe(args)
    df_gk, df_plot = aggregate_for_plot(df)
    png_path, pdf_path = plot_score(df_plot, args, parse_ylim(args.ylim))

    if not args.quiet:
        print_summary(
            args,
            df,
            df_gk,
            df_plot,
            qcol,
            wcol,
            ack_owd_col,
        )
    print(f"Saved PNG: {png_path}")
    print(f"Saved PDF: {pdf_path}")


if __name__ == "__main__":
    main()
