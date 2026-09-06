#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Summarize SMDP bandwidth allocation by video position.

Position is relative to the current playing video: pos=0 is current video,
pos=1 is the next video, and so on.  By default, missing positions inside K
are counted as zero allocation so skipped future videos are visible in the
distribution.
"""

from __future__ import annotations

import argparse
import csv
import glob
import math
import os
import re
import signal
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence


signal.signal(signal.SIGPIPE, signal.SIG_DFL)

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
LOG_MARK_RE = re.compile(
    r"INFO SMDP\]|INFO Consumer\]|CLIENT QoE Allocation\]|"
    r"SERVER QoE Allocation\]|INFO Transport\]"
)
CONSUMER_VIDEO_RE = re.compile(r"INFO Consumer\]\s+Video=(\d+)\|")
SMDP_RE = re.compile(r"INFO SMDP\]")
K_RE = re.compile(r"\bK=(\d+)\b")
H_RE = re.compile(r"\bH=(\d+)\b")
SCORE_RE = re.compile(r"\bScore=(-?[0-9]+(?:\.[0-9]+)?)\b")
BB_RE = re.compile(r"\bbb=(-?[0-9]+(?:\.[0-9]+)?)\b")
COST_RE = re.compile(r"\bcost=([-+0-9.]+)ms\b")
BW_PAIR_RE = re.compile(r"V\[(\d+)\]:\s*([-+0-9.]+)Mbps")
TIME_RE = re.compile(r"\[([0-9]+):([0-9]{2}):([0-9]{3,6})\s+")
ALPHA_RE = re.compile(r"(?:^|[-_])a([0-9]+(?:\.[0-9]+)?)")
TEST_NAME_PREFIXES = sorted([
    "SS-DS-AS", "SS-DS", "SS",
    "Amphi",
    "DA-S", "DE-S", "OR-S", "GA-S",
    "DA-M", "DE-M", "OR-M", "GA-M",
    "DA-X", "DE-X", "OR-X", "GA-X",
], key=len, reverse=True)


@dataclass
class PositionRecord:
    path: Path
    line_no: int
    alpha: str
    test_name: str
    time_s: float | None
    curr: int
    curr_source: str
    position: int
    video: int
    k: int | None
    h: int | None
    bw_mbps: float
    ratio: float
    total_mbps: float
    score: float | None
    bb: float | None
    cost_ms: float | None
    observed: bool


def exp_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description=(
            "Analyze INFO SMDP allocation bandwidth distribution by relative "
            "video position."
        )
    )
    ap.add_argument(
        "inputs",
        nargs="*",
        help="log file, log directory, or glob. Default: script/xplayer_log",
    )
    ap.add_argument(
        "--by",
        choices=("overall", "alpha", "file", "test_name"),
        default="overall",
        help="summary grouping; default overall",
    )
    ap.add_argument(
        "--max-pos",
        type=int,
        default=None,
        help="maximum relative position to print/count; default inferred from K",
    )
    ap.add_argument(
        "--observed-only",
        action="store_true",
        help="only count V[...] entries explicitly printed in SMDP logs",
    )
    ap.add_argument(
        "--details",
        action="store_true",
        help="print per-decision position records",
    )
    ap.add_argument(
        "--max-details",
        type=int,
        default=80,
        help="maximum detail rows when --details is set; 0 means all",
    )
    ap.add_argument(
        "--csv-out",
        type=Path,
        default=None,
        help="optional CSV path for all position records",
    )
    return ap.parse_args()


def strip_ansi(line: str) -> str:
    return ANSI_RE.sub("", line).rstrip("\n")


def parse_prefix_seconds(line: str) -> float | None:
    match = TIME_RE.search(line)
    if not match:
        return None
    frac = match.group(3)
    return (
        int(match.group(1)) * 60.0
        + int(match.group(2))
        + int(frac) / (10 ** len(frac))
    )


def parse_optional_int(regex: re.Pattern[str], text: str) -> int | None:
    match = regex.search(text)
    return int(match.group(1)) if match else None


def parse_optional_float(regex: re.Pattern[str], text: str) -> float | None:
    match = regex.search(text)
    if not match:
        return None
    try:
        val = float(match.group(1))
    except ValueError:
        return None
    return val if math.isfinite(val) else None


def expand_inputs(inputs: Iterable[str]) -> list[Path]:
    if not inputs:
        inputs = [str(exp_dir() / "xplayer_log")]

    files: list[Path] = []
    for item in inputs:
        matches = glob.glob(item) or [item]
        for match in matches:
            path = Path(match)
            if path.is_dir():
                files.extend(sorted(path.glob("*.log")))
            elif path.is_file():
                files.append(path)

    out: list[Path] = []
    seen: set[str] = set()
    for path in files:
        real = os.path.realpath(path)
        if real in seen:
            continue
        seen.add(real)
        out.append(path)
    return out


def infer_alpha(path: Path) -> str:
    match = ALPHA_RE.search(path.stem)
    return match.group(1) if match else ""


def infer_test_name(path: Path) -> str:
    name = re.sub(r"^\d+-", "", path.stem)
    for prefix in TEST_NAME_PREFIXES:
        if name == prefix or name.startswith(prefix + "-"):
            return prefix
    return name


def parse_smdp_segment(
    segment: str,
    path: Path,
    line_no: int,
    time_s: float | None,
    alpha: str,
    test_name: str,
    current_video: int | None,
    observed_only: bool,
    max_pos: int | None,
) -> list[PositionRecord]:
    pairs = {
        int(video): float(bw)
        for video, bw in BW_PAIR_RE.findall(segment)
    }
    if not pairs:
        return []

    curr_source = "consumer"
    curr = current_video
    if curr is None:
        curr = min(pairs)
        curr_source = "min_v"

    k = parse_optional_int(K_RE, segment)
    h = parse_optional_int(H_RE, segment)
    score = parse_optional_float(SCORE_RE, segment)
    bb = parse_optional_float(BB_RE, segment)
    cost_ms = parse_optional_float(COST_RE, segment)

    total_mbps = sum(max(0.0, bw) for bw in pairs.values())
    if observed_only:
        positions = sorted(video - curr for video in pairs)
    else:
        if max_pos is not None:
            last_pos = max_pos
        elif k is not None and k > 0:
            last_pos = k - 1
        else:
            last_pos = max(video - curr for video in pairs)
        positions = list(range(0, max(0, last_pos) + 1))

    records: list[PositionRecord] = []
    for pos in positions:
        if pos < 0:
            continue
        if max_pos is not None and pos > max_pos:
            continue
        video = curr + pos
        observed = video in pairs
        bw_mbps = pairs.get(video, 0.0)
        ratio = bw_mbps / total_mbps if total_mbps > 1e-12 else 0.0
        records.append(PositionRecord(
            path=path,
            line_no=line_no,
            alpha=alpha,
            test_name=test_name,
            time_s=time_s,
            curr=curr,
            curr_source=curr_source,
            position=pos,
            video=video,
            k=k,
            h=h,
            bw_mbps=bw_mbps,
            ratio=ratio,
            total_mbps=total_mbps,
            score=score,
            bb=bb,
            cost_ms=cost_ms,
            observed=observed,
        ))
    return records


def load_records(files: Iterable[Path],
                 observed_only: bool,
                 max_pos: int | None) -> list[PositionRecord]:
    records: list[PositionRecord] = []
    for path in files:
        alpha = infer_alpha(path)
        test_name = infer_test_name(path)
        current_video: int | None = None
        with path.open("r", encoding="utf-8", errors="ignore") as fh:
            for line_no, raw in enumerate(fh, 1):
                line = strip_ansi(raw)
                marks = list(LOG_MARK_RE.finditer(line))
                if not marks:
                    continue

                for idx, mark in enumerate(marks):
                    end = marks[idx + 1].start() if idx + 1 < len(marks) else len(line)
                    segment = line[mark.start():end]
                    consumer = CONSUMER_VIDEO_RE.search(segment)
                    if consumer:
                        current_video = int(consumer.group(1))
                        continue
                    if not SMDP_RE.search(segment):
                        continue

                    records.extend(parse_smdp_segment(
                        segment=segment,
                        path=path,
                        line_no=line_no,
                        time_s=parse_prefix_seconds(segment),
                        alpha=alpha,
                        test_name=test_name,
                        current_video=current_video,
                        observed_only=observed_only,
                        max_pos=max_pos,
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
    var = sum((x - mean) ** 2 for x in vals) / (len(vals) - 1)
    return mean, 1.96 * math.sqrt(var) / math.sqrt(len(vals))


def fmt_mean_ci(values: Sequence[float], digits: int = 3) -> str:
    mean, ci = mean_ci95(values)
    return f"{mean:.{digits}f} ± {ci:.{digits}f}"


def table_print(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(str(cell)))

    def fmt_row(row: Sequence[str]) -> str:
        return "  ".join(str(cell).rjust(widths[i]) for i, cell in enumerate(row))

    print(fmt_row(headers))
    print("  ".join("-" * w for w in widths))
    for row in rows:
        print(fmt_row(row))


def group_name(record: PositionRecord, mode: str) -> str:
    if mode == "alpha":
        return record.alpha or "-"
    if mode == "file":
        return record.path.name
    if mode == "test_name":
        return record.test_name or "-"
    return "all"


def summary_rows(records: Sequence[PositionRecord], by: str) -> list[list[str]]:
    grouped: dict[tuple[str, int], list[PositionRecord]] = {}
    for rec in records:
        grouped.setdefault((group_name(rec, by), rec.position), []).append(rec)

    rows: list[list[str]] = []
    for (group, pos), recs in sorted(grouped.items(), key=lambda x: (x[0][0], x[0][1])):
        bw = [r.bw_mbps for r in recs]
        ratio = [r.ratio for r in recs]
        positive = sum(1 for r in recs if r.bw_mbps > 1e-9)
        observed = sum(1 for r in recs if r.observed)
        rows.append([
            group,
            str(pos),
            str(len(recs)),
            fmt_mean_ci(bw, 3),
            f"{percentile(bw, 50):.3f}",
            f"{percentile(bw, 80):.3f}",
            f"{percentile(bw, 95):.3f}",
            fmt_mean_ci(ratio, 3),
            f"{100.0 * positive / len(recs):.1f}%",
            f"{100.0 * observed / len(recs):.1f}%",
        ])
    return rows


def print_details(records: Sequence[PositionRecord], max_details: int) -> None:
    shown = records if max_details == 0 else records[:max_details]
    rows: list[list[str]] = []
    for r in shown:
        rows.append([
            r.path.name,
            str(r.line_no),
            "-" if r.time_s is None else f"{r.time_s:.3f}",
            str(r.curr),
            r.curr_source,
            str(r.position),
            str(r.video),
            "-" if r.k is None else str(r.k),
            f"{r.bw_mbps:.3f}",
            f"{r.ratio:.3f}",
            f"{r.total_mbps:.3f}",
            "1" if r.observed else "0",
        ])
    table_print([
        "file", "line", "time_s", "curr", "curr_src", "pos", "video",
        "K", "bw_mbps", "ratio", "total_mbps", "observed",
    ], rows)
    if max_details and len(records) > max_details:
        print(f"... {len(records) - max_details} more rows omitted")


def write_csv(path: Path, records: Sequence[PositionRecord]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow([
            "file", "line", "alpha", "test_name", "time_s", "curr", "curr_source",
            "position", "video", "k", "h", "bw_mbps", "ratio",
            "total_mbps", "score", "bb", "cost_ms", "observed",
        ])
        for r in records:
            writer.writerow([
                str(r.path), r.line_no, r.alpha, r.test_name,
                "" if r.time_s is None else f"{r.time_s:.6f}",
                r.curr, r.curr_source, r.position, r.video,
                "" if r.k is None else r.k,
                "" if r.h is None else r.h,
                f"{r.bw_mbps:.6f}", f"{r.ratio:.6f}",
                f"{r.total_mbps:.6f}",
                "" if r.score is None else f"{r.score:.6f}",
                "" if r.bb is None else f"{r.bb:.6f}",
                "" if r.cost_ms is None else f"{r.cost_ms:.6f}",
                int(r.observed),
            ])


def main() -> None:
    args = parse_args()
    files = expand_inputs(args.inputs)
    if not files:
        raise SystemExit("no log files found")

    records = load_records(
        files=files,
        observed_only=args.observed_only,
        max_pos=args.max_pos,
    )
    if not records:
        raise SystemExit("no INFO SMDP allocation entries found")

    print(f"logs: {len(files)}")
    print(f"records: {len(records)}")
    print(f"group_by: {args.by}")
    print(f"missing_positions: {'excluded' if args.observed_only else 'counted_as_zero'}")

    rows = summary_rows(records, args.by)
    table_print([
        "group", "pos", "n", "BW(mean±95%CI)", "BW_p50", "BW_p80",
        "BW_p95", "Ratio(mean±95%CI)", "positive", "observed",
    ], rows)

    if args.details:
        print()
        print_details(records, args.max_details)

    if args.csv_out:
        write_csv(args.csv_out, records)
        print(f"csv: {args.csv_out}")


if __name__ == "__main__":
    main()
