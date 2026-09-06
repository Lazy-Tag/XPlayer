#!/usr/bin/env python3
"""Replay xplayer logs and simulate preload decisions at video switches.

The default ``pending`` opportunity is a counterfactual request opportunity:

* switches with an inflight request for the departing video are excluded;
* any other inflight chunk is treated as not downloaded and returned to PENDING,
  including truncating partial buffer contributed by that chunk;
* the preload algorithm is then evaluated on the reconstructed player state.

This produces substantially more switch samples than waiting for a naturally
idle switch.  To match the single-stream motivation scenario in Fig. 4 of the
Amphi paper, a decision is comparable only when the switch originally had
exactly one non-departing inflight request.  It is a mismatch when the selected
video position differs from that inflight video's position; chunk and
representation differences are ignored.  ``--opportunity actual`` keeps only
naturally idle switches, and ``--opportunity complete`` instead treats a
non-departing inflight request as completed.  ``--opportunity
pending-keep-buffer`` returns the chunk to PENDING but retains any partial
buffer already observed for it.
"""

from __future__ import annotations

import argparse
import copy
import csv
import fnmatch
import math
import re
import shlex
import statistics
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import urlparse

import numpy as np

try:
    from scipy import stats as scipy_stats
except ImportError:
    scipy_stats = None


REPO_ROOT = Path(__file__).resolve().parents[2]
EXP_DIR = REPO_ROOT / "script"
if str(EXP_DIR) not in sys.path:
    sys.path.insert(0, str(EXP_DIR))

from rl.train_gamora import VideoManifest, parse_video_manifest
from paths import DEFAULT_GAMORA_MODEL, MODEL_DIR, TRACE_SET_DIR


ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
CLOCK_PATTERN = r"[0-9]+:[0-9]{2}\.[0-9]{3}"
REQUEST_RE = re.compile(
    r"Next request:\s*Video=(?P<video>\d+)\s+Chunk=(?P<chunk>\d+)"
    r"\s+Rep=(?P<rep>\d+)"
)
TRANSPORT_RE = re.compile(
    r"INFO Transport\].*?Video=(?P<video>\d+)\s*\|\s*Chunk=(?P<chunk>\d+)"
)
CANCEL_RE = re.compile(
    r"cancel video request:\s*video=(?P<video>\d+)\s+chunk=(?P<chunk>\d+)"
)
CONSUMER_RE = re.compile(
    rf"Video=(?P<video>\d+)\|Timestamp=(?P<played>{CLOCK_PATTERN})"
    rf"\|Buffered=(?P<buffered>{CLOCK_PATTERN})"
    rf"\|Switch=(?P<switch>{CLOCK_PATTERN})"
    rf"\|Rebuf=(?P<rebuf>{CLOCK_PATTERN})"
)
SWITCH_RE = re.compile(
    rf"=== Video (?P<video>\d+) switches at (?P<played>{CLOCK_PATTERN})"
    rf"\s*\|\s*Rebuf=(?P<rebuf>{CLOCK_PATTERN})==="
)
ABR_UPDATE_RE = re.compile(r"ABR Update\].*?Estimate=(?P<bw>[0-9.]+)Mbps")
LOG_TS_RE = re.compile(r"\[(?P<ts>\d{2}:\d{2}:\d{6})\s")
BDP_DELAY_RE = re.compile(
    r"BDP delay\s*:\s*wifi\s+(?P<wifi>[0-9.]+)\s+cell\s+(?P<cell>[0-9.]+)"
)
LOG_NAME_RE = re.compile(r"^(?P<group>\d+)-(?P<test>.+)\.log$")

HORIZON = 5
VIDEO_SIZE = 15
PLAY_VIDEO_COUNT = 10
MIN_BW_MBPS = 0.01
XQC_NORM_DURATION = 2.0
SWITCH_GRID_DT = 0.01
DASHLET_GRID_DT = 0.05
DASHLET_MAX_GRID = 512
DASHLET_MAX_CAND = 32
EPS = 1e-9


def clean_line(line: str) -> str:
    return ANSI_RE.sub("", line.rstrip("\n"))


def parse_clock(value: str) -> float:
    fields = value.strip().split(":")
    if len(fields) != 2:
        raise ValueError(f"invalid clock value: {value!r}")
    return float(fields[0]) * 60.0 + float(fields[1])


def lcg_next(state: int) -> int:
    return (state * 1664525 + 1013904223) & 0xFFFFFFFF


def resolve_logged_path(value: str) -> Path:
    path = Path(value)
    if path.exists():
        return path.resolve()
    parts = path.parts
    if parts and parts[0] == "models":
        candidate = MODEL_DIR.joinpath(*parts[1:])
        if candidate.exists():
            return candidate.resolve()
    for marker in ("script", "exp"):
        if marker not in parts:
            continue
        idx = len(parts) - 1 - list(reversed(parts)).index(marker)
        suffix = parts[idx + 1:]
        candidate = EXP_DIR.joinpath(*suffix)
        if suffix and suffix[0] == "models":
            candidate = MODEL_DIR.joinpath(*suffix[1:])
        if suffix and suffix[0] == "datasets":
            for position, part in enumerate(suffix):
                if part in ("wifi", "cellular", "switch_trace"):
                    candidate = TRACE_SET_DIR.joinpath(*suffix[position:])
                    break
        if candidate.exists():
            return candidate.resolve()
    return path


