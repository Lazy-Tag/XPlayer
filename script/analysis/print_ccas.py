#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Print QoE, waste rate, and Amphi score grouped by CCA."""

from __future__ import annotations

import argparse
import math
from pathlib import Path
from typing import Iterable, List, Sequence, Tuple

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
    "K",
    "smdp_k",
    "amphi_min_play_prob",
    "cold_start",
    "cca",
    "repeat",
]

CCA_ORDER = {
    "BBR": 0,
    "BBRv2": 1,
    "CUBIC": 2,
    "Reno": 3,
    "Copa": 4,
}


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description=(
            "Print QoE, waste rate, and Amphi score by test_name and CCA "
            "from qoe_test.py split results."
        )
    )
    ap.add_argument(
        "stats_dir",
        nargs="?",
        type=Path,
        help=(
            "directory containing qoe.csv and waste_rate.csv; default: "
            "latest script/stats_* directory with CCA results"
        ),
    )
    ap.add_argument(
        "--test-name",
        action="append",
        default=[],
        help="only print this test_name; may be repeated",
    )
    ap.add_argument(
        "--cca",
        action="append",
        default=[],
        help="only print this CCA name; may be repeated",
    )
    ap.add_argument(
        "--max-group",
        type=int,
        default=None,
        help="only include rows with group <= MAX_GROUP",
    )
    return ap.parse_args()


def exp_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def has_cca_results(path: Path) -> bool:
    qoe_path = path / "qoe.csv"
    waste_path = path / "waste_rate.csv"
    if not qoe_path.is_file() or not waste_path.is_file():
        return False
    try:
        qoe_columns = pd.read_csv(qoe_path, nrows=0).columns
        waste_columns = pd.read_csv(waste_path, nrows=0).columns
    except (OSError, pd.errors.ParserError):
        return False
    return "cca" in qoe_columns and "cca" in waste_columns


def latest_cca_stats_dir() -> Path:
    candidates = sorted(exp_dir().glob("stats_*"), reverse=True)
    for path in candidates:
        if path.is_dir() and has_cca_results(path):
            return path
    raise FileNotFoundError("no script/stats_* directory with CCA results found")


def resolve_stats_dir(path: Path | None) -> Path:
    stats_dir = path if path is not None else latest_cca_stats_dir()
    if not has_cca_results(stats_dir):
        raise FileNotFoundError(
            f"{stats_dir} must contain qoe.csv and waste_rate.csv with a cca column"
        )
    return stats_dir


def amphi_score(qoe: np.ndarray, waste: np.ndarray) -> np.ndarray:
    return qoe * np.where(qoe >= 0.0, 1.0 - waste, 1.0 + waste)


def load_results(stats_dir: Path) -> pd.DataFrame:
    qoe = pd.read_csv(stats_dir / "qoe.csv")
    waste = pd.read_csv(stats_dir / "waste_rate.csv")

    required_qoe = {"test_name", "group", "cca", "avg_qoe"}
    required_waste = {"test_name", "group", "cca", "avg_waste_rate"}
    missing_qoe = sorted(required_qoe - set(qoe.columns))
    missing_waste = sorted(required_waste - set(waste.columns))
    if missing_qoe:
        raise KeyError(f"qoe.csv missing columns: {', '.join(missing_qoe)}")
    if missing_waste:
        raise KeyError(
            f"waste_rate.csv missing columns: {', '.join(missing_waste)}"
        )

    keys = [col for col in KEY_COLUMNS if col in qoe.columns and col in waste.columns]
    merged = qoe[keys + ["avg_qoe"]].merge(
        waste[keys + ["avg_waste_rate"]],
        on=keys,
        how="inner",
        validate="one_to_one",
    )
    merged["avg_qoe"] = pd.to_numeric(merged["avg_qoe"], errors="coerce")
    merged["avg_waste_rate"] = pd.to_numeric(
        merged["avg_waste_rate"], errors="coerce"
    ).clip(lower=0.0, upper=1.0)
    merged["group"] = pd.to_numeric(merged["group"], errors="coerce")
    merged["test_name"] = merged["test_name"].astype(str).str.strip()
    merged["cca"] = merged["cca"].astype(str).str.strip()
    merged = merged.dropna(
        subset=["avg_qoe", "avg_waste_rate", "group"]
    ).copy()
    merged = merged[
        (merged["test_name"] != "")
        & (merged["cca"] != "")
        & (merged["cca"].str.lower() != "nan")
    ].copy()
    merged["score"] = amphi_score(
        merged["avg_qoe"].to_numpy(dtype=np.float64),
        merged["avg_waste_rate"].to_numpy(dtype=np.float64),
    )
    return merged


def mean_ci95(values: Iterable[float]) -> Tuple[float, float, int]:
    array = np.asarray(list(values), dtype=np.float64)
    array = array[np.isfinite(array)]
    count = int(array.size)
    if count == 0:
        return math.nan, math.nan, 0

    mean = float(array.mean())
    if count == 1:
        return mean, 0.0, count

    critical = float(stats.t.ppf(0.975, count - 1)) if stats else 1.96
    ci = critical * float(array.std(ddof=1)) / math.sqrt(count)
    return mean, ci, count


def format_mean_ci(values: Iterable[float]) -> Tuple[str, int]:
    mean, ci, count = mean_ci95(values)
    return f"{mean:.3f} ± {ci:.3f}", count


def make_rows(df: pd.DataFrame) -> List[List[str]]:
    test_order = {
        name: index for index, name in enumerate(df["test_name"].drop_duplicates())
    }
    rows: List[List[str]] = []
    for (cca, test_name), group in df.groupby(["cca", "test_name"], sort=False):
        qoe, count = format_mean_ci(group["avg_qoe"])
        waste, _ = format_mean_ci(group["avg_waste_rate"])
        score, _ = format_mean_ci(group["score"])
        rows.append([cca, test_name, str(count), qoe, waste, score])

    rows.sort(
        key=lambda row: (
            CCA_ORDER.get(row[0], len(CCA_ORDER)),
            row[0].lower(),
            test_order[row[1]],
        )
    )
    return rows


def print_table(rows: Sequence[Sequence[str]]) -> None:
    headers = [
        "CCA",
        "test_name",
        "n",
        "QoE(mean)",
        "WasteRate(mean)",
        "Score(mean)",
    ]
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


def main() -> None:
    args = parse_args()
    stats_dir = resolve_stats_dir(args.stats_dir)
    results = load_results(stats_dir)

    if args.max_group is not None:
        results = results[results["group"] <= args.max_group].copy()
    if args.test_name:
        results = results[results["test_name"].isin(args.test_name)].copy()
    if args.cca:
        results = results[results["cca"].isin(args.cca)].copy()
    if results.empty:
        raise SystemExit("no matching CCA result rows")

    detected_ccas = sorted(
        results["cca"].unique(),
        key=lambda cca: (CCA_ORDER.get(cca, len(CCA_ORDER)), cca.lower()),
    )
    print(f"stats_dir: {stats_dir}")
    print(f"ccas: {', '.join(detected_ccas)}")
    if args.max_group is not None:
        print(f"max_group: {args.max_group}")
    print(
        "score: QoE*(1-WasteRate) for QoE>=0; "
        "QoE*(1+WasteRate) for QoE<0"
    )
    print()
    print_table(make_rows(results))


if __name__ == "__main__":
    main()
