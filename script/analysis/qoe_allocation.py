#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Compare QoE allocation ratios with actual transmission in xplayer logs.

Current Amphi logs carry video-level QoE Allocation entries
(`stream=<video_id>`) while SERVER QoE BW still reports QUIC stream ids.  This
script detects that format and aggregates actual bytes by video id before
comparing target and actual shares.
"""

from __future__ import annotations

import argparse
import bisect
import csv
import glob
import math
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Iterable, Sequence


ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
TIME_RE = re.compile(r"\[([0-9]+):([0-9]{2}):([0-9]{3,6})\s+")
SERVER_STREAM_RE = re.compile(
    r"SERVER Stream.*Stream:\s*(\d+),\s*Create:\s*([-+0-9.]+),"
    r"\s*FIN:\s*([-+0-9.]+)"
)
ALLOC_RE = re.compile(
    r"(CLIENT|SERVER) QoE Allocation\]\s+version=(\d+).*?(?:\||$)(.*)"
)
ALLOC_PAIR_RE = re.compile(r"stream=(\d+)\s+ratio=([-+0-9.]+)")
SERVER_BW_RE = re.compile(
    r"SERVER (QoE|FIN) BW\]\s+window=([-+0-9.]+)-([-+0-9.]+)s"
    r"\s+dur=([-+0-9.]+)s(.*)"
)
SERVER_BW_PAIR_RE = re.compile(r"stream=(\d+)\s+bytes=(\d+)\s+bw=([-+0-9.]+)Mbps")
TRANSPORT_RE = re.compile(
    r"INFO Transport\]\s+Stream=(\d+)\s+\|\s+Video=(\d+)\s+\|\s+Chunk=(\d+)"
    r"\s+\|\s+Cost=([-+0-9.]+)s\s+\|"
    r"\s+Throughput=([-+0-9.]+)Mbps/s"
)
TRANSPORT_OLD_RE = re.compile(
    r"INFO Transport\]\s+Stream=(\d+)\s+\|.*?\|\s+Cost=([-+0-9.]+)s\s+\|"
    r"\s+Throughput=([-+0-9.]+)Mbps/s"
)
ALPHA_RE = re.compile(r"(?:^|[-_])a([0-9]+(?:\.[0-9]+)?)")
GROUP_RE = re.compile(r"^(\d+)(?:[-_]|$)")


@dataclass
class Allocation:
    path: Path
    line_no: int
    source: str
    raw_time_s: float
    rel_time_s: float
    version: int
    ratios: dict[int, float]


@dataclass
class FinWindow:
    path: Path
    line_no: int
    start_s: float
    end_s: float
    duration_s: float
    bytes_by_stream: dict[int, int]
    source: str


@dataclass
class MatchRecord:
    path: Path
    alpha: str
    line_no: int
    start_s: float
    end_s: float
    duration_s: float
    actual_source: str
    actual_mbps: float
    target_sum: float
    match: float
    l1: float
    rmse: float
    cosine: float
    streams: int
    target: dict[int, float]
    actual: dict[int, float]


def exp_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def repo_dir() -> Path:
    return exp_dir().parent


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description=(
            "Compare QoE allocation ratios with actual per-stream bytes from "
            "[SERVER QoE/FIN BW] windows or reconstructed Transport intervals."
        )
    )
    ap.add_argument(
        "inputs",
        nargs="*",
        help="log file, directory, or glob. Default: script/xplayer_log",
    )
    ap.add_argument(
        "--allocation-source",
        choices=("server", "client"),
        default="server",
        help="which QoE Allocation log to use as target; default server",
    )
    ap.add_argument(
        "--actual-source",
        choices=("auto", "server-bw", "transport"),
        default="auto",
        help=(
            "actual transmission source: [SERVER QoE/FIN BW], client INFO Transport, "
            "or auto fallback; default auto"
        ),
    )
    ap.add_argument(
        "--target-id-mode",
        choices=("auto", "stream", "video"),
        default="auto",
        help=(
            "id namespace used by QoE Allocation entries. Current Amphi logs "
            "use video ids; older logs use QUIC stream ids. Default auto"
        ),
    )
    ap.add_argument(
        "--min-bytes",
        type=int,
        default=1200,
        help="ignore actual streams with fewer bytes in a matched window; default 1200",
    )
    ap.add_argument(
        "--by",
        default="test_name",
        help=(
            "summary grouping: group, overall, alpha, file, or a metadata CSV "
            "column; default test_name"
        ),
    )
    ap.add_argument(
        "--group-column",
        default=None,
        help=(
            "group summary by this qoe.csv column; overrides --by for grouping"
        ),
    )
    ap.add_argument(
        "--metadata-csv",
        type=Path,
        default=None,
        help=(
            "qoe.csv path or stats directory used for metadata grouping. "
            "Default: qoe.csv next to the input run_logs, then latest "
            "script/stats_*/qoe.csv"
        ),
    )
    ap.add_argument(
        "--details",
        action="store_true",
        help="print per-window matching records",
    )
    ap.add_argument(
        "--max-details",
        type=int,
        default=50,
        help="maximum detail rows when --details is set; 0 means all",
    )
    ap.add_argument(
        "--csv",
        type=Path,
        default=None,
        help="optional CSV path for per-window records",
    )
    return ap.parse_args()


def strip_ansi(line: str) -> str:
    return ANSI_RE.sub("", line).rstrip("\n")


def parse_prefix_seconds(line: str) -> float | None:
    m = TIME_RE.search(line)
    if not m:
        return None
    frac = m.group(3)
    return int(m.group(1)) * 60.0 + int(m.group(2)) + int(frac) / (10 ** len(frac))


def expand_inputs(inputs: Iterable[str]) -> list[Path]:
    if not inputs:
        inputs = [str(exp_dir() / "xplayer_log")]

    files: list[Path] = []
    for item in inputs:
        matches = glob.glob(item) or [item]
        for match in matches:
            p = Path(match)
            if p.is_dir():
                files.extend(sorted(p.glob("*.log")))
            elif p.is_file():
                files.append(p)

    out: list[Path] = []
    seen: set[str] = set()
    for p in files:
        real = os.path.realpath(p)
        if real in seen:
            continue
        seen.add(real)
        out.append(p)
    return out


def infer_alpha(path: Path) -> str:
    m = ALPHA_RE.search(path.stem)
    return m.group(1) if m else ""


def infer_group(path: Path) -> str:
    m = GROUP_RE.match(path.stem)
    return m.group(1) if m else "unknown"


def finite_float(text: str, default: float = 0.0) -> float:
    try:
        val = float(text)
    except (TypeError, ValueError):
        return default
    return val if math.isfinite(val) else default


@dataclass
class MetadataIndex:
    csv_path: Path
    column: str
    rows_by_stem: dict[str, dict[str, str]]
    row_count: int

    def lookup(self, path: Path) -> dict[str, str] | None:
        return self.rows_by_stem.get(path.stem)


def sanitize_log_stem(stem: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.\-]+", "-", stem)


def resolve_metadata_csv(path: Path | None,
                         input_files: Sequence[Path] = ()) -> Path:
    if path is not None:
        csv_path = path / "qoe.csv" if path.is_dir() else path
        if not csv_path.is_file():
            raise SystemExit(f"metadata CSV not found: {csv_path}")
        return csv_path

    input_candidates: set[Path] = set()
    for input_file in input_files:
        for parent in input_file.resolve().parents:
            candidate = parent / "qoe.csv"
            if candidate.is_file():
                input_candidates.add(candidate)
                break

    if len(input_candidates) == 1:
        return next(iter(input_candidates))
    if len(input_candidates) > 1:
        paths = ", ".join(str(p) for p in sorted(input_candidates))
        raise SystemExit(
            f"input logs belong to multiple result directories ({paths}); "
            "pass --metadata-csv explicitly"
        )

    candidates = sorted(exp_dir().glob("stats_*/qoe.csv"))
    if not candidates:
        raise SystemExit(
            "metadata grouping needs qoe.csv, but no input-adjacent or "
            "script/stats_*/qoe.csv was found"
        )
    return candidates[-1]


def format_int_tag(value: str) -> str | None:
    value = value.strip()
    if not value:
        return None
    val = finite_float(value, math.nan)
    if math.isfinite(val):
        return str(int(val))
    return value


def format_float_tag(value: str) -> str | None:
    value = value.strip()
    if not value:
        return None
    val = finite_float(value, math.nan)
    if math.isfinite(val):
        return f"{val:g}"
    return value


def prefixed_tag(row: dict[str, str],
                 column: str,
                 prefix: str,
                 is_int: bool) -> str | None:
    value = row.get(column, "")
    formatted = format_int_tag(value) if is_int else format_float_tag(value)
    if formatted is None:
        return None
    return f"{prefix}{formatted}"


def metadata_base_tags(row: dict[str, str]) -> list[str]:
    specs = (
        ("link_buf", "lb", True),
        ("recv_win", "rw", True),
        ("I", "I", True),
        ("K", "K", False),
        ("horizon", "h", True),
        ("smdp_k", "J", True),
        ("loss_rate", "loss", False),
    )
    tags: list[str] = []
    for column, prefix, is_int in specs:
        tag = prefixed_tag(row, column, prefix, is_int)
        if tag is not None:
            tags.append(tag)
    return tags


def metadata_amphi_tag_mode(rows: Sequence[dict[str, str]]) -> str:
    values = {
        value
        for row in rows
        if (value := (row.get("amphi_min_play_prob") or "").strip())
    }
    if not values:
        return "none"
    return "required" if len(values) > 1 else "both"


def metadata_row_stems(row: dict[str, str], amphi_tag_mode: str) -> set[str]:
    group = (row.get("group") or "").strip()
    test_name = (row.get("test_name") or "").strip()
    if not group or not test_name:
        return set()

    tag_sets = [metadata_base_tags(row)]
    amphi_tag = prefixed_tag(row, "amphi_min_play_prob", "u", False)
    if amphi_tag is not None:
        if amphi_tag_mode == "required":
            tag_sets = [tag_sets[0] + [amphi_tag]]
        elif amphi_tag_mode == "both":
            tag_sets = [tag_sets[0], tag_sets[0] + [amphi_tag]]

    stems: set[str] = set()
    for tags in tag_sets:
        suffix = "" if not tags else "-" + "-".join(tags)
        for path_suffix in ("", "-wifi", "-lte"):
            stems.add(sanitize_log_stem(f"{group}-{test_name}{path_suffix}{suffix}"))
    return stems


def load_metadata_index(path: Path | None,
                        column: str,
                        input_files: Sequence[Path] = ()) -> MetadataIndex:
    csv_path = resolve_metadata_csv(path, input_files)
    with csv_path.open("r", newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        fieldnames = reader.fieldnames or []
        if column not in fieldnames:
            raise SystemExit(
                f"metadata column not found: {column}; available: "
                + ", ".join(fieldnames)
            )
        rows = [dict(row) for row in reader]

    amphi_tag_mode = metadata_amphi_tag_mode(rows)
    rows_by_stem: dict[str, dict[str, str]] = {}
    for row in rows:
        for stem in metadata_row_stems(row, amphi_tag_mode):
            rows_by_stem[stem] = row

    return MetadataIndex(csv_path, column, rows_by_stem, len(rows))


def build_transport_interval_windows(path: Path,
                                     allocs: Sequence[Allocation],
                                     requests: Sequence[FinWindow]) -> list[FinWindow]:
    if not allocs or not requests:
        return []

    reqs = sorted(requests, key=lambda w: w.start_s)
    max_end = max(w.end_s for w in reqs)
    windows: list[FinWindow] = []
    req_idx = 0

    for i, alloc in enumerate(allocs):
        start = alloc.rel_time_s
        end = allocs[i + 1].rel_time_s if i + 1 < len(allocs) else max_end
        if end <= start + 1e-6:
            continue

        while req_idx < len(reqs) and reqs[req_idx].end_s <= start + 1e-9:
            req_idx += 1

        bytes_by_stream: dict[int, int] = {}
        j = req_idx
        while j < len(reqs) and reqs[j].start_s < end - 1e-9:
            req = reqs[j]
            overlap = min(end, req.end_s) - max(start, req.start_s)
            if overlap > 1e-9 and req.duration_s > 1e-9:
                sid, total_bytes = next(iter(req.bytes_by_stream.items()))
                b = int(round(total_bytes * overlap / req.duration_s))
                if b > 0:
                    bytes_by_stream[sid] = bytes_by_stream.get(sid, 0) + b
            j += 1

        if bytes_by_stream:
            windows.append(FinWindow(path, alloc.line_no, start, end, end - start,
                                     bytes_by_stream, "transport"))

    return windows


def detect_target_id_mode(path: Path,
                          raw_allocs: Sequence[tuple[int, float, int, dict[int, float], str]],
                          stream_video: dict[int, int],
                          saw_amphi_video_header: bool,
                          requested: str) -> str:
    if requested != "auto":
        return requested
    if not stream_video:
        return "stream"

    alloc_ids: set[int] = set()
    for _, _, _, ratios, _ in raw_allocs:
        alloc_ids.update(ratios)
    if not alloc_ids:
        return "stream"

    video_ids = set(stream_video.values())
    stream_ids = set(stream_video)
    video_hits = sum(1 for sid in alloc_ids if sid in video_ids)
    stream_hits = sum(1 for sid in alloc_ids if sid in stream_ids)

    # Current Amphi/video-allocation logs include x-amphi-video-index request
    # headers and file names normally contain Amphi.  Prefer video mode in that
    # case because small video ids may collide with early QUIC stream ids.
    if saw_amphi_video_header or "Amphi" in path.name:
        return "video"
    if video_hits > stream_hits:
        return "video"
    return "stream"


def remap_windows_to_video(windows: Sequence[FinWindow],
                           stream_video: dict[int, int]) -> list[FinWindow]:
    out: list[FinWindow] = []
    for win in windows:
        bytes_by_video: dict[int, int] = {}
        for sid, b in win.bytes_by_stream.items():
            vid = stream_video.get(sid)
            if vid is None:
                continue
            bytes_by_video[vid] = bytes_by_video.get(vid, 0) + b
        if bytes_by_video:
            out.append(FinWindow(
                win.path, win.line_no, win.start_s, win.end_s,
                win.duration_s, bytes_by_video, f"{win.source}-video"
            ))
    return out


def load_log(path: Path,
             source: str,
             actual_source: str,
             target_id_mode: str) -> tuple[list[Allocation], list[FinWindow], str]:
    source = source.upper()
    raw_allocs: list[tuple[int, float, int, dict[int, float], str]] = []
    server_bw_windows: list[FinWindow] = []
    transport_windows: list[FinWindow] = []
    stream_video: dict[int, int] = {}
    offsets: list[float] = []
    saw_amphi_video_header = False

    with path.open("r", encoding="utf-8", errors="ignore") as fh:
        for line_no, raw in enumerate(fh, 1):
            line = strip_ansi(raw)
            raw_time = parse_prefix_seconds(line)
            if "x-amphi-video-index" in line:
                saw_amphi_video_header = True

            sm = SERVER_STREAM_RE.search(line)
            if sm and raw_time is not None:
                fin_s = finite_float(sm.group(3), math.nan)
                if math.isfinite(fin_s):
                    offsets.append(raw_time - fin_s)

            am = ALLOC_RE.search(line)
            if am and raw_time is not None and am.group(1).upper() == source:
                ratios: dict[int, float] = {}
                for pm in ALLOC_PAIR_RE.finditer(am.group(3)):
                    sid = int(pm.group(1))
                    ratio = finite_float(pm.group(2), 0.0)
                    if ratio < 0.0:
                        ratio = 0.0
                    ratios[sid] = ratio
                if ratios:
                    raw_allocs.append((line_no, raw_time, int(am.group(2)), ratios, source))
                continue

            fm = SERVER_BW_RE.search(line)
            if fm:
                kind = fm.group(1).lower()
                start = finite_float(fm.group(2), math.nan)
                end = finite_float(fm.group(3), math.nan)
                dur = finite_float(fm.group(4), end - start)
                if not (math.isfinite(start) and math.isfinite(end) and end > start):
                    continue
                if not (math.isfinite(dur) and dur > 0.0):
                    dur = end - start

                bytes_by_stream: dict[int, int] = {}
                for pm in SERVER_BW_PAIR_RE.finditer(fm.group(5)):
                    sid = int(pm.group(1))
                    b = int(pm.group(2))
                    if b > 0:
                        bytes_by_stream[sid] = bytes_by_stream.get(sid, 0) + b
                if bytes_by_stream:
                    server_bw_windows.append(FinWindow(
                        path, line_no, start, end, dur, bytes_by_stream,
                        f"server-{kind}-bw"
                    ))
                continue

            tm = TRANSPORT_RE.search(line)
            old_tm = None if tm else TRANSPORT_OLD_RE.search(line)
            if (tm or old_tm) and raw_time is not None:
                if tm:
                    sid = int(tm.group(1))
                    video_id = int(tm.group(2))
                    cost = finite_float(tm.group(4), math.nan)
                    mbps = finite_float(tm.group(5), math.nan)
                    if video_id >= 0:
                        stream_video[sid] = video_id
                else:
                    sid = int(old_tm.group(1))
                    cost = finite_float(old_tm.group(2), math.nan)
                    mbps = finite_float(old_tm.group(3), math.nan)
                if not (math.isfinite(cost) and cost > 0.0 and math.isfinite(mbps) and mbps > 0.0):
                    continue
                # Transport throughput is per completed request. Convert it back to
                # bytes so the same share metric can be used as SERVER FIN BW.
                bytes_sent = int(round(mbps * 1e6 * cost / 8.0))
                if bytes_sent <= 0:
                    continue
                transport_windows.append(FinWindow(
                    path, line_no, raw_time - cost, raw_time, cost,
                    {sid: bytes_sent}, "transport"
                ))

    id_mode = detect_target_id_mode(
        path, raw_allocs, stream_video, saw_amphi_video_header, target_id_mode
    )

    offset = median(offsets) if offsets else None
    use_server_bw = (
        actual_source == "server-bw"
        or (actual_source == "auto" and server_bw_windows and offset is not None)
    )
    use_transport = actual_source == "transport" or (actual_source == "auto" and not use_server_bw)

    if use_server_bw and offset is None:
        return [], [], id_mode
    if use_transport:
        offset = 0.0

    allocs: list[Allocation] = []
    for line_no, raw_time, version, ratios, src in raw_allocs:
        allocs.append(Allocation(path, line_no, src, raw_time,
                                 raw_time - offset, version, ratios))
    allocs.sort(key=lambda a: (a.rel_time_s, a.line_no))

    if use_server_bw:
        windows = server_bw_windows
    elif use_transport:
        windows = build_transport_interval_windows(path, allocs, transport_windows)
    else:
        windows = []

    if id_mode == "video":
        windows = remap_windows_to_video(windows, stream_video)

    return allocs, windows, id_mode


def integrate_target(allocs: Sequence[Allocation],
                     times: Sequence[float],
                     start_s: float,
                     end_s: float) -> dict[int, float] | None:
    duration = end_s - start_s
    if duration <= 1e-12 or not allocs:
        return None

    idx = bisect.bisect_right(times, start_s) - 1
    if idx < 0:
        return None

    accum: dict[int, float] = {}
    t = start_s
    while t < end_s - 1e-12 and idx < len(allocs):
        next_t = end_s
        if idx + 1 < len(allocs):
            next_t = min(next_t, max(t, allocs[idx + 1].rel_time_s))
        dt = next_t - t
        if dt > 1e-12:
            for sid, ratio in allocs[idx].ratios.items():
                if ratio > 0.0:
                    accum[sid] = accum.get(sid, 0.0) + ratio * dt
        t = next_t
        while idx + 1 < len(allocs) and allocs[idx + 1].rel_time_s <= t + 1e-12:
            idx += 1
        if next_t >= end_s - 1e-12:
            break

    return {sid: val / duration for sid, val in accum.items()}


def compare_window(win: FinWindow,
                   allocs: Sequence[Allocation],
                   times: Sequence[float],
                   min_bytes: int) -> MatchRecord | None:
    target_raw = integrate_target(allocs, times, win.start_s, win.end_s)
    if target_raw is None:
        return None
    actual_bytes = {
        sid: b for sid, b in win.bytes_by_stream.items()
        if b >= min_bytes or sid in target_raw
    }
    actual_total = sum(actual_bytes.values())
    if actual_total <= 0:
        return None

    target_sum = sum(v for v in target_raw.values() if v > 0.0)
    streams = sorted(set(actual_bytes) | {sid for sid, v in target_raw.items() if v > 0.0})
    if not streams:
        return None

    actual = {sid: actual_bytes.get(sid, 0) / actual_total for sid in streams}
    if target_sum > 1e-12:
        target = {sid: max(0.0, target_raw.get(sid, 0.0)) / target_sum for sid in streams}
        l1 = 0.5 * sum(abs(actual[sid] - target[sid]) for sid in streams)
    else:
        target = {sid: 0.0 for sid in streams}
        l1 = 1.0

    rmse = math.sqrt(sum((actual[sid] - target[sid]) ** 2 for sid in streams)
                     / max(1, len(streams)))
    dot = sum(actual[sid] * target[sid] for sid in streams)
    an = math.sqrt(sum(actual[sid] ** 2 for sid in streams))
    tn = math.sqrt(sum(target[sid] ** 2 for sid in streams))
    cosine = dot / (an * tn) if an > 1e-12 and tn > 1e-12 else 0.0
    match = max(0.0, min(1.0, 1.0 - l1))
    actual_mbps = actual_total * 8.0 / max(1e-12, win.duration_s) / 1e6

    return MatchRecord(
        path=win.path,
        alpha=infer_alpha(win.path),
        line_no=win.line_no,
        start_s=win.start_s,
        end_s=win.end_s,
        duration_s=win.duration_s,
        actual_source=win.source,
        actual_mbps=actual_mbps,
        target_sum=target_sum,
        match=match,
        l1=l1,
        rmse=rmse,
        cosine=cosine,
        streams=len(streams),
        target=target,
        actual=actual,
    )


def analyze_file(path: Path, source: str, actual_source: str, target_id_mode: str,
                 min_bytes: int) -> list[MatchRecord]:
    allocs, wins, _ = load_log(path, source, actual_source, target_id_mode)
    if not allocs or not wins:
        return []
    times = [a.rel_time_s for a in allocs]
    out: list[MatchRecord] = []
    for win in wins:
        rec = compare_window(win, allocs, times, min_bytes)
        if rec:
            out.append(rec)
    return out


def mean_ci95(vals: Sequence[float]) -> tuple[float, float]:
    xs = [x for x in vals if math.isfinite(x)]
    if not xs:
        return math.nan, math.nan
    mean = sum(xs) / len(xs)
    if len(xs) <= 1:
        return mean, 0.0
    var = sum((x - mean) ** 2 for x in xs) / (len(xs) - 1)
    return mean, 1.96 * math.sqrt(var) / math.sqrt(len(xs))


def fmt_mean_ci(vals: Sequence[float], digits: int = 4) -> str:
    mean, ci = mean_ci95(vals)
    if not math.isfinite(mean):
        return ""
    return f"{mean:.{digits}f} ± {ci:.{digits}f}"


def print_table(rows: Sequence[Sequence[str]], header: Sequence[str]) -> None:
    if not rows:
        print("no matching records")
        return
    widths = [max(len(str(r[i])) for r in [header, *rows]) for i in range(len(header))]
    print("  ".join(str(header[i]).ljust(widths[i]) for i in range(len(header))))
    print("  ".join("-" * widths[i] for i in range(len(header))))
    for row in rows:
        print("  ".join(str(row[i]).rjust(widths[i]) for i in range(len(header))))


def group_key(rec: MatchRecord,
              by: str,
              metadata: MetadataIndex | None = None) -> str:
    if metadata is not None:
        row = metadata.lookup(rec.path)
        if row is None:
            return "unknown"
        return (row.get(metadata.column) or "").strip() or "unknown"
    if by == "alpha":
        return rec.alpha or "unknown"
    if by == "group":
        return infer_group(rec.path)
    if by == "file":
        return os.path.relpath(rec.path, exp_dir())
    return "overall"


def print_summary(records: Sequence[MatchRecord],
                  by: str,
                  metadata: MetadataIndex | None = None) -> None:
    groups: dict[str, list[MatchRecord]] = {}
    for rec in records:
        groups.setdefault(group_key(rec, by, metadata), []).append(rec)

    def sort_key(item: tuple[str, list[MatchRecord]]) -> tuple[int, float | str]:
        key = item[0]
        try:
            return (0, float(key))
        except ValueError:
            return (1, key)

    rows: list[list[str]] = []
    for key, rs in sorted(groups.items(), key=sort_key):
        rows.append([
            key,
            str(len(rs)),
            fmt_mean_ci([r.match for r in rs]),
            fmt_mean_ci([r.l1 for r in rs]),
            fmt_mean_ci([r.rmse for r in rs]),
            fmt_mean_ci([r.cosine for r in rs]),
            fmt_mean_ci([r.target_sum for r in rs]),
            fmt_mean_ci([r.actual_mbps for r in rs]),
        ])

    print_table(rows, [
        metadata.column if metadata is not None else by,
        "n",
        "match(mean ± 95%CI)",
        "l1(mean ± 95%CI)",
        "rmse(mean ± 95%CI)",
        "cosine(mean ± 95%CI)",
        "target_sum(mean ± 95%CI)",
        "actual_mbps(mean ± 95%CI)",
    ])


def print_test_name_summary(records: Sequence[MatchRecord],
                            metadata: MetadataIndex) -> None:
    by_test_group: dict[str, dict[str, list[MatchRecord]]] = {}
    for rec in records:
        row = metadata.lookup(rec.path)
        test_name = "unknown"
        group = infer_group(rec.path)
        if row is not None:
            test_name = (row.get("test_name") or "").strip() or "unknown"
            group = (row.get("group") or "").strip() or group
        by_test_group.setdefault(test_name, {}).setdefault(group, []).append(rec)

    metric_names = (
        "match",
        "l1",
        "rmse",
        "cosine",
        "target_sum",
        "actual_mbps",
    )
    rows: list[list[str]] = []
    for test_name in sorted(by_test_group):
        group_records = by_test_group[test_name]
        values_by_metric: dict[str, list[float]] = {
            metric: [] for metric in metric_names
        }
        windows = 0
        for records_in_group in group_records.values():
            windows += len(records_in_group)
            for metric in metric_names:
                values = [getattr(rec, metric) for rec in records_in_group]
                values_by_metric[metric].append(sum(values) / len(values))

        rows.append([
            test_name,
            str(len(group_records)),
            str(windows),
            *[fmt_mean_ci(values_by_metric[metric]) for metric in metric_names],
        ])

    print_table(rows, [
        "test_name",
        "groups",
        "windows",
        "match(mean ± 95%CI)",
        "l1(mean ± 95%CI)",
        "rmse(mean ± 95%CI)",
        "cosine(mean ± 95%CI)",
        "target_sum(mean ± 95%CI)",
        "actual_mbps(mean ± 95%CI)",
    ])


def fmt_share_map(values: dict[int, float]) -> str:
    return " ".join(f"{sid}:{values[sid]:.3f}" for sid in sorted(values))


def print_details(records: Sequence[MatchRecord], max_rows: int) -> None:
    rows: list[list[str]] = []
    limit = len(records) if max_rows <= 0 else min(max_rows, len(records))
    for rec in records[:limit]:
        rows.append([
            os.path.relpath(rec.path, exp_dir()),
            str(rec.line_no),
            f"{rec.start_s:.3f}-{rec.end_s:.3f}",
            rec.actual_source,
            f"{rec.match:.4f}",
            f"{rec.l1:.4f}",
            f"{rec.actual_mbps:.3f}",
            f"{rec.target_sum:.3f}",
            fmt_share_map(rec.target),
            fmt_share_map(rec.actual),
        ])
    print_table(rows, [
        "file", "line", "window", "actual", "match", "l1", "actual_mbps",
        "target_sum", "target_share", "actual_share",
    ])


def write_csv(path: Path, records: Sequence[MatchRecord]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow([
            "file", "alpha", "line", "start_s", "end_s", "duration_s",
            "actual_source", "match", "l1", "rmse", "cosine", "target_sum",
            "actual_mbps", "target_share", "actual_share",
        ])
        for rec in records:
            writer.writerow([
                os.path.relpath(rec.path, exp_dir()),
                rec.alpha,
                rec.line_no,
                f"{rec.start_s:.6f}",
                f"{rec.end_s:.6f}",
                f"{rec.duration_s:.6f}",
                rec.actual_source,
                f"{rec.match:.6f}",
                f"{rec.l1:.6f}",
                f"{rec.rmse:.6f}",
                f"{rec.cosine:.6f}",
                f"{rec.target_sum:.6f}",
                f"{rec.actual_mbps:.6f}",
                fmt_share_map(rec.target),
                fmt_share_map(rec.actual),
            ])


def main() -> None:
    args = parse_args()
    files = expand_inputs(args.inputs)
    if not files:
        raise SystemExit("no log files found")

    builtin_groups = {"group", "overall", "alpha", "file"}
    group_by = args.by
    metadata: MetadataIndex | None = None
    metadata_column = args.group_column
    if metadata_column:
        group_by = "metadata"
    elif args.by not in builtin_groups:
        metadata_column = args.by
        group_by = "metadata"

    if metadata_column:
        metadata = load_metadata_index(args.metadata_csv, metadata_column, files)

    records: list[MatchRecord] = []
    for path in files:
        records.extend(analyze_file(path, args.allocation_source,
                                    args.actual_source, args.target_id_mode,
                                    args.min_bytes))

    if not records:
        raise SystemExit(
            "no allocation/FIN-BW windows could be matched; check log path "
            "and allocation source"
        )

    print(f"logs: {len(files)}")
    print(f"windows: {len(records)}")
    print(f"allocation_source: {args.allocation_source}")
    print(f"actual_source: {args.actual_source}")
    print(f"target_id_mode: {args.target_id_mode}")
    print(f"min_bytes: {args.min_bytes}")
    if metadata is not None:
        record_paths = {rec.path for rec in records}
        matched_logs = sum(1 for path in record_paths if metadata.lookup(path))
        print(f"group_by: {metadata.column}")
        print(f"metadata_csv: {metadata.csv_path}")
        print(f"metadata_rows: {metadata.row_count}")
        print(f"metadata_matched_logs: {matched_logs}/{len(record_paths)}")
    print()

    if metadata is not None and metadata.column == "test_name":
        print_test_name_summary(records, metadata)
    else:
        print_summary(records, group_by, metadata)

    if metadata is None and args.by == "overall" and len({r.alpha for r in records if r.alpha}) > 1:
        print()
        print_summary(records, "alpha")

    if args.details:
        print()
        print_details(records, args.max_details)

    if args.csv:
        write_csv(args.csv, records)
        print(f"\nwrote {args.csv}")


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:
        try:
            sys.stdout.close()
        finally:
            raise SystemExit(0)
