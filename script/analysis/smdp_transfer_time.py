#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Compare SMDP compute time with SMDP-result transport time."""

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
TIME_RE = re.compile(r"\[([0-9]+):([0-9]{2}):([0-9]{3,6})\s+")
SMDP_RE = re.compile(r"\bINFO SMDP\]")
SMDP_COST_RE = re.compile(r"\bcost=([-+0-9.]+)ms\b")
ALLOC_RE = re.compile(
    r"\b(CLIENT|SERVER) QoE Allocation\]\s+version=(\d+)\s+streams=(\d+)"
)
STEM_RE = re.compile(r"^(?P<group>\d+)-(?P<test_name>.+)$")


@dataclass
class SmdpEvent:
    path: Path
    line_no: int
    time_s: float
    cost_ms: float | None


@dataclass
class AllocationEvent:
    path: Path
    line_no: int
    source: str
    time_s: float
    version: int
    streams: int


@dataclass
class RunTimes:
    group: str
    test_name: str
    file: str
    smdp_cost_ms: list[float]
    smdp_to_client_ms: list[float]
    client_to_server_ms: list[float]
    smdp_to_server_ms: list[float]
    paired_results: int
    client_allocs: int
    server_allocs: int


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description=(
            "Compare INFO SMDP cost=...ms with the time for the resulting "
            "QoE allocation to reach the server."
        )
    )
    ap.add_argument(
        "inputs",
        nargs="*",
        help=(
            "stats_* directory, run_logs directory, log file, or glob. "
            "Default: latest script/stats_*"
        ),
    )
    ap.add_argument(
        "--by",
        choices=("group", "test_name", "file"),
        default="test_name",
        help=(
            "summary grouping; test_name prints one row per mode "
            "(SS, SS+DS, ...), default test_name"
        ),
    )
    ap.add_argument(
        "--max-group",
        type=int,
        default=None,
        help="only include numeric group <= MAX_GROUP",
    )
    ap.add_argument(
        "--test-name",
        default=None,
        help="only include this test_name, e.g. SS+DS",
    )
    ap.add_argument(
        "--max-smdp-client-gap-ms",
        type=float,
        default=1000.0,
        help=(
            "maximum gap for attributing a CLIENT QoE Allocation to the "
            "latest preceding INFO SMDP result; default 1000ms"
        ),
    )
    ap.add_argument(
        "--csv-out",
        type=Path,
        default=None,
        help="optional CSV path for printed rows",
    )
    ap.add_argument(
        "--wide",
        action="store_true",
        help="print all debug columns; default output is compact",
    )
    return ap.parse_args()


def exp_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def latest_stats_dir() -> Path | None:
    candidates = sorted(exp_dir().glob("stats_*"))
    return candidates[-1] if candidates else None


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


def infer_run_id(path: Path) -> tuple[str, str] | None:
    match = STEM_RE.match(path.stem)
    if not match:
        return None
    test_name = match.group("test_name").replace("-DS-AS", "+DS+AS").replace("-DS", "+DS")
    return match.group("group"), test_name


def resolve_inputs(inputs: Iterable[str]) -> list[Path]:
    if not inputs:
        latest = latest_stats_dir()
        if latest is None:
            return []
        inputs = [str(latest)]

    files: list[Path] = []
    for item in inputs:
        matches = glob.glob(item) or [item]
        for match in matches:
            path = Path(match)
            if path.is_file() and path.suffix == ".log":
                files.append(path)
            elif path.is_dir() and path.name == "run_logs":
                files.extend(sorted(path.glob("*.log")))
            elif path.is_dir() and (path / "run_logs").is_dir():
                files.extend(sorted((path / "run_logs").glob("*.log")))
            elif path.is_dir():
                files.extend(sorted(path.glob("*.log")))
                for run_logs in sorted(path.glob("stats_*/run_logs")):
                    files.extend(sorted(run_logs.glob("*.log")))

    return unique_paths(files)


