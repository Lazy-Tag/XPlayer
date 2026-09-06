#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Summarize SMDP runtime from xplayer logs."""

from __future__ import annotations

import argparse
import csv
import glob
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Sequence


ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
COST_RE = re.compile(r"\bcost=([0-9]+(?:\.[0-9]+)?)ms\b")
K_RE = re.compile(r"\bK=(\d+)\b")
H_RE = re.compile(r"\bH=(\d+)\b")
SCORE_RE = re.compile(r"\bScore=(-?[0-9]+(?:\.[0-9]+)?)\b")
BB_RE = re.compile(r"\bbb=(-?[0-9]+(?:\.[0-9]+)?)\b")


@dataclass
class Record:
    cost_ms: float
    k: int | None
    h: int | None
    score: float | None
    bb: float | None
    path: str
    line_no: int
    text: str


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description="Summarize SMDP cost=...ms entries in xplayer logs."
    )
    ap.add_argument(
        "inputs",
        nargs="*",
        help="log file, log directory, or glob. Default: script/xplayer_log",
    )
    ap.add_argument(
        "--by-file",
        action="store_true",
        help="also print a per-log-file runtime summary",
    )
    ap.add_argument(
        "--slow",
        type=int,
        default=10,
        help="print N slowest SMDP calls; 0 disables this section",
    )
    ap.add_argument("--csv-out", help="optional CSV output path for summary rows")
    return ap.parse_args()


def exp_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def repo_dir() -> Path:
    return exp_dir().parent


def expand_inputs(inputs: Iterable[str]) -> List[Path]:
    if not inputs:
        inputs = [str(exp_dir() / "xplayer_log")]

    files: List[Path] = []
    for item in inputs:
        matches = glob.glob(item)
        if not matches:
            matches = [item]

        for match in matches:
            p = Path(match)
            if p.is_dir():
                files.extend(sorted(p.glob("*.log")))
            elif p.is_file():
                files.append(p)

    seen = set()
    out: List[Path] = []
    for p in files:
        real = os.path.realpath(p)
        if real in seen:
            continue
        seen.add(real)
        out.append(p)
    return out


def strip_ansi(line: str) -> str:
    return ANSI_RE.sub("", line).rstrip("\n")


def parse_optional_int(regex: re.Pattern[str], line: str) -> int | None:
    match = regex.search(line)
    return int(match.group(1)) if match else None


def parse_optional_float(regex: re.Pattern[str], line: str) -> float | None:
    match = regex.search(line)
    return float(match.group(1)) if match else None


def load_records(files: Iterable[Path]) -> List[Record]:
    records: List[Record] = []
    for path in files:
        with path.open("r", encoding="utf-8", errors="ignore") as fh:
            for line_no, raw in enumerate(fh, 1):
                line = strip_ansi(raw)
                if "INFO SMDP" not in line:
                    continue

                cost_match = COST_RE.search(line)
                if not cost_match:
                    continue

                records.append(Record(
                    cost_ms=float(cost_match.group(1)),
                    k=parse_optional_int(K_RE, line),
                    h=parse_optional_int(H_RE, line),
                    score=parse_optional_float(SCORE_RE, line),
                    bb=parse_optional_float(BB_RE, line),
                    path=str(path),
                    line_no=line_no,
                    text=line.strip(),
                ))
    return records


def percentile(values: Sequence[float], pct: float) -> float:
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


def mean_ci95(values: Sequence[float]) -> tuple[float, float]:
    vals = list(values)
    if not vals:
        return 0.0, 0.0

    mean = sum(vals) / len(vals)
    if len(vals) == 1:
        return mean, 0.0

    var = sum((v - mean) ** 2 for v in vals) / (len(vals) - 1)
    ci = 1.96 * math.sqrt(var) / math.sqrt(len(vals))
    return mean, ci


def group_key(record: Record) -> str:
    k = "?" if record.k is None else str(record.k)
    h = "?" if record.h is None else str(record.h)
    return f"K={k},H={h}"


def format_row(group: str, records: Sequence[Record]) -> List[str]:
    vals = [r.cost_ms for r in records]
    mean, ci = mean_ci95(vals)
    return [
        group,
        str(len(vals)),
        f"{mean:.3f} ± {ci:.3f}",
        f"{sum(vals):.3f}",
        f"{percentile(vals, 50):.3f}",
        f"{percentile(vals, 90):.3f}",
        f"{percentile(vals, 95):.3f}",
        f"{percentile(vals, 99):.3f}",
        f"{max(vals) if vals else 0.0:.3f}",
    ]


def summary_rows(records: Sequence[Record]) -> List[List[str]]:
    rows = [format_row("ALL", records)]
    for key in sorted({group_key(r) for r in records}):
        rows.append(format_row(key, [r for r in records if group_key(r) == key]))
    return rows


def file_rows(records: Sequence[Record]) -> List[List[str]]:
    rows: List[List[str]] = []
    for path in sorted({r.path for r in records}):
        rel = os.path.relpath(path, repo_dir())
        rows.append(format_row(rel, [r for r in records if r.path == path]))
    return rows


def print_table(rows: Sequence[Sequence[str]]) -> None:
    header = [
        "group",
        "count",
        "cost_ms(mean±95%CI)",
        "sum_ms",
        "p50_ms",
        "p90_ms",
        "p95_ms",
        "p99_ms",
        "max_ms",
    ]
    widths = [
        max(len(str(row[i])) for row in [header, *rows])
        for i in range(len(header))
    ]
    print("  ".join(header[i].ljust(widths[i]) for i in range(len(header))))
    print("  ".join("-" * widths[i] for i in range(len(header))))
    for row in rows:
        print("  ".join(str(row[i]).ljust(widths[i]) for i in range(len(header))))


def write_csv(path: str, rows: Sequence[Sequence[str]]) -> None:
    header = [
        "group",
        "count",
        "cost_ms_mean_ci95",
        "sum_ms",
        "p50_ms",
        "p90_ms",
        "p95_ms",
        "p99_ms",
        "max_ms",
    ]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        writer.writerows(rows)


def print_slowest(records: Sequence[Record], n: int) -> None:
    if n <= 0:
        return
    slow = sorted(records, key=lambda r: r.cost_ms, reverse=True)[:n]
    if not slow:
        return

    print()
    print(f"slowest {len(slow)} calls:")
    for r in slow:
        rel = os.path.relpath(r.path, repo_dir())
        score = "" if r.score is None else f" score={r.score:.4f}"
        bb = "" if r.bb is None else f" bb={r.bb:.4f}"
        print(
            f"{r.cost_ms:9.3f} ms  {group_key(r):<9}"
            f"{score}{bb}  {rel}:{r.line_no}"
        )
        print(f"  {r.text}")


def main() -> None:
    args = parse_args()
    files = expand_inputs(args.inputs)
    if not files:
        raise SystemExit("no log files found")

    records = load_records(files)
    if not records:
        raise SystemExit("no SMDP cost=...ms entries found")

    print(f"files: {len(files)}")
    print(f"records: {len(records)}")
    print()

    rows = summary_rows(records)
    print_table(rows)

    if args.by_file:
        print()
        print("by file:")
        print_table(file_rows(records))

    print_slowest(records, args.slow)

    if args.csv_out:
        write_csv(args.csv_out, rows)
        print(f"\nwrote {args.csv_out}")


if __name__ == "__main__":
    main()
