#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Summarize current-video buffer percentiles from qoe_test others.csv."""

from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import DefaultDict, Iterable, List


BUFFER_PERCENTILES = [50, 25, 20, 10, 5, 1]


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description="Print current-video buffer percentiles from others.csv"
    )
    ap.add_argument(
        "inputs",
        nargs="*",
        help="stats directory, others.csv, parent directory, or glob. "
             "Default: latest script/stats_*",
    )
    ap.add_argument("--csv-out", help="optional output CSV path")
    return ap.parse_args()


def script_experiment_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def latest_stats_others() -> List[str]:
    exp_dir = script_experiment_dir()
    candidates = sorted(exp_dir.glob("stats_*/others.csv"))
    if not candidates:
        return []
    return [str(candidates[-1])]


def expand_input(pattern: str) -> List[str]:
    paths = glob.glob(pattern)
    if not paths:
        paths = [pattern]

    out: List[str] = []
    for p in paths:
        path = Path(p)
        if path.is_file() and path.name == "others.csv":
            out.append(str(path))
        elif path.is_dir() and (path / "others.csv").is_file():
            out.append(str(path / "others.csv"))
        elif path.is_dir():
            out.extend(str(x) for x in sorted(path.glob("stats_*/others.csv")))
    return out


def resolve_inputs(inputs: Iterable[str]) -> List[str]:
    files: List[str] = []
    for item in inputs:
        files.extend(expand_input(item))

    if not files:
        files = latest_stats_others()

    seen = set()
    unique: List[str] = []
    for f in files:
        real = os.path.realpath(f)
        if real in seen:
            continue
        seen.add(real)
        unique.append(f)
    return unique


def parse_float_list(value: str) -> List[float]:
    if not value:
        return []
    try:
        data = json.loads(value)
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []

    vals: List[float] = []
    for item in data:
        try:
            vals.append(float(item))
        except (TypeError, ValueError):
            continue
    return vals


def percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]

    rank = (len(ordered) - 1) * pct / 100.0
    lo = int(rank)
    hi = min(lo + 1, len(ordered) - 1)
    frac = rank - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac


def load_buffers(files: Iterable[str]) -> DefaultDict[str, List[float]]:
    by_name: DefaultDict[str, List[float]] = defaultdict(list)
    missing = 0

    for path in files:
        with open(path, newline="", encoding="utf-8", errors="ignore") as fh:
            reader = csv.DictReader(fh)
            if "buffer_levels" not in (reader.fieldnames or []):
                missing += 1
                continue

            for row in reader:
                name = row.get("test_name", "") or "UNKNOWN"
                by_name[name].extend(parse_float_list(row.get("buffer_levels", "")))

    if missing:
        print(
            f"[WARN] skipped {missing} others.csv file(s) without buffer_levels",
            file=sys.stderr,
        )
    return by_name


def make_rows(by_name: DefaultDict[str, List[float]]) -> List[List[str]]:
    rows: List[List[str]] = []
    for name in sorted(by_name):
        vals = by_name[name]
        if not vals:
            continue
        row = [
            name,
            str(len(vals)),
            f"{sum(vals) / len(vals):.3f}",
        ]
        row.extend(f"{percentile(vals, p):.3f}" for p in BUFFER_PERCENTILES)
        rows.append(row)

    all_vals = [v for vals in by_name.values() for v in vals]
    if all_vals:
        row = [
            "ALL",
            str(len(all_vals)),
            f"{sum(all_vals) / len(all_vals):.3f}",
        ]
        row.extend(f"{percentile(all_vals, p):.3f}" for p in BUFFER_PERCENTILES)
        rows.append(row)
    return rows


def print_table(rows: List[List[str]]) -> None:
    header = ["test_name", "count", "mean"]
    header.extend(f"p{p:02d}" for p in BUFFER_PERCENTILES)
    widths = [
        max(len(row[i]) for row in [header] + rows)
        for i in range(len(header))
    ]
    print("  ".join(header[i].ljust(widths[i]) for i in range(len(header))))
    for row in rows:
        print("  ".join(row[i].ljust(widths[i]) for i in range(len(header))))


def write_csv(path: str, rows: List[List[str]]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        header = ["test_name", "count", "mean"]
        header.extend(f"p{p:02d}" for p in BUFFER_PERCENTILES)
        writer.writerow(header)
        writer.writerows(rows)


def main() -> None:
    args = parse_args()
    files = resolve_inputs(args.inputs)
    if not files:
        raise SystemExit("no others.csv input found")

    print("inputs:")
    for f in files:
        print(f"  {f}")

    rows = make_rows(load_buffers(files))
    if not rows:
        raise SystemExit("no buffer_levels values found")

    print()
    print_table(rows)
    if args.csv_out:
        write_csv(args.csv_out, rows)
        print(f"\nwrote {args.csv_out}")


if __name__ == "__main__":
    main()
