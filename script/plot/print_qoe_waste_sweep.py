#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Print QoE, QoE components, waste-rate, and Amphi score summaries for a sweep
in qoe_test.py split results.

Example:
  python3 script/plot/print_qoe_waste_sweep.py script/stats_20260514_023414 --by smdp_k
  python3 script/plot/print_qoe_waste_sweep.py script/stats_20260514_070302 --by horizon
  python3 script/plot/print_qoe_waste_sweep.py script/stats_20260831_*
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path
from typing import Iterable, List, Tuple

import numpy as np
import pandas as pd

try:
    from scipy import stats
except Exception:
    stats = None


KEY_COLUMNS = [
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
    "amphi_min_play_prob",
    "cold_start",
]

DEFAULT_SWEEP_COLUMNS = [
    "smdp_k",
    "horizon",
    "amphi_min_play_prob",
    "lambda",
    "K",
    "I",
    "link_buf",
    "recv_win",
    "loss_rate",
]

QOE_COMPONENT_COLUMNS = [
    ("avg_bitrate", "Bitrate"),
    ("avg_vmaf", "VMAF"),
    ("switch_pen", "SwitchPen"),
    ("rebuffering_time", "Rebuf"),
    ("ttff", "TTFF"),
]

INPUT_SOURCE_COLUMN = "__input_source"


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description=(
            "Print QoE, waste, Amphi score, and QoE component means grouped "
            "by a sweep column."
        )
    )
    ap.add_argument(
        "stats_dirs",
        nargs="+",
        metavar="STATS_DIR",
        help="one or more stats_* directories containing qoe.csv and waste_rate.csv",
    )
    ap.add_argument("--by", default=None,
                    help="sweep column, e.g. smdp_k or horizon; auto-detected if omitted")
    ap.add_argument(
        "--test-name",
        default=None,
        help=(
            "test_name filter; by default select Amphi when present, "
            "otherwise include all methods"
        ),
    )
    ap.add_argument("--max-group", type=int, default=None,
                    help="only include rows with group <= MAX_GROUP")
    return ap.parse_args()


def mean_ci95(values: Iterable[float]) -> Tuple[float, float, int]:
    arr = np.asarray(list(values), dtype=np.float64)
    arr = arr[np.isfinite(arr)]
    n = int(arr.size)
    if n == 0:
        return math.nan, math.nan, 0
    mean = float(arr.mean())
    if n <= 1:
        return mean, 0.0, n

    tcrit = float(stats.t.ppf(0.975, n - 1)) if stats else 1.96
    ci = tcrit * float(arr.std(ddof=1)) / math.sqrt(n)
    return mean, ci, n


def amphi_score(qoe_values: Iterable[float],
                waste_values: Iterable[float]) -> np.ndarray:
    """Compute Amphi's QoE-waste scalarization from Eq. 10."""
    qoe = np.asarray(list(qoe_values), dtype=np.float64)
    waste = np.asarray(list(waste_values), dtype=np.float64)
    return qoe * np.where(qoe >= 0.0, 1.0 - waste, 1.0 + waste)


def detect_sweep_column(df: pd.DataFrame) -> str:
    candidates: List[str] = []
    for col in DEFAULT_SWEEP_COLUMNS:
        if col not in df.columns:
            continue
        vals = pd.to_numeric(df[col], errors="coerce").dropna().unique()
        if len(vals) > 1:
            candidates.append(col)

    if not candidates:
        raise ValueError("cannot auto-detect sweep column; pass --by explicitly")
    if len(candidates) > 1:
        joined = ", ".join(candidates)
        raise ValueError(f"multiple sweep columns found ({joined}); pass --by explicitly")
    return candidates[0]


def resolve_test_name(df: pd.DataFrame, requested: str | None) -> str:
    if requested is not None:
        return requested
    if "test_name" not in df.columns:
        return "all"
    names = set(df["test_name"].dropna().astype(str))
    return "Amphi" if "Amphi" in names else "all"