@dataclass
class SwitchModel:
    source: Path
    total_len_s: float
    switch_times: List[float]
    switch_counts: List[int]
    total_count: int
    grid_dt: float = SWITCH_GRID_DT
    grid_cdf: np.ndarray = field(init=False, repr=False)
    grid_int_surv: np.ndarray = field(init=False, repr=False)

    def __post_init__(self) -> None:
        nbin = max(1, int(math.ceil(self.total_len_s / self.grid_dt)))
        grid_n = nbin + 1
        cdf = np.zeros(grid_n, dtype=np.float64)
        cumulative = 0
        pos = 0
        for i in range(1, grid_n):
            t = min(float(i) * self.grid_dt, self.total_len_s)
            while pos < len(self.switch_times) and self.switch_times[pos] <= t:
                cumulative += self.switch_counts[pos]
                pos += 1
            if self.total_count > 0:
                cdf[i] = cumulative / float(self.total_count)
        cdf[-1] = 1.0

        integral = np.zeros(grid_n, dtype=np.float64)
        for i in range(1, grid_n):
            t0 = min(float(i - 1) * self.grid_dt, self.total_len_s)
            t1 = min(float(i) * self.grid_dt, self.total_len_s)
            integral[i] = (
                integral[i - 1]
                + 0.5 * ((1.0 - cdf[i - 1]) + (1.0 - cdf[i]))
                * (t1 - t0)
            )
        self.grid_cdf = cdf
        self.grid_int_surv = integral

    @classmethod
    def load(cls, path: Path) -> "SwitchModel":
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        if not lines:
            raise ValueError(f"empty switch model: {path}")
        total_len_s = float(lines[0].strip())
        merged: Dict[float, int] = {}
        for line in lines[1:]:
            text = line.strip()
            if not text or text.startswith("#"):
                continue
            fields = text.split()
            t = float(fields[0])
            count = int(fields[1]) if len(fields) > 1 else 1
            if 0.0 <= t < total_len_s and count > 0:
                merged[t] = merged.get(t, 0) + count
        times = sorted(merged)
        counts = [merged[t] for t in times]
        return cls(path, total_len_s, times, counts, sum(counts))

    def _interp(self, values: np.ndarray, t: float) -> float:
        if t <= 0.0:
            return 0.0
        if t >= self.total_len_s:
            return float(values[-1])
        nbin = len(values) - 1
        idx = min(nbin - 1, max(0, int(math.floor(t / self.grid_dt))))
        t0 = float(idx) * self.grid_dt
        t1 = min(float(idx + 1) * self.grid_dt, self.total_len_s)
        if t1 - t0 <= 1e-12:
            return float(values[idx])
        alpha = (t - t0) / (t1 - t0)
        return float(values[idx] + alpha * (values[idx + 1] - values[idx]))

    def cdf(self, t: float) -> float:
        if t <= 0.0:
            return 0.0
        if t >= self.total_len_s:
            return 1.0
        return min(1.0, max(0.0, self._interp(self.grid_cdf, t)))

    def survival(self, t: float) -> float:
        return min(1.0, max(0.0, 1.0 - self.cdf(t)))

    def cond_survival(self, t: float, start: float) -> float:
        if t <= start + EPS:
            return 1.0
        base = self.survival(max(0.0, start))
        if base <= EPS:
            return 0.0
        return min(1.0, max(0.0, self.survival(t) / base))

    def expect_interval(self, start: float, end: float) -> float:
        start = max(0.0, start)
        end = min(end, self.total_len_s)
        if end <= start:
            return 0.0
        survival = self.survival(start)
        if survival <= 1e-12:
            return 0.0
        lhs = self._interp(self.grid_int_surv, start)
        rhs = self._interp(self.grid_int_surv, end)
        return max(0.0, rhs - lhs) / survival

    def sample(self, state_after_file_pick: int, uniform_s: float) -> float:
        if uniform_s > 1e-6:
            state = lcg_next(state_after_file_pick)
            upper = min(uniform_s, self.total_len_s)
            return float(state) / 4294967296.0 * upper
        if self.total_count <= 0:
            return self.total_len_s
        state = lcg_next(state_after_file_pick)
        high = state
        state = lcg_next(state)
        low = state
        target = ((high << 32) ^ low) % self.total_count
        cumulative = 0
        for t, count in zip(self.switch_times, self.switch_counts):
            cumulative += count
            if cumulative > target:
                return t
        return self.switch_times[-1]


@dataclass
class ModelPair:
    playback: SwitchModel
    policy: SwitchModel
    sampled_switch_s: float


def list_switch_files(directory: Path) -> List[Path]:
    return sorted(
        path
        for path in directory.iterdir()
        if path.name.startswith("video_") and path.name.endswith(".txt")
    )


def global_switch_file(directory: Path) -> Path:
    files = list_switch_files(directory)
    if not files:
        raise FileNotFoundError(f"no video_*.txt under {directory}")
    for path in files:
        if path.name == "video_global.txt":
            return path
    return files[0]


def build_switch_models(config: "RunConfig") -> List[ModelPair]:
    files = list_switch_files(config.switch_dir)
    if not files:
        raise FileNotFoundError(f"no video_*.txt under {config.switch_dir}")
    global_model = (
        SwitchModel.load(global_switch_file(config.global_switch_dir))
        if config.global_switch_dir is not None
        else None
    )

    pairs: List[ModelPair] = []
    seed = config.seed & 0xFFFFFFFF
    for _video in range(VIDEO_SIZE):
        state = seed if seed != 0 else 1
        state = lcg_next(state)
        playback = SwitchModel.load(files[state % len(files)])
        sampled = playback.sample(state, config.uniform_switch_s)
        pairs.append(ModelPair(playback, global_model or playback, sampled))
        seed = (seed * 2) & 0xFFFFFFFF
    return pairs


@dataclass
class RunConfig:
    algorithm: str
    seed: int
    switch_dir: Path
    global_switch_dir: Optional[Path]
    uniform_switch_s: float
    download_video_count: int
    min_play_prob: float
    manifest_root: Path
    latency_s: float


def option_value(tokens: Sequence[str], option: str, default: Optional[str] = None) -> Optional[str]:
    try:
        idx = tokens.index(option)
    except ValueError:
        return default
    return tokens[idx + 1] if idx + 1 < len(tokens) else default


def infer_manifest_root(url: str, override: Optional[Path]) -> Path:
    if override is not None:
        return override.resolve()
    path = urlparse(url).path.lstrip("/")
    candidate = EXP_DIR / path
    if candidate.is_file():
        return candidate.parent.parent
    raise FileNotFoundError(
        f"cannot map logged MPD URL {url!r} to the current exp directory; "
        "pass --dataset"
    )