def unique_paths(paths: Iterable[Path]) -> list[Path]:
    seen: set[str] = set()
    out: list[Path] = []
    for path in paths:
        real = os.path.realpath(path)
        if real in seen:
            continue
        seen.add(real)
        out.append(path)
    return out


def parse_log(path: Path) -> tuple[list[SmdpEvent], list[AllocationEvent], list[AllocationEvent]]:
    smdp: list[SmdpEvent] = []
    client: list[AllocationEvent] = []
    server: list[AllocationEvent] = []

    with path.open("r", encoding="utf-8", errors="ignore") as fh:
        for line_no, raw in enumerate(fh, 1):
            line = strip_ansi(raw)
            ts = parse_prefix_seconds(line)
            if ts is None:
                continue

            if SMDP_RE.search(line):
                cost_ms: float | None = None
                cost_match = SMDP_COST_RE.search(line)
                if cost_match:
                    try:
                        value = float(cost_match.group(1))
                    except ValueError:
                        value = math.nan
                    if math.isfinite(value) and value >= 0.0:
                        cost_ms = value
                smdp.append(SmdpEvent(path, line_no, ts, cost_ms))
                continue

            alloc_match = ALLOC_RE.search(line)
            if not alloc_match:
                continue
            event = AllocationEvent(
                path=path,
                line_no=line_no,
                source=alloc_match.group(1),
                time_s=ts,
                version=int(alloc_match.group(2)),
                streams=int(alloc_match.group(3)),
            )
            if event.source == "CLIENT":
                client.append(event)
            else:
                server.append(event)

    smdp.sort(key=lambda e: (e.time_s, e.line_no))
    client.sort(key=lambda e: (e.time_s, e.line_no))
    server.sort(key=lambda e: (e.time_s, e.line_no))
    return smdp, client, server


def time_delta_ms(start_s: float, end_s: float) -> float | None:
    delta_ms = (end_s - start_s) * 1000.0
    if not math.isfinite(delta_ms) or delta_ms < -0.5:
        return None
    return max(delta_ms, 0.0)


def pair_smdp_to_client(
    smdp: Sequence[SmdpEvent],
    client: Sequence[AllocationEvent],
    max_gap_ms: float,
) -> dict[int, SmdpEvent]:
    paired: dict[int, SmdpEvent] = {}
    latest: SmdpEvent | None = None
    idx = 0

    for alloc in client:
        while idx < len(smdp):
            event = smdp[idx]
            if (event.time_s, event.line_no) > (alloc.time_s, alloc.line_no):
                break
            latest = event
            idx += 1

        if latest is None:
            continue

        gap_ms = time_delta_ms(latest.time_s, alloc.time_s)
        if gap_ms is not None and gap_ms <= max_gap_ms:
            paired[alloc.version] = latest
            latest = None

    return paired


def build_run(path: Path, max_gap_ms: float) -> RunTimes | None:
    run_id = infer_run_id(path)
    if run_id is None:
        return None

    group, test_name = run_id
    smdp, client, server = parse_log(path)
    server_by_version = {event.version: event for event in server}
    smdp_by_client_version = pair_smdp_to_client(smdp, client, max_gap_ms)

    smdp_to_client_ms: list[float] = []
    client_to_server_ms: list[float] = []
    smdp_to_server_ms: list[float] = []

    for alloc in client:
        smdp_event = smdp_by_client_version.get(alloc.version)
        if smdp_event is None:
            continue

        gap_ms = time_delta_ms(smdp_event.time_s, alloc.time_s)
        if gap_ms is not None:
            smdp_to_client_ms.append(gap_ms)

        server_event = server_by_version.get(alloc.version)
        if server_event is None:
            continue

        gap_ms = time_delta_ms(alloc.time_s, server_event.time_s)
        if gap_ms is not None:
            client_to_server_ms.append(gap_ms)

        gap_ms = time_delta_ms(smdp_event.time_s, server_event.time_s)
        if gap_ms is not None:
            smdp_to_server_ms.append(gap_ms)

    return RunTimes(
        group=group,
        test_name=test_name,
        file=path.name,
        smdp_cost_ms=[event.cost_ms for event in smdp if event.cost_ms is not None],
        smdp_to_client_ms=smdp_to_client_ms,
        client_to_server_ms=client_to_server_ms,
        smdp_to_server_ms=smdp_to_server_ms,
        paired_results=len(smdp_by_client_version),
        client_allocs=len(client),
        server_allocs=len(server),
    )


