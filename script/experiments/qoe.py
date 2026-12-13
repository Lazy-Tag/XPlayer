#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
# -*- coding: utf-8 -*-
"""
Batch QoE runner.

The heavy lifting lives under script/experiments/.  This file keeps CLI parsing
and runtime orchestration so the behavior remains easy to inspect.
"""

from __future__ import annotations

import argparse
import csv
import errno
import math
import os
import queue
import random
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections import defaultdict
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from datetime import datetime
from itertools import product
from typing import (
    Any,
    Dict,
    Iterable,
    List,
    NamedTuple,
    Optional,
    Sequence,
    Set,
    Tuple,
    Union,
)
from urllib.parse import urlsplit, urlunsplit

try:
    from tqdm import tqdm
except ImportError:
    tqdm = None

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from experiments.config import (
    ACK_K_DEFAULT,
    ACK_K_PARAMS,
    AMPHI_MIN_PLAY_PROB_DEFAULT,
    AMPHI_MIN_PLAY_PROBS,
    BBB_CHUNK_DATASET_DIR,
    BBB_CHUNK_DURATIONS,
    CLIENT_ARGS,
    DEFAULT_BBB_DATASET_ROOT,
    DEFAULT_GAMORA_MODEL,
    DEFAULT_VIDEO_RESOURCE_SWEEP,
    FAST_SWIPE_DEFAULT,
    GAMORA_TRAINING_DIR,
    HORIZON_DEFAULT,
    HORIZONS,
    LINK_BUFFER_SIZE_DEFAULT,
    LINK_BUFFER_SIZES,
    LOSS_RATES,
    MAX_RECV_WINDOW_DEFAULT,
    MAX_RECV_WINDOWS,
    MIN_TRACE_TOTAL_BPS,
    MODE_GROUPS,
    MODES,
    PLAY_VIDEO_COUNT,
    PROJECT_ROOT,
    SERVER_ARGS,
    SERVER_MODE_OVERRIDES,
    SMDP_K_DEFAULT,
    SMDP_KS,
    SMDP_RUN_INTERVALS_MS,
    SMDP_RUN_INTERVAL_DEFAULT_MS,
    VIDEO_FIXED_BBB_DIR,
    build_dir,
)
from experiments.dataset import (
    build_global_switch_trace,
    find_video_mpd,
    find_video_unit_mpd,
    mpd_min_video_bitrate_bps,
    mpd_url_from_video_mpd,
    require_fixed_video_ladder,
    resolve_network_trace_dir,
    resolve_video_distribution_dir,
)
from experiments.resource_usage import (
    ResourceUsageRecorder, GNU_TIME_BIN, partition_resource_cpus, resource_cpu_affinity,
    host_partition_cpus, host_worker_cpuset,
)
from experiments.report import (
    TABLE_NAMES,
    build_result_rows,
    build_table_headers,
    csv_write_and_fsync,
)
from experiments.runner import (
    ActiveProcessRegistry,
    cleanup_runtime_processes,
    read_server_delta,
    run_shell,
    start_demo_server,
    stop_demo_server,
    wait_for_server_summary,
)
from experiments.traces import (
    calc_p50_bps,
    filter_trace_pairs_by_min_bitrate,
    median_rtt_ms,
    read_rtt_file,
    rtt_trace_for_data_trace,
    scan_paired_trace_dir,
    scan_traces,
)


RttArg = Union[int, str]
TracePair = Tuple[int, str, str, str, str, str, RttArg, RttArg, int]


class VideoResource(NamedTuple):
    label: str
    mpd_path: str
    gamora_profile: str


RUNTIME_ERROR_PATTERNS = (
    (
        "server_read_handler packet process error",
        re.compile(r"server_read_handler:\s*packet process err", re.IGNORECASE),
    ),
)
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
LOG_TIMESTAMP_RE = re.compile(r"\[(\d+):(\d{2}):(\d{3})\s+[^\]]+\]")
ABR_DECISION_RE = re.compile(
    r"Next request:\s*Video=(\d+)\s+Chunk=(\d+)\s+Rep=(\d+)"
)
MEASUREMENT_LOG_MARKERS = (
    "[DATA OWD MEASUREMENT SEND]",
    "[DATA OWD MEASUREMENT RECV]",
    "[ACK OWD MEASUREMENT SEND]",
    "[ACK OWD MEASUREMENT RECV]",
    "[RTT MEASUREMENT ACK]",
)
ABR_LOCK_REFERENCE_MODE = "ABR-Lock-Reference"
ABR_LOCK_REFERENCE_REMOVE_OPTIONS = frozenset({
    "-z",
})
CCA_NAMES = {
    "b": "BBR",
    "B": "BBRv2",
    "c": "CUBIC",
    "r": "Reno",
    "P": "Copa",
}
CCA_CHOICES = tuple(CCA_NAMES)
CCA_SWEEP_CHOICES = CCA_CHOICES


class ProgressReporter:
    """Serialize progress and status output across parallel workers."""

    def __init__(self, total: int, progress_factory) -> None:
        self.total = total
        self.completed = 0
        self._lock = threading.Lock()
        self._bar = (
            progress_factory(total=total, desc="qoe", dynamic_ncols=True)
            if progress_factory is not None
            else None
        )

    def message(self, message: str) -> None:
        with self._lock:
            if self._bar is not None:
                self._bar.write(message)
            else:
                print(message, flush=True)

    def update(self, count: int = 1) -> None:
        with self._lock:
            self.completed += count
            if self._bar is not None:
                self._bar.update(count)
            else:
                print(
                    f"[PROGRESS] qoe {self.completed}/{self.total}",
                    flush=True,
                )

    def close(self) -> None:
        with self._lock:
            if self._bar is not None:
                self._bar.close()
                self._bar = None


def format_group_ids(group_ids: Iterable[int]) -> str:
    values = sorted(set(int(group_id) for group_id in group_ids))
    if not values:
        return "none"

    ranges: List[str] = []
    start = previous = values[0]
    for value in values[1:]:
        if value == previous + 1:
            previous = value
            continue
        ranges.append(
            str(start) if start == previous else f"{start}-{previous}")
        start = previous = value
    ranges.append(str(start) if start == previous else f"{start}-{previous}")
    return ",".join(ranges)


def cancel_parallel_work(
    cancel_event: threading.Event,
    futures: List[Future[Any]],
    process_registry: ActiveProcessRegistry,
) -> Tuple[int, int]:
    cancel_event.set()
    cancelled_futures = sum(1 for future in futures if future.cancel())
    terminated_processes = process_registry.terminate_all()
    return cancelled_futures, terminated_processes


def mode_uses_amphi(extra: Dict[str, str]) -> bool:
    return extra.get("-Q") in ("amphi", "equal", "ru")


def _select_single_video(video_id: str,
                         dataset_root: str) -> Tuple[str, str]:
    requested_video = str(video_id).strip()
    if requested_video.lower() == "bbb":
        return find_video_mpd(dataset_root), "bbb"

    return find_video_unit_mpd(VIDEO_FIXED_BBB_DIR, requested_video), "bbb"


def select_video_mpd(args: argparse.Namespace,
                     dataset_root: str) -> Tuple[str, str]:
    """Return one MPD reused by every logical video and its model profile."""
    return _select_single_video(args.video, dataset_root)


def _video_resource(video_id: str,
                    dataset_root: str) -> VideoResource:
    requested_video = str(video_id).strip()
    video_mpd, profile = _select_single_video(requested_video, dataset_root)
    canonical_id = (
        "bbb" if requested_video.lower() == "bbb" else requested_video
    )
    return VideoResource(canonical_id, video_mpd, profile)


def parse_video_resource(token: str,
                         dataset_root: str) -> VideoResource:
    requested = str(token).strip()
    if not requested:
        raise RuntimeError("video resource cannot be empty")
    if requested.lower() == "mix":
        raise RuntimeError(
            "mix video resource requires playlist support; this branch uses "
            "one direct MPD per experiment"
        )
    if requested.lower() == "bbb":
        return _video_resource("bbb", dataset_root)

    if ":" in requested:
        raise RuntimeError(
            f"invalid video resource: {requested!r}; use a bare video id"
        )
    video_id = requested
    if not video_id:
        raise RuntimeError(f"video resource has no video id: {requested!r}")
    return _video_resource(video_id, dataset_root)


