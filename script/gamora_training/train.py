#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
# -*- coding: utf-8 -*-
"""Train a lightweight PPO policy for the Gamora baseline.

This is an offline trainer over the local bbb_train dataset.  It keeps
Gamora's PPO action form and expert-guided update, while the playback
simulator exposes a chunk to playback only after the full request arrives.
"""

from __future__ import annotations

import argparse
import csv
import heapq
import json
import math
import multiprocessing as mp
import os
import random
import struct
import sys
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from experiments.config import DEFAULT_GAMORA_MODEL, TRACE_SET_DIR, TRAINING_BBB_DATASET_ROOT

try:
    from gamora_policy import (
        CANDIDATE_FEATURE_DIM,
        DASHLET_HORIZON_CHUNKS,
        GamoraDecision,
        GAMORA_EXPERT_PROPORTION,
        GAMORA_POLICY_ARCH,
        GLOBAL_FEATURE_DIM,
        adjust_decision,
        build_policy_net,
        candidate_features,
        dashlet_candidate_threshold,
        expert_decision,
        global_features,
    )
except ImportError:
    from .gamora_policy import (
        CANDIDATE_FEATURE_DIM,
        DASHLET_HORIZON_CHUNKS,
        GamoraDecision,
        GAMORA_EXPERT_PROPORTION,
        GAMORA_POLICY_ARCH,
        GLOBAL_FEATURE_DIM,
        adjust_decision,
        build_policy_net,
        candidate_features,
        dashlet_candidate_threshold,
        expert_decision,
        global_features,
    )


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser("Train Gamora PPO baseline")
    ap.add_argument(
        "--dataset",
        default=TRAINING_BBB_DATASET_ROOT,
    )
    ap.add_argument(
        "--chunk-durations",
        default="1,2,3,4,5",
        help=(
            "comma-separated chunk durations used for one shared model; "
            "default: 1,2,3,4,5. Use 'native' for only --dataset"
        ),
    )
    ap.add_argument(
        "--chunk-datasets",
        nargs="+",
        help=(
            "explicit datasets containing the requested chunk-duration MPDs; "
            "otherwise sibling <name>_chunk_<N>s directories are discovered"
        ),
    )
    ap.add_argument("--output", default=str(DEFAULT_GAMORA_MODEL))
    ap.add_argument("--episodes", type=int, default=2000)
    ap.add_argument("--horizon", type=int, default=0,
                    help="max decisions per rollout; 0 runs the full 10-video session")
    ap.add_argument("--window", "--download-videos", dest="window",
                    type=int, default=12,
                    help="absolute number of downloadable videos; default matches run_test.py -B 12")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--lr", type=float, default=1e-4,
                    help="actor learning rate; Gamora paper uses 1e-4")
    ap.add_argument("--critic-lr", type=float, default=1e-3,
                    help="critic learning rate; Gamora paper uses 1e-3")
    ap.add_argument("--clip", type=float, default=0.2)
    ap.add_argument("--gamma", type=float, default=0.99)
    ap.add_argument("--gae", type=float, default=0.95)
    ap.add_argument("--ppo-epochs", type=int, default=20,
                    help="PPO update steps per rollout batch")
    ap.add_argument("--target-kl", type=float, default=0.03,
                    help="stop the current PPO update early when approximate KL exceeds this value; 0 disables")
    ap.add_argument("--max-grad-norm", type=float, default=0.5,
                    help="per-optimizer-group gradient norm limit; 0 disables")
    ap.add_argument("--imitation-weight", type=float, default=0.5)
    ap.add_argument(
        "--smoothness-weight",
        type=float,
        default=0.5,
        help=(
            "lambda for Gamora Eq. (13) historical-policy smoothness "
            "regularization; 0 disables it"
        ),
    )
    ap.add_argument(
        "--smoothness-history",
        type=int,
        default=5,
        help=(
            "number of previous policy distributions in phi(t,k); "
            "default: 5"
        ),
    )
    ap.add_argument("--expert-proportion", type=float,
                    default=GAMORA_EXPERT_PROPORTION,
                    help="fraction of rollout actions taken from the expert policy; Gamora beta is 0.5")
    ap.add_argument("--batch-episodes", type=int, default=16)
    ap.add_argument("--validation-episodes", type=int, default=32,
                    help="fixed deterministic validation episodes per PPO update")
    ap.add_argument("--validation-seed", type=int, default=1000000007,
                    help="fixed seed for validation traces, offsets, and swipe times")
    ap.add_argument("--update-minibatch", type=int, default=256,
                    help="PPO update minibatch size after grouping by candidate count")
    ap.add_argument("--workers", type=int, default=16,
                    help="CPU rollout worker processes; set to 1 for serial rollout")
    ap.add_argument("--torch-threads", type=int, default=1,
                    help="CPU threads for the main PPO update process; rollout workers stay single-threaded")
    ap.add_argument("--no-progress", action="store_true",
                    help="disable tqdm progress bar")
    ap.add_argument("--log-interval", type=int, default=10,
                    help="print one stable loss/reward line every N batches")
    ap.add_argument("--reward-rebuf-weight", type=float, default=None,
                    help="override rebuffer penalty; default is max MPD bitrate in Mbps")
    ap.add_argument("--reward-startup-weight", type=float, default=None,
                    help="override TTFF penalty; default is max MPD bitrate in Mbps")
    ap.add_argument("--reward-smooth-weight", type=float, default=1.0,
                    help="xplayer diagnostic switch penalty; Gamora Eq. (8) omits it")
    ap.add_argument("--reward-waste-weight", type=float, default=1.0,
                    help="dimensionless weight for aggregate received-byte waste rate; default is 1.0")
    ap.add_argument("--metrics-csv",
                    help="training metrics CSV; default is <output>.metrics.csv")
    ap.add_argument("--early-stop", action="store_true",
                    help="stop when episode return has converged")
    ap.add_argument("--early-stop-window", type=int, default=20,
                    help="number of recent batches used for convergence check")
    ap.add_argument("--early-stop-min-batches", type=int, default=60,
                    help="minimum batches before convergence can stop training")
    ap.add_argument("--early-stop-min-delta", type=float, default=0.01,
                    help="absolute episode-return improvement threshold")
    ap.add_argument("--early-stop-rel-delta", type=float, default=0.001,
                    help="relative episode-return improvement threshold")
    ap.add_argument("--early-stop-patience", type=int, default=3,
                    help="consecutive stagnant windows before stopping")
    return ap.parse_args()


def script_dir() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def dataset_root(path: str) -> str:
    if os.path.isabs(path):
        return path
    cwd_path = os.path.abspath(path)
    if os.path.isdir(cwd_path):
        return cwd_path
    return os.path.join(script_dir(), path)


def parse_chunk_durations(value: str) -> Optional[List[float]]:
    text = str(value).strip()
    if text.lower() == "native":
        return None

    durations: List[float] = []
    for item in text.split(","):
        item = item.strip()
        if not item:
            continue
        try:
            duration = float(item)
        except ValueError as exc:
            raise ValueError(f"invalid chunk duration: {item}") from exc
        if not (duration > 0.0 and math.isfinite(duration)):
            raise ValueError(f"invalid chunk duration: {item}")
        if not any(math.isclose(duration, old, rel_tol=0.0, abs_tol=1e-9)
                   for old in durations):
            durations.append(duration)
    if not durations:
        raise ValueError("--chunk-durations must not be empty")
    return durations


def chunk_duration_label(duration_s: float) -> str:
    rounded = round(duration_s)
    if math.isclose(duration_s, rounded, rel_tol=0.0, abs_tol=1e-9):
        return str(int(rounded))
    return f"{duration_s:g}"


XPLAYER_DURATION = 2.0
XPLAYER_DEFAULT_FPS = 30.0
XPLAYER_PLAY_VIDEO_COUNT = 10
XPLAYER_DOWNLOAD_VIDEO_COUNT = 12
XPLAYER_VIDEO_COUNT = 15
XQC_NORM_DURATION = 2.0
SMOOTH_PEN = 1.0
SIM_DT = 0.01
TP_WIN_LEN = 5
TRACE_BUCKET_S = 1.0
TRACE_MTU_BYTES = 1500
DASHLET_MAX_CANDIDATES = 32
DASHLET_PMF_SAMPLES = 100
GAMORA_SMOOTHNESS_DECAY = 0.5
WORKER_SEED_STRIDE = 9973
BATCH_SEED_STRIDE = 100000
ACTION_SEED_OFFSET = 500000000
METRIC_FIELDS = [
    "batch", "total_batches", "episodes_done", "episodes_total",
    "loss", "imitation_loss", "ail_smoothness_loss",
    "smoothness_coverage_pct",
    "approx_kl", "clip_fraction", "grad_norm",
    "ppo_epochs_run", "ppo_eligible_pct",
    "step_reward", "rollout_s", "update_s",
    "sample_count", "episode_count",
    "episode_return", "reward_score", "qoe", "quality", "avg_bitrate",
    "reward_qoe", "reward_normalized_qoe", "reward_quality",
    "reward_rebuffer_penalty", "reward_startup_penalty",
    "rebuffer", "ttff", "smooth", "waste", "waste_rate",
    "reward_waste_rate", "waste_penalty",
    "played_s", "recv_s", "consume_mbit", "recv_mbit",
    "finished_videos", "actions",
    "chosen_gap", "chosen_chunk", "chosen_play_prob", "chosen_buffer",
    "chosen_rep", "bandwidth_mbps", "chunk_duration_s",
    "current_action_pct", "future_action_pct", "low_prob_action_pct",
    "expert_action_pct", "adjusted_action_pct", "current_guard_pct",
    "future_filtered_pct",
    "validation_s", "validation_episode_count",
    "validation_episode_return", "validation_reward_score",
    "validation_qoe", "validation_quality", "validation_avg_bitrate",
    "validation_reward_qoe", "validation_reward_normalized_qoe",
    "validation_rebuffer", "validation_ttff",
    "validation_smooth", "validation_waste", "validation_waste_rate",
    "validation_reward_waste_rate", "validation_waste_penalty",
    "validation_actions", "validation_chunk_duration_s",
    "conv_improvement", "conv_rel", "conv_stale", "converged",
]
METRIC_INT_FIELDS = {
    "batch", "total_batches", "episodes_done", "episodes_total",
    "sample_count", "episode_count", "validation_episode_count",
    "ppo_epochs_run", "conv_stale", "converged",
}


@dataclass
class VideoManifest:
    rates_kbps: List[float]
    chunk_bits: List[List[float]]
    chunk_duration_s: float
    frame_rate: float
    chunk_count: int
    chunk_durations_s: Optional[List[float]] = None

    def duration_for(self, chunk: int) -> float:
        if (self.chunk_durations_s is not None
                and 0 <= chunk < len(self.chunk_durations_s)):
            duration = self.chunk_durations_s[chunk]
            if duration > 0.0 and math.isfinite(duration):
                return duration
        return self.chunk_duration_s

    def start_for(self, chunk: int) -> float:
        if chunk <= 0:
            return 0.0
        if self.chunk_durations_s:
            known = self.chunk_durations_s[:chunk]
            start = sum(
                duration if duration > 0.0 and math.isfinite(duration)
                else self.chunk_duration_s
                for duration in known
            )
            missing = max(0, chunk - len(known))
            return start + missing * self.chunk_duration_s
        return float(chunk) * self.chunk_duration_s

    def bits_for(self, rep: int, chunk: int) -> float:
        rep = max(0, min(rep, len(self.rates_kbps) - 1))
        if 0 <= chunk < len(self.chunk_bits[rep]):
            bits = self.chunk_bits[rep][chunk]
            if bits > 0.0:
                return bits
        return self.rates_kbps[rep] * 1000.0 * self.duration_for(chunk)

    def rate_mbps(self, rep: int) -> float:
        rep = max(0, min(rep, len(self.rates_kbps) - 1))
        return self.rates_kbps[rep] / 1000.0


@dataclass
class PathTrace:
    name: str
    bw_mbps: List[float]
    rtt_s: List[float]
    bucket_s: float

    def duration_s(self) -> float:
        return max(self.bucket_s, float(len(self.bw_mbps)) * self.bucket_s)


@dataclass
class TraceCorpus:
    wifi: List[PathTrace]
    cellular: List[PathTrace]
    fallback: List[PathTrace]


def parse_iso_duration_s(value: Optional[str], default: float) -> float:
    if not value or not value.startswith("PT"):
        return default
    body = value[2:]
    if body.endswith("S"):
        try:
            return float(body[:-1])
        except ValueError:
            return default
    return default


def parse_frame_rate_value(value: Optional[str]) -> float:
    if not value:
        return 0.0
    if "/" in value:
        lhs, rhs = value.split("/", 1)
        try:
            den = float(rhs)
            return float(lhs) / den if den > 0.0 else 0.0
        except ValueError:
            return 0.0
    try:
        return float(value)
    except ValueError:
        return 0.0


def parse_range_end(value: str) -> Optional[int]:
    try:
        _start, end = value.split("-", 1)
        return int(end)
    except (AttributeError, ValueError):
        return None


