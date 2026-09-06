#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Analyze server-FIN to client-complete gaps from xplayer logs."""

from __future__ import annotations

import argparse
import csv
import glob
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence


ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
TS_RE = re.compile(r"\[(?P<ts>\d{2}:\d{2}:\d{3})\s+")
SERVER_STREAM_RE = re.compile(
    r"\[(?P<ts>\d{2}:\d{2}:\d{3})\s+SERVER Stream\]\s+"
    r"Stream:\s*(?P<stream>\d+),\s*Create:\s*(?P<create>[-+0-9.]+),\s*"
    r"FIN:\s*(?P<fin>[-+0-9.]+),"
)
CLIENT_TRANSPORT_RE = re.compile(
    r"INFO Transport\].*?Stream=(?P<stream>-?\d+)\s*\|\s*"
    r"Video=(?P<video>\d+)\s*\|\s*Chunk=(?P<chunk>\d+)\s*\|\s*"
    r"Cost=(?P<cost>[-+0-9.]+)s"
)
CANCEL_RE = re.compile(
    r"cancel video request:\s*video=(?P<video>\d+)\s+chunk=(?P<chunk>\d+)\s+"
    r"stream=(?P<stream>\d+)"
)


@dataclass(frozen=True)
class ServerFin:
    stream: int
    ts_s: float
    create_s: float
    fin_s: float
    line_no: int


@dataclass(frozen=True)
class ClientComplete:
    stream: int
    video: int
    chunk: int
    ts_s: float
    cost_s: float
    cancelled: bool
    line_no: int


@dataclass(frozen=True)
class GapRecord:
    path: Path
    group: str
    test_name: str
    stream: int
    video: int
    chunk: int
    server_ts_s: float
    server_fin_s: float
    client_ts_s: float
    gap_ms: float
    cost_s: float
    cancelled: bool
    server_line: int
    client_line: int


@dataclass(frozen=True)
class LogResult:
    path: Path
    records: list[GapRecord]
    client_count: int
    matched_count: int
    unmatched_client_count: int
    cancelled_client_count: int
    server_only_count: int


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description=(
            "Pair [SERVER Stream] FIN logs with client INFO Transport completion "
            "logs by stream id and summarize client_ts - server_fin_ts."
        )
    )
    ap.add_argument(
        "inputs",
        nargs="*",
        help="log file, log directory, or glob. Default: script/xplayer_log",
    )
    ap.add_argument(
        "--group-by",
        choices=("group-test", "group", "test", "file"),
        default="group-test",
        help="summary grouping; default group-test, inferred from '<group>-<test>.log'",
    )
    ap.add_argument(
        "--include-cancelled",
        action="store_true",
        help="include streams that have 'cancel video request' log lines",
    )
    ap.add_argument(
        "--server-time",
        choices=("log-ts", "fin-relative"),
        default="log-ts",
        help=(
            "server finish timestamp source. log-ts uses the [SERVER Stream] "
            "line timestamp; fin-relative estimates conn_start + FIN. default log-ts"
        ),
    )
    ap.add_argument(
        "--details",
        action="store_true",
        help="print the largest individual gaps after the summary",
    )
    ap.add_argument(
        "--top",
        type=int,
        default=20,
        help="detail rows to print when --details is set; 0 means all",
    )
    ap.add_argument(
        "--hist",
        action="store_true",
        help="print histogram buckets in addition to percentile summary",
    )
    ap.add_argument(
        "--csv-out",
        type=Path,
        help="optional CSV output path for per-stream gap records",
    )
    ap.add_argument(
        "--summary-csv-out",
        type=Path,
        help="optional CSV output path for summary rows",
    )
    return ap.parse_args()


def exp_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def strip_ansi(line: str) -> str:
    return ANSI_RE.sub("", line).rstrip("\n")


def parse_log_ts_s(text: str) -> float:
    parts = text.split(":")
    if len(parts) != 3:
        return math.nan
    try:
        return int(parts[0]) * 60.0 + int(parts[1]) + int(parts[2]) / 1000.0
    except ValueError:
        return math.nan


