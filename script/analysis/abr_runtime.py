#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Summarize ABR runtime from xplayer logs."""

from __future__ import annotations

import argparse
import csv
import glob
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Sequence


ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
LABEL_RE = re.compile(
    r"\[(?:(?P<ts>\d{2}:\d{2}:\d{3})\s+)?"
    r"(?P<level>INFO|DEBUG|WARN|ERROR)\s+(?P<label>[^\]]+)\]"
)
COST_RE = re.compile(r"\bcost=([0-9]+(?:\.[0-9]+)?)ms\b")
DEFAULT_ABR_LABELS = {
    "AmphiABR",
    "DashletABR",
    "GamoraABR",
    "Gamora",
    "MPC",
    "OracleABR",
    "ThroughputABR",
}


@dataclass
class Record:
    label: str
    cost_ms: float
    path: str
    line_no: int
    text: str


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description="Summarize cost=...ms entries for ABR decisions in xplayer logs."
    )
    ap.add_argument(
        "inputs",
        nargs="*",
        help="log file, log directory, or glob. Default: script/xplayer_log",
    )
    ap.add_argument(
        "--all-cost",
        action="store_true",
        help="include every log line with cost=...ms, including SMDP",
    )
    ap.add_argument(
        "--label",
        action="append",
        default=[],
        help="extra label to include; can be repeated",
    )
    ap.add_argument(
        "--slow",
        type=int,
        default=10,
        help="print N slowest ABR calls; 0 disables this section",
    )
    ap.add_argument("--csv-out", help="optional CSV output path for summary rows")
    return ap.parse_args()


def exp_dir() -> Path:
    return Path(__file__).resolve().parents[1]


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


def label_from_line(line: str) -> str:
    match = LABEL_RE.search(line)
    return match.group("label").strip() if match else "UNKNOWN"


def is_abr_label(label: str, extra_labels: Sequence[str]) -> bool:
    if label in DEFAULT_ABR_LABELS or label in extra_labels:
        return True
    return label.endswith("ABR")


def load_records(files: Iterable[Path],
                 all_cost: bool,
                 extra_labels: Sequence[str]) -> List[Record]:
    records: List[Record] = []
    for path in files:
        with path.open("r", encoding="utf-8", errors="ignore") as fh:
            for line_no, raw in enumerate(fh, 1):
                line = strip_ansi(raw)
                cost_match = COST_RE.search(line)
                if not cost_match:
                    continue

                label = label_from_line(line)
                if not all_cost and not is_abr_label(label, extra_labels):
                    continue

                records.append(Record(
                    label=label,
                    cost_ms=float(cost_match.group(1)),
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


def summary_rows(records: Sequence[Record]) -> List[List[str]]:
    labels = sorted({r.label for r in records})
    rows: List[List[str]] = []
    for label in labels:
        vals = [r.cost_ms for r in records if r.label == label]
        rows.append(format_row(label, vals))

    rows.append(format_row("ALL", [r.cost_ms for r in records]))
    return rows


def format_row(label: str, vals: Sequence[float]) -> List[str]:
    vals = list(vals)
    total = sum(vals)
    return [
        label,
        str(len(vals)),
        f"{total:.3f}",
        f"{(total / len(vals)) if vals else 0.0:.3f}",
        f"{percentile(vals, 50):.3f}",
        f"{percentile(vals, 90):.3f}",
        f"{percentile(vals, 95):.3f}",
        f"{percentile(vals, 99):.3f}",
        f"{max(vals) if vals else 0.0:.3f}",
    ]


def print_table(rows: Sequence[Sequence[str]]) -> None:
    header = [
        "label",
        "count",
        "sum_ms",
        "mean_ms",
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
    for row in rows:
        print("  ".join(str(row[i]).ljust(widths[i]) for i in range(len(header))))


def write_csv(path: str, rows: Sequence[Sequence[str]]) -> None:
    header = [
        "label",
        "count",
        "sum_ms",
        "mean_ms",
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
        rel = os.path.relpath(r.path, exp_dir().parent)
        print(f"{r.cost_ms:9.3f} ms  {r.label:<14}  {rel}:{r.line_no}")
        print(f"  {r.text}")


def main() -> None:
    args = parse_args()
    files = expand_inputs(args.inputs)
    if not files:
        raise SystemExit("no log files found")

    records = load_records(files, args.all_cost, args.label)
    if not records:
        raise SystemExit("no matching ABR cost=...ms entries found")

    print(f"files: {len(files)}")
    print(f"records: {len(records)}")
    print()

    rows = summary_rows(records)
    print_table(rows)
    print_slowest(records, args.slow)

    if args.csv_out:
        write_csv(args.csv_out, rows)
        print(f"\nwrote {args.csv_out}")


if __name__ == "__main__":
    main()