def parse_run_config(
    lines: Sequence[str],
    dataset_override: Optional[Path],
    latency_override: Optional[float],
) -> RunConfig:
    command_tokens: Optional[List[str]] = None
    inferred_latency = 0.0
    for raw in lines:
        line = clean_line(raw)
        delay_match = BDP_DELAY_RE.search(line)
        if delay_match:
            delays = [
                float(delay_match.group("wifi")),
                float(delay_match.group("cell")),
            ]
            positive = [value for value in delays if value > 0.0]
            if positive:
                inferred_latency = 2.0 * min(positive) / 1000.0
        if " -Q " in f" {line} " and " -U " in f" {line} ":
            try:
                command_tokens = shlex.split(line)
            except ValueError:
                continue

    if command_tokens is None:
        raise ValueError("cannot find the injected player command in the log")

    algorithm = str(option_value(command_tokens, "-Q", "")).lower()
    if algorithm not in {"dashlet", "deload", "gamora"}:
        raise ValueError(f"unsupported preload algorithm in log: {algorithm!r}")

    switch_text = option_value(command_tokens, "-G")
    if not switch_text:
        raise ValueError("player command has no -G switch-model directory")
    switch_dir = resolve_logged_path(switch_text)
    if not switch_dir.is_dir():
        raise FileNotFoundError(f"switch-model directory not found: {switch_dir}")

    global_text = option_value(command_tokens, "-g")
    global_dir = resolve_logged_path(global_text) if global_text else None
    if global_dir is not None and not global_dir.is_dir():
        raise FileNotFoundError(f"global switch-model directory not found: {global_dir}")

    mpd_url = option_value(command_tokens, "-U")
    if not mpd_url:
        raise ValueError("player command has no -U MPD URL")
    manifest_root = infer_manifest_root(mpd_url, dataset_override)

    latency_s = (
        max(0.0, latency_override)
        if latency_override is not None
        else inferred_latency
    )
    return RunConfig(
        algorithm=algorithm,
        seed=int(option_value(command_tokens, "-E", "1") or 1),
        switch_dir=switch_dir,
        global_switch_dir=global_dir,
        uniform_switch_s=float(option_value(command_tokens, "-k", "0") or 0.0),
        download_video_count=min(
            VIDEO_SIZE,
            max(PLAY_VIDEO_COUNT, int(option_value(command_tokens, "-B", "12") or 12)),
        ),
        min_play_prob=min(
            1.0,
            max(0.0, float(option_value(command_tokens, "-u", "0.1") or 0.1)),
        ),
        manifest_root=manifest_root,
        latency_s=latency_s,
    )


@dataclass
class VideoState:
    completed: Set[int] = field(default_factory=set)
    inflight: Dict[int, int] = field(default_factory=dict)
    finished: bool = False
    played_s: float = 0.0
    wall_s: float = 0.0
    video_end_s: float = 0.0
    last_rep: int = -1
    rebuf_base_s: float = 0.0

    @property
    def buffered_s(self) -> float:
        return max(0.0, self.video_end_s - self.played_s)


@dataclass
class ReplayState:
    manifest: VideoManifest
    models: List[ModelPair]
    config: RunConfig
    videos: List[VideoState] = field(
        default_factory=lambda: [VideoState() for _ in range(VIDEO_SIZE)]
    )
    curr: int = 0
    bandwidth_mbps: float = MIN_BW_MBPS
    cumulative_rebuf_s: float = 0.0

    @property
    def duration_s(self) -> float:
        return self.manifest.chunk_duration_s

    def next_pending(self, video: int) -> int:
        state = self.videos[video]
        for chunk in range(self.manifest.chunk_count):
            if chunk not in state.completed and chunk not in state.inflight:
                return chunk
        return self.manifest.chunk_count

    def first_not_downloaded(self, video: int) -> int:
        state = self.videos[video]
        for chunk in range(self.manifest.chunk_count):
            if chunk not in state.completed:
                return chunk
        return self.manifest.chunk_count

    def contiguous_end_s(self, video: int) -> float:
        state = self.videos[video]
        chunk = 0
        while chunk < self.manifest.chunk_count and chunk in state.completed:
            chunk += 1
        return self.manifest.start_for(chunk)

    def complete(self, video: int, chunk: int, rep: Optional[int] = None) -> None:
        state = self.videos[video]
        if rep is None:
            rep = state.inflight.get(chunk)
        state.inflight.pop(chunk, None)
        state.completed.add(chunk)
        if rep is not None:
            state.last_rep = rep
        state.video_end_s = max(state.video_end_s, self.contiguous_end_s(video))

    def rollback(self, video: int, chunk: int) -> None:
        self.videos[video].inflight.pop(chunk, None)

    def discard_inflight_download(self, video: int, chunk: int) -> None:
        state = self.videos[video]
        state.inflight.pop(chunk, None)
        chunk_start_s = self.manifest.start_for(chunk)
        buffer_cutoff_s = max(state.played_s, chunk_start_s)
        state.video_end_s = min(state.video_end_s, buffer_cutoff_s)

    def all_inflight(self) -> List[Tuple[int, int, int]]:
        return [
            (video, chunk, rep)
            for video, state in enumerate(self.videos)
            for chunk, rep in state.inflight.items()
        ]


def apply_consumer_observation(
    state: ReplayState, match: re.Match[str]
) -> None:
    video = int(match.group("video"))
    played = parse_clock(match.group("played"))
    buffered_end = parse_clock(match.group("buffered"))
    rebuf = parse_clock(match.group("rebuf"))
    vs = state.videos[video]
    state.curr = video
    state.cumulative_rebuf_s = rebuf
    vs.played_s = played
    vs.video_end_s = max(vs.video_end_s, buffered_end)
    vs.wall_s = played + max(0.0, rebuf - vs.rebuf_base_s)


@dataclass
class Decision:
    video: int
    chunk: int
    rep: int = -1
    detail: str = ""


def model_for(state: ReplayState, video: int, gamora: bool = False) -> SwitchModel:
    pair = state.models[video]
    return pair.policy if gamora else pair.playback