def select_video_resources(args: argparse.Namespace,
                           dataset_root: str) -> List[VideoResource]:
    chunk_durations = getattr(args, "chunk_durations", None)
    if chunk_durations is not None:
        return [
            _video_resource(
                "bbb", os.path.join(dataset_root, f"{seconds}s")
            )._replace(label=f"{seconds}s")
            for seconds in chunk_durations
        ]

    if args.resource is None:
        return [
            _video_resource(args.video, dataset_root)
        ]

    tokens = args.resource or list(DEFAULT_VIDEO_RESOURCE_SWEEP)
    resources = [parse_video_resource(token, dataset_root) for token in tokens]
    if args.resource == []:
        display_labels = {
            "bbb": "BBB",
            "daily-dweebs": "Daily",
            "charge": "Charge",
            "coffee-run": "Coffee",
        }
        resources = [
            resource._replace(
                label=display_labels.get(resource.label, resource.label))
            for resource in resources
        ]
    labels = [resource.label for resource in resources]
    if len(labels) != len(set(labels)):
        raise RuntimeError("--resource contains duplicate video sources")
    return resources


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser("QoE batch tester (scene-isolated)")
    ap.add_argument(
        "dataset_root",
        nargs="?",
        default=None,
        help=("BBB dataset root; videos must be under <root>/video_set; "
              "network inputs use the fixed third_party/short-video_streaming_trace_set/trace_set; "
              "default: video_resources/bbb/default; with --chunk-duration, "
              "the default is video_resources/bbb/chunks"),
    )
    ap.add_argument(
        "--player",
        choices=("release", "debug"),
        default="release",
        help="select build/player/player or player_debug; default release",
    )
    ap.add_argument(
        "--network-trace-dir",
        default="",
        help=("advanced override for a complete trace-set directory containing "
              "wifi/, cellular/, and switch_trace/"),
    )
    ap.add_argument(
        "--video-distribution-dir",
        default="",
        help="advanced one-off override for the bundled switch_trace directory",
    )
    ap.add_argument(
        "--video",
        default="bbb",
        help=("single video reused by all ten logical videos; default bbb. "
              "Other values are directory names below video_resources/fixed-bbb, "
              "for example --video coffee-run"),
    )
    ap.add_argument(
        "--resource",
        nargs="*",
        metavar="SOURCE",
        default=None,
        help=("iterate video resources. With no SOURCE, run BBB, Daily, "
              "Charge, and Coffee. Specify bbb or a VIDEO_ID to "
              "select exact fixed-BBB-ladder sources"),
    )
    ap.add_argument(
        "--chunk-duration", "--chunk_duration",
        dest="chunk_durations",
        nargs="*",
        type=int,
        metavar="SECONDS",
        default=None,
        help=(
            "sweep BBB chunk-duration resources below the chunk dataset root; "
            "with no SECONDS, run 1 2 3 4 5"
        ),
    )
    ap.add_argument("-m", "--mode-group", type=int,
                    choices=sorted(MODE_GROUPS), default=0)
    ap.add_argument("--seed", type=int, default=123456)
    ap.add_argument(
        "--repeat",
        dest="repeat_values",
        nargs="+",
        metavar="N_OR_SEED",
        default=None,
        help=(
            "with one value, repeat N times using the same run_test --seed; "
            "with multiple values, use them as the explicit seed list. "
            "Comma-separated seed lists are also accepted; each repeat is "
            "written as an independent sample group"
        ),
    )
    ap.set_defaults(repeat=1)
    ap.add_argument(
        "--loss",
        action="store_true",
        help=(
            "sweep configured loss rates on the path with lower p50 "
            "downlink bandwidth in each network group"
        ),
    )
    ap.add_argument(
        "--owd-measurement",
        action="store_true",
        help=(
            "measure server Data OWD, client ACK-scheduler OWD, and "
            "SRTT against host-clock ground truth"
        ),
    )
    ap.add_argument("--link-buf", action="store_true")
    ap.add_argument("--recv-win", action="store_true")
    ap.add_argument(
        "--lambda", "--K", dest="k_sweep", action="store_true",
        help=(
            "sweep ACK-scheduler lambda; --K is retained as a compatibility "
            "alias"
        ),
    )
    ap.add_argument("--smdp-k", dest="smdp_k_sweep", action="store_true",
                    help="sweep SMDP active concurrent slots; pass -J with values 2,3,4,5")
    ap.add_argument(
        "--smdp-run-interval", "--smdp-run-interval-ms",
        dest="smdp_run_intervals_ms", nargs="*", type=int,
        metavar="MS", default=None,
        help=("sweep allocation worker intervals via player -T; with no MS, "
              f"use {SMDP_RUN_INTERVALS_MS}; omitted uses {SMDP_RUN_INTERVAL_DEFAULT_MS} ms"),
    )
    ap.add_argument("--amphi-prob", dest="amphi_prob_sweep", action="store_true",
                    help="sweep Amphi minimum play probability for admitting new chunk requests")
    ap.add_argument("--fast-swipe", dest="fast_swipe", type=float, nargs="?",
                    const=FAST_SWIPE_DEFAULT, default=None,
                    help=f"pass -k FAST_SWIPE to client; default value is {FAST_SWIPE_DEFAULT:g}")
    ap.add_argument("--user-ops", dest="user_ops", action="store_true",
                    help="enable deterministic per-video pause/back/seek/speed operations; the shared -E seed keeps each group identical across modes")
    ap.add_argument("--cold-start", dest="cold_start", action="store_true",
                    help="run both all_video (global prior) and per_video (per-video prior), with identical original switch-time and demand samples")
    ap.add_argument("--preload", choices=["dashlet", "deload", "oracle", "amphi", "equal", "ru", "gamora"],
                    help="filter the selected group by preload algorithm; equal explicitly selects the ungrouped Equal variant")
    ap.add_argument(
        "--gamora-policy",
        help="override the default BBB-ladder Gamora checkpoint",
    )
    ap.add_argument(
        "--gamora-startup-timeout", type=float, default=15.0,
        help="Gamora policy server startup timeout in seconds; default 15",
    )
    ap.add_argument("--abr", action="store_true",
                    help="use robust throughput-based ABR; passed as -A")
    ap.add_argument("--horizon", dest="h_sweep", action="store_true",
                    help="sweep horizon list; when enabled, pass -H to client AND append horizon/avg_smdp_cost_ms columns")
    ap.add_argument("--only-group", default=None,
                    help="run selected group(s), e.g. 5, 1-10, or 1,3,7-9")
    ap.add_argument("--abnormal-gap-sec", type=float, default=15.0,
                    help="copy current run logs to abnormal_logs when adjacent timestamped log lines differ by more than this many seconds; <=0 disables")
    ap.add_argument("--lock-abr-decisions", action="store_true",
                    help="record one ABR decision trace per network-trace group/parameter key and replay it for later modes in the same group")
    ap.add_argument("--archive-transport-logs", action="store_true",
                    help="copy slog.log/clog.log/skeys.log for every completed run into <result_dir>/transport_logs")
    ap.add_argument("--out-dir",
                    help="write result CSVs and archived logs directly to this directory instead of stats_<timestamp>")
    ap.add_argument("--cc", choices=CCA_CHOICES,
                    help="set client and server congestion control together: b=BBR, B=BBRv2, c=CUBIC, r=Reno, P=Copa")
    ap.add_argument("--client-cc", choices=CCA_CHOICES,
                    help="override only client congestion control")
    ap.add_argument("--server-cc", choices=CCA_CHOICES,
                    help="override only server congestion control")
    ap.add_argument("--ccas", "--all-ccas", dest="cca_sweep",
                    action="store_true",
                    help=f"run every selected mode with {', '.join(CCA_NAMES.values())} on both client and server")
    ap.add_argument("--jobs", type=int, default=1,
                    help="number of parallel cases; submit parameters/modes then "
                         "network groups within each repeat, finishing the "
                         "repeat before starting the next; default 1")
    ap.add_argument("--port-base", type=int, default=8443,
                    help="first UDP server port used by parallel workers; default 8443")
    ap.add_argument("--timeout", type=float, default=180.0,
                    help="parallel mode timeout for each client run in seconds; <=0 disables")
    ap.add_argument("--retries", type=int, default=1,
                    help="parallel mode retries after a failed run or Gamora startup; default 1")
    ap.add_argument(
        "--resource-usage", "--cpu-usage",
        dest="resource_usage",
        action="store_true",
        help=(
            "measure per-run player, server, and Gamora-policy CPU usage "
            "and peak RSS memory (MiB); "
            "parallel runs receive disjoint physical CPU cores (at least 2 per worker)"
        ),
    )
    args = ap.parse_args()
    if args.smdp_run_intervals_ms is not None:
        if not args.smdp_run_intervals_ms:
            args.smdp_run_intervals_ms = list(SMDP_RUN_INTERVALS_MS)
        if any(value <= 0 or value > 2147483647 for value in args.smdp_run_intervals_ms):
            ap.error("--smdp-run-interval values must be integers in 1..2147483647 ms")
        if len(set(args.smdp_run_intervals_ms)) != len(args.smdp_run_intervals_ms):
            ap.error("--smdp-run-interval contains duplicate values")
    if args.chunk_durations is not None:
        if not args.chunk_durations:
            args.chunk_durations = list(BBB_CHUNK_DURATIONS)
        if any(seconds <= 0 for seconds in args.chunk_durations):
            ap.error("--chunk-duration values must be positive integers")
        if len(args.chunk_durations) != len(set(args.chunk_durations)):
            ap.error("--chunk-duration contains duplicate values")
        if args.resource is not None:
            ap.error("--chunk-duration cannot be combined with --resource")
        if str(args.video).strip().lower() != "bbb":
            ap.error("--chunk-duration cannot be combined with --video")
    if args.dataset_root is None:
        args.dataset_root = (
            BBB_CHUNK_DATASET_DIR
            if args.chunk_durations is not None
            else DEFAULT_BBB_DATASET_ROOT
        )
    if args.cc and (args.client_cc or args.server_cc):
        ap.error("--cc cannot be combined with --client-cc or --server-cc")
    if args.cca_sweep and (args.cc or args.client_cc or args.server_cc):
        ap.error(
            "--ccas cannot be combined with --cc, --client-cc, or --server-cc"
        )
    if args.cc:
        args.client_cc = args.cc
        args.server_cc = args.cc
    if args.jobs < 1:
        ap.error("--jobs must be >= 1")
    if args.retries < 0:
        ap.error("--retries must be >= 0")
    if not math.isfinite(args.gamora_startup_timeout) or args.gamora_startup_timeout <= 0:
        ap.error("--gamora-startup-timeout must be a finite positive number")
    if args.port_base <= 0 or args.port_base > 65535:
        ap.error("--port-base must be in 1..65535")
    if (args.resource is not None
            and str(args.video).strip().lower() != "bbb"):
        ap.error("--resource cannot be combined with --video")
    return args


def parse_group_selection(raw: Optional[str], total_pairs: int) -> Optional[Set[int]]:
    if raw is None:
        return None

    groups: Set[int] = set()
    for part in str(raw).split(","):
        token = part.strip()
        if not token:
            continue

        if "-" in token:
            left, right = token.split("-", 1)
            start = int(left)
            end = int(right)
            if start > end:
                raise RuntimeError(f"--only-group={raw} is invalid: range {token} is reversed")
            groups.update(range(start, end + 1))
        else:
            groups.add(int(token))

    if not groups:
        raise RuntimeError(f"--only-group={raw} is invalid: no groups were parsed")

    bad = [g for g in sorted(groups) if g <= 0 or g > total_pairs]
    if bad:
        raise RuntimeError(
            f"--only-group={raw} is invalid: group {bad[0]} is outside 1..{total_pairs}"
        )

    return groups


def select_loss_path(wifi_down: str, cell_down: str) -> str:
    """Choose the path with lower p50 downlink bandwidth."""

    wifi_bps = calc_p50_bps(wifi_down)
    cell_bps = calc_p50_bps(cell_down)
    return "wifi" if wifi_bps <= cell_bps else "lte"


def path_loss_rates(
    enabled: bool,
    loss_rate: float,
    wifi_down: str,
    cell_down: str,
) -> Tuple[float, float]:
    """Return Wi-Fi/LTE loss with only the lower-p50 path impaired."""

    if not enabled:
        return 0.0, 0.0
    if select_loss_path(wifi_down, cell_down) == "wifi":
        return float(loss_rate), 0.0
    return 0.0, float(loss_rate)