def first_log_ts_s(line: str) -> float:
    match = TS_RE.search(line)
    if not match:
        return math.nan
    return parse_log_ts_s(match.group("ts"))


def adjust_hour_wrap(delta_s: float) -> float:
    while delta_s < -1800.0:
        delta_s += 3600.0
    while delta_s > 1800.0:
        delta_s -= 3600.0
    return delta_s


def infer_identity(path: Path) -> tuple[str, str]:
    stem = path.stem
    if "-" not in stem:
        return stem, "UNKNOWN"
    group, test_name = stem.split("-", 1)
    return group, test_name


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


def median(values: Sequence[float]) -> float:
    vals = sorted(v for v in values if math.isfinite(v))
    if not vals:
        return math.nan
    n = len(vals)
    mid = n // 2
    if n % 2:
        return vals[mid]
    return 0.5 * (vals[mid - 1] + vals[mid])


def percentile(values: Sequence[float], pct: float) -> float:
    vals = sorted(values)
    if not vals:
        return 0.0
    if len(vals) == 1:
        return vals[0]
    rank = (len(vals) - 1) * pct / 100.0
    lo = int(rank)
    hi = min(lo + 1, len(vals) - 1)
    frac = rank - lo
    return vals[lo] * (1.0 - frac) + vals[hi] * frac


def parse_log(path: Path,
              include_cancelled: bool,
              server_time: str) -> LogResult:
    server_by_stream: dict[int, ServerFin] = {}
    client_by_stream: dict[int, ClientComplete] = {}
    cancelled_streams: set[int] = set()

    with path.open("r", encoding="utf-8", errors="ignore") as fh:
        for line_no, raw in enumerate(fh, 1):
            line = strip_ansi(raw)

            cancel = CANCEL_RE.search(line)
            if cancel:
                cancelled_streams.add(int(cancel.group("stream")))

            server = SERVER_STREAM_RE.search(line)
            if server:
                stream = int(server.group("stream"))
                server_by_stream[stream] = ServerFin(
                    stream=stream,
                    ts_s=parse_log_ts_s(server.group("ts")),
                    create_s=float(server.group("create")),
                    fin_s=float(server.group("fin")),
                    line_no=line_no,
                )

            client = CLIENT_TRANSPORT_RE.search(line)
            if client:
                stream = int(client.group("stream"))
                if stream >= 0:
                    client_by_stream[stream] = ClientComplete(
                        stream=stream,
                        video=int(client.group("video")),
                        chunk=int(client.group("chunk")),
                        ts_s=first_log_ts_s(line),
                        cost_s=float(client.group("cost")),
                        cancelled=stream in cancelled_streams,
                        line_no=line_no,
                    )

    conn_start_s = math.nan
    if server_time == "fin-relative":
        starts = [
            fin.ts_s - fin.fin_s
            for fin in server_by_stream.values()
            if math.isfinite(fin.ts_s) and math.isfinite(fin.fin_s)
        ]
        conn_start_s = median(starts)

    group, test_name = infer_identity(path)
    records: list[GapRecord] = []
    matched_streams: set[int] = set()
    cancelled_client_count = 0

    for stream, client in sorted(client_by_stream.items()):
        if client.cancelled:
            cancelled_client_count += 1
            if not include_cancelled:
                continue

        server = server_by_stream.get(stream)
        if not server:
            continue

        if server_time == "fin-relative" and math.isfinite(conn_start_s):
            server_ts_s = conn_start_s + server.fin_s
        else:
            server_ts_s = server.ts_s

        if not (math.isfinite(server_ts_s) and math.isfinite(client.ts_s)):
            continue

        gap_s = adjust_hour_wrap(client.ts_s - server_ts_s)
        records.append(GapRecord(
            path=path,
            group=group,
            test_name=test_name,
            stream=stream,
            video=client.video,
            chunk=client.chunk,
            server_ts_s=server_ts_s,
            server_fin_s=server.fin_s,
            client_ts_s=client.ts_s,
            gap_ms=gap_s * 1000.0,
            cost_s=client.cost_s,
            cancelled=client.cancelled,
            server_line=server.line_no,
            client_line=client.line_no,
        ))
        matched_streams.add(stream)

    unmatched_client_count = 0
    for stream, client in client_by_stream.items():
        if client.cancelled and not include_cancelled:
            continue
        if stream not in server_by_stream:
            unmatched_client_count += 1

    server_only_count = len([
        stream for stream in server_by_stream
        if stream not in matched_streams and stream not in client_by_stream
    ])

    return LogResult(
        path=path,
        records=records,
        client_count=len(client_by_stream),
        matched_count=len(records),
        unmatched_client_count=unmatched_client_count,
        cancelled_client_count=cancelled_client_count,
        server_only_count=server_only_count,
    )