def select_deload(state: ReplayState) -> Optional[Decision]:
    curr = state.curr
    end = min(curr + HORIZON, state.config.download_video_count)
    prefix_satisfied = 1.0
    candidates: List[Tuple[int, int, float, float, float]] = []

    for video in range(curr, end):
        vs = state.videos[video]
        if vs.finished:
            continue
        chunk = state.first_not_downloaded(video)
        if chunk >= state.manifest.chunk_count:
            continue
        cached = vs.video_end_s
        play_pos = max(0.0, vs.wall_s) if video == curr else 0.0
        model = model_for(state, video)
        if video == curr:
            base = model.survival(play_pos)
            uncovered = (
                1.0
                if cached <= play_pos + EPS
                else (model.survival(cached) / base if base > EPS else 0.0)
            )
        else:
            uncovered = model.survival(cached)
        uncovered = min(1.0, max(0.0, uncovered))
        demand = prefix_satisfied * uncovered
        prefix_satisfied *= 1.0 - uncovered
        candidates.append((video, chunk, demand, cached, play_pos))

    best: Optional[Tuple[int, int, float, float, float]] = None
    for candidate in candidates:
        video, chunk, demand, cached, play_pos = candidate
        if cached - play_pos >= 10.0:
            continue
        if best is None or demand > best[2] + EPS:
            best = candidate
        elif best is not None and abs(demand - best[2]) <= EPS:
            if (video, chunk) < (best[0], best[1]):
                best = candidate
    if best is None:
        return None
    return Decision(best[0], best[1], detail=f"demand={best[2]:.6f}")


@dataclass
class DashletCandidate:
    video: int
    chunk: int
    reach_prob: float
    g: np.ndarray
    mass_prefix: np.ndarray
    moment_prefix: np.ndarray

    @classmethod
    def create(
        cls,
        video: int,
        chunk: int,
        reach_prob: float,
        g: np.ndarray,
        grid: np.ndarray,
        dt: float,
    ) -> "DashletCandidate":
        positive = np.maximum(g, 0.0)
        return cls(
            video,
            chunk,
            reach_prob,
            g,
            np.cumsum(positive) * dt,
            np.cumsum(grid * positive) * dt,
        )

    def expected_rebuffer(self, value: float, dt: float) -> float:
        if value <= 0.0:
            return 0.0
        idx = int(math.floor(value / dt))
        if idx < 0:
            return 0.0
        idx = min(idx, len(self.mass_prefix) - 1)
        result = value * self.mass_prefix[idx] - self.moment_prefix[idx]
        return max(0.0, float(result))

    def mean_start(self) -> float:
        mass = float(self.mass_prefix[-1])
        return float(self.moment_prefix[-1]) / mass if mass > EPS else -1.0


def dashlet_pdf_from_cdf(model: SwitchModel, t: float, dt: float) -> float:
    return max(0.0, model.cdf(t + dt) - model.cdf(t)) / max(dt, 1e-12)


def dashlet_unconditional_pdf(
    model: SwitchModel, grid: np.ndarray, dt: float
) -> np.ndarray:
    result = np.zeros(len(grid), dtype=np.float64)
    for idx, t in enumerate(grid):
        if t >= model.total_len_s:
            break
        result[idx] = dashlet_pdf_from_cdf(model, float(t), dt)
    tail = max(0.0, 1.0 - model.cdf(max(0.0, model.total_len_s - 1e-6)))
    if tail > 0.0:
        tail_idx = int(math.floor(min(model.total_len_s, grid[-1]) / dt))
        result[min(len(result) - 1, max(0, tail_idx))] += tail / dt
    return result


def dashlet_residual_pdf(
    model: SwitchModel, played_s: float, grid: np.ndarray, dt: float
) -> np.ndarray:
    result = np.zeros(len(grid), dtype=np.float64)
    survival = model.survival(played_s)
    if survival < 1e-12:
        return result
    for idx, elapsed in enumerate(grid):
        t = played_s + float(elapsed)
        if t >= model.total_len_s:
            break
        result[idx] = dashlet_pdf_from_cdf(model, t, dt) / survival
    tail_unconditional = max(
        0.0, 1.0 - model.cdf(max(0.0, model.total_len_s - 1e-6))
    )
    tail = tail_unconditional / survival
    if tail > 0.0:
        elapsed = max(0.0, model.total_len_s - played_s)
        tail_idx = int(math.floor(min(elapsed, grid[-1]) / dt))
        result[min(len(result) - 1, max(0, tail_idx))] += tail / dt
    return result


def dashlet_start_pdfs(
    state: ReplayState, grid: np.ndarray, dt: float, end_video: int
) -> Dict[int, np.ndarray]:
    curr = state.curr
    starts: Dict[int, np.ndarray] = {}
    now = np.zeros(len(grid), dtype=np.float64)
    now[0] = 1.0 / dt
    starts[curr] = now
    if curr + 1 >= end_video:
        return starts

    residual = dashlet_residual_pdf(
        model_for(state, curr), max(0.0, state.videos[curr].wall_s), grid, dt
    )
    starts[curr + 1] = residual
    for video in range(curr + 2, end_video):
        previous = dashlet_unconditional_pdf(
            model_for(state, video - 1), grid, dt
        )
        starts[video] = np.convolve(starts[video - 1], previous)[: len(grid)] * dt
    return starts


def dashlet_build_candidate(
    state: ReplayState,
    video: int,
    chunk: int,
    starts: Dict[int, np.ndarray],
    grid: np.ndarray,
    dt: float,
) -> DashletCandidate:
    duration = state.duration_s
    shift = float(chunk) * duration
    model = model_for(state, video)
    g = np.zeros(len(grid), dtype=np.float64)
    if video == state.curr:
        played = max(0.0, state.videos[video].wall_s)
        base = model.survival(played)
        if base <= 1e-12:
            return DashletCandidate.create(video, chunk, 0.0, g, grid, dt)
        reach = (
            1.0
            if shift <= played + 1e-12
            else min(1.0, max(0.0, model.survival(shift) / base))
        )
        target = max(0.0, shift - played)
        idx = min(len(grid) - 1, max(0, int(math.floor(target / dt))))
        g[idx] += reach / dt
    else:
        reach = model.survival(shift)
        source = starts.get(video, np.zeros(len(grid), dtype=np.float64))
        for idx, t in enumerate(grid):
            offset = float(t) - shift
            if offset < 0.0:
                continue
            source_idx = int(math.floor(offset / dt))
            if 0 <= source_idx < len(source):
                g[idx] = source[source_idx] * reach
    return DashletCandidate.create(video, chunk, reach, g, grid, dt)