def mean_ci95(values: Sequence[float]) -> tuple[float, float]:
    vals = [v for v in values if math.isfinite(v)]
    if not vals:
        return 0.0, 0.0
    mean = sum(vals) / len(vals)
    if len(vals) <= 1:
        return mean, 0.0
    var = sum((v - mean) ** 2 for v in vals) / (len(vals) - 1)
    return mean, 1.96 * math.sqrt(var) / math.sqrt(len(vals))


def percentile(values: Sequence[float], pct: float) -> float:
    vals = sorted(v for v in values if math.isfinite(v))
    if not vals:
        return 0.0
    if len(vals) == 1:
        return vals[0]
    rank = (len(vals) - 1) * pct / 100.0
    lo = int(rank)
    hi = min(lo + 1, len(vals) - 1)
    frac = rank - lo
    return vals[lo] * (1.0 - frac) + vals[hi] * frac


def fmt_mean_ci(values: Sequence[float], digits: int = 3) -> str:
    mean, ci = mean_ci95(values)
    return f"{mean:.{digits}f} ± {ci:.{digits}f}"


def group_runs(runs: Sequence[RunTimes], by: str) -> list[tuple[str, list[RunTimes]]]:
    grouped: dict[str, list[RunTimes]] = {}
    for run in runs:
        if by == "test_name":
            key = run.test_name
        elif by == "file":
            key = run.file
        else:
            key = f"{run.group}-{run.test_name}"
        grouped.setdefault(key, []).append(run)
    return sorted(grouped.items(), key=lambda item: group_sort_key(item[0], by))


def group_sort_key(key: str, by: str) -> tuple[int, str]:
    if by == "test_name":
        return (0, key)

    match = re.match(r"^(\d+)(?:-|$)", key)
    if match:
        return (int(match.group(1)), key)
    return (10**9, key)


def summary_row(key: str, runs: Sequence[RunTimes], wide: bool) -> list[str]:
    smdp_ms = [v for run in runs for v in run.smdp_cost_ms]
    smdp_to_client_ms = [v for run in runs for v in run.smdp_to_client_ms]
    client_to_server_ms = [v for run in runs for v in run.client_to_server_ms]
    smdp_to_server_ms = [v for run in runs for v in run.smdp_to_server_ms]

    smdp_mean, _ = mean_ci95(smdp_ms)
    c2s_mean, _ = mean_ci95(client_to_server_ms)
    ratio = c2s_mean / smdp_mean if smdp_mean > 0.0 else 0.0

    if not wide:
        return [
            key,
            str(len(runs)),
            str(len(smdp_ms)),
            fmt_mean_ci(smdp_ms),
            f"{percentile(smdp_ms, 95):.3f}",
            str(len(client_to_server_ms)),
            fmt_mean_ci(client_to_server_ms),
            f"{percentile(client_to_server_ms, 95):.3f}",
            fmt_mean_ci(smdp_to_server_ms),
            f"{percentile(smdp_to_server_ms, 95):.3f}",
        ]

    return [
        key,
        str(len(runs)),
        str(len(smdp_ms)),
        fmt_mean_ci(smdp_ms),
        f"{percentile(smdp_ms, 95):.3f}",
        str(sum(run.paired_results for run in runs)),
        fmt_mean_ci(smdp_to_client_ms),
        str(len(client_to_server_ms)),
        fmt_mean_ci(client_to_server_ms),
        f"{percentile(client_to_server_ms, 95):.3f}",
        fmt_mean_ci(smdp_to_server_ms),
        f"{percentile(smdp_to_server_ms, 95):.3f}",
        f"{ratio:.3f}x",
        str(sum(run.client_allocs for run in runs)),
        str(sum(run.server_allocs for run in runs)),
    ]