def load_result(stats_dir: Path) -> pd.DataFrame:
    qoe_path = stats_dir / "qoe.csv"
    waste_path = stats_dir / "waste_rate.csv"
    if not qoe_path.exists():
        raise FileNotFoundError(f"missing {qoe_path}")
    if not waste_path.exists():
        raise FileNotFoundError(f"missing {waste_path}")

    qoe = pd.read_csv(qoe_path)
    waste = pd.read_csv(waste_path)
    if "avg_qoe" not in qoe.columns:
        raise KeyError("qoe.csv missing avg_qoe")
    if "avg_waste_rate" not in waste.columns:
        raise KeyError("waste_rate.csv missing avg_waste_rate")

    keys = [c for c in KEY_COLUMNS if c in qoe.columns and c in waste.columns]
    if not keys:
        raise KeyError("qoe.csv and waste_rate.csv have no shared result keys")

    qoe_metrics = ["avg_qoe"] + [
        col for col, _ in QOE_COMPONENT_COLUMNS if col in qoe.columns
    ]

    merged = qoe[keys + qoe_metrics].merge(
        waste[keys + ["avg_waste_rate"]],
        on=keys,
        how="inner",
    )
    for col in qoe_metrics:
        merged[col] = pd.to_numeric(merged[col], errors="coerce")
    merged["avg_waste_rate"] = pd.to_numeric(
        merged["avg_waste_rate"], errors="coerce"
    ).clip(lower=0.0, upper=1.0)
    merged = merged.dropna(subset=["avg_qoe", "avg_waste_rate"]).copy()
    merged["score"] = amphi_score(
        merged["avg_qoe"],
        merged["avg_waste_rate"],
    )
    return merged


def load_results(stats_dirs: Iterable[Path]) -> pd.DataFrame:
    """Load each split result independently before concatenating samples."""
    frames: List[pd.DataFrame] = []
    for stats_dir in stats_dirs:
        frame = load_result(stats_dir)
        frame[INPUT_SOURCE_COLUMN] = str(stats_dir.resolve())
        frames.append(frame)

    if not frames:
        raise ValueError("at least one stats directory is required")
    return pd.concat(frames, ignore_index=True, sort=False)


def fmt_key(v: object) -> str:
    try:
        x = float(v)
        if math.isfinite(x) and x.is_integer():
            return str(int(x))
        return f"{x:g}"
    except Exception:
        return str(v)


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


def filter_max_group(df: pd.DataFrame, max_group: int | None) -> pd.DataFrame:
    if max_group is None:
        return df
    if "group" not in df.columns:
        raise KeyError("--max-group requires a group column")

    group_values = pd.to_numeric(df["group"], errors="coerce")
    out = df[group_values <= max_group].copy()
    if out.empty:
        raise ValueError(f"no rows found with group <= {max_group}")
    return out


def main() -> None:
    args = parse_args()
    stats_dirs = [Path(value) for value in args.stats_dirs]
    df = load_results(stats_dirs)
    df = filter_max_group(df, args.max_group)

    test_name = resolve_test_name(df, args.test_name)
    if test_name.lower() != "all" and "test_name" in df.columns:
        df = df[df["test_name"].astype(str) == test_name].copy()
        if df.empty:
            raise ValueError(f"no rows found for test_name={test_name!r}")

    if (
        args.by is None
        and test_name.lower() == "all"
        and "test_name" in df.columns
        and df["test_name"].nunique() > 1
    ):
        by = "test_name"
    else:
        by = args.by or detect_sweep_column(df)
    if by not in df.columns:
        raise KeyError(f"missing sweep column: {by}")

    if by != "test_name":
        df[by] = pd.to_numeric(df[by], errors="coerce")
        df = df.dropna(subset=[by])
        if df.empty:
            raise ValueError(f"no numeric values found in sweep column: {by}")

    label = test_name if test_name.lower() != "all" else "all"
    if len(stats_dirs) == 1:
        print(f"stats_dir: {stats_dirs[0]}")
    else:
        print(f"stats_dirs: {len(stats_dirs)}")
        for stats_dir in stats_dirs:
            print(f"  {stats_dir}")
    print(f"test_name: {label}")
    print(f"sweep: {by}")
    if args.max_group is not None:
        print(f"max_group: {args.max_group}")
    component_cols = [
        (col, label) for col, label in QOE_COMPONENT_COLUMNS if col in df.columns
    ]
    headers = [
        by,
        "n",
        "QoE(mean)",
        *[f"{label}(mean)" for _, label in component_cols],
        "WasteRate(mean)",
        "Score(mean)",
    ]
    rows = []

    for value, group in df.groupby(by, sort=True):
        q_mean, q_ci, n = mean_ci95(group["avg_qoe"])
        w_mean, w_ci, _ = mean_ci95(group["avg_waste_rate"])
        score_mean, score_ci, _ = mean_ci95(group["score"])
        row = [
            fmt_key(value),
            str(n),
            f"{q_mean:.3f} ± {q_ci:.3f}",
        ]
        for col, _ in component_cols:
            mean, ci, _ = mean_ci95(group[col])
            row.append(f"{mean:.3f} ± {ci:.3f}")
        row.append(f"{w_mean:.3f} ± {w_ci:.3f}")
        row.append(f"{score_mean:.3f} ± {score_ci:.3f}")
        rows.append(row)

    print_table(headers, rows)


if __name__ == "__main__":
    main()