def extract_abr_decisions(text: str) -> List[Tuple[int, int, int]]:
    return [
        (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        for m in ABR_DECISION_RE.finditer(text or "")
    ]


def abr_decision_key(pair_group_idx: int, log_tag: str) -> str:
    raw = f"group{pair_group_idx}{log_tag}"
    key = re.sub(r"[^A-Za-z0-9_.\-]+", "-", raw).strip("-")
    return key or "default"


def abr_lock_decision_key(
    pair_group_idx: int,
    log_tag: str,
    cca: Optional[str],
    seed: Optional[int] = None,
) -> str:
    decision_tag = log_tag if cca is None else f"{log_tag}-cc{cca}"
    if seed is not None:
        decision_tag += f"-seed{seed}"
    return abr_decision_key(pair_group_idx, decision_tag)


def build_abr_lock_reference_cli_args(
    source: Dict[str, str],
) -> Dict[str, str]:
    reference = {
        option: value
        for option, value in source.items()
        if option not in ABR_LOCK_REFERENCE_REMOVE_OPTIONS
    }
    reference.update(dict(MODES)["Amphi"])
    reference.setdefault("-u", f"{AMPHI_MIN_PLAY_PROB_DEFAULT:g}")
    return reference


def build_parallel_abr_lock_waves(
    specs: List[Dict[str, Any]],
    lock_enabled: bool,
    recorded_keys: Optional[Set[str]] = None,
) -> List[List[Dict[str, Any]]]:
    if not lock_enabled:
        return [specs]

    references: List[Dict[str, Any]] = []
    seen_keys: Set[str] = set(recorded_keys or ())
    trace_fields = {
        "cell_up": "abr_lock_cell_up",
        "cell_down": "abr_lock_cell_down",
        "wifi_up": "abr_lock_wifi_up",
        "wifi_down": "abr_lock_wifi_down",
        "wifi_rtt": "abr_lock_wifi_rtt",
        "lte_rtt": "abr_lock_lte_rtt",
        "wifi_loss": "abr_lock_wifi_loss",
        "lte_loss": "abr_lock_lte_loss",
    }
    for spec in specs:
        decision_key = str(spec["abr_lock_key"])
        if decision_key in seen_keys:
            continue
        seen_keys.add(decision_key)

        reference = dict(spec)
        reference.update({
            target: spec[source]
            for target, source in trace_fields.items()
        })
        reference.update({
            "mode_name": "Amphi",
            "result_mode_name": ABR_LOCK_REFERENCE_MODE,
            "log_tag": spec["abr_lock_tag"],
            "cli_args": build_abr_lock_reference_cli_args(
                spec["cli_args"]
            ),
            "lock_reference": True,
        })
        references.append(reference)

    return [references, specs]


def url_with_port(url: str, port: int) -> str:
    parts = urlsplit(url)
    host = parts.hostname
    if not host:
        raise RuntimeError(f"URL has no hostname: {url}")
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    userinfo = ""
    if parts.username:
        userinfo = parts.username
        if parts.password:
            userinfo += f":{parts.password}"
        userinfo += "@"
    return urlunsplit((
        parts.scheme,
        f"{userinfo}{host}:{port}",
        parts.path,
        parts.query,
        parts.fragment,
    ))


def write_abr_decision_trace(path: str,
                             decisions: List[Tuple[int, int, int]]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write("# video chunk rep\n")
        for video, chunk, rep in decisions:
            f.write(f"{video} {chunk} {rep}\n")


def select_modes(args: argparse.Namespace) -> List[Tuple[str, Dict[str, str]]]:
    selected_mode_names = MODE_GROUPS[args.mode_group]
    modes_by_name = dict(MODES)
    modes = [
        (name, modes_by_name[name])
        for name in selected_mode_names
        if name in modes_by_name
    ]
    if args.preload:
        modes = [m for m in modes if m[1].get("-Q") == args.preload]
        if args.preload == "equal" and not modes:
            # Equal remains opt-in without appearing in any automatic group.
            modes = [("Equal", modes_by_name["Equal"])]
    return modes


def needs_gamora_policy(modes: List[Tuple[str, Dict[str, str]]]) -> bool:
    return any(extra.get("-Q") == "gamora" for _name, extra in modes)


def resolve_repeat_seeds(
    repeat_values: Optional[Sequence[str]],
    base_seed: int,
) -> List[int]:
    """Resolve the compatible repeat-count or explicit-seed-list syntax."""
    if repeat_values is None:
        return [int(base_seed)]

    tokens = [
        token.strip()
        for value in repeat_values
        for token in str(value).split(",")
        if token.strip()
    ]
    if not tokens:
        raise ValueError("--repeat requires a repeat count or seed list")

    try:
        values = [int(token) for token in tokens]
    except ValueError as exc:
        raise ValueError(
            "--repeat values must be integer repeat counts or seeds"
        ) from exc

    if len(values) == 1:
        repeat_count = values[0]
        if repeat_count < 1:
            raise ValueError("--repeat count must be >= 1")
        return [int(base_seed)] * repeat_count

    return values


def repeat_qoe_seed(repeat_seeds: Sequence[int], repeat_idx: int) -> int:
    """Return an explicit run_test seed for a one-based repeat index."""
    if repeat_idx < 1:
        raise ValueError("repeat_idx must be >= 1")
    if repeat_idx > len(repeat_seeds):
        raise ValueError("repeat_idx exceeds the repeat seed list")
    return int(repeat_seeds[repeat_idx - 1])


def repeat_sample_group(
    source_group_idx: int,
    repeat_idx: int,
    total_source_groups: int,
) -> int:
    """Give each (source group, repeat seed) pair a unique sample group."""
    if source_group_idx < 1 or source_group_idx > total_source_groups:
        raise ValueError("source_group_idx is outside the source group range")
    if repeat_idx < 1:
        raise ValueError("repeat_idx must be >= 1")
    if total_source_groups < 1:
        raise ValueError("total_source_groups must be >= 1")
    return source_group_idx + (repeat_idx - 1) * total_source_groups


def remove_stale_gamora_socket(sock_path: str) -> None:
    """Remove only an inactive socket owned by this runtime instance."""
    if not os.path.lexists(sock_path):
        return
    if not stat.S_ISSOCK(os.lstat(sock_path).st_mode):
        raise RuntimeError(f"Gamora policy socket path is not a socket: {sock_path}")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.1)
        try:
            probe.connect(sock_path)
        except OSError as exc:
            if exc.errno not in (errno.ECONNREFUSED, errno.ENOENT):
                raise RuntimeError(f"Cannot check existing Gamora policy socket: {sock_path}") from exc
        else:
            raise RuntimeError(f"Gamora policy socket is already active: {sock_path}")
    try:
        os.unlink(sock_path)
    except FileNotFoundError:
        pass


def start_gamora_policy_server(
    work_dir: str,
    model_path: str,
    instance: Optional[str] = None,
    startup_timeout: float = 15.0,
):
    if not math.isfinite(startup_timeout) or startup_timeout <= 0:
        raise ValueError("Gamora startup timeout must be a finite positive number")
    sock_dir = os.path.join(work_dir, "gamora")
    if instance:
        sock_dir = os.path.join(sock_dir, instance)
    os.makedirs(sock_dir, exist_ok=True)
    sock_path = os.path.join(sock_dir, "policy.sock")
    remove_stale_gamora_socket(sock_path)
    log_name = (
        "gamora_policy.log"
        if not instance
        else f"gamora_policy-{instance}.log"
    )
    log_path = os.path.join(work_dir, "xplayer_log", log_name)
    script = str(GAMORA_TRAINING_DIR / "gamora_policy_server.py")
    model = os.path.abspath(model_path)
    cmd = [sys.executable, script, "--socket", sock_path, "--model", model]

    log_fh = open(log_path, "a", encoding="utf-8", errors="ignore")
    log_fh.write("[GamoraPolicy cmd] " + " ".join(cmd) + "\n")
    log_fh.flush()
    proc = None
    started = time.monotonic()
    deadline = started + startup_timeout
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            cwd=work_dir,
        )
        while True:
            status = proc.poll()
            if status is not None:
                reason = f"exited with status {status}"
                break
            # A socket file alone is insufficient: bind() can precede listen().
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                probe.settimeout(0.1)
                try:
                    probe.connect(sock_path)
                except OSError:
                    pass
                else:
                    if proc.poll() is None:
                        export_env = instance is None
                        log_fh.write(
                            f"[GamoraPolicy ready] elapsed={time.monotonic() - started:.3f}s\n")
                        log_fh.flush()
                        if export_env:
                            os.environ["XQC_GAMORA_SOCKET"] = sock_path
                        return proc, log_fh, sock_path, export_env
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                reason = f"timed out after {startup_timeout:g}s"
                break
            time.sleep(min(0.05, remaining))
        raise RuntimeError(
            f"Gamora policy server failed to start ({reason}; "
            f"elapsed={time.monotonic() - started:.3f}s): {log_path}")
    except BaseException:
        if proc is None:
            log_fh.close()
        else:
            stop_gamora_policy_server((proc, log_fh, sock_path, False))
        raise


def stop_gamora_policy_server(handle) -> None:
    if not handle:
        return
    proc, log_fh, sock_path, export_env = handle
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
    finally:
        if export_env:
            os.environ.pop("XQC_GAMORA_SOCKET", None)
        try:
            os.unlink(sock_path)
        except FileNotFoundError:
            pass
        log_fh.close()


def build_trace_pairs(args: argparse.Namespace,
                      dataset_root: str,
                      dataset_name: str,
                      base_dir: str,
                      min_trace_bps: int,
                      seed: Optional[int] = None,
                      ) -> Tuple[List[TracePair], bool, str]:
    trace_seed = int(args.seed if seed is None else seed)
    network_dir = os.path.join(base_dir, "network_trace")

    def has_bbb_trace_layout(path: str) -> bool:
        return (
            os.path.isdir(os.path.join(path, "wifi"))
            and os.path.isdir(os.path.join(path, "cellular"))
        )

    hide_scene = has_bbb_trace_layout(base_dir) or has_bbb_trace_layout(network_dir)

    def read_optional_rtts(path: str) -> List[int]:
        if not os.path.isfile(path):
            return []
        return read_rtt_file(path)

    if hide_scene:
        wifi_rtts = read_optional_rtts(os.path.join(network_dir, "wifi_rtt"))
        lte_rtts = read_optional_rtts(os.path.join(network_dir, "lte_rtt"))
    else:
        wifi_rtts = read_rtt_file(os.path.join(network_dir, "wifi_rtt"))
        lte_rtts = read_rtt_file(os.path.join(network_dir, "lte_rtt"))

    if hide_scene:
        trace_source_dir = (
            base_dir if has_bbb_trace_layout(base_dir) else network_dir
        )
        tmp_pairs = scan_paired_trace_dir(
            trace_source_dir, trace_seed, min_trace_bps)
    else:
        tmp_pairs = []
        scenes = scan_traces(network_dir)
        for scene, data in list(scenes.items()):
            if not data["wifi"] or not data.get("lte_pairs"):
                print(f"⚠️  Scene {scene} is missing Wi-Fi or LTE; skipping")
                del scenes[scene]
        if not scenes:
            raise RuntimeError("❌ No complete scenes found")

        for scene in sorted(scenes.keys()):
            data = scenes[scene]
            wifi_list = sorted(data["wifi"])
            lte_list = sorted(data["lte_pairs"], key=lambda x: (x[0], x[1]))
            for cell_up, cell_down in lte_list:
                for wifi_t in wifi_list:
                    tmp_pairs.append((scene, wifi_t, wifi_t, cell_up, cell_down))

    if dataset_name != "jellyfin":
        tmp_pairs, _ = filter_trace_pairs_by_min_bitrate(
            tmp_pairs, min_trace_bps)
        if not tmp_pairs:
            raise RuntimeError(
                "no trace pairs satisfy median_5s(wifi)+median_5s(cell) > "
                f"{min_trace_bps / 1e6:.3f}Mbps"
            )

    rnd = random.Random(trace_seed)

    def rtt_arg_for_trace(trace_path: str, fallback_rtts: List[int], label: str) -> RttArg:
        rtt_trace = rtt_trace_for_data_trace(trace_path)
        if rtt_trace:
            # mpshell can consume rtt-trace-v1 directly; keep the dynamic RTT.
            median_rtt_ms(rtt_trace)
            return rtt_trace
        if fallback_rtts:
            return rnd.choice(fallback_rtts)
        raise RuntimeError(f"no RTT trace or fallback RTT list for {label}: {trace_path}")

    pairs: List[TracePair] = []
    for idx0, (scene, wifi_up, wifi_down, cell_up, cell_down) in enumerate(tmp_pairs, start=1):
        if hide_scene:
            wifi_rtt = rtt_arg_for_trace(wifi_down, wifi_rtts, "wifi")
            lte_rtt = rtt_arg_for_trace(cell_down, lte_rtts, "cellular")
        else:
            wifi_rtt = rnd.choice(wifi_rtts)
            lte_rtt = rnd.choice(lte_rtts)
        seed_e = rnd.randrange(1, 2**16)
        pairs.append((idx0, scene, wifi_up, wifi_down, cell_up, cell_down,
                      wifi_rtt, lte_rtt, seed_e))

    return pairs, hide_scene, network_dir