def parse_sidx(data: bytes, idx_end: int,
               timescale: int) -> Tuple[List[int], List[float]]:
    if len(data) < 12:
        raise ValueError("short sidx")

    box_sz = struct.unpack_from(">I", data, 0)[0]
    if box_sz > len(data) or data[4:8] != b"sidx":
        raise ValueError("not sidx")

    p = 8
    version = data[p]
    p += 4
    p += 4
    sidx_timescale = struct.unpack_from(">I", data, p)[0]
    p += 4
    if version == 0:
        p += 4
        first_offset = struct.unpack_from(">I", data, p)[0]
        p += 4
    else:
        p += 8
        first_offset = struct.unpack_from(">Q", data, p)[0]
        p += 8
    p += 2
    ref_count = struct.unpack_from(">H", data, p)[0]
    p += 2

    sizes: List[int] = []
    durations: List[float] = []
    # SegmentBase@timescale is not guaranteed to match the SIDX box.  The
    # generated 1-5 second datasets use a 12800-Hz SIDX while their MPD keeps
    # 90000, so using the MPD value shrinks every duration by 7.03125x.
    ts = sidx_timescale if sidx_timescale > 0 else timescale
    ts = ts if ts > 0 else 1
    for _ in range(ref_count):
        if p + 12 > min(box_sz, len(data)):
            break
        entry1 = struct.unpack_from(">I", data, p)[0]
        p += 4
        dur = struct.unpack_from(">I", data, p)[0]
        p += 4
        p += 4
        sizes.append(entry1 & 0x7FFFFFFF)
        durations.append(float(dur) / float(ts))

    # Keep the same range derivation as xqc_parse_index_chunk.  We only need
    # sizes in the trainer, but retaining this validation catches malformed
    # sidx offsets early.
    _first_byte = idx_end + 1 + first_offset
    return sizes, durations