def group_key(record: GapRecord, mode: str) -> str:
    if mode == "group":
        return record.group
    if mode == "test":
        return record.test_name
    if mode == "file":
        return record.path.name
    return f"{record.group}-{record.test_name}"


def make_summary_rows(records: Sequence[GapRecord],
                      mode: str,
                      results: Sequence[LogResult]) -> list[list[str]]:
    labels = sorted({group_key(r, mode) for r in records})
    rows: list[list[str]] = []
    for label in labels:
        vals = [r.gap_ms for r in records if group_key(r, mode) == label]
        neg = sum(1 for v in vals if v < 0.0)
        rows.append(format_summary_row(label, vals, neg))

    all_vals = [r.gap_ms for r in records]
    if all_vals:
        rows.append(format_summary_row(
            "ALL",
            all_vals,
            sum(1 for v in all_vals if v < 0.0),
        ))

    matched = sum(r.matched_count for r in results)
    unmatched = sum(r.unmatched_client_count for r in results)
    cancelled = sum(r.cancelled_client_count for r in results)
    server_only = sum(r.server_only_count for r in results)
    rows.append([
        "MATCH_STATS",
        str(matched),
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        f"unmatched_client={unmatched}; cancelled={cancelled}; server_only={server_only}",
    ])
    return rows


def format_summary_row(label: str, vals: Sequence[float], neg: int) -> list[str]:
    vals = list(vals)
    count = len(vals)
    mean = sum(vals) / count if count else 0.0
    variance = (
        sum((v - mean) * (v - mean) for v in vals) / count
        if count else 0.0
    )
    return [
        label,
        str(count),
        f"{mean:.3f}",
        f"{math.sqrt(variance):.3f}",
        f"{percentile(vals, 5):.3f}",
        f"{percentile(vals, 50):.3f}",
        f"{percentile(vals, 90):.3f}",
        f"{percentile(vals, 95):.3f}",
        f"{percentile(vals, 99):.3f}",
        f"min={min(vals):.3f}; max={max(vals):.3f}; neg={neg}" if vals else "",
    ]


def print_table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    if not rows:
        return
    widths = [
        max(len(str(row[i])) for row in [header, *rows])
        for i in range(len(header))
    ]
    print("  ".join(header[i].ljust(widths[i]) for i in range(len(header))))
    for row in rows:
        print("  ".join(str(row[i]).ljust(widths[i]) for i in range(len(header))))


def print_summary(rows: Sequence[Sequence[str]]) -> None:
    print_table(
        [
            "group",
            "count",
            "mean_ms",
            "std_ms",
            "p05_ms",
            "p50_ms",
            "p90_ms",
            "p95_ms",
            "p99_ms",
            "notes",
        ],
        rows,
    )