def dashlet_precedes(
    lhs: DashletCandidate,
    rhs: Optional[DashletCandidate],
    lhs_gain: float,
    rhs_gain: float,
    horizon_s: float,
    curr: int,
    curr_chunk: int,
    dt: float,
) -> bool:
    if rhs is None:
        return True
    if lhs_gain > rhs_gain + EPS:
        return True
    if lhs_gain + EPS < rhs_gain:
        return False

    lhs_penalty = lhs.expected_rebuffer(horizon_s, dt)
    rhs_penalty = rhs.expected_rebuffer(horizon_s, dt)
    if lhs_penalty > rhs_penalty + EPS:
        return True
    if lhs_penalty + EPS < rhs_penalty:
        return False

    def distance(candidate: DashletCandidate) -> int:
        if candidate.video <= curr:
            return max(0, candidate.chunk - curr_chunk)
        return max(0, candidate.video - curr + candidate.chunk)

    lhs_distance = distance(lhs)
    rhs_distance = distance(rhs)
    if lhs_distance != rhs_distance:
        return lhs_distance < rhs_distance

    lhs_mean = lhs.mean_start()
    rhs_mean = rhs.mean_start()
    if lhs_mean >= 0.0 > rhs_mean:
        return True
    if rhs_mean >= 0.0 > lhs_mean:
        return False
    if lhs_mean >= 0.0 and rhs_mean >= 0.0:
        if lhs_mean + EPS < rhs_mean:
            return True
        if lhs_mean > rhs_mean + EPS:
            return False
    return (lhs.video, lhs.chunk) < (rhs.video, rhs.chunk)


def select_dashlet(state: ReplayState) -> Optional[Decision]:
    horizon_s = HORIZON * state.duration_s
    point_count = min(
        DASHLET_MAX_GRID,
        max(2, int(math.ceil(horizon_s / DASHLET_GRID_DT)) + 1),
    )
    dt = horizon_s / float(point_count - 1)
    grid = np.arange(point_count, dtype=np.float64) * dt
    end_video = min(state.curr + HORIZON, state.config.download_video_count)
    starts = dashlet_start_pdfs(state, grid, dt, end_video)

    rates = state.manifest.rates_kbps
    min_reward = min(rates) / 1000.0 * state.duration_s / XQC_NORM_DURATION
    threshold = min_reward / max(max(rates) / 1000.0, EPS)
    candidates: List[DashletCandidate] = []
    seen: Set[Tuple[int, int]] = set()

    for video in range(state.curr, end_video):
        if state.videos[video].finished:
            continue
        first = state.first_not_downloaded(video)
        if first >= state.manifest.chunk_count:
            continue
        for chunk in range(first, state.manifest.chunk_count):
            if len(candidates) >= DASHLET_MAX_CAND:
                break
            candidate = dashlet_build_candidate(
                state, video, chunk, starts, grid, dt
            )
            if candidate.expected_rebuffer(horizon_s, dt) <= threshold:
                continue
            for predecessor in range(first, chunk + 1):
                key = (video, predecessor)
                if key in seen:
                    continue
                if len(candidates) >= DASHLET_MAX_CAND:
                    break
                candidates.append(
                    dashlet_build_candidate(
                        state, video, predecessor, starts, grid, dt
                    )
                )
                seen.add(key)
        if len(candidates) >= DASHLET_MAX_CAND:
            break

    if not candidates:
        return None
    slot_s = horizon_s / float(len(candidates))
    left = slot_s
    right = 2.0 * slot_s
    current_chunk = max(
        0, int(math.floor(state.videos[state.curr].wall_s / state.duration_s))
    )
    best: Optional[DashletCandidate] = None
    best_gain = -1.0
    for candidate in candidates:
        gain = (
            candidate.expected_rebuffer(right, dt)
            - candidate.expected_rebuffer(left, dt)
        )
        if dashlet_precedes(
            candidate,
            best,
            gain,
            best_gain,
            horizon_s,
            state.curr,
            current_chunk,
            dt,
        ):
            best = candidate
            best_gain = gain
    if best is None:
        return None
    return Decision(
        best.video,
        best.chunk,
        detail=f"gain={best_gain:.6f},candidates={len(candidates)}",
    )


class GamoraPolicy:
    def __init__(self, checkpoint: Path):
        from rl.gamora_policy import adjust_decision, load_policy

        self.adjust_decision = adjust_decision
        self.policy = load_policy(str(checkpoint))
        if self.policy is None:
            raise FileNotFoundError(f"cannot load Gamora checkpoint: {checkpoint}")

    def select(self, state: ReplayState) -> Optional[Decision]:
        candidates: List[Dict[str, object]] = []
        duration = state.duration_s
        curr = state.curr

        def expected_leave(video: int, start: float) -> float:
            model = model_for(state, video, gamora=True)
            if model.total_len_s > start:
                return model.expect_interval(start, model.total_len_s)
            return max(0.0, state.manifest.chunk_count * duration - start)

        expected_video_starts: Dict[int, float] = {curr: 0.0}
        delay = 0.0
        for video in range(curr, state.config.download_video_count):
            if video > curr:
                expected_video_starts[video] = delay
            start = state.videos[video].wall_s if video == curr else 0.0
            delay += expected_leave(video, max(0.0, start))

        for video in range(curr, state.config.download_video_count):
            vs = state.videos[video]
            if vs.finished or vs.inflight:
                continue
            chunk = state.next_pending(video)
            if chunk >= state.manifest.chunk_count:
                continue
            model = model_for(state, video, gamora=True)
            chunk_start = float(chunk) * duration
            if video == curr:
                play_prob = (
                    1.0
                    if chunk_start <= vs.wall_s + 1e-12
                    else model.cond_survival(chunk_start, max(0.0, vs.wall_s))
                )
                expected_start = max(0.0, chunk_start - vs.played_s)
            else:
                play_prob = model.cond_survival(chunk_start, 0.0)
                expected_start = expected_video_starts[video] + chunk_start
            rep_mbits = [
                state.manifest.bits_for(rep, chunk) / 1e6
                for rep in range(len(state.manifest.rates_kbps))
            ]
            chunk_mbit = statistics.fmean(rep_mbits)
            candidates.append(
                {
                    "idx": len(candidates),
                    "video": video,
                    "chunk": chunk,
                    "priority": max(0, video - curr),
                    "play_prob": round(play_prob, 6),
                    "buffer": round(vs.buffered_s, 6),
                    "expected_start": round(expected_start, 6),
                    "last_rep": vs.last_rep,
                    "aoi": float(max(0, video - curr)),
                    "chunk_size_mbit": round(chunk_mbit, 6),
                    "download_time": round(
                        chunk_mbit / max(state.bandwidth_mbps, MIN_BW_MBPS),
                        6,
                    ),
                    "rep_chunk_mbits": [
                        round(rep_mbit, 6) for rep_mbit in rep_mbits
                    ],
                }
            )

        if not candidates:
            return None
        total_buffer = sum(float(candidate["buffer"]) for candidate in candidates)
        raw_state = {
            "version": 1,
            "curr": curr,
            "duration": round(duration, 6),
            "bandwidth_mbps": round(state.bandwidth_mbps, 6),
            "latency_s": round(state.config.latency_s, 6),
            "packet_loss": 0.0,
            "curr_buffer": round(state.videos[curr].buffered_s, 6),
            "total_buffer": round(total_buffer, 6),
            "buffer_max": round(duration * len(candidates), 6),
            "min_play_prob": round(state.config.min_play_prob, 6),
            "queue_size": len(candidates),
            "candidates": candidates,
            "rates_kbps": [
                round(rate_kbps, 3) for rate_kbps in state.manifest.rates_kbps
            ],
        }
        raw = self.policy.decide(raw_state)
        adjusted = self.adjust_decision(raw_state, raw)
        idx = max(0, min(int(adjusted.candidate), len(candidates) - 1))
        chosen = candidates[idx]
        return Decision(
            int(chosen["video"]),
            int(chosen["chunk"]),
            int(adjusted.rep),
            detail=f"candidate={idx},reason={adjusted.reason}",
        )


