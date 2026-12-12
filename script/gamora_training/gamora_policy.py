#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared policy code for the Gamora baseline.

The C player sends one JSON object per decision.  The model scores every
candidate chunk and bitrate pair, then returns the best valid pair.
If no checkpoint is available, the same entrypoint falls back to a small
Dashlet-style expert so experiments remain runnable.
"""

from __future__ import annotations

import json
import itertools
import math
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple


GAMORA_REBUF_WEIGHT = 1.85
GAMORA_STARTUP_WEIGHT = 0.5
GAMORA_EXPERT_PROPORTION = 0.5
CANDIDATE_FEATURE_DIM = 13
GLOBAL_FEATURE_DIM = 7
GAMORA_LEGACY_POLICY_ARCH = "mlp_v0"
GAMORA_SEPARATE_POLICY_ARCH = "cnn_fc_v1"
GAMORA_IDLE_POLICY_ARCH = "joint_cnn_fc_v2"
GAMORA_POLICY_ARCH = "joint_cnn_fc_v3"
DASHLET_HORIZON_CHUNKS = 5
DASHLET_NORM_DURATION_S = 2.0
DASHLET_EPS = 1e-9
_DASHLET_MPC_SEQUENCE_CACHE = {}


@dataclass
class GamoraDecision:
    candidate: int
    rep: int
    source: str
    raw_candidate: Optional[int] = None
    raw_rep: Optional[int] = None
    adjusted: bool = False
    reason: str = "policy"

    def to_json(self) -> str:
        raw_candidate = self.candidate if self.raw_candidate is None else self.raw_candidate
        raw_rep = self.rep if self.raw_rep is None else self.raw_rep
        return json.dumps(
            {"candidate": int(self.candidate), "rep": int(self.rep),
             "source": self.source,
             "raw_candidate": int(raw_candidate),
             "raw_rep": int(raw_rep),
             "adjusted": 1 if self.adjusted else 0,
             "reason": self.reason},
            separators=(",", ":"),
        )


def clamp(v: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, v))


def clamp_float(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def safe_float(value, default: float = 0.0) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def fit_feature_dim(values: Sequence[float], dim: Optional[int]) -> List[float]:
    out = [float(x) for x in values]
    if dim is None:
        return out
    dim = max(0, int(dim))
    if len(out) >= dim:
        return out[:dim]
    return out + [0.0] * (dim - len(out))


def build_policy_net(max_rates: int,
                     hidden: int,
                     candidate_feature_dim: int,
                     global_feature_dim: int,
                     include_value: bool = False,
                     arch: str = GAMORA_POLICY_ARCH):
    import torch.nn as nn

    max_rates = max(1, int(max_rates))
    hidden = max(1, int(hidden))
    candidate_feature_dim = max(1, int(candidate_feature_dim))
    global_feature_dim = max(1, int(global_feature_dim))

    def mlp_head(input_dim: int, output_dim: int) -> nn.Sequential:
        return nn.Sequential(
            nn.Linear(input_dim, hidden), nn.ReLU(),
            nn.Linear(hidden, hidden), nn.ReLU(),
            nn.Linear(hidden, output_dim),
        )

    class CNNFCHead(nn.Module):
        def __init__(self, input_dim: int, output_dim: int,
                     fc_layers: int = 8):
            super().__init__()
            self.conv = nn.Sequential(
                nn.Conv1d(1, hidden, kernel_size=3, padding=1),
                nn.ReLU(),
                nn.Conv1d(hidden, hidden, kernel_size=3, padding=1),
                nn.ReLU(),
            )
            layers = []
            in_dim = hidden * input_dim
            fc_layers = max(1, int(fc_layers))
            for _ in range(fc_layers - 1):
                layers.append(nn.Linear(in_dim, hidden))
                layers.append(nn.ReLU())
                in_dim = hidden
            layers.append(nn.Linear(in_dim, output_dim))
            self.fc = nn.Sequential(*layers)

        def forward(self, x):
            if x.dim() != 2:
                x = x.reshape(x.shape[0], -1)
            y = self.conv(x.unsqueeze(1)).flatten(1)
            return self.fc(y)

    class Net(nn.Module):
        def __init__(self):
            super().__init__()
            self.arch = arch
            if arch in (GAMORA_POLICY_ARCH, GAMORA_IDLE_POLICY_ARCH):
                self.joint = CNNFCHead(
                    candidate_feature_dim + global_feature_dim, 1)
                if arch == GAMORA_IDLE_POLICY_ARCH:
                    self.idle = CNNFCHead(global_feature_dim, 1)
                if include_value:
                    self.value = CNNFCHead(global_feature_dim, 1)
            elif arch == GAMORA_LEGACY_POLICY_ARCH:
                self.cand = mlp_head(candidate_feature_dim, 1)
                self.rep = mlp_head(global_feature_dim, max_rates)
                if include_value:
                    self.value = nn.Sequential(
                        nn.Linear(global_feature_dim, hidden), nn.ReLU(),
                        nn.Linear(hidden, 1),
                    )
            else:
                self.cand = CNNFCHead(candidate_feature_dim, 1)
                self.rep = CNNFCHead(global_feature_dim, max_rates)
                if include_value:
                    self.value = CNNFCHead(global_feature_dim, 1)

        def joint_logits(self, pair_x, glob_x):
            if pair_x.dim() == 3:
                cand_cnt, rate_cnt, _ = pair_x.shape
                glob = glob_x.reshape(1, 1, -1).expand(
                    cand_cnt, rate_cnt, -1)
                joined = self._cat_candidate_global(pair_x, glob)
                pair_logits = self.joint(joined.reshape(
                    cand_cnt * rate_cnt, -1)).reshape(cand_cnt, rate_cnt)
            elif pair_x.dim() == 4:
                bsz, cand_cnt, rate_cnt, _ = pair_x.shape
                glob = glob_x.reshape(bsz, 1, 1, -1).expand(
                    -1, cand_cnt, rate_cnt, -1)
                joined = self._cat_candidate_global(pair_x, glob)
                pair_logits = self.joint(joined.reshape(
                    bsz * cand_cnt * rate_cnt, -1)).reshape(
                        bsz, cand_cnt, rate_cnt)
            else:
                raise ValueError("pair tensor must be 3-D or 4-D")
            return pair_logits

        @staticmethod
        def _cat_candidate_global(cand_x, glob_x):
            import torch
            return torch.cat((cand_x, glob_x), dim=-1)

        def forward(self, cand_x, glob_x):
            if self.arch in (GAMORA_POLICY_ARCH, GAMORA_IDLE_POLICY_ARCH):
                pair_logits = self.joint_logits(cand_x, glob_x)
                if self.arch == GAMORA_IDLE_POLICY_ARCH:
                    idle_logits = self.idle(glob_x).squeeze(-1)
                    if include_value:
                        return (pair_logits, idle_logits,
                                self.value(glob_x).squeeze(-1))
                    return pair_logits, idle_logits
                if include_value:
                    return pair_logits, self.value(glob_x).squeeze(-1)
                return pair_logits

            cand_logits = self.cand(cand_x).squeeze(-1)
            rep_logits = self.rep(glob_x)
            if include_value:
                return cand_logits, rep_logits, self.value(glob_x).squeeze(-1)
            return cand_logits, rep_logits

    return Net()


def parse_state(raw: str) -> Dict:
    state = json.loads(raw)
    if not isinstance(state.get("candidates"), list):
        state["candidates"] = []
    if not isinstance(state.get("rates_kbps"), list):
        state["rates_kbps"] = []
    return state


def estimate_download_time_s(state: Dict, cand: Dict, rep: int) -> float:
    rates = [safe_float(x) for x in state.get("rates_kbps", [])]
    dur = max(1e-6, safe_float(state.get("duration", 1.0), 1.0))
    bw = max(0.01, safe_float(state.get("bandwidth_mbps", 0.01), 0.01))
    if rates:
        rep = clamp(rep, 0, len(rates) - 1)
        rep_sizes = cand.get("rep_chunk_mbits", [])
        if isinstance(rep_sizes, list) and rep < len(rep_sizes):
            size_mbit = max(0.0, safe_float(rep_sizes[rep], 0.0))
            if size_mbit > 0.0:
                return max(1e-6, size_mbit / bw)
        bits = rates[rep] * 1000.0 * dur
        return max(1e-6, bits / (bw * 1e6))
    return max(1e-6, safe_float(cand.get("download_time", dur), dur))


def safe_rep_for_bandwidth(state: Dict, rep: int, safety: float = 0.90) -> int:
    rates = [safe_float(x) for x in state.get("rates_kbps", [])]
    if not rates:
        return max(0, rep)
    bw_kbps = max(10.0, safe_float(state.get("bandwidth_mbps", 0.01), 0.01) * 1000.0)
    limit = bw_kbps * safety
    safe = 0
    for i, rate in enumerate(rates):
        if rate <= limit:
            safe = i
    return min(clamp(rep, 0, len(rates) - 1), safe)


def queue_budget_s(state: Dict, priority: int) -> float:
    candidates = state.get("candidates", [])
    dur = max(1e-6, safe_float(state.get("duration", 1.0), 1.0))
    buffer_max = safe_float(
        state.get("buffer_max", dur * max(1, len(candidates))),
        dur * max(1, len(candidates)),
    )
    if buffer_max <= 0.0:
        buffer_max = dur * max(1, len(candidates))

    priorities = []
    for cand in candidates:
        p = int(max(0.0, safe_float(cand.get("priority", 0), 0.0)))
        priorities.append(p)
    if not priorities:
        return buffer_max

    weights = {p: 1.0 / (1.0 + float(p)) for p in set(priorities)}
    total = sum(weights[p] * priorities.count(p) for p in weights)
    if total <= 0.0:
        return buffer_max
    budget = buffer_max * weights.get(max(0, priority), 1.0) / total
    return max(dur, budget)


def candidate_eligible(state: Dict, cand: Dict) -> Tuple[bool, str]:
    curr = int(safe_float(state.get("curr", 0), 0.0))
    video = int(safe_float(cand.get("video", curr), float(curr)))
    priority = int(max(0, video - curr))
    priority = int(safe_float(cand.get("priority", priority), priority))
    play_prob = clamp_float(
        safe_float(cand.get("play_prob", 1.0), 1.0), 0.0, 1.0)
    min_prob = clamp_float(
        safe_float(state.get("min_play_prob", 0.1), 0.1), 0.0, 1.0)
    if play_prob + 1e-12 < min_prob:
        return False, "low-prob"

    buffer_s = max(0.0, safe_float(cand.get("buffer", 0.0), 0.0))
    if buffer_s >= queue_budget_s(state, priority) - 1e-12:
        return False, "budget"
    return True, "eligible"


def best_candidate_by_abm(state: Dict, rep: int) -> Tuple[int, str]:
    candidates = state.get("candidates", [])
    if not candidates:
        return -1, "no-candidates"

    curr = int(safe_float(state.get("curr", 0), 0.0))
    dur = max(1e-6, safe_float(state.get("duration", 1.0), 1.0))
    best_i = -1
    best_score = -1e30
    best_reason = "abm-best"
    for i, cand in enumerate(candidates):
        video = int(safe_float(cand.get("video", curr), float(curr)))
        priority = int(max(0, video - curr))
        priority = int(safe_float(cand.get("priority", priority), priority))
        eligible, _ = candidate_eligible(state, cand)
        if not eligible:
            continue

        p = clamp_float(safe_float(cand.get("play_prob", 1.0), 1.0), 0.0, 1.0)
        buffer_s = max(0.0, safe_float(cand.get("buffer", 0.0), 0.0))
        expected_start = max(0.0, safe_float(cand.get("expected_start", 0.0), 0.0))
        download_s = estimate_download_time_s(state, cand, rep)
        deadline_slack = expected_start + buffer_s - download_s
        urgency = 1.0 / (1.0 + max(0.0, deadline_slack))
        locality = 1.0 / (1.0 + max(0, priority))
        score = 4.0 * p + 2.0 * urgency + locality - 0.10 * priority
        if video == curr:
            score += 0.50
        if score > best_score:
            best_score = score
            best_i = i
            best_reason = "abm-best"

    if best_i < 0:
        return -1, "no-eligible"
    return best_i, best_reason


def adjust_decision(state: Dict, decision: GamoraDecision) -> GamoraDecision:
    candidates = state.get("candidates", [])
    rates = state.get("rates_kbps", [])
    if not candidates:
        return decision

    raw_candidate = clamp(int(decision.candidate), 0, len(candidates) - 1)
    raw_rep = clamp(int(decision.rep), 0, max(0, len(rates) - 1)) if rates else max(0, int(decision.rep))
    cand_idx = raw_candidate
    rep = safe_rep_for_bandwidth(state, raw_rep)
    reason = "policy"

    curr = int(safe_float(state.get("curr", 0), 0.0))
    curr_buffer = max(0.0, safe_float(state.get("curr_buffer", 0.0), 0.0))
    chosen = candidates[cand_idx]
    chosen_video = int(safe_float(chosen.get("video", curr), float(curr)))
    chosen_priority = int(max(0, chosen_video - curr))
    chosen_priority = int(safe_float(
        chosen.get("priority", chosen_priority), chosen_priority))

    current_idx = -1
    for i, cand in enumerate(candidates):
        eligible, _ = candidate_eligible(state, cand)
        if (eligible
                and int(safe_float(cand.get("video", curr), float(curr))) == curr):
            current_idx = i
            break

    if current_idx >= 0 and chosen_video != curr:
        future_download_s = estimate_download_time_s(state, chosen, rep)
        current_buffer_s = curr_buffer
        if future_download_s > current_buffer_s + 1e-12:
            cand_idx = current_idx
            reason = "current-buffer"

    chosen = candidates[cand_idx]
    chosen_video = int(safe_float(chosen.get("video", curr), float(curr)))
    chosen_priority = int(max(0, chosen_video - curr))
    chosen_priority = int(safe_float(
        chosen.get("priority", chosen_priority), chosen_priority))
    eligible, filter_reason = candidate_eligible(state, chosen)
    if not eligible:
        fallback_idx, fallback_reason = best_candidate_by_abm(state, rep)
        if fallback_idx >= 0:
            cand_idx = fallback_idx
            reason = fallback_reason
        else:
            cand_idx = raw_candidate
            reason = "no-eligible-" + filter_reason

    chosen = candidates[cand_idx]
    chosen_video = int(safe_float(chosen.get("video", curr), float(curr)))
    chosen_chunk = int(safe_float(chosen.get("chunk", 0), 0.0))
    if chosen_video == 0 and chosen_chunk == 0 and rep != 0:
        rep = 0
        reason = "initial-chunk"

    adjusted = cand_idx != raw_candidate or rep != raw_rep
    return GamoraDecision(
        cand_idx, rep, decision.source,
        raw_candidate=raw_candidate,
        raw_rep=raw_rep,
        adjusted=adjusted,
        reason=reason if adjusted else "policy",
    )


def candidate_features(state: Dict,
                       cand: Dict,
                       dim: Optional[int] = CANDIDATE_FEATURE_DIM,
                       rep: Optional[int] = None) -> List[float]:
    curr = safe_float(state.get("curr", 0), 0.0)
    dur = max(1e-6, safe_float(state.get("duration", 1.0), 1.0))
    bw = max(0.01, safe_float(state.get("bandwidth_mbps", 0.01), 0.01))
    video = safe_float(cand.get("video", curr), curr)
    chunk = safe_float(cand.get("chunk", 0), 0.0)
    play_prob = safe_float(cand.get("play_prob", 1.0), 1.0)
    buffer_s = max(0.0, safe_float(cand.get("buffer", 0.0), 0.0))
    last_rep = safe_float(cand.get("last_rep", 0), 0.0)
    queue_size = safe_float(
        state.get("queue_size", len(state.get("candidates", []))),
        float(len(state.get("candidates", []))),
    )
    latency_s = max(0.0, safe_float(
        state.get("latency_s", state.get("latency", 0.0)), 0.0))
    packet_loss = clamp_float(safe_float(
        state.get("packet_loss", state.get("loss", 0.0)), 0.0), 0.0, 1.0)
    aoi = max(0.0, safe_float(
        cand.get("aoi", cand.get("priority", video - curr)), video - curr))
    chunk_size_mbit = max(0.0, safe_float(
        cand.get("chunk_size_mbit", cand.get("chunk_size", 0.0)), 0.0))
    download_time = max(0.0, safe_float(
        cand.get("download_time", cand.get("download_time_s", 0.0)), 0.0))
    selected_rep = 0.0
    rates = state.get("rates_kbps", [])
    if rep is not None and rates:
        rep = clamp(int(rep), 0, len(rates) - 1)
        selected_rep = float(rep) / float(max(1, len(rates) - 1))
        rep_sizes = cand.get("rep_chunk_mbits", [])
        if isinstance(rep_sizes, list) and rep < len(rep_sizes):
            rep_size = max(0.0, safe_float(rep_sizes[rep], 0.0))
        else:
            rep_size = max(0.0, safe_float(rates[rep], 0.0)) * dur / 1000.0
        if rep_size > 0.0:
            chunk_size_mbit = rep_size
            download_time = rep_size / bw

    # Keep the first seven entries unchanged for old 7-D checkpoints.
    features = [
        (video - curr) / 10.0,
        chunk / 20.0,
        max(0.0, min(1.0, play_prob)),
        buffer_s / dur / 10.0,
        last_rep / 16.0,
        math.log(max(bw, 0.01)),
        queue_size / 10.0,
        min(latency_s, 5.0) / 5.0,
        packet_loss,
        aoi / 10.0,
        math.log1p(chunk_size_mbit),
        download_time / dur / 10.0,
        selected_rep,
    ]
    return fit_feature_dim(features, dim)


def global_features(state: Dict,
                    dim: Optional[int] = GLOBAL_FEATURE_DIM) -> List[float]:
    bw = max(0.01, safe_float(state.get("bandwidth_mbps", 0.01), 0.01))
    dur = max(1e-6, safe_float(state.get("duration", 1.0), 1.0))
    curr = safe_float(state.get("curr", 0), 0.0)
    queue_size = safe_float(
        state.get("queue_size", len(state.get("candidates", []))),
        float(len(state.get("candidates", []))),
    )
    latency_s = max(0.0, safe_float(
        state.get("latency_s", state.get("latency", 0.0)), 0.0))
    packet_loss = clamp_float(safe_float(
        state.get("packet_loss", state.get("loss", 0.0)), 0.0), 0.0, 1.0)
    total_buffer = max(0.0, safe_float(state.get("total_buffer", 0.0), 0.0))
    buffer_max = max(1e-6, safe_float(state.get("buffer_max", dur), dur))

    # Keep the first four entries unchanged for old 4-D checkpoints.
    features = [
        math.log(max(bw, 0.01)),
        dur / 10.0,
        curr / 100.0,
        queue_size / 10.0,
        min(latency_s, 5.0) / 5.0,
        packet_loss,
        total_buffer / buffer_max,
    ]
    return fit_feature_dim(features, dim)


def dashlet_candidate_threshold(state: Dict) -> float:
    rates = [
        safe_float(rate, 0.0)
        for rate in state.get("rates_kbps", [])
        if safe_float(rate, 0.0) > 0.0
    ]
    if not rates:
        return 1.0

    duration_s = max(
        DASHLET_EPS, safe_float(state.get("duration", 1.0), 1.0))
    min_reward = min(rates) / 1000.0 * duration_s
    min_reward /= DASHLET_NORM_DURATION_S
    return min_reward / max(max(rates) / 1000.0, DASHLET_EPS)


def dashlet_proxy_expected_rebuffer(cand: Dict, finish_s: float) -> float:
    play_prob = clamp_float(
        safe_float(cand.get("play_prob", 1.0), 1.0), 0.0, 1.0)
    expected_start_s = max(
        0.0, safe_float(cand.get("expected_start", 0.0), 0.0))
    return play_prob * max(0.0, finish_s - expected_start_s)


def dashlet_candidate_metrics(state: Dict, cand: Dict,
                              slot_s: float,
                              horizon_s: float,
                              threshold: float) -> Tuple[bool, float, float,
                                                          float]:
    penalty_horizon = safe_float(
        cand.get("dashlet_penalty_horizon"), -1.0)
    if penalty_horizon < 0.0:
        penalty_horizon = dashlet_proxy_expected_rebuffer(cand, horizon_s)

    gain = safe_float(cand.get("dashlet_gain"), -1.0)
    if gain < 0.0:
        early = dashlet_proxy_expected_rebuffer(cand, slot_s)
        late = dashlet_proxy_expected_rebuffer(cand, 2.0 * slot_s)
        gain = max(0.0, late - early)

    included_value = cand.get("dashlet_included")
    included = (bool(included_value) if included_value is not None
                else penalty_horizon > threshold)
    mean_start_s = max(0.0, safe_float(
        cand.get("dashlet_mean_start", cand.get("expected_start", 0.0)),
        0.0))
    return included, gain, penalty_horizon, mean_start_s


def dashlet_mpc_sequences(rate_count: int, horizon: int):
    import numpy as np

    key = (int(rate_count), int(horizon))
    cached = _DASHLET_MPC_SEQUENCE_CACHE.get(key)
    if cached is None:
        cached = np.asarray(
            list(itertools.product(range(rate_count), repeat=horizon)),
            dtype=np.int16,
        )
        _DASHLET_MPC_SEQUENCE_CACHE[key] = cached
    return cached


def dashlet_mpc_expected_rebuffer(samples, thresholds, np):
    values = np.asarray(samples, dtype=np.float64)
    if values.size == 0:
        values = np.asarray([0.0], dtype=np.float64)
    values = np.sort(np.maximum(values, 0.0))
    prefix = np.concatenate((np.asarray([0.0]), np.cumsum(values)))
    idx = np.searchsorted(values, thresholds, side="right")
    return (idx * thresholds - prefix[idx]) / float(values.size)


def dashlet_mpc_choose_rep(state: Dict, ordered_indices: Sequence[int]) -> int:
    import numpy as np

    rates = [safe_float(x, 0.0) for x in state.get("rates_kbps", [])]
    candidates = state.get("candidates", [])
    action_queue = [
        candidates[int(i)] for i in ordered_indices
        if 0 <= int(i) < len(candidates)
    ]
    if not rates or not action_queue:
        return 0

    # The action space exposes only each video's next pending chunk, whereas
    # Dashlet's MPC evaluates the complete greedy buffer sequence. Promote the
    # selected executable action to the head, then retain the full sequence as
    # lookahead so quality gains can be amortized across subsequent chunks.
    selected = action_queue[0]
    target_key = (
        int(safe_float(selected.get("video", 0), 0.0)),
        max(0, int(safe_float(selected.get("chunk", 0), 0.0))),
    )
    queue = [selected]
    full_queue = state.get("dashlet_mpc_queue", [])
    if isinstance(full_queue, list):
        for cand in full_queue:
            if not isinstance(cand, dict):
                continue
            key = (
                int(safe_float(cand.get("video", 0), 0.0)),
                max(0, int(safe_float(cand.get("chunk", 0), 0.0))),
            )
            if key == target_key:
                continue
            queue.append(cand)
    if len(queue) == 1:
        queue.extend(action_queue[1:])
    queue = queue[:DASHLET_HORIZON_CHUNKS]

    duration_s = max(
        DASHLET_EPS, safe_float(state.get("duration", 1.0), 1.0))
    bandwidth_mbps = max(
        0.01, safe_float(state.get("bandwidth_mbps", 0.01), 0.01))
    frame_rate = max(1.0, safe_float(state.get("frame_rate", 30.0), 30.0))
    rates_mbps = np.asarray(rates, dtype=np.float64) / 1000.0
    sequences = dashlet_mpc_sequences(len(rates), len(queue))
    sequence_count = sequences.shape[0]

    elapsed_s = np.zeros(sequence_count, dtype=np.float64)
    quality = np.zeros(sequence_count, dtype=np.float64)
    stall = np.zeros(sequence_count, dtype=np.float64)
    startup_stall = np.zeros(sequence_count, dtype=np.float64)
    smooth = np.zeros(sequence_count, dtype=np.float64)

    videos = {
        int(safe_float(cand.get("video", 0), 0.0))
        for cand in queue
    }
    buffers = {}
    thresholds = {}
    last_reps = {}
    start_samples = state.get("dashlet_start_samples", {})
    starts_by_video = {}
    for video in videos:
        matching = next(
            cand for cand in queue
            if int(safe_float(cand.get("video", 0), 0.0)) == video
        )
        buffers[video] = max(
            0.0, safe_float(matching.get("buffer", 0.0), 0.0))
        thresholds[video] = np.zeros(sequence_count, dtype=np.float64)
        last = int(safe_float(matching.get("last_rep", -1), -1.0))
        last_reps[video] = np.full(sequence_count, last, dtype=np.int16)
        values = (start_samples.get(video)
                  if isinstance(start_samples, dict) else None)
        if values is None and isinstance(start_samples, dict):
            values = start_samples.get(str(video))
        if not values:
            expected_chunk_start = max(0.0, safe_float(
                matching.get("expected_start", 0.0), 0.0))
            chunk = max(0, int(safe_float(
                matching.get("chunk", 0), 0.0)))
            values = [max(0.0, expected_chunk_start - chunk * duration_s)]
        starts_by_video[video] = values

    for pos, cand in enumerate(queue):
        video = int(safe_float(cand.get("video", 0), 0.0))
        chunk = max(0, int(safe_float(cand.get("chunk", 0), 0.0)))
        reps = sequences[:, pos]
        bitrate_mbps = rates_mbps[reps]
        start_s = elapsed_s
        download_s = bitrate_mbps * duration_s / bandwidth_mbps
        end_s = start_s + download_s
        playable_s = buffers[video]

        old_threshold = thresholds[video]
        old_rebuffer = dashlet_mpc_expected_rebuffer(
            starts_by_video[video], old_threshold, np)
        if chunk == 0:
            first_fraction = min(1.0, 1.0 / (frame_rate * duration_s))
            first_threshold = start_s + download_s * first_fraction
            first_threshold -= playable_s
            raises_threshold = first_threshold > old_threshold + 1e-12
            next_threshold = np.where(
                raises_threshold, first_threshold, old_threshold)
            next_rebuffer = dashlet_mpc_expected_rebuffer(
                starts_by_video[video], next_threshold, np)
            startup_delta = np.where(
                raises_threshold, next_rebuffer - old_rebuffer, 0.0)
            startup_delta = np.maximum(startup_delta, 0.0)
            stall += startup_delta
            startup_stall += startup_delta
            old_threshold = next_threshold
            old_rebuffer = next_rebuffer

        chunk_threshold = end_s - playable_s
        raises_threshold = chunk_threshold > old_threshold + 1e-12
        next_threshold = np.where(
            raises_threshold, chunk_threshold, old_threshold)
        next_rebuffer = dashlet_mpc_expected_rebuffer(
            starts_by_video[video], next_threshold, np)
        stall_delta = np.where(
            raises_threshold, next_rebuffer - old_rebuffer, 0.0)
        stall += np.maximum(stall_delta, 0.0)
        thresholds[video] = next_threshold

        previous = last_reps[video]
        has_previous = (previous >= 0) & (previous < len(rates))
        previous_clamped = np.clip(previous, 0, len(rates) - 1)
        smooth += np.where(
            has_previous,
            np.abs(bitrate_mbps - rates_mbps[previous_clamped]),
            0.0,
        )
        last_reps[video] = reps.astype(np.int16, copy=False)
        buffers[video] = playable_s + duration_s
        quality += (
            bitrate_mbps * duration_s / DASHLET_NORM_DURATION_S
        )
        elapsed_s = end_s

    rebuffer_penalty = max(max(rates_mbps), DASHLET_EPS)
    score = quality - rebuffer_penalty * (stall + startup_stall) - smooth
    best = int(np.argmax(score))
    return int(sequences[best, 0])


def expert_decision(state: Dict) -> GamoraDecision:
    candidates = state.get("candidates", [])
    rates = state.get("rates_kbps", [])
    if not candidates or not rates:
        return GamoraDecision(0, 0, "dashlet-empty")

    duration_s = max(
        DASHLET_EPS, safe_float(state.get("duration", 1.0), 1.0))
    horizon_s = max(duration_s, safe_float(
        state.get("dashlet_horizon_s"),
        DASHLET_HORIZON_CHUNKS * duration_s))
    threshold = max(0.0, safe_float(
        state.get("dashlet_threshold"), dashlet_candidate_threshold(state)))

    has_annotated_count = "dashlet_candidate_count" in state
    annotated_count = int(safe_float(
        state.get("dashlet_candidate_count"), 0.0))
    initial_count = max(1, annotated_count or len(candidates))
    slot_s = horizon_s / float(initial_count)

    metrics = [
        dashlet_candidate_metrics(
            state, cand, slot_s, horizon_s, threshold)
        for cand in candidates
    ]
    included_indices = [i for i, values in enumerate(metrics) if values[0]]
    candidate_count = (annotated_count if has_annotated_count
                       else len(included_indices))

    # The xplayer Dashlet selector returns no request for an empty candidate
    # set. Gamora has no idle request action, so retain an urgent request.
    curr = int(safe_float(state.get("curr", 0), 0.0))
    visible_indices = [
        i for i, cand in enumerate(candidates)
        if int(safe_float(cand.get("video", curr), float(curr)))
        < curr + DASHLET_HORIZON_CHUNKS
    ]
    pool = included_indices or visible_indices or list(range(len(candidates)))

    def rank(i: int):
        cand = candidates[i]
        _included, gain, penalty, mean_start = metrics[i]
        video = int(safe_float(cand.get("video", curr), float(curr)))
        chunk = max(0, int(safe_float(cand.get("chunk", 0), 0.0)))
        distance = int(safe_float(
            cand.get("dashlet_distance", max(0, video - curr) + chunk),
            max(0, video - curr) + chunk))
        return (gain, penalty, -distance, -mean_start, -video, -chunk)

    supplied_order = state.get("dashlet_ordered_candidates", [])
    order = []
    seen = set()
    if isinstance(supplied_order, list):
        for value in supplied_order:
            idx = int(safe_float(value, -1.0))
            if idx in seen or idx not in pool:
                continue
            order.append(idx)
            seen.add(idx)
    if not order:
        order = sorted(pool, key=rank, reverse=True)

    best_i = order[0]
    # xplayer returns no request for an empty Dashlet candidate set. Training
    # intentionally has no idle action, so its fallback request still uses MPC
    # instead of injecting a systematic lowest-representation label.
    rep = dashlet_mpc_choose_rep(state, order)
    return GamoraDecision(best_i, rep, "dashlet-expert")


class TorchPolicy:
    def __init__(self, checkpoint_path: str):
        import torch

        self.torch = torch
        try:
            ckpt = torch.load(
                checkpoint_path, map_location="cpu", weights_only=False)
        except TypeError:
            ckpt = torch.load(checkpoint_path, map_location="cpu")
        self.rates = ckpt.get("rates_kbps", [])
        cand_dim = int(ckpt.get("candidate_feature_dim", 7))
        glob_dim = int(ckpt.get("global_feature_dim", 4))
        self.candidate_feature_dim = cand_dim
        self.global_feature_dim = glob_dim
        hidden = int(ckpt.get("hidden", 64))
        max_rates = int(ckpt.get("max_rates", max(1, len(self.rates))))
        arch = str(ckpt.get("arch", GAMORA_LEGACY_POLICY_ARCH))
        self.arch = arch

        self.net = build_policy_net(
            max_rates=max_rates,
            hidden=hidden,
            candidate_feature_dim=cand_dim,
            global_feature_dim=glob_dim,
            include_value=False,
            arch=arch,
        )
        self.net.load_state_dict(ckpt["model"], strict=False)
        self.net.eval()
        self.max_rates = max_rates

    def decide(self, state: Dict) -> GamoraDecision:
        candidates = state.get("candidates", [])
        rates = state.get("rates_kbps", [])
        if not candidates or not rates:
            return expert_decision(state)

        cand_x = [
            [candidate_features(
                state, c, self.candidate_feature_dim, rep=rep)
             for rep in range(self.max_rates)]
            for c in candidates
        ] if self.arch in (GAMORA_POLICY_ARCH, GAMORA_IDLE_POLICY_ARCH) else [
            candidate_features(state, c, self.candidate_feature_dim)
            for c in candidates
        ]
        glob_x = global_features(state, self.global_feature_dim)
        with self.torch.no_grad():
            c = self.torch.tensor(cand_x, dtype=self.torch.float32)
            g = self.torch.tensor([glob_x], dtype=self.torch.float32)
            rep_limit = min(len(rates), self.max_rates)
            if self.arch in (GAMORA_POLICY_ARCH, GAMORA_IDLE_POLICY_ARCH):
                if self.arch == GAMORA_IDLE_POLICY_ARCH:
                    pair_logits, _idle_logits = self.net(c, g)
                else:
                    pair_logits = self.net(c, g)
                pair_logits = pair_logits.clone()
                if rep_limit < self.max_rates:
                    pair_logits[:, rep_limit:] = -self.torch.inf
                action = int(self.torch.argmax(
                    pair_logits.reshape(-1)).item())
                candidate = action // self.max_rates
                rep = action % self.max_rates
            else:
                cand_logits, rep_logits = self.net(c, g)
                candidate = int(self.torch.argmax(cand_logits).item())
                rep = int(self.torch.argmax(
                    rep_logits[0, :rep_limit]).item())
        return GamoraDecision(candidate, rep, "ppo")


def load_policy(checkpoint_path: Optional[str]):
    if not checkpoint_path:
        return None
    try:
        return TorchPolicy(checkpoint_path)
    except FileNotFoundError:
        return None
    except Exception as exc:
        print(f"[GamoraPolicy] failed to load checkpoint: {exc}", flush=True)
        return None


def decide(raw_state: str, policy=None) -> str:
    state = parse_state(raw_state)
    raw = policy.decide(state) if policy is not None else expert_decision(state)
    decision = adjust_decision(state, raw)
    return decision.to_json()