def choose_iterables(args: argparse.Namespace):
    it_lb = LINK_BUFFER_SIZES if args.link_buf else [LINK_BUFFER_SIZE_DEFAULT]
    it_rw = MAX_RECV_WINDOWS if args.recv_win else [MAX_RECV_WINDOW_DEFAULT]
    it_k = ACK_K_PARAMS if args.k_sweep else [ACK_K_DEFAULT]
    it_h = HORIZONS if args.h_sweep else [HORIZON_DEFAULT]
    it_sk = SMDP_KS if args.smdp_k_sweep else [SMDP_K_DEFAULT]
    it_ap = AMPHI_MIN_PLAY_PROBS if args.amphi_prob_sweep else [AMPHI_MIN_PLAY_PROB_DEFAULT]
    return it_lb, it_rw, it_k, it_h, it_sk, it_ap


def download_video_count(args: argparse.Namespace) -> int:
    k = max(SMDP_KS) if args.smdp_k_sweep else SMDP_K_DEFAULT
    return PLAY_VIDEO_COUNT + int(k) - 1


def smdp_run_intervals(args: argparse.Namespace) -> Sequence[int]:
    values = getattr(args, "smdp_run_intervals_ms", None)
    return values if values is not None else (SMDP_RUN_INTERVAL_DEFAULT_MS,)


def cold_start_modes(args: argparse.Namespace) -> Tuple[str, ...]:
    return ("all_video", "per_video") if args.cold_start else ("",)


def build_sweep_log_tag(args: argparse.Namespace,
                        mode_name: str,
                        lb_val,
                        rw_val,
                        k_val,
                        h_val,
                        loss_val,
                        smdp_k_val,
                        amphi_prob_val,
                        cold_start_mode: str = "",
                        smdp_run_interval_ms: Optional[int] = None) -> str:
    parts: List[str] = []
    if args.link_buf:
        parts.append(f"lb{int(lb_val)}")
    if args.recv_win:
        parts.append(f"rw{int(rw_val)}")
    if args.k_sweep:
        parts.append(f"lambda{float(k_val):g}")
    if args.h_sweep:
        parts.append(f"h{int(h_val)}")
    if args.smdp_k_sweep:
        parts.append(f"J{int(smdp_k_val)}")
    if args.loss:
        parts.append(f"loss{float(loss_val):g}")
    if args.amphi_prob_sweep and amphi_prob_val is not None:
        parts.append(f"u{float(amphi_prob_val):g}")
    if (getattr(args, "smdp_run_intervals_ms", None) is not None
            and smdp_run_interval_ms is not None):
        parts.append(f"smdp{int(smdp_run_interval_ms)}ms")
    if cold_start_mode:
        parts.append(f"cold-{cold_start_mode}")
    return "" if not parts else "-" + "-".join(parts)


def build_resource_log_tag(args: argparse.Namespace, resource: str) -> str:
    if args.resource is None and getattr(args, "chunk_durations", None) is None:
        return ""
    safe = re.sub(r"[^A-Za-z0-9_.\-]+", "-", resource).strip("-")
    return f"-res-{safe}"


def detect_runtime_error(*texts: str) -> str:
    for text in texts:
        if not text:
            continue
        for desc, pattern in RUNTIME_ERROR_PATTERNS:
            m = pattern.search(text)
            if m:
                line_start = text.rfind("\n", 0, m.start()) + 1
                line_end = text.find("\n", m.end())
                if line_end < 0:
                    line_end = len(text)
                line = text[line_start:line_end].strip()
                return f"{desc}: {line}"
    return ""


def _log_ts_seconds(match: re.Match) -> float:
    minutes = int(match.group(1))
    seconds = int(match.group(2))
    millis = int(match.group(3))
    return minutes * 60.0 + seconds + millis / 1000.0


def _log_line_summary(line: str) -> str:
    line = ANSI_ESCAPE_RE.sub("", line).strip()
    return line[:180]


def detect_abnormal_log_gap(threshold_s: float, **texts: str) -> str:
    if threshold_s <= 0:
        return ""

    for source, text in texts.items():
        prev_ts = None
        prev_line_no = 0
        prev_line = ""
        for line_no, line in enumerate(text.splitlines(), start=1):
            match = LOG_TIMESTAMP_RE.search(line)
            if not match:
                continue

            ts = _log_ts_seconds(match)
            if prev_ts is not None:
                gap = ts - prev_ts
                if gap > threshold_s:
                    return (
                        f"{source} log gap {gap:.3f}s > {threshold_s:.3f}s "
                        f"between line {prev_line_no} and {line_no}; "
                        f"prev={_log_line_summary(prev_line)}; "
                        f"curr={_log_line_summary(line)}"
                    )
                if gap < 0:
                    prev_ts = ts
                    prev_line_no = line_no
                    prev_line = line
                    continue

            prev_ts = ts
            prev_line_no = line_no
            prev_line = line

    return ""


def preserve_runtime_logs(result_dir: str, reason: str, root: str,
                          prefix: str = "failure_logs",
                          reason_file: str = "failure_reason.txt") -> str:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dst = os.path.join(result_dir, f"{prefix}_{stamp}")
    os.makedirs(dst, exist_ok=True)

    for dirname in ("xplayer_log", "log"):
        src = os.path.join(root, dirname)
        if os.path.isdir(src):
            shutil.copytree(src, os.path.join(dst, dirname),
                            dirs_exist_ok=True)

    for name in ("slog.log", "clog.log", "skeys.log"):
        src = os.path.join(root, name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(dst, name))

    with open(os.path.join(dst, reason_file), "w", encoding="utf-8") as f:
        f.write(reason.rstrip() + "\n")
    return dst


def preserve_abnormal_logs(result_dir: str, reason: str, root: str) -> str:
    return preserve_runtime_logs(
        result_dir,
        reason,
        root,
        prefix="abnormal_logs",
        reason_file="abnormal_reason.txt",
    )


def preserve_parallel_runtime_logs(
    result_dir: str,
    runtime_dir: str,
    log_path: str,
    log_name: str,
    reason: str,
    prefix: str = "failure_logs",
    reason_file: str = "failure_reason.txt",
) -> str:
    stem = os.path.splitext(log_name)[0]
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    dst = os.path.join(result_dir, f"{prefix}_{stem}_{stamp}")
    os.makedirs(dst, exist_ok=True)

    if os.path.isdir(runtime_dir):
        shutil.copytree(
            runtime_dir,
            os.path.join(dst, "runtime"),
            ignore=shutil.ignore_patterns("www", "server.key", "server.crt",
                                          "token", "session_ticket", "transport_params"),
            dirs_exist_ok=True,
        )
    if log_path and os.path.isfile(log_path):
        shutil.copy2(log_path, os.path.join(dst, log_name))
    with open(os.path.join(dst, reason_file), "w", encoding="utf-8") as f:
        f.write(reason.rstrip() + "\n")
    return dst


def archive_run_log(result_dir: str, log_path: str, log_name: str) -> None:
    if not log_path or not os.path.isfile(log_path):
        return

    dst_dir = os.path.join(result_dir, "run_logs")
    os.makedirs(dst_dir, exist_ok=True)
    try:
        shutil.copy2(log_path, os.path.join(dst_dir, log_name))
    except Exception as e:
        print(f"[WARN] Failed to archive run logs: {e}")


def archive_transport_logs(
    result_dir: str,
    log_name: str,
    root: str,
) -> None:
    stem, _ext = os.path.splitext(log_name)
    dst_dir = os.path.join(result_dir, "transport_logs")
    os.makedirs(dst_dir, exist_ok=True)

    for name in ("slog.log", "clog.log", "skeys.log"):
        src = os.path.join(root, name)
        if not os.path.isfile(src):
            continue
        dst = os.path.join(dst_dir, f"{stem}.{name}")
        try:
            shutil.copy2(src, dst)
        except Exception as e:
            print(f"[WARN] Failed to archive transport logs {name}: {e}")


def prepare_measurement_logs(root: str) -> None:
    for name in ("slog.log", "clog.log"):
        path = os.path.join(root, name)
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass


def read_transport_logs(
    root: str,
) -> Tuple[str, str]:

    def read_one(name: str) -> str:
        path = os.path.join(root, name)
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as handle:
                return handle.read()
        except FileNotFoundError:
            return ""

    return read_one("clog.log"), read_one("slog.log")


def append_measurement_logs(
    log_path: str,
    root: str,
) -> int:
    matched_lines: List[str] = []
    for name in ("slog.log", "clog.log"):
        path = os.path.join(root, name)
        if not os.path.isfile(path):
            continue
        with open(path, "r", encoding="utf-8", errors="ignore") as handle:
            matched_lines.extend(
                line for line in handle
                if any(marker in line for marker in MEASUREMENT_LOG_MARKERS)
            )

    if matched_lines:
        with open(log_path, "a", encoding="utf-8", errors="ignore") as handle:
            handle.writelines(matched_lines)
    return len(matched_lines)


def compute_total_runs(args: argparse.Namespace,
                       modes: List[Tuple[str, Dict[str, str]]],
                       total_pairs: int) -> int:
    loss_mult = len(LOSS_RATES) if args.loss else 1
    linkbuf_mult = len(LINK_BUFFER_SIZES) if args.link_buf else 1
    recvwin_mult = len(MAX_RECV_WINDOWS) if args.recv_win else 1
    k_mult = len(ACK_K_PARAMS) if args.k_sweep else 1
    h_mult = len(HORIZONS) if args.h_sweep else 1
    sk_mult = len(SMDP_KS) if args.smdp_k_sweep else 1
    cca_mult = len(CCA_SWEEP_CHOICES) if args.cca_sweep else 1

    mode_mult = 0
    for _mn, extra in modes:
        path_mult = 1
        prob_mult = (
            len(AMPHI_MIN_PLAY_PROBS)
            if args.amphi_prob_sweep and mode_uses_amphi(extra)
            else 1
        )
        mode_mult += path_mult * prob_mult
    base_mult = (
        mode_mult * loss_mult * linkbuf_mult * recvwin_mult
        * k_mult * h_mult * sk_mult * cca_mult * len(smdp_run_intervals(args))
    )
    resource_mult = max(1, int(getattr(args, "resource_count", 1)))
    only_groups = getattr(args, "only_groups", None)
    eff_pairs = len(only_groups) if only_groups is not None else total_pairs
    return (
        eff_pairs * base_mult * resource_mult * len(cold_start_modes(args))
        * max(1, int(getattr(args, "repeat", 1)))
    )