def histogram_rows(records: Sequence[GapRecord], mode: str) -> list[list[str]]:
    buckets = [
        (-math.inf, -100.0),
        (-100.0, -10.0),
        (-10.0, 0.0),
        (0.0, 10.0),
        (10.0, 20.0),
        (20.0, 50.0),
        (50.0, 100.0),
        (100.0, 200.0),
        (200.0, 500.0),
        (500.0, 1000.0),
        (1000.0, math.inf),
    ]

    labels = sorted({group_key(r, mode) for r in records})
    rows: list[list[str]] = []
    for label in labels:
        vals = [r.gap_ms for r in records if group_key(r, mode) == label]
        total = len(vals)
        for lo, hi in buckets:
            if math.isinf(lo):
                name = f"<{hi:.0f}"
                count = sum(1 for v in vals if v < hi)
            elif math.isinf(hi):
                name = f">={lo:.0f}"
                count = sum(1 for v in vals if v >= lo)
            else:
                name = f"{lo:.0f}-{hi:.0f}"
                count = sum(1 for v in vals if lo <= v < hi)
            pct = 100.0 * count / total if total else 0.0
            rows.append([label, name, str(count), f"{pct:.2f}"])
    return rows


def print_histogram(records: Sequence[GapRecord], mode: str) -> None:
    rows = histogram_rows(records, mode)
    if not rows:
        return
    print()
    print_table(["group", "bucket_ms", "count", "pct"], rows)


def print_details(records: Sequence[GapRecord], mode: str, top: int) -> None:
    rows: list[list[str]] = []
    ordered = sorted(records, key=lambda r: r.gap_ms, reverse=True)
    if top > 0:
        ordered = ordered[:top]
    for r in ordered:
        rows.append([
            group_key(r, mode),
            r.path.name,
            str(r.stream),
            str(r.video),
            str(r.chunk),
            f"{r.gap_ms:.3f}",
            f"{r.server_ts_s:.3f}",
            f"{r.client_ts_s:.3f}",
            "yes" if r.cancelled else "no",
        ])
    if rows:
        print()
        print_table(
            [
                "group",
                "file",
                "stream",
                "video",
                "chunk",
                "gap_ms",
                "server_ts",
                "client_ts",
                "cancelled",
            ],
            rows,
        )


def write_record_csv(path: Path, records: Sequence[GapRecord], mode: str) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow([
            "group_key",
            "group",
            "test_name",
            "file",
            "stream",
            "video",
            "chunk",
            "gap_ms",
            "server_ts_s",
            "server_fin_s",
            "client_ts_s",
            "cost_s",
            "cancelled",
            "server_line",
            "client_line",
        ])
        for r in records:
            writer.writerow([
                group_key(r, mode),
                r.group,
                r.test_name,
                str(r.path),
                r.stream,
                r.video,
                r.chunk,
                f"{r.gap_ms:.6f}",
                f"{r.server_ts_s:.6f}",
                f"{r.server_fin_s:.6f}",
                f"{r.client_ts_s:.6f}",
                f"{r.cost_s:.6f}",
                int(r.cancelled),
                r.server_line,
                r.client_line,
            ])


def write_summary_csv(path: Path, rows: Sequence[Sequence[str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow([
            "group",
            "count",
            "mean_ms",
            "std_ms",
            "p05_ms",
            "p50_ms",
            "p90_ms",
            "p95_ms",
            "p99_ms",
            "notes",
        ])
        writer.writerows(rows)


def main() -> None:
    args = parse_args()
    files = expand_inputs(args.inputs)
    if not files:
        raise SystemExit("no log files found")

    results = [
        parse_log(
            path,
            include_cancelled=args.include_cancelled,
            server_time=args.server_time,
        )
        for path in files
    ]
    records = [record for result in results for record in result.records]
    if not records:
        raise SystemExit("no paired server/client stream records found")

    rows = make_summary_rows(records, args.group_by, results)
    print_summary(rows)

    if args.hist:
        print_histogram(records, args.group_by)
    if args.details:
        print_details(records, args.group_by, args.top)
    if args.csv_out:
        write_record_csv(args.csv_out, records, args.group_by)
    if args.summary_csv_out:
        write_summary_csv(args.summary_csv_out, rows)


if __name__ == "__main__":
    main()