class PolicySet:
    def __init__(self, gamora_checkpoint: Path):
        self.gamora_checkpoint = gamora_checkpoint
        self.gamora: Optional[GamoraPolicy] = None

    def select(self, state: ReplayState) -> Optional[Decision]:
        if state.config.algorithm == "dashlet":
            return select_dashlet(state)
        if state.config.algorithm == "deload":
            return select_deload(state)
        if self.gamora is None:
            self.gamora = GamoraPolicy(self.gamora_checkpoint)
        return self.gamora.select(state)


@dataclass
class Event:
    log: str
    test_name: str
    group: int
    algorithm: str
    line: int
    log_ts: str
    switch_from: int
    current_video: int
    opportunity: str
    eligible: int
    excluded_reason: str
    inflight: str
    assumed: str
    selected_video: Optional[int]
    selected_chunk: Optional[int]
    mismatch: Optional[int]
    bandwidth_mbps: float
    duration_s: float
    detail: str


@dataclass
class Validation:
    line: int
    expected_video: int
    expected_chunk: int
    actual_video: int
    actual_chunk: int
    matched: int


@dataclass
class ReplayResult:
    log: Path
    test_name: str
    group: int
    algorithm: str
    events: List[Event]
    validations: List[Validation]
    model_switch_checks: int
    model_switch_mismatches: int


def format_inflight(items: Sequence[Tuple[int, int, int]]) -> str:
    return "|".join(f"V{video}C{chunk}R{rep}" for video, chunk, rep in items)


def policy_state_for_switch(
    state: ReplayState,
    old_video: int,
    opportunity: str,
) -> Tuple[Optional[ReplayState], str, str]:
    inflight = state.all_inflight()
    if any(video == old_video for video, _chunk, _rep in inflight):
        return None, "departing-video-inflight", ""
    if opportunity == "actual" and inflight:
        return None, "other-inflight", ""

    simulated = copy.deepcopy(state)
    assumed: List[str] = []
    if opportunity == "complete":
        for video, chunk, rep in simulated.all_inflight():
            simulated.complete(video, chunk, rep)
            assumed.append(f"complete:V{video}C{chunk}")
    elif opportunity == "pending":
        for video, chunk, _rep in simulated.all_inflight():
            simulated.discard_inflight_download(video, chunk)
            assumed.append(f"undownloaded:V{video}C{chunk}")
    elif opportunity == "pending-keep-buffer":
        for video, chunk, _rep in simulated.all_inflight():
            simulated.rollback(video, chunk)
            assumed.append(f"undownloaded-keep-buffer:V{video}C{chunk}")
    return simulated, "", "|".join(assumed)