def main() -> None:
    args = parse_args()
    with tempfile.TemporaryDirectory(prefix="qoe-", dir=build_dir()) as work_dir:
        os.mkdir(os.path.join(work_dir, "xplayer_log"))
        run_experiment(args, work_dir)


def run_experiment(args: argparse.Namespace, work_dir: str) -> None:
    try:
        repeat_seeds = resolve_repeat_seeds(args.repeat_values, args.seed)
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    args.repeat_seeds = repeat_seeds
    args.repeat = len(repeat_seeds)
    if args.resource_usage and not os.access(GNU_TIME_BIN, os.X_OK):
        raise RuntimeError(f"--resource-usage requires executable {GNU_TIME_BIN}")

    random.seed(args.seed)

    modes = select_modes(args)
    if args.client_cc:
        CLIENT_ARGS["-c"] = args.client_cc
    if args.server_cc:
        SERVER_ARGS["-c"] = args.server_cc
    cca_values: Tuple[Optional[str], ...] = (
        CCA_SWEEP_CHOICES if args.cca_sweep else (None,)
    )
    args.record_amphi_min_play_prob = any(
        mode_uses_amphi(extra) for _mode_name, extra in modes
    )
    dataset_root = os.path.abspath(args.dataset_root)
    dataset_name = os.path.basename(os.path.normpath(dataset_root)).lower()

    base_dir = resolve_network_trace_dir(args.network_trace_dir)
    selected_resources = select_video_resources(args, dataset_root)
    gamora_model_default = str(DEFAULT_GAMORA_MODEL)
    resource_cases: List[Dict[str, Any]] = []
    for resource in selected_resources:
        require_fixed_video_ladder(resource.mpd_path)
        min_bitrate_bps = mpd_min_video_bitrate_bps(resource.mpd_path)
        resource_cases.append({
            "label": resource.label,
            "mpd_url": mpd_url_from_video_mpd(resource.mpd_path),
            "mpd_path": resource.mpd_path,
            "min_bitrate_bps": min_bitrate_bps,
            "gamora_model": (
                args.gamora_policy
                or gamora_model_default
            ),
        })
    args.resource_count = len(resource_cases)
    min_trace_bps = max(
        MIN_TRACE_TOTAL_BPS,
        *(int(resource["min_bitrate_bps"]) for resource in resource_cases),
    )
    switch_model_dir = resolve_video_distribution_dir(
        args.network_trace_dir, args.video_distribution_dir)

    global_switch_model_dir = None
    if args.cold_start:
        global_switch_model_dir = build_global_switch_trace(switch_model_dir, work_dir)
    elif not os.path.isdir(switch_model_dir):
        print(f"[WARN] switch_model directory does not exist: {switch_model_dir} (the path will still be passed through -G)")

    pairs_by_repeat: Dict[int, Dict[int, TracePair]] = {}
    pairs: List[TracePair] = []
    hide_scene: Optional[bool] = None
    _network_dir = ""
    expected_group_ids: Optional[Set[int]] = None
    for repeat_idx in range(1, args.repeat + 1):
        repeat_seed = repeat_qoe_seed(repeat_seeds, repeat_idx)
        repeat_pairs, repeat_hide_scene, repeat_network_dir = build_trace_pairs(
            args,
            dataset_root,
            dataset_name,
            base_dir,
            min_trace_bps,
            seed=repeat_seed,
        )
        repeat_pairs_by_group = {
            int(pair[0]): pair for pair in repeat_pairs
        }
        repeat_group_ids = set(repeat_pairs_by_group)
        if expected_group_ids is None:
            expected_group_ids = repeat_group_ids
            pairs = repeat_pairs
            hide_scene = repeat_hide_scene
            _network_dir = repeat_network_dir
        elif repeat_group_ids != expected_group_ids:
            raise RuntimeError(
                "repeat seed changed the available source groups: "
                f"seed={repeat_seed}"
            )
        elif repeat_hide_scene != hide_scene:
            raise RuntimeError(
                "repeat seed changed the trace dataset layout: "
                f"seed={repeat_seed}"
            )
        pairs_by_repeat[repeat_idx] = repeat_pairs_by_group

    if hide_scene is None:
        raise RuntimeError("no trace pairs generated")
    if args.repeat > 1:
        print(">>> repeat run_test seeds: " + ", ".join(map(str, repeat_seeds)))
    client_download_videos = download_video_count(args)

    total_pairs = len(pairs)
    args.only_groups = parse_group_selection(args.only_group, total_pairs)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    result_dir = args.out_dir or str(PROJECT_ROOT / "result" / f"stats_{timestamp}")
    os.makedirs(result_dir, exist_ok=True)
    abr_decision_traces: Dict[str, str] = {}
    # Parallel players chdir to private runtime directories before opening -z.
    abr_decision_dir = os.path.abspath(os.path.join(result_dir, "abr_decisions"))
    if args.lock_abr_decisions:
        os.makedirs(abr_decision_dir, exist_ok=True)

    headers = build_table_headers(args)
    files = {
        name: open(os.path.join(result_dir, f"{name}.csv"), "a", newline="")
        for name in TABLE_NAMES
    }
    writers = {name: csv.writer(files[name]) for name in TABLE_NAMES}
    progress: Optional[ProgressReporter] = None
    try:
        for name in TABLE_NAMES:
            if os.stat(files[name].name).st_size == 0:
                csv_write_and_fsync(writers[name], files[name], headers[name])

        it_lb, it_rw, it_k, it_h, it_sk, it_ap = choose_iterables(args)
        it_cold_start = cold_start_modes(args)
        it_interval = smdp_run_intervals(args)
        loss_values = LOSS_RATES if args.loss else [0.0]

        def write_result_rows(rows: Dict[str, List]) -> None:
            for table_name in TABLE_NAMES:
                csv_write_and_fsync(
                    writers[table_name], files[table_name],
                    rows[table_name])

        total_runs = compute_total_runs(args, modes, total_pairs)
        progress = ProgressReporter(total_runs, tqdm)

        gamora_handles: Dict[str, Any] = {}
        try:
            if needs_gamora_policy(modes) and args.jobs <= 1:
                models = list(dict.fromkeys(
                    str(resource["gamora_model"])
                    for resource in resource_cases
                ))
                for index, model in enumerate(models):
                    gamora_handles[model] = start_gamora_policy_server(
                        work_dir, model, instance=f"serial_{index}",
                        startup_timeout=args.gamora_startup_timeout)

            if args.jobs > 1:
                specs_by_repeat: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
                run_idx = 0

                for repeat_idx in range(1, args.repeat + 1):
                    for pair_group_idx in pairs_by_repeat[repeat_idx]:
                        if (args.only_groups is not None
                                and pair_group_idx not in args.only_groups):
                            continue
                        for (resource_case, lb_val, rw_val, k_val, h_val,
                             smdp_k_val, loss_val, cold_start_mode, interval_ms) in product(
                                resource_cases, it_lb, it_rw, it_k, it_h, it_sk,
                                loss_values, it_cold_start, it_interval,
                        ):
                            for mode_name, extra in modes:
                                for cca in cca_values:
                                    result_mode_name = (
                                        mode_name if cca is None
                                        else f"{mode_name}-{CCA_NAMES[cca]}"
                                    )
                                    amphi_mode = mode_uses_amphi(extra)
                                    prob_values = it_ap if (
                                        args.amphi_prob_sweep and amphi_mode
                                    ) else [AMPHI_MIN_PLAY_PROB_DEFAULT]

                                    for amphi_prob_val in prob_values:
                                        cli_common = dict(CLIENT_ARGS, **{
                                            "-O": str(int(rw_val) * 1024 * 1024),
                                            "-K": str(k_val),
                                            "-B": str(client_download_videos),
                                        })
                                        if args.h_sweep:
                                            cli_common["-H"] = str(int(h_val))
                                        cli_common["-J"] = str(int(smdp_k_val))
                                        if interval_ms is not None:
                                            cli_common["-T"] = str(interval_ms)
                                        if args.fast_swipe is not None:
                                            cli_common["-k"] = (
                                                f"{float(args.fast_swipe):g}"
                                            )
                                        if args.user_ops:
                                            cli_common["-e"] = ""
                                        if args.abr:
                                            cli_common["-A"] = ""

                                        cli_common.update(extra)
                                        if cca is not None:
                                            cli_common["-c"] = cca
                                        if amphi_mode:
                                            cli_common["-u"] = (
                                                f"{float(amphi_prob_val):g}"
                                            )
                                            result_amphi_prob_val = amphi_prob_val
                                        else:
                                            result_amphi_prob_val = None

                                        sweep_tag = (
                                            build_resource_log_tag(
                                                args,
                                                str(resource_case["label"]),
                                            )
                                            + build_sweep_log_tag(
                                                args, mode_name, lb_val, rw_val,
                                                k_val, h_val, loss_val,
                                                smdp_k_val,
                                                result_amphi_prob_val,
                                                cold_start_mode,
                                                interval_ms,
                                            )
                                        )
                                        is_single_path = "-M" not in cli_common

                                        (
                                            _source_group_idx,
                                            scene,
                                            wifi_up,
                                            wifi_down,
                                            cell_up,
                                            cell_down,
                                            wifi_rtt,
                                            lte_rtt,
                                            seed_e,
                                        ) = pairs_by_repeat[
                                            repeat_idx
                                        ][pair_group_idx]
                                        sample_group_idx = repeat_sample_group(
                                            pair_group_idx,
                                            repeat_idx,
                                            total_pairs,
                                        )
                                        cli_args = dict(cli_common, **{
                                            "-U": resource_case["mpd_url"],
                                            "-E": str(seed_e),
                                            "-G": switch_model_dir,
                                        })
                                        if cold_start_mode == "all_video":
                                            cli_args["-g"] = (
                                                global_switch_model_dir
                                            )

                                        wifi_loss, lte_loss = path_loss_rates(
                                            args.loss,
                                            loss_val,
                                            wifi_down,
                                            cell_down,
                                        )
                                        abr_lock_key = abr_lock_decision_key(
                                            pair_group_idx, sweep_tag, cca,
                                            repeat_qoe_seed(repeat_seeds, repeat_idx))
                                        if is_single_path:
                                            use_cell_trace = scene.startswith(
                                                "cellular_")
                                            run_rtt = (
                                                lte_rtt
                                                if use_cell_trace
                                                else wifi_rtt
                                            )
                                            run_up = (
                                                cell_up
                                                if use_cell_trace
                                                else wifi_up
                                            )
                                            run_down = (
                                                cell_down
                                                if use_cell_trace
                                                else wifi_down
                                            )
                                            run_loss = (
                                                lte_loss
                                                if use_cell_trace
                                                else wifi_loss
                                            )
                                            single_tag = (
                                                "lte"
                                                if use_cell_trace
                                                else "wifi"
                                            )
                                            cell_up_run = wifi_up_run = run_up
                                            cell_down_run = wifi_down_run = run_down
                                            wifi_rtt_run = lte_rtt_run = run_rtt
                                            wifi_loss_run = lte_loss_run = run_loss
                                            log_tag = (
                                                f"-{single_tag}{sweep_tag}"
                                            )
                                        else:
                                            cell_up_run = cell_up
                                            cell_down_run = cell_down
                                            wifi_up_run = wifi_up
                                            wifi_down_run = wifi_down
                                            wifi_rtt_run = wifi_rtt
                                            lte_rtt_run = lte_rtt
                                            wifi_loss_run = wifi_loss
                                            lte_loss_run = lte_loss
                                            log_tag = sweep_tag

                                        specs_by_repeat[
                                            repeat_idx
                                        ].append({
                                            "run_idx": run_idx,
                                            "pair_group_idx": sample_group_idx,
                                            "source_group_idx": pair_group_idx,
                                            "qoe_seed": repeat_qoe_seed(
                                                repeat_seeds, repeat_idx),
                                            "scene": scene,
                                            "wifi_rtt": wifi_rtt_run,
                                            "lte_rtt": lte_rtt_run,
                                            "cell_up": cell_up_run,
                                            "cell_down": cell_down_run,
                                            "wifi_up": wifi_up_run,
                                            "wifi_down": wifi_down_run,
                                            "log_tag": log_tag,
                                            "mode_name": mode_name,
                                            "result_mode_name": result_mode_name,
                                            "cca": cca,
                                            "cli_args": cli_args,
                                            "wifi_loss": wifi_loss_run,
                                            "lte_loss": lte_loss_run,
                                            "lb_val": lb_val,
                                            "rw_val": rw_val,
                                            "k_val": k_val,
                                            "h_val": h_val,
                                            "loss_val": loss_val,
                                            "smdp_k_val": smdp_k_val,
                                            "smdp_run_interval_ms": interval_ms,
                                            "amphi_prob_val":
                                                result_amphi_prob_val,
                                            "repeat_idx": repeat_idx,
                                            "cold_start_mode": cold_start_mode,
                                            "resource_label":
                                                resource_case["label"],
                                            "gamora_model":
                                                resource_case["gamora_model"],
                                            "abr_lock_key": abr_lock_key,
                                            "abr_lock_tag": sweep_tag,
                                            "abr_lock_cell_up": cell_up,
                                            "abr_lock_cell_down": cell_down,
                                            "abr_lock_wifi_up": wifi_up,
                                            "abr_lock_wifi_down": wifi_down,
                                            "abr_lock_wifi_rtt": wifi_rtt,
                                            "abr_lock_lte_rtt": lte_rtt,
                                            "abr_lock_wifi_loss": wifi_loss,
                                            "abr_lock_lte_loss": lte_loss,
                                            "lock_reference": False,
                                        })
                                        run_idx += 1

                if run_idx != total_runs:
                    raise RuntimeError(
                        "parallel run expansion mismatch: "
                        f"built={run_idx}, expected={total_runs}"
                    )
                if not specs_by_repeat:
                    raise RuntimeError("no experiment groups selected")
                worker_count = min(
                    args.jobs,
                    max(len(specs) for specs in specs_by_repeat.values()),
                )
                if args.port_base + worker_count - 1 > 65535:
                    raise RuntimeError(
                        f"parallel port range exceeds 65535: "
                        f"{args.port_base}.."
                        f"{args.port_base + worker_count - 1}"
                    )

                resource_cpu_sets = None
                if args.resource_usage:
                    resource_cpu_sets = host_partition_cpus(worker_count)
                    if resource_cpu_sets is None:
                        resource_cpu_sets = partition_resource_cpus(worker_count)
                if resource_cpu_sets is not None:
                    for slot, cpus in enumerate(resource_cpu_sets):
                        print(f">>> resource worker {slot}: CPUs {','.join(map(str, cpus))}")

                runtime_root = os.path.join(work_dir, "parallel")
                os.mkdir(runtime_root)
                port_pool: queue.Queue[int] = queue.Queue()
                for offset in range(worker_count):
                    port_pool.put(args.port_base + offset)
                cancel_event = threading.Event()
                decision_lock = threading.Lock()
                process_registry = ActiveProcessRegistry()

                group_ids = {
                    spec["pair_group_idx"]
                    for specs in specs_by_repeat.values()
                    for spec in specs
                }
                progress.message(
                    ">>> QoE parallel start: "
                    f"runs={total_runs} workers={worker_count} "
                    f"groups={format_group_ids(group_ids)} "
                    f"modes={','.join(name for name, _extra in modes)}"
                )

                def parallel_spec_decision_key(
                    spec: Dict[str, Any],
                ) -> str:
                    return str(spec.get(
                        "abr_lock_key",
                        abr_lock_decision_key(
                            int(spec["pair_group_idx"]),
                            str(spec["log_tag"]),
                            spec["cca"],
                        ),
                    ))

                def execute_parallel_spec(
                    spec: Dict[str, Any],
                    port: int,
                    attempt: int,
                    gamora_socket: Optional[str],
                    policy_pid: Optional[int] = None,
                ) -> Optional[Dict[str, List]]:
                    lock_reference = bool(spec.get("lock_reference"))
                    repeat_tag = (
                        ""
                        if args.repeat == 1
                        else f"-r{spec['repeat_idx']}"
                    )
                    log_name_raw = (
                        f"{spec['pair_group_idx']}-"
                        f"{spec['result_mode_name']}"
                        f"{spec['log_tag']}{repeat_tag}.log"
                    )
                    log_name = re.sub(
                        r"[^A-Za-z0-9_.\-]+", "-", log_name_raw)
                    runtime_dir = os.path.join(
                        runtime_root,
                        f"run_{int(spec['run_idx']):06d}_"
                        f"attempt_{attempt + 1}",
                    )
                    os.makedirs(runtime_dir, exist_ok=True)
                    log_path = os.path.join(runtime_dir, "client.log")

                    run_cli_args = dict(spec["cli_args"])
                    run_cli_args["-p"] = str(port)
                    run_cli_args["-U"] = url_with_port(
                        run_cli_args["-U"], port)

                    decision_key = parallel_spec_decision_key(spec)
                    with decision_lock:
                        replay_trace = abr_decision_traces.get(decision_key)
                    if args.lock_abr_decisions and replay_trace:
                        run_cli_args["-z"] = replay_trace

                    run_server_args = dict(SERVER_ARGS)
                    for key, value in SERVER_MODE_OVERRIDES.get(
                        str(spec["mode_name"]), {}
                    ).items():
                        if value is None:
                            run_server_args.pop(key, None)
                        else:
                            run_server_args[key] = value
                    run_server_args["-p"] = str(port)
                    if spec["cca"] is not None:
                        run_server_args["-c"] = str(spec["cca"])

                    first_path = "wifi"

                    run_env: Dict[str, str] = {}
                    prepare_measurement_logs(runtime_dir)
                    if args.owd_measurement:
                        run_env["XQC_OWD_MEASUREMENT"] = "1"
                        run_server_args["-l"] = "s"
                    if gamora_socket:
                        run_env["XQC_GAMORA_SOCKET"] = gamora_socket

                    srv = None
                    drainer = None
                    delta_out = ""
                    run_error: Optional[Exception] = None
                    cli_text = ""
                    resource_recorder = None
                    resource_metrics = None
                    try:
                        srv, drainer = start_demo_server(
                            run_server_args,
                            quiet=True,
                            run_dir=runtime_dir,
                            extra_env=run_env or None,
                        )
                        try:
                            if args.resource_usage:
                                resource_dir = os.path.join(result_dir, "resource_raw")
                                os.makedirs(resource_dir, exist_ok=True)
                                resource_time_path = os.path.abspath(os.path.join(
                                    resource_dir, f"{os.path.splitext(log_name)[0]}.time"))
                                resource_recorder = ResourceUsageRecorder(int(srv.pid), policy_pid)
                                run_env["XQC_RESOURCE_METRICS_FILE"] = resource_time_path
                            (client_metrics, delay_str, bandwidth_val,
                             cli_text, buffer_levels) = run_shell(
                                str(spec["cell_up"]),
                                str(spec["cell_down"]),
                                str(spec["wifi_up"]),
                                str(spec["wifi_down"]),
                                spec["wifi_rtt"],
                                spec["lte_rtt"],
                                int(spec["run_idx"]),
                                run_cli_args,
                                float(spec["wifi_loss"]),
                                float(spec["lte_loss"]),
                                bdp_factor=int(spec["lb_val"]),
                                first_path=first_path,
                                log_path=log_path,
                                run_dir=runtime_dir,
                                parallel=True,
                                stream_output=False,
                                quiet=True,
                                timeout_sec=float(args.timeout),
                                player_variant=args.player,
                                cancel_event=cancel_event,
                                process_registry=process_registry,
                                extra_env=run_env or None,
                            )
                            if resource_recorder is not None:
                                resource_metrics = resource_recorder.finish(resource_time_path)
                                resource_metrics["resource_jobs"] = worker_count
                                resource_metrics["resource_cpu_affinity"] = ",".join(
                                    map(str, resource_cpu_sets[port - args.port_base]))
                        except Exception as exc:
                            run_error = exc
                        if run_error is None:
                            wait_for_server_summary(drainer)
                        delta_out += read_server_delta(drainer)
                    except Exception as exc:
                        run_error = exc
                    finally:
                        if resource_recorder is not None:
                            resource_recorder.close()
                        if drainer is not None:
                            delta_out += read_server_delta(drainer)
                        stop_demo_server(srv, isolated=True)
                        if drainer is not None:
                            delta_out += read_server_delta(drainer)

                    if log_path and delta_out:
                        try:
                            with open(
                                log_path,
                                "a",
                                encoding="utf-8",
                                errors="ignore",
                            ) as lf:
                                lf.write(delta_out)
                        except Exception as exc:
                            print(f"[WARN] Failed to write server log: {exc}")

                    if args.owd_measurement:
                        append_measurement_logs(log_path, runtime_dir)

                    client_transport_log, server_transport_log = (
                        read_transport_logs(runtime_dir)
                    )

                    if run_error is not None:
                        reason = f"{log_name}: {run_error}"
                        fail_dir = preserve_parallel_runtime_logs(
                            result_dir,
                            runtime_dir,
                            log_path,
                            log_name,
                            reason,
                        )
                        raise RuntimeError(
                            f"{reason}; logs={fail_dir}"
                        ) from run_error

                    runtime_error = detect_runtime_error(
                        cli_text, delta_out)
                    if runtime_error:
                        reason = f"{log_name}: {runtime_error}"
                        fail_dir = preserve_parallel_runtime_logs(
                            result_dir,
                            runtime_dir,
                            log_path,
                            log_name,
                            reason,
                        )
                        raise RuntimeError(
                            f"{reason}; logs={fail_dir}"
                        )

                    if args.lock_abr_decisions and not replay_trace:
                        decisions = extract_abr_decisions(cli_text)
                        if not decisions:
                            reason = (
                                f"{log_name}: no ABR decisions captured "
                                f"for lock key {decision_key}"
                            )
                            fail_dir = preserve_parallel_runtime_logs(
                                result_dir,
                                runtime_dir,
                                log_path,
                                log_name,
                                reason,
                            )
                            raise RuntimeError(
                                f"{reason}; logs={fail_dir}"
                            )
                        trace_path = os.path.join(
                            abr_decision_dir, f"{decision_key}.trace")
                        with decision_lock:
                            if decision_key not in abr_decision_traces:
                                write_abr_decision_trace(
                                    trace_path, decisions)
                                abr_decision_traces[
                                    decision_key
                                ] = trace_path
                            replay_trace = abr_decision_traces[decision_key]
                        print(
                            f"[ABR Lock] recorded {len(decisions)} "
                            f"decisions for {decision_key}: "
                            f"{replay_trace}"
                        )

                    abnormal_gap = detect_abnormal_log_gap(
                        args.abnormal_gap_sec,
                        client=cli_text,
                        server=delta_out,
                    )
                    if abnormal_gap:
                        reason = f"{log_name}: {abnormal_gap}"
                        abnormal_dir = preserve_parallel_runtime_logs(
                            result_dir,
                            runtime_dir,
                            log_path,
                            log_name,
                            reason,
                            prefix="abnormal_logs",
                            reason_file="abnormal_reason.txt",
                        )
                        print(f"[Abnormal] {reason}")
                        print(
                            "[Abnormal] Preserved logs for the current group: "
                            f"{abnormal_dir}"
                        )

                    archive_run_log(result_dir, log_path, log_name)
                    if args.archive_transport_logs:
                        archive_transport_logs(
                            result_dir, log_name, runtime_dir)

                    if lock_reference:
                        shutil.rmtree(runtime_dir, ignore_errors=True)
                        return None

                    rows = build_result_rows(
                        args,
                        str(spec["mode_name"]),
                        int(spec["pair_group_idx"]),
                        str(spec["scene"]),
                        hide_scene,
                        client_metrics,
                        delay_str,
                        bandwidth_val,
                        buffer_levels,
                        cli_text,
                        delta_out,
                        spec["lb_val"],
                        spec["rw_val"],
                        spec["k_val"],
                        spec["h_val"],
                        spec["loss_val"],
                        spec["smdp_k_val"],
                        spec["amphi_prob_val"],
                        int(spec["repeat_idx"]),
                        (
                            CCA_NAMES[str(spec["cca"])]
                            if spec["cca"] is not None
                            else ""
                        ),
                        resource_val=str(spec["resource_label"]),
                        client_transport_log=client_transport_log,
                        server_transport_log=server_transport_log,
                        cold_start_mode=str(spec["cold_start_mode"]),
                        smdp_run_interval_ms=spec["smdp_run_interval_ms"],
                        resource_metrics=resource_metrics,
                    )
                    shutil.rmtree(runtime_dir, ignore_errors=True)
                    return rows

                def execute_parallel_with_retry(
                    spec: Dict[str, Any],
                    port: int,
                ) -> Optional[Dict[str, List]]:
                    last_error: Optional[Exception] = None
                    for attempt in range(args.retries + 1):
                        if cancel_event.is_set():
                            raise RuntimeError("parallel run cancelled")
                        run_number = int(spec["run_idx"]) + 1
                        case_label = (
                            f"run={run_number}/{total_runs} "
                            f"group={spec['pair_group_idx']} "
                            f"mode={spec['result_mode_name']} port={port}"
                        )
                        progress.message(
                            f"[RUN] {case_label} attempt={attempt + 1}"
                        )
                        started_at = time.monotonic()
                        gamora_handle = None
                        try:
                            gamora_socket = None
                            if spec["cli_args"].get("-Q") == "gamora":
                                gamora_handle = start_gamora_policy_server(
                                    work_dir,
                                    str(spec["gamora_model"]),
                                    instance=f"run_{int(spec['run_idx']):06d}",
                                    startup_timeout=args.gamora_startup_timeout,
                                )
                                gamora_socket = gamora_handle[2]
                            rows = execute_parallel_spec(
                                spec, port, attempt, gamora_socket,
                                int(gamora_handle[0].pid)
                                if args.resource_usage and gamora_handle else None,
                            )
                            elapsed = time.monotonic() - started_at
                            progress.message(
                                f"[DONE] {case_label} elapsed={elapsed:.1f}s"
                            )
                            return rows
                        except Exception as exc:
                            last_error = exc
                            if (
                                attempt >= args.retries
                                or cancel_event.is_set()
                            ):
                                break
                            progress.message(
                                f"[RETRY] {case_label} error={exc}"
                            )
                        finally:
                            stop_gamora_policy_server(gamora_handle)
                        cancel_event.wait(1)
                    assert last_error is not None
                    if cancel_event.is_set():
                        progress.message(f"[CANCELLED] {case_label}")
                    else:
                        progress.message(
                            f"[FAILED] {case_label} error={last_error}"
                        )
                    raise last_error

                def execute_parallel_case(
                    spec: Dict[str, Any],
                ) -> Tuple[Optional[int], Optional[Dict[str, List]]]:
                    port = port_pool.get()
                    try:
                        cpus = (resource_cpu_sets[port - args.port_base]
                                if resource_cpu_sets is not None else None)
                        if args.resource_usage:
                            with host_worker_cpuset(port - args.port_base):
                                with resource_cpu_affinity(cpus):
                                    rows = execute_parallel_with_retry(spec, port)
                        else:
                            rows = execute_parallel_with_retry(spec, port)
                        if rows is None:
                            return None, None
                        return int(spec["run_idx"]), rows
                    finally:
                        port_pool.put(port)

                cleanup_runtime_processes()
                executor = ThreadPoolExecutor(max_workers=worker_count)
                active_futures: List[Future[Any]] = []
                ready_rows: Dict[int, Dict[str, List]] = {}
                next_run_idx = 0

                def store_parallel_result(
                    completed_idx: Optional[int],
                    rows: Optional[Dict[str, List]],
                ) -> None:
                    nonlocal next_run_idx
                    if completed_idx is None or rows is None:
                        return
                    ready_rows[completed_idx] = rows
                    progress.update(1)
                    while next_run_idx in ready_rows:
                        write_result_rows(ready_rows.pop(next_run_idx))
                        next_run_idx += 1

                interrupted = False
                try:
                    # Keep construction order: repeat -> parameters/modes ->
                    # network groups. Each repeat is a completion barrier;
                    # ABR references must finish before its measured cases.
                    for repeat_specs in specs_by_repeat.values():
                        for wave in build_parallel_abr_lock_waves(
                            repeat_specs, args.lock_abr_decisions,
                            set(abr_decision_traces),
                        ):
                            active_futures = [
                                executor.submit(execute_parallel_case, spec)
                                for spec in wave
                            ]
                            for future in as_completed(active_futures):
                                completed_idx, rows = future.result()
                                store_parallel_result(completed_idx, rows)
                            active_futures = []

                    if next_run_idx != total_runs:
                        raise RuntimeError(
                            "parallel result ordering mismatch: "
                            f"wrote={next_run_idx}, expected={total_runs}"
                        )
                except KeyboardInterrupt:
                    interrupted = True
                    progress.message(
                        "[CANCEL] Ctrl-C received; stopping active QoE runs"
                    )
                    cancelled_count, process_count = cancel_parallel_work(
                        cancel_event,
                        active_futures,
                        process_registry,
                    )
                    progress.message(
                        "[CANCEL] cleanup requested: "
                        f"queued={cancelled_count} active={process_count}"
                    )
                except BaseException:
                    cancel_parallel_work(
                        cancel_event,
                        active_futures,
                        process_registry,
                    )
                    raise
                finally:
                    cancel_event.set()
                    executor.shutdown(wait=True)
                    shutil.rmtree(runtime_root, ignore_errors=True)

                if interrupted:
                    progress.message("[CANCEL] QoE run stopped")
                    raise SystemExit(130)

                print(f">>> Completed; results written to: {result_dir}")
                print(
                    ">>> Per-run client output logs written to: "
                    f"{os.path.join(result_dir, 'run_logs')}"
                )
                return

            test_idx = 0

            def run_one(pair_group_idx: int,
                        scene: str,
                        wifi_rtt: RttArg,
                        lte_rtt: RttArg,
                        cell_up_run: str,
                        cell_down_run: str,
                        wifi_up_run: str,
                        wifi_down_run: str,
                        log_tag: str,
                        resource_label: str,
                        gamora_model: str,
                        mode_name: str,
                        result_mode_name: str,
                        cca: Optional[str],
                        cli_args: Dict[str, str],
                        wifi_loss: float,
                        lte_loss: float,
                        lb_val,
                        rw_val,
                        k_val,
                        h_val,
                        loss_val,
                        smdp_k_val,
                        amphi_prob_val,
                        repeat_idx: int,
                        cold_start_mode: str,
                        smdp_run_interval_ms: Optional[int],
                        abr_source_group_idx: int) -> Tuple[Dict[str, List], float]:
                nonlocal test_idx

                first_path = "wifi"

                repeat_tag = "" if args.repeat == 1 else f"-r{repeat_idx}"
                log_name_raw = (
                    f"{pair_group_idx}-{result_mode_name}{log_tag}{repeat_tag}.log"
                )
                log_name = re.sub(r'[^A-Za-z0-9_.\-]+', '-', log_name_raw)
                log_path = os.path.join(work_dir, "xplayer_log", log_name)
                decision_key = abr_lock_decision_key(
                    abr_source_group_idx, log_tag, cca,
                    repeat_qoe_seed(repeat_seeds, repeat_idx))
                run_cli_args = dict(cli_args)
                run_server_args = dict(SERVER_ARGS)
                for key, value in SERVER_MODE_OVERRIDES.get(
                    mode_name, {}
                ).items():
                    if value is None:
                        run_server_args.pop(key, None)
                    else:
                        run_server_args[key] = value
                if cca is not None:
                    run_server_args["-c"] = cca
                replay_trace = abr_decision_traces.get(decision_key)
                if args.lock_abr_decisions and replay_trace:
                    run_cli_args["-z"] = replay_trace
                selected_gamora_handle = None
                run_env: Dict[str, str] = {}
                prepare_measurement_logs(work_dir)
                if args.owd_measurement:
                    run_env["XQC_OWD_MEASUREMENT"] = "1"
                    run_server_args["-l"] = "s"
                if run_cli_args.get("-Q") == "gamora":
                    selected_gamora_handle = gamora_handles.get(gamora_model)
                    if selected_gamora_handle is None:
                        raise RuntimeError(
                            "Gamora policy server is unavailable for "
                            f"resource {resource_label}"
                        )
                    run_env["XQC_GAMORA_SOCKET"] = selected_gamora_handle[2]

                srv = None
                master_fd = None
                delta_out = ""
                run_error = None
                resource_metrics = None
                resource_recorder = None
                resource_time_path = None
                try:
                    cleanup_runtime_processes()
                    srv, master_fd = start_demo_server(
                        run_server_args,
                        run_dir=work_dir,
                        extra_env=run_env or None,
                    )
                    try:
                        if args.resource_usage:
                            resource_dir = os.path.join(result_dir, "resource_raw")
                            os.makedirs(resource_dir, exist_ok=True)
                            resource_time_path = os.path.abspath(os.path.join(
                                resource_dir,
                                f"{os.path.splitext(log_name)[0]}.time",
                            ))
                            policy_pid = None
                            if run_cli_args.get("-Q") == "gamora":
                                policy_pid = int(
                                    selected_gamora_handle[0].pid)
                            resource_recorder = ResourceUsageRecorder(
                                int(srv.pid), policy_pid)
                            run_env["XQC_RESOURCE_METRICS_FILE"] = resource_time_path
                        (client_metrics, delay_str, bandwidth_val,
                         cli_text, buffer_levels) = run_shell(
                            cell_up_run, cell_down_run, wifi_up_run, wifi_down_run,
                            wifi_rtt, lte_rtt, test_idx, run_cli_args,
                            wifi_loss, lte_loss,
                            bdp_factor=int(lb_val),
                            first_path=first_path,
                            log_path=log_path,
                            run_dir=work_dir,
                            player_variant=args.player,
                            extra_env=run_env or None,
                        )
                        if resource_recorder is not None:
                            assert resource_time_path is not None
                            resource_metrics = resource_recorder.finish(resource_time_path)
                    except Exception as e:
                        run_error = e
                    if run_error is None:
                        wait_for_server_summary(master_fd)
                    delta_out += read_server_delta(master_fd)
                finally:
                    if resource_recorder is not None:
                        resource_recorder.close()
                    if master_fd is not None:
                        delta_out += read_server_delta(master_fd)
                    stop_demo_server(srv)
                    if master_fd is not None:
                        delta_out += read_server_delta(master_fd)
                    cleanup_runtime_processes()

                if log_path and delta_out:
                    try:
                        with open(log_path, "a", encoding="utf-8", errors="ignore") as lf:
                            lf.write(delta_out)
                    except Exception as e:
                        print(f"[WARN] Failed to write server log: {e}")

                if args.owd_measurement:
                    append_measurement_logs(log_path, work_dir)

                client_transport_log, server_transport_log = (
                    read_transport_logs(work_dir)
                )

                test_idx += 1

                if run_error is not None:
                    reason = (f"{log_name}: {run_error}")
                    fail_dir = preserve_runtime_logs(result_dir, reason, work_dir)
                    raise RuntimeError(
                        f"{reason}\n"
                        f"[FailFast] Stopped subsequent tests and preserved logs: {fail_dir}"
                    ) from run_error

                runtime_error = detect_runtime_error(cli_text, delta_out)
                if runtime_error:
                    reason = f"{log_name}: {runtime_error}"
                    fail_dir = preserve_runtime_logs(result_dir, reason, work_dir)
                    raise RuntimeError(
                        f"{reason}\n"
                        f"[FailFast] Stopped subsequent tests and preserved logs: {fail_dir}"
                    )

                if args.lock_abr_decisions and not replay_trace:
                    decisions = extract_abr_decisions(cli_text)
                    if not decisions:
                        reason = f"{log_name}: no ABR decisions captured for lock key {decision_key}"
                        fail_dir = preserve_runtime_logs(result_dir, reason, work_dir)
                        raise RuntimeError(
                            f"{reason}\n"
                            f"[FailFast] Stopped subsequent tests and preserved logs: {fail_dir}"
                        )
                    trace_path = os.path.join(
                        abr_decision_dir, f"{decision_key}.trace")
                    write_abr_decision_trace(trace_path, decisions)
                    abr_decision_traces[decision_key] = trace_path
                    print(
                        f"[ABR Lock] recorded {len(decisions)} decisions "
                        f"for {decision_key}: {trace_path}"
                    )

                abnormal_gap = detect_abnormal_log_gap(
                    args.abnormal_gap_sec,
                    client=cli_text,
                    server=delta_out,
                )
                if abnormal_gap:
                    reason = f"{log_name}: {abnormal_gap}"
                    abnormal_dir = preserve_abnormal_logs(result_dir, reason, work_dir)
                    print(f"[Abnormal] {reason}")
                    print(f"[Abnormal] Preserved logs for the current group: {abnormal_dir}")

                archive_run_log(result_dir, log_path, log_name)
                if args.archive_transport_logs:
                    archive_transport_logs(result_dir, log_name, work_dir)

                rows = build_result_rows(
                    args, mode_name, pair_group_idx, scene, hide_scene,
                    client_metrics, delay_str, bandwidth_val,
                    buffer_levels, cli_text, delta_out,
                    lb_val, rw_val, k_val,
                    h_val, loss_val, smdp_k_val, amphi_prob_val,
                    repeat_idx,
                    CCA_NAMES[cca] if cca is not None else "",
                    resource_metrics=resource_metrics,
                    resource_val=resource_label,
                    client_transport_log=client_transport_log,
                    server_transport_log=server_transport_log,
                    cold_start_mode=cold_start_mode,
                    smdp_run_interval_ms=smdp_run_interval_ms,
                )
                return rows, float(client_metrics.get("qoe", 0.0))

            for repeat_idx in range(1, args.repeat + 1):
                for pair_group_idx in pairs_by_repeat[repeat_idx]:
                    if (args.only_groups is not None
                            and pair_group_idx not in args.only_groups):
                        continue
                    for (resource_case, lb_val, rw_val, k_val, h_val,
                         smdp_k_val, loss_val, cold_start_mode, interval_ms) in product(
                            resource_cases, it_lb, it_rw, it_k, it_h, it_sk,
                            loss_values, it_cold_start, it_interval,
                    ):
                        expanded_modes = (
                            (
                                mode_name,
                                extra,
                                cca,
                                mode_name if cca is None
                                else f"{mode_name}-{CCA_NAMES[cca]}",
                            )
                            for mode_name, extra in modes
                            for cca in cca_values
                        )
                        for mode_name, extra, cca, result_mode_name in expanded_modes:
                            amphi_mode = mode_uses_amphi(extra)
                            prob_values = it_ap if (
                                args.amphi_prob_sweep and amphi_mode
                            ) else [AMPHI_MIN_PLAY_PROB_DEFAULT]
                            for amphi_prob_val in prob_values:
                                cli_common = dict(CLIENT_ARGS, **{
                                    "-O": str(int(rw_val) * 1024 * 1024),
                                    "-K": str(k_val),
                                    "-B": str(client_download_videos),
                                })

                                if args.h_sweep:
                                    cli_common["-H"] = str(int(h_val))
                                cli_common["-J"] = str(int(smdp_k_val))
                                if interval_ms is not None:
                                    cli_common["-T"] = str(interval_ms)
                                if args.fast_swipe is not None:
                                    cli_common["-k"] = f"{float(args.fast_swipe):g}"
                                if args.user_ops:
                                    cli_common["-e"] = ""
                                if args.abr:
                                    cli_common["-A"] = ""

                                cli_common.update(extra)
                                if cca is not None:
                                    cli_common["-c"] = cca
                                if amphi_mode:
                                    cli_common["-u"] = f"{float(amphi_prob_val):g}"
                                    result_amphi_prob_val = amphi_prob_val
                                else:
                                    result_amphi_prob_val = None
                                is_single_path = ("-M" not in cli_common)
                                sweep_tag = (
                                    build_resource_log_tag(
                                        args, str(resource_case["label"])
                                    )
                                    + build_sweep_log_tag(
                                        args, mode_name, lb_val, rw_val, k_val,
                                        h_val, loss_val, smdp_k_val,
                                        result_amphi_prob_val,
                                        cold_start_mode,
                                        interval_ms,
                                    )
                                )
                                (
                                    _source_group_idx,
                                    scene,
                                    wifi_up,
                                    wifi_down,
                                    cell_up,
                                    cell_down,
                                    wifi_rtt,
                                    lte_rtt,
                                    seed_e,
                                ) = pairs_by_repeat[
                                    repeat_idx
                                ][pair_group_idx]
                                sample_group_idx = repeat_sample_group(
                                    pair_group_idx,
                                    repeat_idx,
                                    total_pairs,
                                )
                                cli_args = dict(cli_common, **{
                                    "-U": resource_case["mpd_url"],
                                    "-E": str(seed_e),
                                    "-G": switch_model_dir,
                                })
                                if cold_start_mode == "all_video":
                                    cli_args["-g"] = global_switch_model_dir

                                wifi_loss, lte_loss = path_loss_rates(
                                    args.loss,
                                    loss_val,
                                    wifi_down,
                                    cell_down,
                                )
                                if is_single_path:
                                    use_cell_trace = scene.startswith("cellular_")
                                    single_rtt = lte_rtt if use_cell_trace else wifi_rtt
                                    single_up = cell_up if use_cell_trace else wifi_up
                                    single_down = cell_down if use_cell_trace else wifi_down
                                    single_loss = lte_loss if use_cell_trace else wifi_loss
                                    single_tag = "lte" if use_cell_trace else "wifi"
                                    row, _q = run_one(
                                        sample_group_idx,
                                        scene, single_rtt, single_rtt,
                                        single_up, single_down,
                                        single_up, single_down,
                                        f"-{single_tag}{sweep_tag}",
                                        str(resource_case["label"]),
                                        str(resource_case["gamora_model"]),
                                        mode_name, result_mode_name, cca, cli_args,
                                        single_loss, single_loss,
                                        lb_val, rw_val, k_val,
                                        h_val, loss_val, smdp_k_val,
                                        result_amphi_prob_val, repeat_idx,
                                        cold_start_mode,
                                        interval_ms,
                                        pair_group_idx,
                                    )
                                    write_result_rows(row)
                                    progress.update(1)

                                    continue

                                row, _q = run_one(
                                    sample_group_idx,
                                    scene, wifi_rtt, lte_rtt,
                                    cell_up, cell_down, wifi_up, wifi_down,
                                    sweep_tag,
                                    str(resource_case["label"]),
                                    str(resource_case["gamora_model"]),
                                    mode_name,
                                    result_mode_name, cca, cli_args,
                                    wifi_loss, lte_loss,
                                    lb_val, rw_val, k_val,
                                    h_val, loss_val, smdp_k_val,
                                    result_amphi_prob_val, repeat_idx,
                                    cold_start_mode,
                                    interval_ms,
                                    pair_group_idx,
                                )
                                write_result_rows(row)
                                progress.update(1)
        finally:
            for handle in gamora_handles.values():
                stop_gamora_policy_server(handle)
    finally:
        if progress is not None:
            progress.close()
        for fh in files.values():
            fh.close()

    print(f">>> Completed; results written to: {result_dir}")
    print(f">>> Per-run client output logs written to: {result_dir}/run_logs")


def cli() -> None:
    try:
        main()
    except KeyboardInterrupt:
        print("\n[CANCEL] Ctrl-C received; QoE run stopped", flush=True)
        raise SystemExit(130)


if __name__ == "__main__":
    cli()