def key_header(by: str) -> str:
    if by == "test_name":
        return "test_name"
    if by == "file":
        return "file"
    return "group"


def print_table(rows: Sequence[Sequence[str]], by: str, wide: bool) -> None:
    if wide:
        headers = [
            key_header(by),
            "runs",
            "smdp_n",
            "smdp_ms(mean ± 95%CI)",
            "smdp_p95_ms",
            "result_n",
            "smdp->client_ms(mean ± 95%CI)",
            "c2s_n",
            "client->server_ms(mean ± 95%CI)",
            "c2s_p95_ms",
            "smdp->server_ms(mean ± 95%CI)",
            "smdp->server_p95_ms",
            "c2s/smdp",
            "client_allocs",
            "server_allocs",
        ]
    else:
        headers = [
            key_header(by),
            "runs",
            "smdp_n",
            "smdp_ms",
            "smdp_p95",
            "tx_n",
            "tx_ms",
            "tx_p95",
            "end_ms",
            "end_p95",
        ]
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(str(cell)))

    def fmt(row: Sequence[str]) -> str:
        return "  ".join(str(cell).rjust(widths[i]) for i, cell in enumerate(row))

    print(fmt(headers))
    print("  ".join("-" * w for w in widths))
    for row in rows:
        print(fmt(row))


def write_csv(path: Path, rows: Sequence[Sequence[str]], by: str, wide: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if wide:
        headers = [
            key_header(by),
            "runs",
            "smdp_n",
            "smdp_ms_mean_ci95",
            "smdp_p95_ms",
            "result_n",
            "smdp_to_client_ms_mean_ci95",
            "c2s_n",
            "client_to_server_ms_mean_ci95",
            "c2s_p95_ms",
            "smdp_to_server_ms_mean_ci95",
            "smdp_to_server_p95_ms",
            "c2s_over_smdp_mean",
            "client_allocs",
            "server_allocs",
        ]
    else:
        headers = [
            key_header(by),
            "runs",
            "smdp_n",
            "smdp_ms_mean_ci95",
            "smdp_p95_ms",
            "tx_n",
            "client_to_server_ms_mean_ci95",
            "tx_p95_ms",
            "smdp_to_server_ms_mean_ci95",
            "smdp_to_server_p95_ms",
        ]
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(headers)
        writer.writerows(rows)


def filter_runs(
    runs: Sequence[RunTimes],
    max_group: int | None,
    test_name: str | None,
) -> list[RunTimes]:
    out: list[RunTimes] = []
    for run in runs:
        if max_group is not None:
            if not run.group.isdigit() or int(run.group) > max_group:
                continue
        if test_name is not None and run.test_name != test_name:
            continue
        out.append(run)
    return out


def main() -> None:
    args = parse_args()
    log_files = resolve_inputs(args.inputs)
    if not log_files:
        raise SystemExit("no log inputs found")

    runs = [
        run for path in log_files
        if (run := build_run(path, args.max_smdp_client_gap_ms)) is not None
    ]
    runs = filter_runs(runs, args.max_group, args.test_name)
    if not runs:
        raise SystemExit("no matching runs found")

    print(f"log_files: {len(log_files)}")
    print(f"group_by: {args.by}")
    print(f"max_smdp_client_gap_ms: {args.max_smdp_client_gap_ms:.3f}")
    if args.max_group is not None:
        print(f"max_group: {args.max_group}")
    if args.test_name is not None:
        print(f"test_name: {args.test_name}")
    print()

    rows = [
        summary_row(key, group, args.wide)
        for key, group in group_runs(runs, args.by)
    ]
    print_table(rows, args.by, args.wide)
    if args.csv_out:
        write_csv(args.csv_out, rows, args.by, args.wide)
        print(f"\nwrote {args.csv_out}")


if __name__ == "__main__":
    main()