def replay_log(
    log_path: Path,
    args: argparse.Namespace,
    policies: PolicySet,
) -> ReplayResult:
    raw_lines = log_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    lines = [clean_line(line) for line in raw_lines]
    config = parse_run_config(lines, args.dataset, args.gamora_latency_s)
    manifest = parse_video_manifest(str(config.manifest_root))
    models = build_switch_models(config)
    state = ReplayState(manifest=manifest, models=models, config=config)

    name_match = LOG_NAME_RE.match(log_path.name)
    group = int(name_match.group("group")) if name_match else 0
    test_name = name_match.group("test") if name_match else log_path.stem
    events: List[Event] = []
    validations: List[Validation] = []
    cancelled: Set[Tuple[int, int]] = set()
    request_count = 0
    switch_checks = 0
    switch_mismatches = 0

    for line_index, line in enumerate(lines):
        line_no = line_index + 1
        abr_match = ABR_UPDATE_RE.search(line)
        if abr_match:
            state.bandwidth_mbps = max(
                MIN_BW_MBPS, float(abr_match.group("bw"))
            )

        consumer_match = CONSUMER_RE.search(line)
        if consumer_match:
            apply_consumer_observation(state, consumer_match)

            video = int(consumer_match.group("video"))
            expected_switch = models[video].sampled_switch_s
            observed_switch = parse_clock(consumer_match.group("switch"))
            switch_checks += 1
            if abs(expected_switch - observed_switch) > 0.0015:
                switch_mismatches += 1

        cancel_match = CANCEL_RE.search(line)
        if cancel_match:
            cancelled.add(
                (int(cancel_match.group("video")), int(cancel_match.group("chunk")))
            )

        transport_match = TRANSPORT_RE.search(line)
        if transport_match:
            video = int(transport_match.group("video"))
            chunk = int(transport_match.group("chunk"))
            key = (video, chunk)
            if key in cancelled:
                state.rollback(video, chunk)
                cancelled.remove(key)
            else:
                state.complete(video, chunk)

        switch_match = SWITCH_RE.search(line)
        if switch_match:
            old_video = int(switch_match.group("video"))
            played = parse_clock(switch_match.group("played"))
            rebuf = parse_clock(switch_match.group("rebuf"))
            old = state.videos[old_video]
            old.played_s = played
            old.wall_s = played + max(0.0, rebuf - old.rebuf_base_s)
            old.finished = True
            state.cumulative_rebuf_s = rebuf
            state.curr = old_video + 1
            if state.curr < VIDEO_SIZE:
                new = state.videos[state.curr]
                new.played_s = 0.0
                new.wall_s = 0.0
                new.rebuf_base_s = rebuf

            if state.curr < PLAY_VIDEO_COUNT:
                active = state.all_inflight()
                simulated, reason, assumed = policy_state_for_switch(
                    state, old_video, args.opportunity
                )
                if simulated is not None and len(active) != 1:
                    reason = (
                        "no-inflight-reference"
                        if not active
                        else "multiple-inflight-references"
                    )
                    simulated = None
                decision = policies.select(simulated) if simulated else None
                selected = decision is not None
                mismatch = (
                    int(decision.video != active[0][0])
                    if decision is not None and len(active) == 1
                    else None
                )
                ts_match = LOG_TS_RE.search(line)
                events.append(
                    Event(
                        log=str(log_path),
                        test_name=test_name,
                        group=group,
                        algorithm=config.algorithm,
                        line=line_no,
                        log_ts=ts_match.group("ts") if ts_match else "",
                        switch_from=old_video,
                        current_video=state.curr,
                        opportunity=args.opportunity,
                        eligible=int(simulated is not None),
                        excluded_reason=reason,
                        inflight=format_inflight(active),
                        assumed=assumed,
                        selected_video=decision.video if selected else None,
                        selected_chunk=decision.chunk if selected else None,
                        mismatch=mismatch,
                        bandwidth_mbps=state.bandwidth_mbps,
                        duration_s=state.duration_s,
                        detail=decision.detail if decision else "",
                    )
                )

        request_match = REQUEST_RE.search(line)
        if request_match:
            video = int(request_match.group("video"))
            chunk = int(request_match.group("chunk"))
            rep = int(request_match.group("rep"))
            if (
                request_count > 0
                and len(validations) < args.validation_limit
                and not state.all_inflight()
                and state.curr < PLAY_VIDEO_COUNT
            ):
                validation_state = copy.deepcopy(state)
                expected = policies.select(validation_state)
                if expected is not None:
                    validations.append(
                        Validation(
                            line_no,
                            expected.video,
                            expected.chunk,
                            video,
                            chunk,
                            int((expected.video, expected.chunk) == (video, chunk)),
                        )
                    )
            state.videos[video].inflight[chunk] = rep
            request_count += 1

    return ReplayResult(
        log=log_path,
        test_name=test_name,
        group=group,
        algorithm=config.algorithm,
        events=events,
        validations=validations,
        model_switch_checks=switch_checks,
        model_switch_mismatches=switch_mismatches,
    )


def mean_ci95(values: Iterable[float]) -> Tuple[float, float]:
    data = [float(value) for value in values if math.isfinite(float(value))]
    if not data:
        return math.nan, math.nan
    mean = statistics.fmean(data)
    if len(data) <= 1:
        return mean, 0.0
    critical = (
        float(scipy_stats.t.ppf(0.975, len(data) - 1))
        if scipy_stats is not None
        else 1.96
    )
    return mean, critical * statistics.stdev(data) / math.sqrt(len(data))


def percent(value: float) -> str:
    return "n/a" if not math.isfinite(value) else f"{100.0 * value:.2f}%"


def mean_ci_text(mean: float, ci: float) -> str:
    if not math.isfinite(mean):
        return "n/a"
    return f"{100.0 * mean:.2f} ± {100.0 * ci:.2f}%"


def print_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    widths = [
        max(len(str(row[idx])) for row in [headers, *rows])
        for idx in range(len(headers))
    ]
    for row_no, row in enumerate([headers, *rows]):
        cells = [str(row[0]).ljust(widths[0])]
        cells.extend(
            str(row[idx]).rjust(widths[idx]) for idx in range(1, len(row))
        )
        print("  ".join(cells))
        if row_no == 0:
            print("  ".join("-" * width for width in widths))


def summary_rows(
    results: Sequence[ReplayResult],
    key_fn,
) -> List[List[str]]:
    grouped: Dict[str, List[ReplayResult]] = {}
    for result in results:
        grouped.setdefault(str(key_fn(result)), []).append(result)

    rows: List[List[str]] = []
    for key in sorted(grouped):
        subset = grouped[key]
        eligible = sum(event.eligible for result in subset for event in result.events)
        selected_events = [
            event
            for result in subset
            for event in result.events
            if event.mismatch is not None
        ]
        mismatch = sum(int(event.mismatch or 0) for event in selected_events)
        per_log = []
        for result in subset:
            values = [
                int(event.mismatch)
                for event in result.events
                if event.mismatch is not None
            ]
            if values:
                per_log.append(statistics.fmean(values))
        mean, ci = mean_ci95(per_log)
        validations = [
            validation
            for result in subset
            for validation in result.validations
        ]
        replay_match = (
            statistics.fmean(validation.matched for validation in validations)
            if validations
            else math.nan
        )
        model_checks = sum(result.model_switch_checks for result in subset)
        model_mismatches = sum(
            result.model_switch_mismatches for result in subset
        )
        model_match = (
            1.0 - model_mismatches / float(model_checks)
            if model_checks
            else math.nan
        )
        rows.append(
            [
                key,
                str(len(subset)),
                str(eligible),
                str(len(selected_events)),
                f"{mismatch}/{len(selected_events)}",
                percent(mismatch / len(selected_events))
                if selected_events
                else "n/a",
                mean_ci_text(mean, ci),
                percent(replay_match),
                percent(model_match),
            ]
        )
    return rows


def write_events(path: Path, results: Sequence[ReplayResult]) -> None:
    fields = list(Event.__dataclass_fields__)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for result in results:
            for event in result.events:
                writer.writerow(
                    {
                        field_name: getattr(event, field_name)
                        for field_name in fields
                    }
                )


