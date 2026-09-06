#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Summarize where rebuffering happens from xplayer logs.

The parser treats Rebuf=... as a cumulative counter.  Whenever the counter
increases, the delta is attributed to the Consumer line's video and playback
timestamp.  Switch lines are attributed to the video being switched away from.
"""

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
VIDEO_RE = re.compile(
    r"INFO Consumer\].*?Video=(\d+)\|Timestamp=([0-9:.]+).*?"
    r"\|Rebuf=([0-9:.]+)"
)
SWITCH_RE = re.compile(
    r"INFO Consumer\].*?=== Video\s+(\d+)\s+switches at\s+([0-9:.]+)"
    r"\s*(?:\|\s*)?Rebuf=([0-9:.]+)"
)


@dataclass(frozen=True)
class Event:
    path: Path
    line_no: int
    kind: str
    video: int
    timestamp_s: float
    chunk: int
    delta_s: float
    rebuf_s: float


def exp_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def repo_dir() -> Path:
    return exp_dir().parent


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description=(
            "Find the video/chunk positions where cumulative Rebuf increases "
            "in xplayer logs."
        )
    )
    ap.add_argument(
        "inputs",
        nargs="*",
        help="log file, log directory, or glob. Default: script/xplayer_log",
    )
    ap.add_argument(
        "--chunk-duration",
        type=float,
        default=2.0,
        help="chunk duration in seconds used to map Timestamp to chunk index; default 2.0",
    )
    ap.add_argument(
        "--min-delta-ms",
        type=float,
        default=0.5,
        help="ignore Rebuf increases smaller than this many ms; default 0.5",
    )
    ap.add_argument(
        "--top",
        type=int,
        default=30,
        help="maximum rows per table; 0 means all rows; default 30",
    )
    ap.add_argument(
        "--by-test",
        action="store_true",
        help="split the video/chunk table by test name inferred from log filename",
    )
    ap.add_argument(
        "--details",
        action="store_true",
        help="print individual rebuffer events after summary tables",
    )
    ap.add_argument(
        "--max-details",
        type=int,
        default=80,
        help="maximum detail rows when --details is set; 0 means all",
    )
    ap.add_argument("--csv-out", type=Path, help="optional CSV path for event rows")
    return ap.parse_args()


def strip_ansi(line: str) -> str:
    return ANSI_RE.sub("", line).rstrip("\n")


def parse_time_s(text: str) -> float:
    parts = text.strip().split(":")
    try:
        if len(parts) == 2:
            return int(parts[0]) * 60.0 + float(parts[1])
        if len(parts) == 3:
            return int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + float(parts[2])
    except ValueError:
        return math.nan
    return math.nan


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


def infer_test_name(path: Path) -> str:
    stem = path.stem
    if "-" not in stem:
        return stem
    return stem.split("-", 1)[1]


def line_events(line: str) -> list[tuple[int, str, int, float, float]]:
    parsed: list[tuple[int, str, int, float, float]] = []
    for match in SWITCH_RE.finditer(line):
        ts = parse_time_s(match.group(2))
        rebuf = parse_time_s(match.group(3))
        if math.isfinite(ts) and math.isfinite(rebuf):
            parsed.append((match.start(), "switch", int(match.group(1)), ts, rebuf))

    for match in VIDEO_RE.finditer(line):
        ts = parse_time_s(match.group(2))
        rebuf = parse_time_s(match.group(3))
        if math.isfinite(ts) and math.isfinite(rebuf):
            parsed.append((match.start(), "play", int(match.group(1)), ts, rebuf))

    parsed.sort(key=lambda item: item[0])
    return parsed


def load_events(path: Path, chunk_duration: float, min_delta_s: float) -> list[Event]:
    events: list[Event] = []
    last_rebuf = 0.0

    with path.open("r", encoding="utf-8", errors="ignore") as fh:
        for line_no, raw in enumerate(fh, 1):
            line = strip_ansi(raw)
            if "INFO Consumer" not in line or "Rebuf=" not in line:
                continue

            for _, kind, video, ts, rebuf in line_events(line):
                delta = rebuf - last_rebuf
                if delta > min_delta_s:
                    chunk = int(math.floor(ts / chunk_duration))
                    if chunk < 0:
                        chunk = 0
                    events.append(Event(
                        path=path,
                        line_no=line_no,
                        kind=kind,
                        video=video,
                        timestamp_s=ts,
                        chunk=chunk,
                        delta_s=delta,
                        rebuf_s=rebuf,
                    ))

                if rebuf > last_rebuf:
                    last_rebuf = rebuf

    return events


def load_all(files: Iterable[Path],
             chunk_duration: float,
             min_delta_s: float) -> list[Event]:
    events: list[Event] = []
    for path in files:
        events.extend(load_events(path, chunk_duration, min_delta_s))
    return events


def pct(part: float, total: float) -> float:
    if not (total > 0.0):
        return 0.0
    return 100.0 * part / total


def summarize(events: Sequence[Event],
              key_fn,
              label_fn) -> list[list[str]]:
    total_events = len(events)
    total_rebuf = sum(e.delta_s for e in events)

    by_key: dict[object, list[Event]] = {}
    for event in events:
        by_key.setdefault(key_fn(event), []).append(event)

    keyed_rows: list[tuple[float, int, list[str]]] = []
    for key, group in by_key.items():
        delta = sum(e.delta_s for e in group)
        files = {os.path.realpath(e.path) for e in group}
        play_count = sum(1 for e in group if e.kind == "play")
        switch_count = len(group) - play_count
        row = [
            *label_fn(key),
            str(len(group)),
            str(len(files)),
            f"{delta:.3f}",
            f"{delta / len(group):.3f}",
            f"{pct(len(group), total_events):.2f}",
            f"{pct(delta, total_rebuf):.2f}",
            str(play_count),
            str(switch_count),
        ]
        keyed_rows.append((delta, len(group), row))

    keyed_rows.sort(key=lambda item: (-item[0], -item[1], item[2]))
    return [row for _, _, row in keyed_rows]


def limit_rows(rows: list[list[str]], top: int) -> list[list[str]]:
    if top <= 0:
        return rows
    return rows[:top]


def print_table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    if not rows:
        print("(empty)")
        return
    widths = [
        max(len(str(row[i])) for row in [header, *rows])
        for i in range(len(header))
    ]
    print("  ".join(str(header[i]).ljust(widths[i]) for i in range(len(header))))
    print("  ".join("-" * widths[i] for i in range(len(header))))
    for row in rows:
        print("  ".join(str(row[i]).ljust(widths[i]) for i in range(len(header))))


def print_details(events: Sequence[Event], max_details: int) -> None:
    rows: list[list[str]] = []
    selected = events if max_details <= 0 else events[:max_details]
    for event in selected:
        rows.append([
            os.path.relpath(event.path, repo_dir()),
            str(event.line_no),
            event.kind,
            str(event.video),
            str(event.chunk),
            f"{event.timestamp_s:.3f}",
            f"{event.delta_s:.3f}",
            f"{event.rebuf_s:.3f}",
        ])

    print_table([
        "file", "line", "kind", "video", "chunk", "ts_s",
        "delta_s", "cum_rebuf_s",
    ], rows)


def write_events_csv(path: Path, events: Sequence[Event]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow([
            "file", "line", "test_name", "kind", "video", "chunk",
            "timestamp_s", "rebuf_delta_s", "cumulative_rebuf_s",
        ])
        for event in events:
            writer.writerow([
                os.path.relpath(event.path, repo_dir()),
                event.line_no,
                infer_test_name(event.path),
                event.kind,
                event.video,
                event.chunk,
                f"{event.timestamp_s:.6f}",
                f"{event.delta_s:.6f}",
                f"{event.rebuf_s:.6f}",
            ])


def main() -> None:
    args = parse_args()
    if not (args.chunk_duration > 0.0):
        raise SystemExit("--chunk-duration must be positive")

    files = expand_inputs(args.inputs)
    if not files:
        raise SystemExit("no log files found")

    events = load_all(files, args.chunk_duration, args.min_delta_ms / 1000.0)
    total_rebuf = sum(e.delta_s for e in events)
    print(
        f"inputs={len(files)} logs  events={len(events)}  "
        f"rebuf_delta={total_rebuf:.3f}s  chunk_duration={args.chunk_duration:.3f}s"
    )

    if not events:
        return

    exact_header = [
        "test" if args.by_test else "video",
        "video" if args.by_test else "chunk",
        "chunk" if args.by_test else "events",
        "events" if args.by_test else "logs",
        "logs" if args.by_test else "rebuf_s",
        "rebuf_s" if args.by_test else "mean_s",
        "mean_s" if args.by_test else "event_pct",
        "event_pct" if args.by_test else "rebuf_pct",
        "rebuf_pct" if args.by_test else "play",
        "play" if args.by_test else "switch",
        "switch" if args.by_test else "",
    ]
    if not args.by_test:
        exact_header = exact_header[:-1]

    if args.by_test:
        exact_rows = summarize(
            events,
            lambda e: (infer_test_name(e.path), e.video, e.chunk),
            lambda k: [str(k[0]), str(k[1]), str(k[2])],
        )
    else:
        exact_rows = summarize(
            events,
            lambda e: (e.video, e.chunk),
            lambda k: [str(k[0]), str(k[1])],
        )

    print("\nBy video/chunk:")
    print_table(exact_header, limit_rows(exact_rows, args.top))

    chunk_rows = summarize(
        events,
        lambda e: e.chunk,
        lambda k: [str(k)],
    )
    print("\nBy chunk index:")
    print_table([
        "chunk", "events", "logs", "rebuf_s", "mean_s",
        "event_pct", "rebuf_pct", "play", "switch",
    ], limit_rows(chunk_rows, args.top))

    video_rows = summarize(
        events,
        lambda e: e.video,
        lambda k: [str(k)],
    )
    print("\nBy video index:")
    print_table([
        "video", "events", "logs", "rebuf_s", "mean_s",
        "event_pct", "rebuf_pct", "play", "switch",
    ], limit_rows(video_rows, args.top))

    if args.details:
        ordered = sorted(events, key=lambda e: (-e.delta_s, str(e.path), e.line_no))
        print("\nLargest individual events:")
        print_details(ordered, args.max_details)

    if args.csv_out:
        write_events_csv(args.csv_out, events)
        print(f"\nwrote {args.csv_out}")


if __name__ == "__main__":
    main()