def parse_video_manifest(dataset: str) -> VideoManifest:
    video_dir = os.path.join(dataset, "video_set")
    mpds = [os.path.join(video_dir, f) for f in os.listdir(video_dir)
            if f.endswith(".mpd")]
    if not mpds:
        raise RuntimeError(f"no MPD under {video_dir}")
    mpd_path = sorted(mpds)[0]
    tree = ET.parse(mpd_path)
    root = tree.getroot()
    default_duration = parse_iso_duration_s(
        root.attrib.get("maxSegmentDuration"), XPLAYER_DURATION)

    reps = []
    aset_frame_rate = 0.0
    for elem in tree.iter():
        tag = elem.tag.rsplit("}", 1)[-1]
        if tag == "AdaptationSet":
            aset_frame_rate = parse_frame_rate_value(
                elem.attrib.get("frameRate"))
        if tag != "Representation":
            continue
        bw = elem.attrib.get("bandwidth")
        if not bw:
            continue
        bandwidth = float(bw)
        base_url = ""
        idx_range = ""
        timescale = 0
        for child in elem:
            ctag = child.tag.rsplit("}", 1)[-1]
            if ctag == "BaseURL" and child.text:
                base_url = child.text.strip()
            elif ctag == "SegmentBase":
                idx_range = child.attrib.get("indexRange", "")
                try:
                    timescale = int(child.attrib.get("timescale", "0"))
                except ValueError:
                    timescale = 0
        frame_rate = parse_frame_rate_value(elem.attrib.get("frameRate"))
        if frame_rate <= 0.0:
            frame_rate = aset_frame_rate

        sizes: List[int] = []
        durations: List[float] = []
        idx_end = parse_range_end(idx_range)
        path = os.path.join(video_dir, base_url)
        if idx_end is not None and os.path.exists(path):
            start_text = idx_range.split("-", 1)[0]
            try:
                idx_start = int(start_text)
                with open(path, "rb") as f:
                    f.seek(idx_start)
                    data = f.read(idx_end - idx_start + 1)
                sizes, durations = parse_sidx(data, idx_end, timescale)
            except (OSError, ValueError, struct.error):
                sizes, durations = [], []
        reps.append({
            "bandwidth": bandwidth,
            "rate_kbps": bandwidth / 1000.0,
            "bits": [float(s) * 8.0 for s in sizes],
            "durations": durations,
            "frame_rate": frame_rate,
        })

    reps.sort(key=lambda x: x["bandwidth"])
    rates = [float(r["rate_kbps"]) for r in reps if r["rate_kbps"] > 0.0]
    if not reps or not rates:
        raise RuntimeError("MPD has no Representation bandwidth")

    chunk_count = min(
        (len(r["bits"]) for r in reps if r["bits"]),
        default=0,
    )
    if chunk_count <= 0:
        chunk_count = max(1, int(math.ceil(30.0 / default_duration)))

    duration_values = [
        d for r in reps for d in r["durations"][:chunk_count]
        if d > 0.0 and math.isfinite(d)
    ]
    if duration_values:
        duration_values.sort()
        chunk_duration = duration_values[len(duration_values) // 2]
    else:
        chunk_duration = default_duration
    if not (chunk_duration > 0.0 and math.isfinite(chunk_duration)):
        chunk_duration = XPLAYER_DURATION

    frame_rates = [
        float(r["frame_rate"]) for r in reps
        if r["frame_rate"] > 0.0 and math.isfinite(r["frame_rate"])
    ]
    frame_rate = frame_rates[0] if frame_rates else XPLAYER_DEFAULT_FPS

    chunk_bits: List[List[float]] = []
    for r in reps:
        bits = list(r["bits"][:chunk_count])
        if len(bits) < chunk_count:
            est = float(r["rate_kbps"]) * 1000.0 * chunk_duration
            bits.extend([est] * (chunk_count - len(bits)))
        chunk_bits.append(bits)

    chunk_durations: List[float] = []
    for chunk in range(chunk_count):
        values = [
            float(r["durations"][chunk])
            for r in reps
            if chunk < len(r["durations"])
            and r["durations"][chunk] > 0.0
            and math.isfinite(r["durations"][chunk])
        ]
        if values:
            values.sort()
            chunk_durations.append(values[len(values) // 2])
        else:
            chunk_durations.append(chunk_duration)

    return VideoManifest(
        rates_kbps=rates,
        chunk_bits=chunk_bits,
        chunk_duration_s=chunk_duration,
        frame_rate=frame_rate,
        chunk_count=chunk_count,
        chunk_durations_s=chunk_durations,
    )


def chunk_duration_matches(actual: float, expected: float) -> bool:
    tolerance = max(0.02, 0.02 * expected)
    return math.isclose(actual, expected, rel_tol=0.0, abs_tol=tolerance)


def inferred_chunk_dataset_roots(base_root: str,
                                 durations: Sequence[float],
                                 native_duration: float) -> List[str]:
    normalized = os.path.normpath(base_root)
    parent = os.path.dirname(normalized)
    basename = os.path.basename(normalized)
    stem = basename[:-len("_train")] if basename.endswith("_train") else basename
    roots: List[str] = []

    for duration in durations:
        label = chunk_duration_label(duration)
        candidates = [
            os.path.join(parent, "chunks", f"{label}s"),
            os.path.join(parent, f"{stem}_chunk_{label}s"),
            os.path.join(parent, f"{basename}_chunk_{label}s"),
        ]
        if chunk_duration_matches(native_duration, duration):
            candidates.append(normalized)

        selected = next(
            (path for path in candidates
             if os.path.isfile(os.path.join(path, "video_set", "manifest.mpd"))),
            None,
        )
        if selected is None:
            searched = ", ".join(candidates)
            raise RuntimeError(
                f"no dataset for {duration:g}s chunks; searched: {searched}. "
                "Pass --chunk-datasets explicitly or use "
                "--chunk-durations native."
            )
        roots.append(selected)
    return roots


def load_manifest_corpus(base_root: str,
                         duration_spec: str,
                         explicit_datasets: Optional[Sequence[str]],
                         ) -> Tuple[List[VideoManifest], List[str]]:
    requested = parse_chunk_durations(duration_spec)
    native = parse_video_manifest(base_root)
    if explicit_datasets:
        roots = [dataset_root(path) for path in explicit_datasets]
    elif requested is None:
        roots = [base_root]
    else:
        roots = inferred_chunk_dataset_roots(
            base_root, requested, native.chunk_duration_s)

    manifests = [parse_video_manifest(path) for path in roots]
    if requested is not None:
        if len(manifests) != len(requested):
            raise RuntimeError(
                f"expected {len(requested)} chunk datasets, got "
                f"{len(manifests)}"
            )
        actual = sorted(manifest.chunk_duration_s for manifest in manifests)
        expected = sorted(requested)
        for got, want in zip(actual, expected):
            if not chunk_duration_matches(got, want):
                raise RuntimeError(
                    f"chunk dataset duration mismatch: expected {want:g}s, "
                    f"parsed {got:.6f}s"
                )

    reference_rates = manifests[0].rates_kbps
    for root, manifest in zip(roots, manifests):
        same_rates = (
            len(manifest.rates_kbps) == len(reference_rates)
            and all(math.isclose(lhs, rhs, rel_tol=1e-9, abs_tol=1e-6)
                    for lhs, rhs in zip(manifest.rates_kbps,
                                        reference_rates))
        )
        if not same_rates:
            raise RuntimeError(
                f"representation ladder differs in chunk dataset: {root}")

    paired = sorted(
        zip(manifests, roots),
        key=lambda item: item[0].chunk_duration_s,
    )
    return [item[0] for item in paired], [item[1] for item in paired]


def trace_bandwidth_buckets(path: str,
                            bucket_s: float = TRACE_BUCKET_S,
                            mtu_bytes: int = TRACE_MTU_BYTES) -> List[float]:
    counts: Dict[int, int] = {}
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            s = line.strip()
            if not s:
                continue
            try:
                ts_ms = int(float(s.split()[0]))
            except ValueError:
                continue
            bucket = int((ts_ms / 1000.0) / bucket_s)
            counts[bucket] = counts.get(bucket, 0) + 1
    if not counts:
        return []

    last_bucket = max(counts)
    bits_per_packet = float(mtu_bytes) * 8.0
    return [
        counts.get(i, 0) * bits_per_packet / max(bucket_s, 1e-9) / 1e6
        for i in range(last_bucket + 1)
    ]


def trace_avg_mbps(path: str, mtu_bytes: int = TRACE_MTU_BYTES) -> float:
    buckets = trace_bandwidth_buckets(path, 1.0, mtu_bytes)
    return sum(buckets) / len(buckets) if buckets else 0.0


def load_rtt_buckets(path: str,
                     bucket_count: int,
                     bucket_s: float = TRACE_BUCKET_S) -> List[float]:
    if bucket_count <= 0:
        return []
    events: List[Tuple[float, float]] = []
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 2:
                    continue
                try:
                    ts_ms = float(parts[0])
                    rtt_ms = float(parts[1])
                except ValueError:
                    continue
                if math.isfinite(ts_ms) and math.isfinite(rtt_ms):
                    events.append((max(0.0, ts_ms), max(0.0, rtt_ms)))
    if not events:
        return [0.0] * bucket_count

    events.sort(key=lambda x: x[0])
    out: List[float] = []
    idx = 0
    for bucket in range(bucket_count):
        ts_ms = float(bucket) * bucket_s * 1000.0
        while idx + 1 < len(events) and events[idx + 1][0] <= ts_ms + 1e-12:
            idx += 1
        out.append(events[idx][1] / 1000.0)
    return out


def load_path_traces(root: str, label: str,
                     bucket_s: float = TRACE_BUCKET_S) -> List[PathTrace]:
    traces: List[PathTrace] = []
    if not os.path.isdir(root):
        return traces

    for name in sorted(os.listdir(root)):
        if not name.endswith(".down"):
            continue
        down_path = os.path.join(root, name)
        bw = trace_bandwidth_buckets(down_path, bucket_s)
        if not bw:
            continue
        rtt_path = os.path.join(root, name[:-5] + ".rtt")
        rtt = load_rtt_buckets(rtt_path, len(bw), bucket_s)
        traces.append(PathTrace(
            name=f"{label}/{name[:-5]}",
            bw_mbps=bw,
            rtt_s=rtt,
            bucket_s=bucket_s,
        ))
    return traces


def harmonic_mean(values: Sequence[float], fallback: float = 0.01) -> float:
    denom = 0.0
    cnt = 0
    for value in values:
        if value > 0.0 and math.isfinite(value):
            denom += 1.0 / value
            cnt += 1
    if cnt <= 0 or denom <= 0.0:
        return fallback
    return max(fallback, float(cnt) / denom)


def resolve_training_trace_roots() -> Tuple[str, str]:
    trace_root = str(TRACE_SET_DIR)
    switch_root = os.path.join(trace_root, "switch_trace")
    required = (
        os.path.join(trace_root, "wifi"),
        os.path.join(trace_root, "cellular"),
        switch_root,
    )
    missing = [path for path in required if not os.path.isdir(path)]
    if missing:
        raise RuntimeError(
            f"incomplete packaged trace set: {missing}; "
            "run git submodule update --init --recursive")
    return trace_root, switch_root


def load_trace_corpus(trace_root: Optional[str] = None) -> TraceCorpus:
    if trace_root is None:
        trace_root, _ = resolve_training_trace_roots()
    wifi = load_path_traces(os.path.join(trace_root, "wifi"), "wifi")
    cellular = load_path_traces(os.path.join(trace_root, "cellular"),
                                "cellular")
    fallback = wifi + cellular
    if not fallback:
        fallback = [PathTrace(
            name="constant/3mbps",
            bw_mbps=[3.0],
            rtt_s=[0.0],
            bucket_s=TRACE_BUCKET_S,
        )]

    return TraceCorpus(wifi=wifi, cellular=cellular, fallback=fallback)


def load_switch_times(rng=None,
                      switch_root: Optional[str] = None) -> List[float]:
    if switch_root is None:
        _, switch_root = resolve_training_trace_roots()
    out: List[float] = []
    picker = rng if rng is not None else random
    if not os.path.isdir(switch_root):
        return [4.0, 6.0, 8.0, 10.0]
    for name in sorted(os.listdir(switch_root)):
        if not name.startswith("video_") or not name.endswith(".txt"):
            continue
        path = os.path.join(switch_root, name)
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            first = f.readline().strip()
            try:
                total = float(first)
            except ValueError:
                total = 10.0
            points: List[Tuple[float, int]] = []
            for line in f:
                parts = line.split()
                if parts:
                    try:
                        switch_s = float(parts[0])
                        count = int(parts[1]) if len(parts) >= 2 else 1
                    except (ValueError, IndexError):
                        pass
                    else:
                        if 0.0 <= switch_s < total and count > 0:
                            points.append((switch_s, count))

            if points:
                total_count = sum(count for _switch_s, count in points)
                draw = picker.randrange(total_count)
                cumulative = 0
                selected = points[-1][0]
                for switch_s, count in points:
                    cumulative += count
                    if draw < cumulative:
                        selected = switch_s
                        break
                out.append(selected)
            else:
                out.append(total)
    return out or [4.0, 6.0, 8.0, 10.0]


@dataclass
class EnvState:
    curr: int
    wall_ts: float
    net_time_s: float
    video_ts: List[float]
    played_ts: List[float]
    next_chunks: List[int]
    last_reps: List[int]
    chunk_reps: List[List[int]]
    played_chunks: List[set]
    last_played_rep: List[int]
    quality_score: float
    bitrate_sum: List[float]
    consume_bits: List[float]
    recv_bits: List[float]
    smooth_score: float
    switch_score: List[float]
    closed_recv_bits: float
    closed_consume_bits: float
    rebuf_s: List[float]
    ttff_s: List[float]
    bandwidth_mbps: float
    network_mbps: float
    recent_tp: List[float]
    switches: List[float]
    waste_closed: List[bool]


class GamoraEnv:
    def __init__(self, manifest: VideoManifest,
                 traces: TraceCorpus,
                 switch_times: Sequence[float],
                 window: int,
                 horizon: int,
                 seed: int,
                 rebuffer_weight: float,
                 startup_weight: float,
                 smooth_weight: float,
                 waste_weight: float):
        self.manifest = manifest
        self.rates = list(manifest.rates_kbps)
        self.traces = traces
        self.switch_times = list(switch_times) or [4.0, 6.0, 8.0, 10.0]
        self.download_video_count = max(
            XPLAYER_PLAY_VIDEO_COUNT,
            min(XPLAYER_VIDEO_COUNT, int(window)),
        )
        # Retain the old attribute for checkpoint and caller compatibility.
        self.window = self.download_video_count
        self.horizon = horizon
        self.rng = random.Random(seed)
        self.chunk_dur = manifest.chunk_duration_s
        self.rebuffer_weight = rebuffer_weight
        self.startup_weight = startup_weight
        self.smooth_weight = smooth_weight
        self.waste_weight = waste_weight
        self.reward_qoe_scale = max(
            1e-9,
            XPLAYER_PLAY_VIDEO_COUNT * max(self.rates) / 1000.0,
        )
        self.active_traces: List[PathTrace] = []
        self.trace_offsets_s: List[float] = []
        self.state: EnvState
        self.steps = 0

    def select_episode_traces(self) -> None:
        trace_pool = self.traces.fallback
        if not trace_pool:
            trace_pool = self.traces.wifi + self.traces.cellular
        if not trace_pool:
            raise RuntimeError("no network traces available")

        self.active_traces = [self.rng.choice(trace_pool)]

        self.trace_offsets_s = [
            self.rng.random() * trace.duration_s()
            for trace in self.active_traces
        ]

    @staticmethod
    def trace_index(trace: PathTrace, t_s: float, offset_s: float) -> int:
        if not trace.bw_mbps:
            return 0
        duration = trace.duration_s()
        pos = (max(0.0, t_s) + max(0.0, offset_s)) % duration
        idx = int(pos / max(trace.bucket_s, 1e-9))
        return max(0, min(idx, len(trace.bw_mbps) - 1))

    def path_bw_mbps(self, path_idx: int, t_s: Optional[float] = None) -> float:
        if path_idx < 0 or path_idx >= len(self.active_traces):
            return 0.0
        trace = self.active_traces[path_idx]
        offset = self.trace_offsets_s[path_idx]
        if t_s is None:
            t_s = self.state.net_time_s
        idx = self.trace_index(trace, t_s, offset)
        return max(0.0, trace.bw_mbps[idx])

    def path_rtt_s(self, path_idx: int, t_s: Optional[float] = None) -> float:
        if path_idx < 0 or path_idx >= len(self.active_traces):
            return 0.0
        trace = self.active_traces[path_idx]
        if not trace.rtt_s:
            return 0.0
        offset = self.trace_offsets_s[path_idx]
        if t_s is None:
            t_s = self.state.net_time_s
        idx = self.trace_index(trace, t_s, offset)
        idx = max(0, min(idx, len(trace.rtt_s) - 1))
        return max(0.0, trace.rtt_s[idx])

    def current_total_bw_mbps(self, t_s: Optional[float] = None) -> float:
        return sum(self.path_bw_mbps(i, t_s)
                   for i in range(len(self.active_traces)))

    def current_latency_s(self, t_s: Optional[float] = None) -> float:
        vals = [
            self.path_rtt_s(i, t_s)
            for i in range(len(self.active_traces))
        ]
        vals = [x for x in vals if x > 0.0 and math.isfinite(x)]
        return max(vals) if vals else 0.0

    def candidate_chunk_size_mbit(self, chunk: int) -> float:
        sizes = self.candidate_rep_chunk_mbits(chunk)
        return sum(sizes) / len(sizes) if sizes else 0.0

    def candidate_rep_chunk_mbits(self, chunk: int) -> List[float]:
        return [
            self.manifest.bits_for(rep, chunk) / 1e6
            for rep in range(len(self.rates))
        ]

    def reset(self) -> Dict:
        self.select_episode_traces()
        n = XPLAYER_VIDEO_COUNT
        network_mbps = max(0.01, self.current_total_bw_mbps(0.0))
        self.state = EnvState(
            curr=0,
            wall_ts=0.0,
            net_time_s=0.0,
            video_ts=[0.0] * n,
            played_ts=[0.0] * n,
            next_chunks=[0] * n,
            last_reps=[-1] * n,
            chunk_reps=[[-1] * self.manifest.chunk_count for _ in range(n)],
            played_chunks=[set() for _ in range(n)],
            last_played_rep=[-1] * n,
            quality_score=0.0,
            bitrate_sum=[0.0] * n,
            consume_bits=[0.0] * n,
            recv_bits=[0.0] * n,
            smooth_score=0.0,
            switch_score=[0.0] * n,
            closed_recv_bits=0.0,
            closed_consume_bits=0.0,
            rebuf_s=[0.0] * n,
            ttff_s=[0.0] * n,
            bandwidth_mbps=0.01,
            network_mbps=network_mbps,
            recent_tp=[],
            switches=[self.rng.choice(self.switch_times) for _ in range(n)],
            waste_closed=[False] * n,
        )
        self.steps = 0
        self.last_transition_s = 0.0
        return self.observe()

    def buffered_s(self, video: int) -> float:
        st = self.state
        if video < 0 or video >= len(st.video_ts):
            return 0.0
        return max(0.0, st.video_ts[video] - st.played_ts[video])

    def survival_prob(self, chunk_start: float, watched: float) -> float:
        if chunk_start <= watched + 1e-12:
            return 1.0
        denom = sum(1 for x in self.switch_times if x >= watched - 1e-12)
        if denom <= 0:
            return 0.0
        numer = sum(1 for x in self.switch_times if x >= chunk_start - 1e-12)
        return max(0.0, min(1.0, float(numer) / float(denom)))

    def mean_watch_remaining_s(self, watched: float) -> float:
        vals = [max(0.0, x - watched)
                for x in self.switch_times
                if x >= watched - 1e-12]
        if not vals:
            return max(0.0, self.chunk_dur)
        return sum(vals) / len(vals)

    def expected_start_s(self, video: int, chunk: int) -> float:
        st = self.state
        if video <= st.curr:
            chunk_start = self.manifest.start_for(chunk)
            return max(0.0, chunk_start - st.played_ts[st.curr])

        delay = self.mean_watch_remaining_s(st.wall_ts)
        for _v in range(st.curr + 1, video):
            delay += self.mean_watch_remaining_s(0.0)
        return max(0.0, delay + self.manifest.start_for(chunk))

    def total_buffer_s(self) -> float:
        st = self.state
        end = min(len(st.video_ts), self.download_video_count)
        return sum(self.buffered_s(v) for v in range(st.curr, end))

    @staticmethod
    def dashlet_expected_rebuffer(play_starts: Sequence[float],
                                  reach_prob: float,
                                  finish_s: float) -> float:
        if not play_starts or reach_prob <= 0.0:
            return 0.0
        total = sum(max(0.0, finish_s - start) for start in play_starts)
        return reach_prob * total / float(len(play_starts))

    @staticmethod
    def dashlet_resample(values: Sequence[float], count: int,
                         offset: int = 0) -> List[float]:
        if not values or count <= 0:
            return []
        n = len(values)
        stride = 37 if n % 37 else 39
        return [
            max(0.0, float(values[(offset + i * stride) % n]))
            for i in range(count)
        ]

    def dashlet_start_samples(self, end_video: int) -> Dict[int, List[float]]:
        st = self.state
        count = max(1, min(DASHLET_PMF_SAMPLES, len(self.switch_times)))
        starts: Dict[int, List[float]] = {st.curr: [0.0] * count}

        residual = [
            switch_s - st.wall_ts
            for switch_s in self.switch_times
            if switch_s >= st.wall_ts - 1e-12
        ]
        if not residual:
            residual = [0.0]
        if st.curr + 1 < end_video:
            starts[st.curr + 1] = self.dashlet_resample(residual, count)

        uncond = self.dashlet_resample(self.switch_times, count)
        if not uncond:
            uncond = [self.chunk_dur] * count
        for video in range(st.curr + 2, end_video):
            previous = starts.get(video - 1, [0.0] * count)
            rhs = self.dashlet_resample(
                uncond, count, offset=video - st.curr)
            starts[video] = [
                previous[i % len(previous)] + rhs[i % len(rhs)]
                for i in range(count)
            ]
        return starts

    def dashlet_chunk_play_starts(
            self, video: int, chunk: int,
            start_samples: Dict[int, List[float]]) -> Tuple[List[float], float]:
        st = self.state
        chunk_start_s = self.manifest.start_for(chunk)
        samples = self.switch_times
        if video == st.curr:
            remaining = [
                value for value in samples
                if value >= st.wall_ts - 1e-12
            ]
            if not remaining:
                return [], 0.0
            reached = sum(
                1 for value in remaining
                if value >= chunk_start_s - 1e-12
            )
            reach_prob = float(reached) / float(len(remaining))
            return [max(0.0, chunk_start_s - st.wall_ts)], reach_prob

        if not samples:
            return [], 0.0
        reached = sum(
            1 for value in samples
            if value >= chunk_start_s - 1e-12
        )
        reach_prob = float(reached) / float(len(samples))
        starts = [
            value + chunk_start_s
            for value in start_samples.get(video, [])
        ]
        return starts, reach_prob

    def annotate_dashlet_expert(self, obs: Dict) -> None:
        st = self.state
        candidates = obs.get("candidates", [])
        horizon_s = float(DASHLET_HORIZON_CHUNKS) * self.chunk_dur
        threshold = dashlet_candidate_threshold(obs)
        end_video = min(
            len(st.video_ts),
            self.download_video_count,
            st.curr + DASHLET_HORIZON_CHUNKS,
        )
        start_samples = self.dashlet_start_samples(end_video)
        records: Dict[Tuple[int, int], Dict] = {}

        def record_for(video: int, chunk: int) -> Dict:
            key = (video, chunk)
            if key in records:
                return records[key]
            starts, reach_prob = self.dashlet_chunk_play_starts(
                video, chunk, start_samples)
            penalty_horizon = self.dashlet_expected_rebuffer(
                starts, reach_prob, horizon_s)
            mean_start = (sum(starts) / float(len(starts))
                          if starts and reach_prob > 1e-9 else -1.0)
            current_chunk = max(0, int(st.wall_ts / self.chunk_dur))
            if video <= st.curr:
                distance = max(0, chunk - current_chunk)
            else:
                distance = max(0, video - st.curr + chunk)
            records[key] = {
                "penalty_horizon": penalty_horizon,
                "mean_start": mean_start,
                "distance": float(distance),
                "starts": starts,
                "reach_prob": reach_prob,
            }
            return records[key]

        included: List[Tuple[int, int]] = []
        included_set = set()
        for video in range(st.curr, end_video):
            next_chunk = st.next_chunks[video]
            if next_chunk < 0 or next_chunk >= self.manifest.chunk_count:
                continue
            for chunk in range(next_chunk, self.manifest.chunk_count):
                record = record_for(video, chunk)
                if record["penalty_horizon"] <= threshold:
                    continue
                for predecessor in range(next_chunk, chunk + 1):
                    key = (video, predecessor)
                    if key in included_set:
                        continue
                    if len(included) >= DASHLET_MAX_CANDIDATES:
                        break
                    record_for(video, predecessor)
                    included.append(key)
                    included_set.add(key)
                if len(included) >= DASHLET_MAX_CANDIDATES:
                    break
            if len(included) >= DASHLET_MAX_CANDIDATES:
                break

        candidate_count = len(included)
        slot_s = (horizon_s / float(candidate_count)
                  if candidate_count > 0 else horizon_s)

        def gain_at(record: Dict, slot: int) -> float:
            early = self.dashlet_expected_rebuffer(
                record["starts"], record["reach_prob"], slot * slot_s)
            late = self.dashlet_expected_rebuffer(
                record["starts"], record["reach_prob"],
                (slot + 1) * slot_s)
            return max(0.0, late - early)

        def precedes(lhs_key: Tuple[int, int], lhs_gain: float,
                     rhs_key: Optional[Tuple[int, int]],
                     rhs_gain: float) -> bool:
            if rhs_key is None:
                return True
            eps = 1e-9
            if lhs_gain > rhs_gain + eps:
                return True
            if lhs_gain + eps < rhs_gain:
                return False

            lhs = records[lhs_key]
            rhs = records[rhs_key]
            if lhs["penalty_horizon"] > rhs["penalty_horizon"] + eps:
                return True
            if lhs["penalty_horizon"] + eps < rhs["penalty_horizon"]:
                return False
            if lhs["distance"] < rhs["distance"]:
                return True
            if lhs["distance"] > rhs["distance"]:
                return False
            lhs_mean = lhs["mean_start"]
            rhs_mean = rhs["mean_start"]
            if lhs_mean >= 0.0 and rhs_mean < 0.0:
                return True
            if lhs_mean < 0.0 and rhs_mean >= 0.0:
                return False
            if lhs_mean >= 0.0 and rhs_mean >= 0.0:
                if lhs_mean + eps < rhs_mean:
                    return True
                if lhs_mean > rhs_mean + eps:
                    return False
            return lhs_key < rhs_key

        remaining = set(included)
        full_order: List[Tuple[int, int]] = []
        for slot in range(1, candidate_count + 1):
            best_key: Optional[Tuple[int, int]] = None
            best_gain = -1.0
            for key in remaining:
                record = records[key]
                gain = gain_at(record, slot)
                if precedes(key, gain, best_key, best_gain):
                    best_key = key
                    best_gain = gain
            if best_key is None:
                break
            remaining.remove(best_key)
            full_order.append(best_key)
            records[best_key]["gain"] = best_gain

        candidate_index = {
            (int(cand["video"]), int(cand["chunk"])): idx
            for idx, cand in enumerate(candidates)
        }
        ordered_candidates = [
            candidate_index[key]
            for key in full_order
            if key in candidate_index
        ]
        mpc_queue = [
            {
                "video": video,
                "chunk": chunk,
                "buffer": self.buffered_s(video),
                "last_rep": st.last_reps[video],
                "expected_start": self.expected_start_s(video, chunk),
            }
            for video, chunk in full_order
        ]

        for cand in candidates:
            key = (int(cand["video"]), int(cand["chunk"]))
            record = record_for(*key)
            cand["dashlet_included"] = 1 if key in included_set else 0
            cand["dashlet_gain"] = record.get("gain", 0.0)
            cand["dashlet_penalty_horizon"] = record["penalty_horizon"]
            cand["dashlet_mean_start"] = record["mean_start"]
            cand["dashlet_distance"] = record["distance"]

        obs["dashlet_horizon_s"] = horizon_s
        obs["dashlet_threshold"] = threshold
        obs["dashlet_candidate_count"] = candidate_count
        obs["dashlet_ordered_candidates"] = ordered_candidates
        obs["dashlet_mpc_queue"] = mpc_queue
        obs["dashlet_start_samples"] = start_samples
        obs["frame_rate"] = self.manifest.frame_rate

    def observe(self) -> Dict:
        st = self.state
        cands = []
        bw_mbps = max(0.01, st.bandwidth_mbps)
        end_video = min(len(st.video_ts), self.download_video_count)
        for v in range(st.curr, end_video):
            chunk = st.next_chunks[v]
            if chunk >= self.manifest.chunk_count:
                continue
            start = self.manifest.start_for(chunk)
            watched = st.wall_ts if v == st.curr else 0.0
            p = self.survival_prob(start, watched)
            rep_chunk_mbits = self.candidate_rep_chunk_mbits(chunk)
            chunk_size_mbit = (sum(rep_chunk_mbits) / len(rep_chunk_mbits)
                               if rep_chunk_mbits else 0.0)
            cands.append({
                "idx": len(cands),
                "video": v,
                "chunk": chunk,
                "priority": max(0, v - st.curr),
                "play_prob": p,
                "buffer": self.buffered_s(v),
                "expected_start": self.expected_start_s(v, chunk),
                "last_rep": st.last_reps[v],
                "aoi": max(0, v - st.curr),
                "chunk_size_mbit": chunk_size_mbit,
                "download_time": chunk_size_mbit / bw_mbps,
                "rep_chunk_mbits": rep_chunk_mbits,
            })
        obs = {
            "curr": st.curr,
            "duration": self.chunk_dur,
            "bandwidth_mbps": st.bandwidth_mbps,
            "latency_s": self.current_latency_s(),
            "packet_loss": 0.0,
            "curr_buffer": self.buffered_s(st.curr),
            "total_buffer": self.total_buffer_s(),
            "buffer_max": self.chunk_dur * max(1.0, float(len(cands))),
            "min_play_prob": 0.1,
            "queue_size": len(cands),
            "candidates": cands,
            "rates_kbps": self.rates,
        }
        self.annotate_dashlet_expert(obs)
        return obs

    def xplayer_video_metrics(self) -> List[Dict[str, float]]:
        st = self.state
        limit = min(XPLAYER_PLAY_VIDEO_COUNT, len(st.video_ts))
        out: List[Dict[str, float]] = []
        for video in range(limit):
            played = max(0.0, st.played_ts[video])
            recv = max(0.0, st.video_ts[video])
            consume_bits = max(0.0, st.consume_bits[video])
            recv_bits = max(0.0, st.recv_bits[video])
            bitrate_sum = st.bitrate_sum[video]
            avg_bitrate = bitrate_sum / played if played > 1e-9 else 0.0
            rebuf = st.rebuf_s[video]
            ttff = st.ttff_s[video]
            switch = st.switch_score[video]
            quality = bitrate_sum / XQC_NORM_DURATION
            qoe = (quality
                   - self.rebuffer_weight * rebuf
                   - self.startup_weight * ttff
                   - self.smooth_weight * switch)
            waste_rate = (1.0 - consume_bits / recv_bits
                          if recv_bits > 1e-9 else 0.0)
            waste_rate = max(0.0, min(1.0, waste_rate))
            out.append({
                "qoe": qoe,
                "quality": quality,
                "avg_bitrate": avg_bitrate,
                "rebuffer": rebuf,
                "ttff": ttff,
                "switch": switch,
                "waste_rate": waste_rate,
                "played_s": played,
                "recv_s": recv,
                "consume_bits": consume_bits,
                "recv_bits": recv_bits,
            })
        return out

    def xplayer_summary_metrics(self) -> Dict[str, float]:
        details = self.xplayer_video_metrics()
        if not details:
            return {
                "qoe": 0.0,
                "quality": 0.0,
                "avg_bitrate": 0.0,
                "rebuffer": 0.0,
                "ttff": 0.0,
                "smooth": 0.0,
                "waste_rate": 0.0,
                "played_s": 0.0,
                "recv_s": 0.0,
                "consume_mbit": 0.0,
                "recv_mbit": 0.0,
            }

        n = float(len(details))
        consume_bits = sum(x["consume_bits"] for x in details)
        recv_bits = sum(x["recv_bits"] for x in details)
        waste_rate = (1.0 - consume_bits / recv_bits
                      if recv_bits > 1e-9 else 0.0)
        waste_rate = max(0.0, min(1.0, waste_rate))
        return {
            "qoe": sum(x["qoe"] for x in details) / n,
            "quality": sum(x["quality"] for x in details) / n,
            "avg_bitrate": sum(x["avg_bitrate"] for x in details) / n,
            "rebuffer": sum(x["rebuffer"] for x in details) / n,
            "ttff": sum(x["ttff"] for x in details) / n,
            "smooth": sum(x["switch"] for x in details) / n,
            "waste_rate": waste_rate,
            "played_s": sum(x["played_s"] for x in details),
            "recv_s": sum(x["recv_s"] for x in details),
            "consume_mbit": consume_bits / 1e6,
            "recv_mbit": recv_bits / 1e6,
        }

    def paper_reward_metrics(self) -> Dict[str, float]:
        """Return the scale-compatible cumulative Gamora objective terms."""
        st = self.state
        limit = min(XPLAYER_PLAY_VIDEO_COUNT, len(st.rebuf_s))
        rebuffer_s = sum(st.rebuf_s[:limit])
        startup_s = sum(st.ttff_s[:limit])
        rebuffer_penalty = self.rebuffer_weight * rebuffer_s
        startup_penalty = self.startup_weight * startup_s
        qoe = st.quality_score - rebuffer_penalty - startup_penalty
        normalized_qoe = qoe / self.reward_qoe_scale
        wasted_bits = max(
            0.0, st.closed_recv_bits - st.closed_consume_bits)
        waste_rate = (
            wasted_bits / st.closed_recv_bits
            if st.closed_recv_bits > 1e-9 else 0.0
        )
        waste_rate = max(0.0, min(1.0, waste_rate))
        waste_penalty = self.waste_weight * waste_rate
        return {
            "quality": st.quality_score,
            "rebuffer_s": rebuffer_s,
            "startup_s": startup_s,
            "rebuffer_penalty": rebuffer_penalty,
            "startup_penalty": startup_penalty,
            "qoe": qoe,
            "normalized_qoe": normalized_qoe,
            "wastage": wasted_bits / 1e6,
            "waste_rate": waste_rate,
            "waste_penalty": waste_penalty,
            "score": normalized_qoe - waste_penalty,
        }

    def reward_score(self) -> float:
        return self.paper_reward_metrics()["score"]

    def episode_metrics(self, episode_return: float, action_count: int) -> Dict[str, float]:
        metrics = self.xplayer_summary_metrics()
        reward_metrics = self.paper_reward_metrics()
        return {
            "episode_return": float(episode_return),
            "reward_score": float(reward_metrics["score"]),
            "qoe": float(metrics["qoe"]),
            "quality": float(metrics["quality"]),
            "avg_bitrate": float(metrics["avg_bitrate"]),
            "reward_qoe": float(reward_metrics["qoe"]),
            "reward_normalized_qoe": float(
                reward_metrics["normalized_qoe"]),
            "reward_quality": float(reward_metrics["quality"]),
            "reward_rebuffer_penalty": float(
                reward_metrics["rebuffer_penalty"]),
            "reward_startup_penalty": float(
                reward_metrics["startup_penalty"]),
            "rebuffer": float(metrics["rebuffer"]),
            "ttff": float(metrics["ttff"]),
            "smooth": float(metrics["smooth"]),
            "waste": float(reward_metrics["wastage"]),
            "waste_rate": float(metrics["waste_rate"]),
            "reward_waste_rate": float(reward_metrics["waste_rate"]),
            "waste_penalty": float(reward_metrics["waste_penalty"]),
            "played_s": float(metrics["played_s"]),
            "recv_s": float(metrics["recv_s"]),
            "consume_mbit": float(metrics["consume_mbit"]),
            "recv_mbit": float(metrics["recv_mbit"]),
            "finished_videos": float(min(self.state.curr, XPLAYER_PLAY_VIDEO_COUNT)),
            "actions": float(action_count),
            "chunk_duration_s": float(self.chunk_dur),
        }

    def set_chunk_arrival(self, video: int, chunk: int, delivered_s: float) -> None:
        st = self.state
        if video < 0 or video >= len(st.video_ts):
            return
        chunk_start = self.manifest.start_for(chunk)
        chunk_duration = self.manifest.duration_for(chunk)
        playable_end = chunk_start + max(
            0.0, min(chunk_duration, delivered_s))
        if playable_end > st.video_ts[video]:
            st.video_ts[video] = playable_end

    def add_quality_for_playback(self, video: int, seconds: float) -> None:
        st = self.state
        rem = max(0.0, seconds)
        while rem > 1e-12:
            chunk = int(st.played_ts[video] / self.chunk_dur)
            if chunk >= self.manifest.chunk_count:
                break
            chunk_duration = self.manifest.duration_for(chunk)
            seg_end = min(self.manifest.start_for(chunk) + chunk_duration,
                          st.played_ts[video] + rem)
            seg = max(0.0, seg_end - st.played_ts[video])
            if seg <= 1e-12:
                break
            rep = st.chunk_reps[video][chunk]
            if rep >= 0:
                if chunk not in st.played_chunks[video]:
                    last = st.last_played_rep[video]
                    if last >= 0:
                        switch = abs(
                            self.manifest.rate_mbps(rep)
                            - self.manifest.rate_mbps(last))
                        st.switch_score[video] += switch
                        st.smooth_score += switch
                    st.played_chunks[video].add(chunk)
                    st.last_played_rep[video] = rep
                br_sum = self.manifest.rate_mbps(rep) * seg
                st.bitrate_sum[video] += br_sum
                st.quality_score += br_sum / XQC_NORM_DURATION
                chunk_bits = self.manifest.bits_for(rep, chunk)
                st.consume_bits[video] += (
                    chunk_bits * seg / max(chunk_duration, 1e-9))
            st.played_ts[video] += seg
            rem -= seg

    def add_waste_for_video(self, video: int) -> None:
        st = self.state
        if video < 0 or video >= len(st.video_ts) or st.waste_closed[video]:
            return

        if video < XPLAYER_PLAY_VIDEO_COUNT:
            st.closed_recv_bits += max(0.0, st.recv_bits[video])
            st.closed_consume_bits += max(0.0, st.consume_bits[video])
        st.waste_closed[video] = True

    def switch_to_next_video(self) -> None:
        old = self.state.curr
        self.add_waste_for_video(old)
        self.state.curr += 1
        self.state.wall_ts = 0.0

    def advance_playback(self, interval_s: float) -> None:
        st = self.state
        remaining = max(0.0, interval_s)
        while remaining > 1e-12 and st.curr < XPLAYER_PLAY_VIDEO_COUNT:
            curr = st.curr
            time_to_switch = max(0.0, st.switches[curr] - st.wall_ts)
            dt = min(remaining, time_to_switch)
            if dt > 1e-12:
                available = self.buffered_s(curr)
                if available > 1e-12:
                    play_dt = min(dt, available)
                    self.add_quality_for_playback(curr, play_dt)
                    if play_dt < dt:
                        stall = dt - play_dt
                        st.rebuf_s[curr] += stall
                        if st.played_ts[curr] <= 1e-12:
                            st.ttff_s[curr] += stall
                else:
                    st.rebuf_s[curr] += dt
                    if st.played_ts[curr] <= 1e-12:
                        st.ttff_s[curr] += dt
                st.wall_ts += dt
                remaining -= dt

            if st.wall_ts >= st.switches[curr] - 1e-12:
                self.switch_to_next_video()
                continue
            break

    def finish_session_playback(self) -> None:
        """Consume the first ten videos after all downloadable work is done."""
        st = self.state
        if st.curr >= XPLAYER_PLAY_VIDEO_COUNT:
            return

        remaining = max(0.0, st.switches[st.curr] - st.wall_ts)
        for video in range(st.curr + 1, XPLAYER_PLAY_VIDEO_COUNT):
            remaining += max(0.0, st.switches[video])
        self.advance_playback(remaining)

    def simulate_download_and_playback(self,
                                       video: int,
                                       chunk: int,
                                       bits: float) -> Tuple[bool, float, float]:
        st = self.state
        elapsed = 0.0
        sent_bits = 0.0
        arrived_bits = 0.0
        arrivals: List[Tuple[float, float]] = []
        canceled = False
        bits = max(1.0, float(bits))

        def advance_playback(interval_s: float) -> bool:
            self.advance_playback(interval_s)
            return video < st.curr

        while arrived_bits < bits - 1e-6 and st.curr < XPLAYER_PLAY_VIDEO_COUNT:
            dt = SIM_DT
            curr = st.curr
            time_to_switch = st.switches[curr] - st.wall_ts
            if time_to_switch > 0.0:
                dt = min(dt, time_to_switch)

            step_start_net = st.net_time_s
            remaining_bits = bits - sent_bits
            if remaining_bits > 1e-6:
                caps: List[Tuple[int, float]] = []
                total_cap = 0.0
                for path_idx in range(len(self.active_traces)):
                    bw = self.path_bw_mbps(path_idx, step_start_net)
                    cap = max(0.0, bw) * 1e6 * dt
                    if cap > 0.0:
                        caps.append((path_idx, cap))
                        total_cap += cap
                if total_cap > 0.0:
                    scale = min(1.0, remaining_bits / total_cap)
                    for path_idx, cap in caps:
                        send_bits = cap * scale
                        if send_bits <= 0.0:
                            continue
                        rtt_s = self.path_rtt_s(path_idx, step_start_net)
                        heapq.heappush(arrivals,
                                       (elapsed + dt + rtt_s, send_bits))
                        sent_bits += send_bits

            st.net_time_s += dt
            step_start = elapsed
            step_end = elapsed + dt

            completion_ts: Optional[float] = None
            while arrivals and arrivals[0][0] <= step_end + 1e-12:
                arrival_ts, arrival_bits = heapq.heappop(arrivals)
                accepted_bits = min(arrival_bits, bits - arrived_bits)
                if accepted_bits <= 0.0:
                    continue
                arrived_bits += accepted_bits
                st.recv_bits[video] += accepted_bits
                if arrived_bits >= bits - 1e-6:
                    completion_ts = arrival_ts
                    break

            play_cursor = step_start
            if completion_ts is not None:
                completion_ts = max(play_cursor, min(step_end, completion_ts))
                if advance_playback(completion_ts - play_cursor):
                    canceled = True
                else:
                    play_cursor = completion_ts
                    self.set_chunk_arrival(
                        video, chunk, self.manifest.duration_for(chunk))

            if not canceled and advance_playback(step_end - play_cursor):
                canceled = True

            elapsed = step_end
            if canceled:
                break

        if arrived_bits < bits - 1e-6:
            canceled = True
        measured_mbps = arrived_bits / max(elapsed, 1e-6) / 1e6
        return canceled, elapsed, measured_mbps

    def step(self, cand_idx: int, rep: int) -> Tuple[Dict, float, bool]:
        obs = self.observe()
        cands = obs["candidates"]
        if not cands:
            before = self.reward_score()
            self.finish_session_playback()
            reward = self.reward_score() - before
            return self.observe(), reward, True

        before = self.reward_score()
        cand_idx = max(0, min(cand_idx, len(cands) - 1))
        rep = max(0, min(rep, len(self.rates) - 1))
        cand = cands[cand_idx]
        v = int(cand["video"])
        chunk = int(cand["chunk"])
        bits = self.manifest.bits_for(rep, chunk)

        self.state.chunk_reps[v][chunk] = rep
        canceled, _elapsed, measured_mbps = self.simulate_download_and_playback(
            v, chunk, bits)
        self.last_transition_s = max(0.0, _elapsed)
        if not canceled:
            self.set_chunk_arrival(
                v, chunk, self.manifest.duration_for(chunk))
            if self.state.next_chunks[v] == chunk:
                self.state.next_chunks[v] += 1
            self.state.last_reps[v] = rep
        if measured_mbps > 0.0 and math.isfinite(measured_mbps):
            self.state.recent_tp.append(measured_mbps)
            if len(self.state.recent_tp) > TP_WIN_LEN:
                self.state.recent_tp = self.state.recent_tp[-TP_WIN_LEN:]
            self.state.bandwidth_mbps = harmonic_mean(self.state.recent_tp)
        self.state.network_mbps = max(0.01, self.current_total_bw_mbps())
        self.steps += 1
        horizon_done = self.horizon > 0 and self.steps >= self.horizon
        next_obs = self.observe()
        if (not horizon_done
                and self.state.curr < XPLAYER_PLAY_VIDEO_COUNT
                and not next_obs["candidates"]):
            self.finish_session_playback()
            next_obs = self.observe()

        reward = self.reward_score() - before
        done = horizon_done or self.state.curr >= XPLAYER_PLAY_VIDEO_COUNT
        return next_obs, reward, done


def make_actor_critic(max_rates: int,
                      hidden: int = 64,
                      candidate_feature_dim: int = CANDIDATE_FEATURE_DIM,
                      global_feature_dim: int = GLOBAL_FEATURE_DIM):
    return build_policy_net(
        max_rates=max_rates,
        hidden=hidden,
        candidate_feature_dim=candidate_feature_dim,
        global_feature_dim=global_feature_dim,
        include_value=True,
        arch=GAMORA_POLICY_ARCH,
    )


def pad_action_distribution(probs: Sequence[float],
                            action_dim: int) -> List[float]:
    """Project a dynamic candidate distribution into a fixed slot space."""
    action_dim = max(0, int(action_dim))
    if len(probs) > action_dim:
        raise ValueError(
            f"policy action dimension {len(probs)} exceeds {action_dim}")
    out = [0.0] * action_dim
    for idx, value in enumerate(probs):
        prob = float(value)
        out[idx] = prob if math.isfinite(prob) and prob > 0.0 else 0.0
    return out


def smoothness_history_target(history: Sequence[Sequence[float]],
                              action_dim: int,
                              max_history: int,
                              decay: float = GAMORA_SMOOTHNESS_DECAY
                              ) -> Optional[List[float]]:
    """Build paper Eq. (12): phi(t,k) = sum_i 2^-i pi(s_{t-i})."""
    max_history = max(0, int(max_history))
    action_dim = max(0, int(action_dim))
    if max_history == 0 or action_dim == 0 or not history:
        return None
    if not (0.0 < decay < 1.0):
        raise ValueError("smoothness decay must be in (0, 1)")

    target = [0.0] * action_dim
    recent = history[-max_history:]
    for offset, probs in enumerate(reversed(recent), start=1):
        padded = pad_action_distribution(probs, action_dim)
        weight = decay ** offset
        for idx, prob in enumerate(padded):
            target[idx] += weight * prob
    return target


def collect_rollout_batch(worker_args) -> Dict[str, List[Dict]]:
    (state_dict, manifests, traces, switches, window, horizon,
     scenario_seed, action_seed, manifest_schedule, gamma, gae_lambda, max_rates,
     rebuffer_weight, startup_weight, smooth_weight, waste_weight,
     candidate_feature_dim, global_feature_dim, expert_proportion,
     smoothness_history) = worker_args

    import torch

    torch.set_num_threads(1)
    random.seed(action_seed)
    torch.manual_seed(action_seed)
    net = make_actor_critic(
        max_rates, candidate_feature_dim=candidate_feature_dim,
        global_feature_dim=global_feature_dim)
    net.load_state_dict(state_dict)
    net.eval()
    scenario_rng = random.Random(scenario_seed)

    samples: List[Dict] = []
    episode_metrics: List[Dict] = []
    with torch.no_grad():
        for manifest_idx in manifest_schedule:
            manifest = manifests[int(manifest_idx)]
            env = GamoraEnv(
                manifest, traces, switches, window, horizon,
                scenario_rng.randrange(1 << 63),
                rebuffer_weight, startup_weight, smooth_weight, waste_weight,
            )
            obs = env.reset()
            done = False
            episode = []
            episode_return = 0.0
            policy_history: List[List[float]] = []
            smooth_action_dim = env.download_video_count * max_rates
            while not done:
                cands = obs["candidates"]
                if not cands:
                    break
                cand_features = [
                    [candidate_features(
                        obs, c, candidate_feature_dim, rep=rep)
                     for rep in range(max_rates)]
                    for c in cands
                ]
                glob_features = global_features(obs, global_feature_dim)
                cand_x = torch.tensor(cand_features, dtype=torch.float32)
                glob_x = torch.tensor([glob_features], dtype=torch.float32)
                pair_logits, value = net(cand_x, glob_x)
                action_logits = pair_logits.reshape(-1)
                action_dist = torch.distributions.Categorical(
                    logits=action_logits)
                behavior_probs = action_dist.probs.detach().cpu().tolist()
                smooth_target = smoothness_history_target(
                    policy_history,
                    smooth_action_dim,
                    smoothness_history,
                )
                if smoothness_history > 0:
                    policy_history.append(pad_action_distribution(
                        behavior_probs, smooth_action_dim))
                    if len(policy_history) > smoothness_history:
                        policy_history = policy_history[-smoothness_history:]
                sampled_action = int(action_dist.sample().item())
                expert = adjust_decision(obs, expert_decision(obs))
                expert_action = (
                    int(expert.candidate) * max_rates + int(expert.rep))
                use_expert = random.random() < expert_proportion
                if use_expert:
                    raw_action = expert_action
                    source = "expert"
                else:
                    raw_action = sampled_action
                    source = "ppo"
                raw_action = max(
                    0, min(raw_action, len(cands) * max_rates - 1))
                raw_action_idx = raw_action // max_rates
                raw_rep_idx = raw_action % max_rates
                decision = adjust_decision(obs, GamoraDecision(
                    raw_action_idx,
                    raw_rep_idx,
                    source,
                    raw_candidate=raw_action_idx,
                    raw_rep=raw_rep_idx,
                ))
                action_idx = int(decision.candidate)
                rep_idx = int(decision.rep)
                final_action = action_idx * max_rates + rep_idx
                old_logp = action_dist.log_prob(torch.tensor(
                    final_action, dtype=torch.long))
                chosen = cands[action_idx]

                next_obs, reward, done = env.step(action_idx, rep_idx)
                episode_return += float(reward)
                episode.append({
                    "cand_features": cand_features,
                    "global_features": glob_features,
                    "action": final_action,
                    "old_logp": float(old_logp.item()),
                    "value": float(value[0].item()),
                    "reward": float(reward),
                    "expert_action": expert_action,
                    "smoothness_target": smooth_target,
                    "smoothness_valid": (
                        1.0 if smooth_target is not None else 0.0),
                    "raw_candidate": raw_action_idx,
                    "raw_rep": raw_rep_idx,
                    "is_expert": 1.0 if use_expert else 0.0,
                    "adjusted": 1.0 if decision.adjusted else 0.0,
                    "adjust_reason": decision.reason,
                    "chosen_video_gap": (
                        int(chosen.get("video", obs["curr"])) - int(obs["curr"])),
                    "chosen_chunk": int(chosen.get("chunk", 0)),
                    "chosen_play_prob": float(chosen.get("play_prob", 1.0)),
                    "chosen_buffer": float(chosen.get("buffer", 0.0)),
                    "chosen_rep": rep_idx,
                    "bandwidth_mbps": float(obs.get("bandwidth_mbps", 0.0)),
                    "transition_s": float(env.last_transition_s),
                })
                obs = next_obs

            episode_metrics.append(env.episode_metrics(
                episode_return, len(episode)))

            episode_weight = 1.0 / float(max(1, len(episode)))
            for item in episode:
                item["episode_weight"] = episode_weight

            gae = 0.0
            next_value = 0.0
            for item in reversed(episode):
                transition_units = max(
                    0.0, item["transition_s"] / max(env.chunk_dur, 1e-9))
                discount = gamma ** transition_units
                delta = (item["reward"] + discount * next_value
                         - item["value"])
                gae = delta + discount * gae_lambda * gae
                item["advantage"] = gae
                item["return"] = gae + item["value"]
                next_value = item["value"]
            samples.extend(episode)

    return {"samples": samples, "episodes": episode_metrics}


def evaluate_policy_batch(worker_args) -> Dict[str, List[Dict]]:
    (state_dict, manifests, traces, switches, window, horizon,
     scenario_seed, manifest_schedule, max_rates,
     rebuffer_weight, startup_weight, smooth_weight, waste_weight,
     candidate_feature_dim, global_feature_dim) = worker_args

    import torch

    torch.set_num_threads(1)
    net = make_actor_critic(
        max_rates, candidate_feature_dim=candidate_feature_dim,
        global_feature_dim=global_feature_dim)
    net.load_state_dict(state_dict)
    net.eval()
    scenario_rng = random.Random(scenario_seed)

    episode_metrics: List[Dict] = []
    with torch.no_grad():
        for manifest_idx in manifest_schedule:
            manifest = manifests[int(manifest_idx)]
            env = GamoraEnv(
                manifest, traces, switches, window, horizon,
                scenario_rng.randrange(1 << 63),
                rebuffer_weight, startup_weight, smooth_weight, waste_weight,
            )
            obs = env.reset()
            done = False
            episode_return = 0.0
            action_count = 0
            while not done:
                cands = obs["candidates"]
                if not cands:
                    break
                cand_features = [
                    [candidate_features(
                        obs, cand, candidate_feature_dim, rep=rep)
                     for rep in range(max_rates)]
                    for cand in cands
                ]
                glob_features = global_features(obs, global_feature_dim)
                cand_x = torch.tensor(cand_features, dtype=torch.float32)
                glob_x = torch.tensor([glob_features], dtype=torch.float32)
                pair_logits, _value = net(cand_x, glob_x)
                raw_action = int(torch.argmax(
                    pair_logits.reshape(-1)).item())
                raw_action_idx = raw_action // max_rates
                raw_rep_idx = raw_action % max_rates
                decision = adjust_decision(obs, GamoraDecision(
                    raw_action_idx,
                    raw_rep_idx,
                    "ppo-validation",
                    raw_candidate=raw_action_idx,
                    raw_rep=raw_rep_idx,
                ))
                obs, reward, done = env.step(
                    int(decision.candidate), int(decision.rep))
                episode_return += float(reward)
                action_count += 1

            episode_metrics.append(env.episode_metrics(
                episode_return, action_count))

    return {"episodes": episode_metrics}


def split_episodes(total: int, workers: int) -> List[int]:
    workers = max(1, min(workers, total))
    base = total // workers
    rem = total % workers
    return [base + (1 if i < rem else 0) for i in range(workers)]


def balanced_manifest_schedule(total: int,
                               manifest_count: int,
                               start_index: int,
                               seed: int) -> List[int]:
    if total <= 0 or manifest_count <= 0:
        return []
    schedule = [
        (start_index + offset) % manifest_count
        for offset in range(total)
    ]
    random.Random(seed).shuffle(schedule)
    return schedule


def split_manifest_schedule(schedule: Sequence[int],
                            sizes: Sequence[int]) -> List[List[int]]:
    chunks: List[List[int]] = []
    offset = 0
    for size in sizes:
        size = max(0, int(size))
        chunks.append(list(schedule[offset:offset + size]))
        offset += size
    if offset != len(schedule):
        raise ValueError("manifest schedule split does not consume all episodes")
    return chunks


def training_worker_seeds(base_seed: int,
                          batch_idx: int,
                          worker_idx: int) -> Tuple[int, int]:
    scenario_seed = (
        base_seed
        + batch_idx * BATCH_SEED_STRIDE
        + worker_idx * WORKER_SEED_STRIDE
    )
    action_seed = scenario_seed + ACTION_SEED_OFFSET
    return scenario_seed, action_seed


def validation_worker_seed(base_seed: int, worker_idx: int) -> int:
    return base_seed + worker_idx * WORKER_SEED_STRIDE


def normalize_advantages(samples: List[Dict]) -> None:
    if not samples:
        return
    import torch

    adv_t = torch.tensor([s["advantage"] for s in samples],
                         dtype=torch.float32)
    weights = torch.tensor(
        [s.get("episode_weight", 1.0) for s in samples],
        dtype=torch.float32)
    if adv_t.numel() > 1:
        weight_sum = weights.sum().clamp_min(1e-9)
        mean = (adv_t * weights).sum() / weight_sum
        var = ((adv_t - mean).square() * weights).sum() / weight_sum
        adv_t = (adv_t - mean) / (var.sqrt() + 1e-6)
    for i, s in enumerate(samples):
        s["advantage_norm"] = float(adv_t[i])


def mean_value(items: Sequence[Dict], key: str) -> float:
    vals = [float(x.get(key, 0.0)) for x in items]
    return sum(vals) / len(vals) if vals else 0.0


def pct_value(items: Sequence[Dict], pred) -> float:
    if not items:
        return 0.0
    return 100.0 * sum(1 for x in items if pred(x)) / len(items)


def summarize_batch(samples: List[Dict],
                    episodes: List[Dict],
                    loss_val: float,
                    step_reward: float,
                    rollout_sec: float,
                    update_sec: float,
                    batch_idx: int,
                    total_batches: int,
                    done_episodes: int,
                    total_episodes: int) -> Dict[str, float]:
    out: Dict[str, float] = {
        "batch": float(batch_idx),
        "total_batches": float(total_batches),
        "episodes_done": float(done_episodes),
        "episodes_total": float(total_episodes),
        "loss": float(loss_val),
        "step_reward": float(step_reward),
        "rollout_s": float(rollout_sec),
        "update_s": float(update_sec),
        "sample_count": float(len(samples)),
        "episode_count": float(len(episodes)),
    }

    for key in (
        "episode_return", "reward_score", "qoe", "quality", "avg_bitrate",
        "reward_qoe", "reward_normalized_qoe", "reward_quality",
        "reward_rebuffer_penalty", "reward_startup_penalty",
        "rebuffer", "ttff", "smooth", "waste", "waste_rate",
        "reward_waste_rate", "waste_penalty",
        "played_s", "recv_s", "consume_mbit", "recv_mbit",
        "finished_videos", "actions", "chunk_duration_s",
    ):
        out[key] = mean_value(episodes, key)

    out["chosen_gap"] = mean_value(samples, "chosen_video_gap")
    out["chosen_chunk"] = mean_value(samples, "chosen_chunk")
    out["chosen_play_prob"] = mean_value(samples, "chosen_play_prob")
    out["chosen_buffer"] = mean_value(samples, "chosen_buffer")
    out["chosen_rep"] = mean_value(samples, "chosen_rep")
    out["bandwidth_mbps"] = mean_value(samples, "bandwidth_mbps")
    out["current_action_pct"] = pct_value(
        samples, lambda x: int(x.get("chosen_video_gap", 0)) == 0)
    out["future_action_pct"] = pct_value(
        samples, lambda x: int(x.get("chosen_video_gap", 0)) > 0)
    out["low_prob_action_pct"] = pct_value(
        samples, lambda x: float(x.get("chosen_play_prob", 1.0)) < 0.2)
    out["expert_action_pct"] = pct_value(
        samples, lambda x: float(x.get("is_expert", 0.0)) > 0.5)
    out["adjusted_action_pct"] = pct_value(
        samples, lambda x: float(x.get("adjusted", 0.0)) > 0.5)
    out["current_guard_pct"] = pct_value(
        samples, lambda x: x.get("adjust_reason") == "current-buffer")
    out["future_filtered_pct"] = pct_value(
        samples,
        lambda x: x.get("adjust_reason") in (
            "abm-best", "low-prob", "budget"))
    return out


def add_validation_metrics(summary: Dict[str, float],
                           episodes: List[Dict],
                           elapsed_s: float) -> None:
    summary["validation_s"] = float(elapsed_s)
    summary["validation_episode_count"] = float(len(episodes))
    for key in (
        "episode_return", "reward_score", "qoe", "quality", "avg_bitrate",
        "reward_qoe", "reward_normalized_qoe",
        "rebuffer", "ttff", "smooth", "waste", "waste_rate",
        "reward_waste_rate", "waste_penalty", "actions",
        "chunk_duration_s",
    ):
        summary[f"validation_{key}"] = mean_value(episodes, key)


def default_metrics_csv_path(output_path: str) -> str:
    out = output_path if os.path.isabs(output_path) else os.path.join(script_dir(), output_path)
    return out + ".metrics.csv"


def write_metrics_row(writer, fh, row: Dict[str, float]) -> None:
    writer.writerow({
        k: (int(row.get(k, 0.0)) if k in METRIC_INT_FIELDS
            else f"{float(row.get(k, 0.0)):.6f}")
        for k in METRIC_FIELDS
    })
    fh.flush()


def convergence_status(history: Sequence[float],
                       window: int,
                       min_batches: int,
                       min_delta: float,
                       rel_delta: float,
                       patience: int,
                       stale_count: int) -> Tuple[int, float, float, bool]:
    if len(history) < max(min_batches, 2 * window) or window <= 0:
        return 0, 0.0, 0.0, False

    prev_vals = history[-2 * window:-window]
    curr_vals = history[-window:]
    prev = sum(prev_vals) / len(prev_vals)
    curr = sum(curr_vals) / len(curr_vals)
    improvement = curr - prev
    rel = improvement / max(1.0, abs(prev))
    if improvement < min_delta and rel < rel_delta:
        stale_count += 1
    else:
        stale_count = 0
    return stale_count, improvement, rel, stale_count >= patience


def ppo_update(net,
               opt,
               samples: List[Dict],
               ppo_epochs: int,
               clip: float,
               imitation_weight: float,
               minibatch_size: int,
               target_kl: float,
               max_grad_norm: float,
               smoothness_weight: float = 0.0) -> Dict[str, float]:
    import torch
    import torch.nn.functional as F

    empty = {
        "loss": 0.0,
        "imitation_loss": 0.0,
        "ail_smoothness_loss": 0.0,
        "smoothness_coverage_pct": 0.0,
        "approx_kl": 0.0,
        "clip_fraction": 0.0,
        "grad_norm": 0.0,
        "ppo_epochs_run": 0.0,
        "ppo_eligible_pct": 0.0,
    }
    if not samples:
        return empty

    groups = defaultdict(list)
    for s in samples:
        groups[len(s["cand_features"])].append(s)

    eligible_samples = sum(
        1 for s in samples
        if float(s.get("is_expert", 0.0)) <= 0.5
        and float(s.get("adjusted", 0.0)) <= 0.5
    )
    loss_sum = 0.0
    imitation_sum = 0.0
    smoothness_sum = 0.0
    update_count = 0
    epochs_run = 0
    final_epoch_kl = 0.0
    final_epoch_clip_fraction = 0.0
    max_observed_grad_norm = 0.0
    target_kl = max(0.0, float(target_kl))
    max_grad_norm = max(0.0, float(max_grad_norm))
    smoothness_weight = max(0.0, float(smoothness_weight))
    smoothness_samples = sum(
        1 for s in samples if float(s.get("smoothness_valid", 0.0)) > 0.5)

    for epoch in range(max(0, ppo_epochs)):
        epoch_kl_sum = 0.0
        epoch_clip_sum = 0.0
        epoch_policy_weight = 0.0
        for group_samples in groups.values():
            random.shuffle(group_samples)
            step = max(1, minibatch_size)
            for start in range(0, len(group_samples), step):
                batch = group_samples[start:start + step]
                if not batch:
                    continue

                cand_x = torch.tensor(
                    [s["cand_features"] for s in batch],
                    dtype=torch.float32,
                )
                glob_x = torch.tensor(
                    [s["global_features"] for s in batch],
                    dtype=torch.float32,
                )
                actions = torch.tensor(
                    [s["action"] for s in batch], dtype=torch.long)
                old_logps = torch.tensor(
                    [s["old_logp"] for s in batch], dtype=torch.float32)
                adv = torch.tensor(
                    [s["advantage_norm"] for s in batch], dtype=torch.float32)
                returns = torch.tensor(
                    [s["return"] for s in batch], dtype=torch.float32)
                is_expert = torch.tensor(
                    [s.get("is_expert", 0.0) for s in batch],
                    dtype=torch.float32)
                adjusted = torch.tensor(
                    [s.get("adjusted", 0.0) for s in batch],
                    dtype=torch.float32)
                sample_weights = torch.tensor(
                    [s.get("episode_weight", 1.0) for s in batch],
                    dtype=torch.float32)
                expert_actions = torch.tensor(
                    [s["expert_action"] for s in batch], dtype=torch.long)

                pair_logits, values = net(cand_x, glob_x)
                bsz = pair_logits.shape[0]
                action_logits = pair_logits.reshape(bsz, -1)

                action_dist = torch.distributions.Categorical(
                    logits=action_logits)
                new_logps = action_dist.log_prob(actions)
                log_ratio = new_logps - old_logps
                ratio = torch.exp(torch.clamp(log_ratio, -20.0, 20.0))
                clipped = torch.clamp(ratio, 1.0 - clip, 1.0 + clip) * adv
                policy_obj = torch.min(ratio * adv, clipped)
                # adjust_decision is many-to-one. Its transformed behavior
                # probability is not the log-probability of the final action,
                # so projected samples cannot form a valid PPO ratio.
                policy_mask = (
                    (1.0 - is_expert) * (1.0 - adjusted) * sample_weights
                )
                policy_count = policy_mask.sum()
                if policy_count.item() > 0.0:
                    policy_loss = -(
                        policy_obj * policy_mask).sum() / policy_count
                    approx_kl = (
                        ((ratio - 1.0) - log_ratio) * policy_mask
                    ).sum()
                    clip_count = (
                        ((ratio - 1.0).abs() > clip).to(torch.float32)
                        * policy_mask
                    ).sum()
                    epoch_kl_sum += float(approx_kl.detach().item())
                    epoch_clip_sum += float(clip_count.detach().item())
                    epoch_policy_weight += float(policy_count.detach().item())
                else:
                    policy_loss = new_logps.sum() * 0.0
                weight_sum = sample_weights.sum().clamp_min(1e-9)
                value_loss = (
                    (values - returns).square() * sample_weights
                ).sum() / weight_sum
                entropy_loss = -(
                    action_dist.entropy() * sample_weights
                ).sum() / weight_sum * 0.01
                imitation = (
                    F.cross_entropy(action_logits, expert_actions,
                                    reduction="none")
                    * sample_weights
                ).sum() / weight_sum
                smooth_targets = [
                    s.get("smoothness_target") for s in batch
                ]
                smooth_action_dim = max(
                    action_logits.shape[1],
                    max(
                        (len(target) for target in smooth_targets
                         if target is not None),
                        default=0,
                    ),
                )
                current_probs = action_dist.probs
                if current_probs.shape[1] < smooth_action_dim:
                    current_probs = F.pad(
                        current_probs,
                        (0, smooth_action_dim - current_probs.shape[1]),
                    )
                target_rows = [
                    (
                        list(target)
                        + [0.0] * (smooth_action_dim - len(target))
                        if target is not None
                        else [0.0] * smooth_action_dim
                    )
                    for target in smooth_targets
                ]
                target_probs = action_logits.new_tensor(target_rows)
                smooth_valid = action_logits.new_tensor(
                    [s.get("smoothness_valid", 0.0) for s in batch],
                )
                smooth_mask = smooth_valid * sample_weights
                smooth_count = smooth_mask.sum()
                if smooth_count.item() > 0.0:
                    smoothness = (
                        torch.linalg.vector_norm(
                            current_probs - target_probs, ord=2, dim=1)
                        * smooth_mask
                    ).sum() / smooth_count
                else:
                    smoothness = action_logits.sum() * 0.0

                loss = (policy_loss + 0.5 * value_loss + entropy_loss
                        + imitation_weight
                        * (imitation + smoothness_weight * smoothness))
                opt.zero_grad()
                loss.backward()
                for param_group in opt.param_groups:
                    params = [
                        param for param in param_group["params"]
                        if param.grad is not None
                    ]
                    if not params:
                        continue
                    limit = max_grad_norm if max_grad_norm > 0.0 else math.inf
                    grad_norm = torch.nn.utils.clip_grad_norm_(params, limit)
                    max_observed_grad_norm = max(
                        max_observed_grad_norm, float(grad_norm))
                opt.step()
                loss_sum += float(loss.detach().item())
                imitation_sum += float(imitation.detach().item())
                smoothness_sum += float(smoothness.detach().item())
                update_count += 1

        epochs_run = epoch + 1
        if epoch_policy_weight > 0.0:
            final_epoch_kl = epoch_kl_sum / epoch_policy_weight
            final_epoch_clip_fraction = (
                epoch_clip_sum / epoch_policy_weight)
        else:
            final_epoch_kl = 0.0
            final_epoch_clip_fraction = 0.0
        if target_kl > 0.0 and final_epoch_kl > target_kl:
            break

    return {
        "loss": loss_sum / max(1, update_count),
        "imitation_loss": imitation_sum / max(1, update_count),
        "ail_smoothness_loss": smoothness_sum / max(1, update_count),
        "smoothness_coverage_pct": (
            100.0 * smoothness_samples / len(samples) if samples else 0.0
        ),
        "approx_kl": final_epoch_kl,
        "clip_fraction": final_epoch_clip_fraction,
        "grad_norm": max_observed_grad_norm,
        "ppo_epochs_run": float(epochs_run),
        "ppo_eligible_pct": (
            100.0 * eligible_samples / len(samples) if samples else 0.0
        ),
    }


def save_checkpoint(path: str,
                    net,
                    rates: Sequence[float],
                    hidden: int,
                    max_rates: int,
                    meta: Dict,
                    quiet: bool = False) -> None:
    save_checkpoint_state(path, net.state_dict(), rates, hidden, max_rates,
                          meta, quiet=quiet)


def save_checkpoint_state(path: str,
                          model_state: Dict,
                          rates: Sequence[float],
                          hidden: int,
                          max_rates: int,
                          meta: Dict,
                          quiet: bool = False) -> None:
    import torch

    out = path if os.path.isabs(path) else os.path.join(script_dir(), path)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    torch.save({
        "model": {
            k: v.detach().cpu().clone()
            for k, v in model_state.items()
        },
        "arch": GAMORA_POLICY_ARCH,
        "rates_kbps": list(rates),
        "candidate_feature_dim": CANDIDATE_FEATURE_DIM,
        "global_feature_dim": GLOBAL_FEATURE_DIM,
        "hidden": hidden,
        "max_rates": max_rates,
        "meta": meta,
    }, out)
    if not quiet:
        print(f"saved {out}")


def main() -> None:
    args = parse_args()
    random.seed(args.seed)

    import torch
    try:
        from tqdm import tqdm
    except ImportError:
        tqdm = None

    torch_threads = max(1, int(args.torch_threads))
    torch.set_num_threads(torch_threads)
    root = dataset_root(args.dataset)
    try:
        manifests, manifest_roots = load_manifest_corpus(
            root, args.chunk_durations, args.chunk_datasets)
        rates = manifests[0].rates_kbps
        trace_root, switch_root = resolve_training_trace_roots()
        traces = load_trace_corpus(trace_root)
        switches = load_switch_times(switch_root=switch_root)
    except KeyboardInterrupt:
        print("interrupted before model initialization; no checkpoint saved",
              flush=True)
        return

    duration_summary = ", ".join(
        f"{manifest.chunk_duration_s:g}s/{manifest.chunk_count} chunks"
        for manifest in manifests
    )
    print(f"chunk training corpus: {duration_summary}", flush=True)
    print(
        f"network trace corpus: fixed 89-case set root={trace_root}",
        flush=True,
    )

    max_rates = len(rates)
    max_bitrate_mbps = max(rates) / 1000.0
    rebuffer_weight = (
        max_bitrate_mbps
        if args.reward_rebuf_weight is None
        else float(args.reward_rebuf_weight)
    )
    startup_weight = (
        max_bitrate_mbps
        if args.reward_startup_weight is None
        else float(args.reward_startup_weight)
    )
    smooth_weight = float(args.reward_smooth_weight)
    waste_weight = float(args.reward_waste_weight)
    target_kl = max(0.0, float(args.target_kl))
    max_grad_norm = max(0.0, float(args.max_grad_norm))
    smoothness_weight = max(0.0, float(args.smoothness_weight))
    smoothness_history = max(0, int(args.smoothness_history))
    expert_proportion = max(0.0, min(1.0, float(args.expert_proportion)))
    validation_episodes = max(1, int(args.validation_episodes))
    if args.episodes < len(manifests):
        raise ValueError(
            f"--episodes must be at least {len(manifests)} to cover every "
            "chunk duration"
        )
    if validation_episodes < len(manifests):
        raise ValueError(
            f"--validation-episodes must be at least {len(manifests)} to "
            "cover every chunk duration"
        )
    hidden = 64

    net = make_actor_critic(max_rates, hidden)
    opt = torch.optim.Adam([
        {"params": net.joint.parameters(),
         "lr": args.lr},
        {"params": net.value.parameters(), "lr": args.critic_lr},
    ])
    workers = max(1, int(args.workers))
    ctx = mp.get_context("fork") if workers > 1 else None
    progress = None
    if tqdm is not None and not args.no_progress:
        progress = tqdm(total=args.episodes, desc="gamora train",
                        unit="ep", dynamic_ncols=True)
    completed_batches = 0
    completed_episodes = 0
    interrupted = False
    stop_reason = ""
    validation_return_history: List[float] = []
    stale_windows = 0
    best_validation_return = -math.inf
    best_batch = 0
    best_episodes = 0
    best_state_dict: Optional[Dict] = None
    best_summary: Optional[Dict[str, float]] = None

    metrics_csv = args.metrics_csv or default_metrics_csv_path(args.output)
    metrics_dir = os.path.dirname(metrics_csv)
    if metrics_dir:
        os.makedirs(metrics_dir, exist_ok=True)
    metrics_fh = open(metrics_csv, "w", newline="", encoding="utf-8")
    metrics_writer = csv.DictWriter(metrics_fh, fieldnames=METRIC_FIELDS)
    metrics_writer.writeheader()
    print(f"metrics {metrics_csv}", flush=True)

    def make_checkpoint_meta(checkpoint_kind: str,
                             batches: int,
                             episodes: int,
                             interrupted_flag: bool,
                             stop_text: str,
                             selected_summary: Optional[
                                 Dict[str, float]] = None) -> Dict:
        meta = {
            "dataset": root,
            "episodes": args.episodes,
            "completed_batches": batches,
            "completed_episodes": episodes,
            "interrupted": interrupted_flag,
            "stop_reason": stop_text,
            "metrics_csv": metrics_csv,
            "checkpoint_kind": checkpoint_kind,
            "selection_policy": "fixed_validation",
            "selection_metric": "validation_episode_return",
            "early_stop_enabled": bool(args.early_stop),
            "early_stop_window": args.early_stop_window,
            "early_stop_min_batches": args.early_stop_min_batches,
            "early_stop_min_delta": args.early_stop_min_delta,
            "early_stop_rel_delta": args.early_stop_rel_delta,
            "early_stop_patience": args.early_stop_patience,
            "workers": workers,
            "torch_threads": torch_threads,
            "network_trace_mode": "single_path",
            "network_trace_corpus": "fixed_89_case",
            "network_trace_root": trace_root,
            "switch_trace_root": switch_root,
            "network_latency_aggregation": "selected_path_rtt",
            "training_scenario_sampling": "random_across_batches",
            "chunk_duration_sampling": "balanced_across_episodes",
            "training_action_sampling": "stochastic_with_expert",
            "training_seed": args.seed,
            "validation_scenario_sampling": "fixed",
            "validation_policy": "deterministic_argmax_without_expert",
            "validation_seed": args.validation_seed,
            "validation_episodes": validation_episodes,
            "window": args.window,
            "download_video_count": max(
                XPLAYER_PLAY_VIDEO_COUNT,
                min(XPLAYER_VIDEO_COUNT, int(args.window)),
            ),
            "horizon": args.horizon,
            "candidate_feature_dim": CANDIDATE_FEATURE_DIM,
            "global_feature_dim": GLOBAL_FEATURE_DIM,
            "chunk_duration_feature": "global_features[1]=duration_s/10",
            "policy_arch": GAMORA_POLICY_ARCH,
            "expert_policy": "dashlet",
            "expert_bitrate_policy": "dashlet_mpc",
            "expert_horizon_chunks": DASHLET_HORIZON_CHUNKS,
            "expert_proportion": expert_proportion,
            "imitation_weight": args.imitation_weight,
            "smoothness_regularization_enabled": (
                smoothness_weight > 0.0 and smoothness_history > 0),
            "smoothness_regularization_formula": (
                "imitation_weight*(cross_entropy+lambda*"
                "l2(policy-phi)); phi=sum_i(2^-i*previous_policy_i)"
            ),
            "smoothness_regularization_weight": smoothness_weight,
            "smoothness_regularization_history": smoothness_history,
            "smoothness_regularization_decay": GAMORA_SMOOTHNESS_DECAY,
            "smoothness_action_alignment": (
                "zero_padded_candidate_slot_x_representation"
            ),
            "actor_lr": args.lr,
            "critic_lr": args.critic_lr,
            "ppo_epochs": args.ppo_epochs,
            "ppo_target_kl": target_kl,
            "max_grad_norm": max_grad_norm,
            "projected_actions_in_ppo_ratio": False,
            "reward_objective": "normalized_gamora_qoe_minus_waste_rate",
            "reward_formula": (
                "gamora_eq8_qoe/(play_video_count*max_bitrate_mbps)"
                "-reward_waste_weight*(1-closed_consume_bits/"
                "closed_recv_bits)"
            ),
            "reward_qoe_scale": (
                XPLAYER_PLAY_VIDEO_COUNT * max_bitrate_mbps),
            "reward_wastage_unit": "aggregate_received_byte_ratio",
            "reward_wastage_settlement": "when_video_is_swiped_away",
            "reward_rebuffer_weight": rebuffer_weight,
            "reward_startup_weight": startup_weight,
            "reward_smooth_weight": smooth_weight,
            "reward_smooth_enabled": False,
            "reward_waste_weight": waste_weight,
            "chunk_duration_s": (
                manifests[0].chunk_duration_s
                if len(manifests) == 1 else None
            ),
            "chunk_durations_s": [
                manifest.chunk_duration_s for manifest in manifests
            ],
            "chunk_datasets": list(manifest_roots),
            "frame_rate": manifests[0].frame_rate,
            "chunk_counts": [
                manifest.chunk_count for manifest in manifests
            ],
            "media_durations_s": [
                sum(manifest.duration_for(chunk)
                    for chunk in range(manifest.chunk_count))
                for manifest in manifests
            ],
        }
        if selected_summary is not None:
            meta.update({
                "selected_batch": int(selected_summary["batch"]),
                "selected_episodes": int(
                    selected_summary["episodes_done"]),
                "selected_episode_return": float(
                    selected_summary["validation_episode_return"]),
                "selected_training_episode_return": float(
                    selected_summary["episode_return"]),
                "selected_validation_episode_return": float(
                    selected_summary["validation_episode_return"]),
                "selected_reward_score": float(
                    selected_summary["validation_reward_score"]),
                "selected_qoe": float(selected_summary["validation_qoe"]),
                "selected_waste_rate": float(
                    selected_summary["validation_waste_rate"]),
            })
        return meta

    total_batches = max(1, math.ceil(args.episodes / args.batch_episodes))
    validation_schedule = balanced_manifest_schedule(
        validation_episodes,
        len(manifests),
        start_index=0,
        seed=args.validation_seed,
    )
    pool = None
    try:
        if workers > 1:
            pool = ctx.Pool(processes=workers)
        for batch in range(total_batches):
            batch_episodes = min(
                args.batch_episodes,
                max(1, args.episodes - batch * args.batch_episodes),
            )
            rollout_start = time.monotonic()
            rollout_state_dict = {
                k: v.detach().cpu().clone()
                for k, v in net.state_dict().items()
            }
            episode_splits = split_episodes(batch_episodes, workers)
            manifest_schedule = balanced_manifest_schedule(
                batch_episodes,
                len(manifests),
                start_index=batch * args.batch_episodes,
                seed=args.seed + batch * BATCH_SEED_STRIDE,
            )
            manifest_splits = split_manifest_schedule(
                manifest_schedule, episode_splits)
            worker_jobs = [
                (rollout_state_dict, manifests, traces, switches,
                 args.window, args.horizon,
                 *training_worker_seeds(args.seed, batch, i),
                 manifest_splits[i],
                 args.gamma, args.gae, max_rates,
                 rebuffer_weight, startup_weight, smooth_weight, waste_weight,
                 CANDIDATE_FEATURE_DIM, GLOBAL_FEATURE_DIM,
                 expert_proportion, smoothness_history)
                for i, eps in enumerate(episode_splits)
                if eps > 0
            ]
            if pool is not None and len(worker_jobs) > 1:
                chunks = pool.map(collect_rollout_batch, worker_jobs)
                samples = [
                    item for chunk in chunks
                    for item in chunk["samples"]
                ]
                episode_rows = [
                    item for chunk in chunks
                    for item in chunk["episodes"]
                ]
            else:
                chunk = collect_rollout_batch(worker_jobs[0])
                samples = chunk["samples"]
                episode_rows = chunk["episodes"]
            rollout_sec = time.monotonic() - rollout_start

            if not samples or not episode_rows:
                if progress is not None:
                    progress.update(batch_episodes)
                continue

            update_start = time.monotonic()
            normalize_advantages(samples)
            update_metrics = ppo_update(
                net, opt, samples, args.ppo_epochs, args.clip,
                args.imitation_weight, args.update_minibatch,
                target_kl, max_grad_norm, smoothness_weight)
            loss_val = update_metrics["loss"]
            update_sec = time.monotonic() - update_start

            updated_state_dict = {
                k: v.detach().cpu().clone()
                for k, v in net.state_dict().items()
            }
            validation_start = time.monotonic()
            validation_splits = split_episodes(
                validation_episodes, workers)
            validation_manifest_splits = split_manifest_schedule(
                validation_schedule, validation_splits)
            validation_jobs = [
                (updated_state_dict, manifests, traces, switches,
                 args.window, args.horizon,
                 validation_worker_seed(args.validation_seed, i),
                 validation_manifest_splits[i],
                 max_rates,
                 rebuffer_weight, startup_weight, smooth_weight, waste_weight,
                 CANDIDATE_FEATURE_DIM, GLOBAL_FEATURE_DIM)
                for i, eps in enumerate(validation_splits)
                if eps > 0
            ]
            if pool is not None and len(validation_jobs) > 1:
                validation_chunks = pool.map(
                    evaluate_policy_batch, validation_jobs)
                validation_rows = [
                    item for chunk in validation_chunks
                    for item in chunk["episodes"]
                ]
            else:
                validation_chunk = evaluate_policy_batch(validation_jobs[0])
                validation_rows = validation_chunk["episodes"]
            validation_sec = time.monotonic() - validation_start
            if not validation_rows:
                raise RuntimeError("fixed validation produced no episodes")

            mean_reward = sum(s["reward"] for s in samples) / len(samples)
            done_eps = min(args.episodes, (batch + 1) * args.batch_episodes)
            summary = summarize_batch(
                samples, episode_rows, loss_val, mean_reward,
                rollout_sec, update_sec,
                batch + 1, total_batches, done_eps, args.episodes,
            )
            summary.update(update_metrics)
            add_validation_metrics(summary, validation_rows, validation_sec)
            validation_return_history.append(
                summary["validation_episode_return"])
            stale_windows, conv_improvement, conv_rel, converged = (
                convergence_status(
                    validation_return_history,
                    args.early_stop_window,
                    args.early_stop_min_batches,
                    args.early_stop_min_delta,
                    args.early_stop_rel_delta,
                    args.early_stop_patience,
                    stale_windows,
                )
            )
            summary["conv_improvement"] = conv_improvement
            summary["conv_rel"] = conv_rel
            summary["conv_stale"] = float(stale_windows)
            summary["converged"] = 1.0 if converged else 0.0
            write_metrics_row(metrics_writer, metrics_fh, summary)

            if progress is not None:
                progress.set_postfix(
                    batch=f"{batch + 1}/{total_batches}",
                    loss=f"{loss_val:.4f}",
                    ail_s=f"{summary['ail_smoothness_loss']:.3f}",
                    kl=f"{summary['approx_kl']:.4f}",
                    ppo=f"{int(summary['ppo_epochs_run'])}",
                    train=f"{summary['episode_return']:.3f}",
                    val=f"{summary['validation_episode_return']:.3f}",
                    rebuf=f"{summary['rebuffer']:.3f}s",
                    ttff=f"{summary['ttff']:.3f}s",
                    cur=f"{summary['current_action_pct']:.1f}%",
                    exp=f"{summary['expert_action_pct']:.1f}%",
                    adj=f"{summary['adjusted_action_pct']:.1f}%",
                    rollout=f"{rollout_sec:.2f}s",
                    update=f"{update_sec:.2f}s",
                )
                progress.update(batch_episodes)

            should_log = (
                args.log_interval > 0
                and ((batch + 1) % args.log_interval == 0
                     or batch + 1 == total_batches)
            )
            completed_batches = batch + 1
            completed_episodes = done_eps

            if (summary["validation_episode_return"]
                    > best_validation_return):
                best_validation_return = float(
                    summary["validation_episode_return"])
                best_batch = completed_batches
                best_episodes = completed_episodes
                best_state_dict = updated_state_dict
                best_summary = dict(summary)
                save_checkpoint_state(
                    args.output, best_state_dict, rates, hidden, max_rates,
                    make_checkpoint_meta(
                        "best",
                        completed_batches,
                        completed_episodes,
                        False,
                        "",
                        best_summary,
                    ),
                    quiet=True,
                )
                best_line = (
                    f"best checkpoint: batch={best_batch}/{total_batches} "
                    f"episodes={best_episodes}/{args.episodes} "
                    f"validation_return={best_validation_return:.4f}"
                )
                if progress is not None:
                    progress.write(best_line)
                else:
                    print(best_line, flush=True)

            if should_log:
                line = (f"batch={batch + 1}/{total_batches} "
                        f"episodes={done_eps}/{args.episodes} "
                        f"loss={loss_val:.4f} "
                        f"imitation={summary['imitation_loss']:.4f} "
                        f"ail_smooth="
                        f"{summary['ail_smoothness_loss']:.4f} "
                        f"smooth_cov="
                        f"{summary['smoothness_coverage_pct']:.1f}% "
                        f"kl={summary['approx_kl']:.5f} "
                        f"clip_frac={summary['clip_fraction']:.3f} "
                        f"grad={summary['grad_norm']:.3f} "
                        f"ppo_epochs={int(summary['ppo_epochs_run'])} "
                        f"ppo_eligible={summary['ppo_eligible_pct']:.1f}% "
                        f"step_reward={mean_reward:.4f} "
                        f"train_return={summary['episode_return']:.4f} "
                        f"val_return="
                        f"{summary['validation_episode_return']:.4f} "
                        f"val_qoe={summary['validation_qoe']:.3f} "
                        f"val_waste={summary['validation_waste']:.3f} "
                        f"val_waste_rate="
                        f"{summary['validation_waste_rate']:.3f} "
                        f"val_reward_waste_rate="
                        f"{summary['validation_reward_waste_rate']:.3f} "
                        f"reward_qoe={summary['reward_qoe']:.3f} "
                        f"reward_qoe_norm="
                        f"{summary['reward_normalized_qoe']:.3f} "
                        f"qoe={summary['qoe']:.3f} "
                        f"quality={summary['quality']:.3f} "
                        f"br={summary['avg_bitrate']:.3f}Mbps "
                        f"rebuf={summary['rebuffer']:.3f}s "
                        f"ttff={summary['ttff']:.3f}s "
                        f"smooth={summary['smooth']:.3f} "
                        f"waste={summary['waste']:.3f} "
                        f"waste_pen={summary['waste_penalty']:.3f} "
                        f"waste_rate={summary['waste_rate']:.3f} "
                        f"cur={summary['current_action_pct']:.1f}% "
                        f"future={summary['future_action_pct']:.1f}% "
                        f"low_p={summary['low_prob_action_pct']:.1f}% "
                        f"expert={summary['expert_action_pct']:.1f}% "
                        f"adj={summary['adjusted_action_pct']:.1f}% "
                        f"curr_guard={summary['current_guard_pct']:.1f}% "
                        f"conv_delta={conv_improvement:.4f} "
                        f"conv_stale={stale_windows}/{args.early_stop_patience} "
                        f"rollout={rollout_sec:.3f}s "
                        f"update={update_sec:.3f}s "
                        f"validation={validation_sec:.3f}s")
                if progress is not None:
                    progress.write(line)
                else:
                    print(line, flush=True)

            if args.early_stop and converged:
                stop_reason = (
                    f"validation return converged: "
                    f"delta={conv_improvement:.6f}, "
                    f"rel={conv_rel:.6f}, stale="
                    f"{stale_windows}/{args.early_stop_patience}"
                )
                if progress is not None:
                    progress.write(f"early stop: {stop_reason}")
                else:
                    print(f"early stop: {stop_reason}", flush=True)
                break
    except KeyboardInterrupt:
        interrupted = True
        interrupt_action = (
            "keeping best checkpoint"
            if best_state_dict is not None
            else "saving current checkpoint"
        )
        if progress is not None:
            progress.write(
                f"interrupted: {interrupt_action} at "
                f"batch={completed_batches}/{total_batches} "
                f"episodes={completed_episodes}/{args.episodes}"
            )
        else:
            print(
                f"interrupted: {interrupt_action} at "
                f"batch={completed_batches}/{total_batches} "
                f"episodes={completed_episodes}/{args.episodes}",
                flush=True,
            )
    finally:
        if pool is not None:
            pool.close()
            pool.join()
        if progress is not None:
            progress.close()
        metrics_fh.close()

    if best_state_dict is not None and best_summary is not None:
        save_checkpoint_state(
            args.output, best_state_dict, rates, hidden, max_rates,
            make_checkpoint_meta(
                "best",
                completed_batches,
                completed_episodes,
                interrupted,
                stop_reason,
                best_summary,
            ),
            quiet=True,
        )
        print(
            f"kept best checkpoint at {args.output}: "
            f"batch={best_batch}/{total_batches} "
            f"episodes={best_episodes}/{args.episodes} "
            f"validation_return={best_validation_return:.4f}",
            flush=True,
        )
    else:
        save_checkpoint(
            args.output, net, rates, hidden, max_rates,
            make_checkpoint_meta(
                "last_fallback",
                completed_batches,
                completed_episodes,
                interrupted,
                stop_reason,
            ),
        )


if __name__ == "__main__":
    main()