def discover_logs(args: argparse.Namespace) -> List[Path]:
    root = args.stats_dir.resolve()
    if root.is_file():
        log_dir = root.parent
        logs = [root]
    else:
        log_dir = root / "run_logs" if (root / "run_logs").is_dir() else root
        logs = sorted(log_dir.glob("*.log"))
    selected: List[Path] = []
    patterns = args.test_name or ["Dashlet-*", "Deload-*", "Gamora-*"]
    for log in logs:
        match = LOG_NAME_RE.match(log.name)
        if not match:
            continue
        group = int(match.group("group"))
        test_name = match.group("test")
        if args.max_group is not None and group > args.max_group:
            continue
        if any(fnmatch.fnmatchcase(test_name, pattern) for pattern in patterns):
            selected.append(log)
    if not selected:
        raise FileNotFoundError(
            f"no matching run logs under {log_dir}; patterns={patterns}"
        )
    return sorted(
        selected,
        key=lambda path: (
            int(LOG_NAME_RE.match(path.name).group("group")),
            LOG_NAME_RE.match(path.name).group("test"),
        ),
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Replay xplayer logs and evaluate hypothetical preload decisions "
            "at video switches."
        )
    )
    parser.add_argument(
        "stats_dir",
        type=Path,
        help=(
            "result directory containing run_logs, a run_logs directory, "
            "or one .log file"
        ),
    )
    parser.add_argument(
        "--test-name",
        action="append",
        help=(
            "test-name glob; repeatable. Default: Dashlet-*, Deload-*, Gamora-*"
        ),
    )
    parser.add_argument("--max-group", type=int)
    parser.add_argument(
        "--opportunity",
        choices=("complete", "pending", "pending-keep-buffer", "actual"),
        default="pending",
        help=(
            "counterfactual treatment of a non-departing inflight chunk; "
            "default: pending (the chunk and its partial buffer remain "
            "undownloaded)"
        ),
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        help="override dataset root containing video_set/manifest.mpd",
    )
    parser.add_argument(
        "--gamora-model",
        type=Path,
        default=DEFAULT_GAMORA_MODEL,
        help=(
            "Gamora checkpoint; default: "
            "script/rl/models/gamora/policy.pt"
        ),
    )
    parser.add_argument(
        "--gamora-latency-s",
        type=float,
        help=(
            "override Gamora header RTT input; default infers twice the "
            "minimum BDP-delay value printed in the log"
        ),
    )
    parser.add_argument(
        "--validation-limit",
        type=int,
        default=5,
        help="maximum real request opportunities replayed per log; default: 5",
    )
    parser.add_argument(
        "--events-csv",
        type=Path,
        help="write one row per switch, including exclusions and decisions",
    )
    parser.add_argument(
        "--show-events",
        action="store_true",
        help="print every eligible switch decision",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.validation_limit < 0:
        raise ValueError("--validation-limit must be non-negative")
    logs = discover_logs(args)
    policies = PolicySet(args.gamora_model.resolve())
    results: List[ReplayResult] = []
    for index, log in enumerate(logs, start=1):
        try:
            result = replay_log(log, args, policies)
        except Exception as exc:
            raise RuntimeError(f"failed to replay {log}: {exc}") from exc
        results.append(result)
        print(
            f"\r[Replay] {index}/{len(logs)} {result.test_name} "
            f"group={result.group}",
            end="",
            flush=True,
        )
    print()

    headers = [
        "Test name",
        "Logs",
        "Eligible",
        "Selected",
        "Mismatch",
        "Pooled",
        "Mean ± 95%CI",
        "Replay match",
        "Model match",
    ]
    print(f"\nOpportunity: {args.opportunity}")
    print_table(headers, summary_rows(results, lambda result: result.test_name))

    if len({result.algorithm for result in results}) > 1:
        print("\nAggregated by preload algorithm")
        print_table(
            [headers[0].replace("Test name", "Algorithm"), *headers[1:]],
            summary_rows(
                results,
                lambda result: result.algorithm.capitalize(),
            ),
        )

    if args.show_events:
        print("\nSwitch decisions")
        event_rows: List[List[str]] = []
        for result in results:
            for event in result.events:
                if not event.eligible:
                    continue
                selected = (
                    f"V{event.selected_video}C{event.selected_chunk}"
                    if event.selected_video is not None
                    else "idle"
                )
                event_rows.append(
                    [
                        event.test_name,
                        str(event.group),
                        f"V{event.switch_from}->V{event.current_video}",
                        event.inflight or "-",
                        event.assumed or "-",
                        selected,
                        str(event.mismatch) if event.mismatch is not None else "-",
                    ]
                )
        print_table(
            ["Test name", "Group", "Switch", "Inflight", "Assumption", "Output", "Mismatch"],
            event_rows,
        )

    if args.events_csv:
        write_events(args.events_csv, results)
        print(f"\nEvents: {args.events_csv}")

    validation_mismatches = [
        (result, validation)
        for result in results
        for validation in result.validations
        if not validation.matched
    ]
    if validation_mismatches:
        print("\nReplay validation mismatches")
        print_table(
            ["Test name", "Group", "Line", "Expected", "Actual"],
            [
                [
                    result.test_name,
                    str(result.group),
                    str(validation.line),
                    f"V{validation.expected_video}C{validation.expected_chunk}",
                    f"V{validation.actual_video}C{validation.actual_chunk}",
                ]
                for result, validation in validation_mismatches
            ],
        )

    excluded = [
        event
        for result in results
        for event in result.events
        if not event.eligible
    ]
    no_selection = [
        event
        for result in results
        for event in result.events
        if event.eligible and event.selected_video is None
    ]
    print(
        f"\nExcluded departing-video inflight: "
        f"{sum(event.excluded_reason == 'departing-video-inflight' for event in excluded)}"
        f"; other inflight: "
        f"{sum(event.excluded_reason == 'other-inflight' for event in excluded)}"
        f"; no inflight reference: "
        f"{sum(event.excluded_reason == 'no-inflight-reference' for event in excluded)}"
        f"; multiple inflight references: "
        f"{sum(event.excluded_reason == 'multiple-inflight-references' for event in excluded)}"
        f"; no policy output: {len(no_selection)}"
    )
    if any(result.algorithm == "gamora" for result in results):
        print(f"Gamora model: {args.gamora_model.resolve()}")
        print(
            "Gamora latency input: "
            + (
                f"fixed at {args.gamora_latency_s:.6f}s"
                if args.gamora_latency_s is not None
                else "inferred as 2 × min(wifi, cellular) BDP delay"
            )
        )


if __name__ == "__main__":
    main()
