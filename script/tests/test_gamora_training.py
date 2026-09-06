#!/usr/bin/env python3

import math
import os
import struct
import tempfile
import unittest

from rl.gamora_policy import (
    CANDIDATE_FEATURE_DIM,
    GAMORA_POLICY_ARCH,
    GLOBAL_FEATURE_DIM,
    GamoraDecision,
    TorchPolicy,
    adjust_decision,
    candidate_features,
    expert_decision,
    global_features,
)
from rl.train_gamora import (
    GamoraEnv,
    PathTrace,
    TraceCorpus,
    VideoManifest,
    balanced_manifest_schedule,
    evaluate_policy_batch,
    inferred_chunk_dataset_roots,
    load_switch_times,
    make_actor_critic,
    pad_action_distribution,
    parse_sidx,
    ppo_update,
    resolve_training_trace_roots,
    save_checkpoint_state,
    smoothness_history_target,
    split_manifest_schedule,
    training_worker_seeds,
    validation_worker_seed,
)


def make_env(bits=8e6, bandwidth_mbps=1.0, switch_s=0.5):
    manifest = VideoManifest(
        rates_kbps=[500.0],
        chunk_bits=[[float(bits)] * 4],
        chunk_duration_s=2.0,
        frame_rate=30.0,
        chunk_count=4,
    )
    trace = PathTrace(
        name="fixed",
        bw_mbps=[float(bandwidth_mbps)],
        rtt_s=[0.0],
        bucket_s=1.0,
    )
    env = GamoraEnv(
        manifest,
        TraceCorpus(wifi=[], cellular=[], fallback=[trace]),
        [float(switch_s)],
        window=12,
        horizon=0,
        seed=1,
        rebuffer_weight=4.3,
        startup_weight=4.3,
        smooth_weight=1.0,
        waste_weight=1.0,
    )
    env.reset()
    return env


class TrainingTraceSetTest(unittest.TestCase):
    def test_training_uses_fixed_packaged_trace_set(self):
        trace_root, switch_root = resolve_training_trace_roots()
        self.assertTrue(trace_root.endswith("/third_party/short-video_streaming_trace_set/trace_set"))
        self.assertEqual(switch_root, os.path.join(trace_root, "switch_trace"))

    def test_current_chunk_dataset_layout_is_discovered(self):
        with tempfile.TemporaryDirectory() as root:
            training = os.path.join(root, "training")
            os.makedirs(training)
            expected = []
            for duration in (1, 2):
                chunk_root = os.path.join(root, "chunks", f"{duration}s")
                os.makedirs(os.path.join(chunk_root, "video_set"))
                with open(
                        os.path.join(chunk_root, "video_set", "manifest.mpd"),
                        "w",
                        encoding="utf-8",
                ) as stream:
                    stream.write("<MPD />")
                expected.append(chunk_root)
            self.assertEqual(
                inferred_chunk_dataset_roots(training, (1, 2), 3),
                expected,
            )


class GamoraTrainingTest(unittest.TestCase):
    def test_smoothness_history_target_matches_paper_decay(self):
        history = [
            [1.0, 0.0, 0.0, 0.0],
            [0.0, 1.0, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0],
        ]

        target = smoothness_history_target(
            history, action_dim=4, max_history=2)

        self.assertEqual(target, [0.0, 0.25, 0.5, 0.0])
        self.assertAlmostEqual(sum(target), 0.75)
        self.assertIsNone(smoothness_history_target(
            history, action_dim=4, max_history=0))

    def test_action_distribution_padding_preserves_dynamic_slots(self):
        self.assertEqual(
            pad_action_distribution([0.25, 0.75], 4),
            [0.25, 0.75, 0.0, 0.0],
        )
        with self.assertRaises(ValueError):
            pad_action_distribution([0.25, 0.75], 1)

    def test_training_scenarios_change_but_validation_is_fixed(self):
        scenario_0, action_0 = training_worker_seeds(7, 0, 3)
        scenario_1, action_1 = training_worker_seeds(7, 1, 3)

        self.assertNotEqual(scenario_0, scenario_1)
        self.assertNotEqual(action_0, action_1)
        self.assertEqual(
            validation_worker_seed(1234, 3),
            validation_worker_seed(1234, 3),
        )
        self.assertNotEqual(
            validation_worker_seed(1234, 3),
            validation_worker_seed(1234, 4),
        )

    def test_fixed_validation_is_deterministic(self):
        env = make_env(bits=0.6e6, bandwidth_mbps=3.0, switch_s=0.5)
        net = make_actor_critic(max_rates=1)
        job = (
            net.state_dict(),
            [env.manifest],
            env.traces,
            env.switch_times,
            env.window,
            2,
            1234,
            [0, 0],
            1,
            env.rebuffer_weight,
            env.startup_weight,
            env.smooth_weight,
            env.waste_weight,
            CANDIDATE_FEATURE_DIM,
            GLOBAL_FEATURE_DIM,
        )

        first = evaluate_policy_batch(job)
        second = evaluate_policy_batch(job)

        self.assertEqual(first, second)

    def test_manifest_schedule_is_balanced_and_deterministic(self):
        first = balanced_manifest_schedule(17, 5, 3, 1234)
        second = balanced_manifest_schedule(17, 5, 3, 1234)
        self.assertEqual(first, second)
        counts = [first.count(index) for index in range(5)]
        self.assertLessEqual(max(counts) - min(counts), 1)
        self.assertEqual(
            split_manifest_schedule(first, [6, 6, 5]),
            [first[:6], first[6:12], first[12:]],
        )

    def test_sidx_box_timescale_overrides_mpd_timescale(self):
        payload = b"".join([
            b"\x00\x00\x00\x00",
            struct.pack(">I", 1),
            struct.pack(">I", 12800),
            struct.pack(">I", 0),
            struct.pack(">I", 0),
            struct.pack(">H", 0),
            struct.pack(">H", 1),
            struct.pack(">I", 1000),
            struct.pack(">I", 12800),
            struct.pack(">I", 0),
        ])
        data = struct.pack(">I4s", len(payload) + 8, b"sidx") + payload

        sizes, durations = parse_sidx(data, idx_end=100, timescale=90000)

        self.assertEqual(sizes, [1000])
        self.assertEqual(durations, [1.0])

    def test_manifest_preserves_short_final_chunk_duration(self):
        manifest = VideoManifest(
            rates_kbps=[500.0],
            chunk_bits=[[1e6, 1e6, 0.1e6]],
            chunk_duration_s=2.0,
            frame_rate=30.0,
            chunk_count=3,
            chunk_durations_s=[2.0, 2.0, 0.2],
        )

        self.assertEqual(manifest.start_for(2), 4.0)
        self.assertEqual(manifest.duration_for(2), 0.2)

    def test_chunk_duration_is_a_global_policy_feature(self):
        base = {
            "bandwidth_mbps": 4.0,
            "curr": 0,
            "queue_size": 1,
            "latency_s": 0.05,
            "packet_loss": 0.0,
            "total_buffer": 2.0,
            "buffer_max": 10.0,
        }
        one_second = global_features({**base, "duration": 1.0})
        five_seconds = global_features({**base, "duration": 5.0})

        self.assertAlmostEqual(one_second[1], 0.1)
        self.assertAlmostEqual(five_seconds[1], 0.5)

    def test_episode_uses_one_network_trace(self):
        wifi = PathTrace(
            name="wifi/test",
            bw_mbps=[4.0],
            rtt_s=[0.04],
            bucket_s=1.0,
        )
        cellular = PathTrace(
            name="cellular/test",
            bw_mbps=[1.5],
            rtt_s=[0.12],
            bucket_s=1.0,
        )
        env = GamoraEnv(
            VideoManifest(
                rates_kbps=[500.0],
                chunk_bits=[[1e6] * 4],
                chunk_duration_s=2.0,
                frame_rate=30.0,
                chunk_count=4,
            ),
            TraceCorpus(
                wifi=[wifi],
                cellular=[cellular],
                fallback=[wifi, cellular],
            ),
            [1.0],
            window=12,
            horizon=0,
            seed=1,
            rebuffer_weight=4.3,
            startup_weight=4.3,
            smooth_weight=1.0,
            waste_weight=1.0,
        )

        obs = env.reset()

        self.assertEqual(len(env.active_traces), 1)
        selected = env.active_traces[0]
        self.assertIn(selected.name, {"wifi/test", "cellular/test"})
        self.assertAlmostEqual(
            env.current_total_bw_mbps(), selected.bw_mbps[0], places=6)
        self.assertAlmostEqual(
            env.current_latency_s(), selected.rtt_s[0], places=6)
        self.assertAlmostEqual(obs["latency_s"], selected.rtt_s[0], places=6)

    def test_switch_time_sampling_uses_trace_counts(self):
        class RecordingRng:
            def __init__(self):
                self.bounds = []

            def randrange(self, stop):
                self.bounds.append(stop)
                return 50

        with tempfile.TemporaryDirectory() as root:
            trace_dir = os.path.join(root, "switch_trace")
            os.makedirs(trace_dir)
            with open(os.path.join(trace_dir, "video_1.txt"),
                      "w", encoding="utf-8") as f:
                f.write("10\n")
                f.write("1.0 100\n")
                f.write("8.0 1\n")

            rng = RecordingRng()
            switches = load_switch_times(rng=rng, switch_root=trace_dir)

        self.assertEqual(rng.bounds, [101])
        self.assertEqual(switches, [1.0])

    def test_partial_download_does_not_enter_playback_buffer(self):
        env = make_env()
        env.step(0, 0)
        metrics = env.xplayer_summary_metrics()

        self.assertAlmostEqual(metrics["recv_mbit"], 0.5, places=6)
        self.assertAlmostEqual(metrics["consume_mbit"], 0.0, places=6)
        self.assertAlmostEqual(env.state.video_ts[0], 0.0, places=6)
        self.assertAlmostEqual(metrics["waste_rate"], 1.0, places=6)
        self.assertEqual(env.state.next_chunks[0], 0)

    def test_ttff_waits_for_request_completion(self):
        env = make_env(bits=2e6, bandwidth_mbps=1.0, switch_s=4.0)
        env.step(0, 0)
        metrics = env.xplayer_summary_metrics()

        self.assertGreater(env.last_transition_s, 1.9)
        self.assertGreater(env.state.ttff_s[0], 1.9)
        self.assertGreater(metrics["ttff"], 0.19)
        self.assertAlmostEqual(env.state.played_ts[0], 0.0, places=6)
        self.assertAlmostEqual(env.buffered_s(0), env.chunk_dur, places=6)

    def test_waste_rate_aggregates_bytes_across_videos(self):
        env = make_env()
        env.state.recv_bits[0] = 10e6
        env.state.consume_bits[0] = 9e6
        env.state.recv_bits[1] = 1e6
        env.state.consume_bits[1] = 0.0
        metrics = env.xplayer_summary_metrics()
        self.assertAlmostEqual(metrics["waste_rate"], 2.0 / 11.0, places=6)

    def test_download_limit_is_absolute_and_metrics_only_use_first_ten(self):
        env = make_env()
        env.state.curr = 9
        obs = env.observe()

        self.assertEqual(
            [cand["video"] for cand in obs["candidates"]],
            [9, 10, 11],
        )
        self.assertAlmostEqual(obs["buffer_max"], 6.0, places=6)

        env.state.recv_bits[9] = 10e6
        env.state.consume_bits[9] = 5e6
        env.state.recv_bits[10] = 100e6
        env.state.recv_bits[11] = 100e6
        metrics = env.xplayer_summary_metrics()
        self.assertAlmostEqual(metrics["recv_mbit"], 10.0, places=6)
        self.assertAlmostEqual(metrics["consume_mbit"], 5.0, places=6)
        self.assertAlmostEqual(metrics["waste_rate"], 0.5, places=6)

    def test_no_downloadable_work_finishes_first_ten_video_playback(self):
        env = make_env(bits=0.6e6, bandwidth_mbps=3.0, switch_s=0.5)
        for video in range(env.download_video_count):
            env.state.next_chunks[video] = env.manifest.chunk_count
        for video in range(10):
            env.state.video_ts[video] = (
                env.manifest.chunk_count * env.chunk_dur)
            env.state.chunk_reps[video] = [0] * env.manifest.chunk_count

        _obs, _reward, done = env.step(0, 0)
        metrics = env.xplayer_summary_metrics()

        self.assertTrue(done)
        self.assertEqual(env.state.curr, 10)
        self.assertAlmostEqual(metrics["played_s"], 5.0, places=6)
        self.assertEqual(metrics["recv_mbit"], 0.0)

    def test_paper_reward_uses_cumulative_eq8_terms(self):
        env = make_env()
        env.state.quality_score = 5.0
        env.state.rebuf_s[0] = 0.25
        env.state.rebuf_s[1] = 0.75
        env.state.ttff_s[0] = 0.5
        env.state.closed_recv_bits = 4e6
        env.state.closed_consume_bits = 2e6
        env.state.smooth_score = 100.0
        env.state.switch_score[0] = 100.0

        raw_qoe = 5.0 - 4.3 * 1.0 - 4.3 * 0.5
        expected = raw_qoe / env.reward_qoe_scale - 0.5
        self.assertAlmostEqual(env.reward_score(), expected, places=6)

    def test_reward_waste_rate_only_uses_closed_video_bytes(self):
        env = make_env()
        env.state.recv_bits[0] = 3e6
        env.state.consume_bits[0] = 1e6

        before = env.paper_reward_metrics()
        self.assertAlmostEqual(before["waste_rate"], 0.0, places=6)

        env.add_waste_for_video(0)
        after = env.paper_reward_metrics()
        self.assertAlmostEqual(env.state.closed_recv_bits, 3e6, places=6)
        self.assertAlmostEqual(env.state.closed_consume_bits, 1e6, places=6)
        self.assertAlmostEqual(after["wastage"], 2.0, places=6)
        self.assertAlmostEqual(after["waste_rate"], 2.0 / 3.0, places=6)

        env.add_waste_for_video(0)
        self.assertAlmostEqual(env.state.closed_recv_bits, 3e6, places=6)
        self.assertAlmostEqual(env.state.closed_consume_bits, 1e6, places=6)

    def test_final_reward_waste_rate_matches_xplayer_byte_ratio(self):
        env = make_env()
        env.state.recv_bits[0] = 10e6
        env.state.consume_bits[0] = 9e6
        env.state.recv_bits[1] = 1e6
        env.state.consume_bits[1] = 0.0

        env.add_waste_for_video(0)
        env.add_waste_for_video(1)

        reward_metrics = env.paper_reward_metrics()
        xplayer_metrics = env.xplayer_summary_metrics()
        self.assertAlmostEqual(
            reward_metrics["waste_rate"],
            xplayer_metrics["waste_rate"],
            places=6,
        )
        self.assertAlmostEqual(
            reward_metrics["waste_rate"], 2.0 / 11.0, places=6)

    def test_reward_waste_rate_uses_aggregate_before_clamping(self):
        env = make_env()
        env.state.recv_bits[0] = 1e6
        env.state.consume_bits[0] = 1.1e6
        env.state.recv_bits[1] = 1e6
        env.state.consume_bits[1] = 0.0

        env.add_waste_for_video(0)
        env.add_waste_for_video(1)

        reward_metrics = env.paper_reward_metrics()
        xplayer_metrics = env.xplayer_summary_metrics()
        self.assertAlmostEqual(reward_metrics["waste_rate"], 0.45, places=6)
        self.assertAlmostEqual(
            reward_metrics["waste_rate"],
            xplayer_metrics["waste_rate"],
            places=6,
        )

    def test_projected_action_is_excluded_from_ppo_ratio(self):
        import torch

        net = make_actor_critic(max_rates=1)
        opt = torch.optim.Adam(net.parameters(), lr=1e-4)
        samples = [{
            "cand_features": [[[0.0] * CANDIDATE_FEATURE_DIM]],
            "global_features": [0.0] * GLOBAL_FEATURE_DIM,
            "action": 0,
            "old_logp": 0.0,
            "advantage_norm": 1.0,
            "return": 0.0,
            "is_expert": 0.0,
            "adjusted": 1.0,
            "episode_weight": 1.0,
            "expert_action": 0,
        }]

        update = ppo_update(
            net, opt, samples,
            ppo_epochs=1,
            clip=0.2,
            imitation_weight=0.0,
            minibatch_size=1,
            target_kl=0.03,
            max_grad_norm=0.5,
        )

        self.assertEqual(update["ppo_eligible_pct"], 0.0)
        self.assertEqual(update["approx_kl"], 0.0)
        self.assertEqual(update["clip_fraction"], 0.0)

    def test_ppo_stops_current_update_when_kl_is_too_large(self):
        import torch

        net = make_actor_critic(max_rates=2)
        opt = torch.optim.Adam(net.parameters(), lr=1e-4)
        samples = [{
            "cand_features": [[
                [0.0] * CANDIDATE_FEATURE_DIM,
                [0.0] * CANDIDATE_FEATURE_DIM,
            ]],
            "global_features": [0.0] * GLOBAL_FEATURE_DIM,
            "action": 0,
            "old_logp": -20.0,
            "advantage_norm": 1.0,
            "return": 0.0,
            "is_expert": 0.0,
            "adjusted": 0.0,
            "episode_weight": 1.0,
            "expert_action": 0,
        }]

        update = ppo_update(
            net, opt, samples,
            ppo_epochs=5,
            clip=0.2,
            imitation_weight=0.0,
            minibatch_size=1,
            target_kl=0.03,
            max_grad_norm=0.5,
        )

        self.assertEqual(update["ppo_epochs_run"], 1.0)
        self.assertGreater(update["approx_kl"], 0.03)
        self.assertTrue(math.isfinite(update["grad_norm"]))

    def test_ppo_applies_smoothness_with_padded_action_target(self):
        import torch

        net = make_actor_critic(max_rates=2)
        opt = torch.optim.Adam(net.parameters(), lr=1e-4)
        samples = [{
            "cand_features": [[
                [0.0] * CANDIDATE_FEATURE_DIM,
                [0.0] * CANDIDATE_FEATURE_DIM,
            ]],
            "global_features": [0.0] * GLOBAL_FEATURE_DIM,
            "action": 0,
            "old_logp": math.log(0.5),
            "advantage_norm": 0.0,
            "return": 0.0,
            "is_expert": 1.0,
            "adjusted": 0.0,
            "episode_weight": 1.0,
            "expert_action": 0,
            "smoothness_target": [0.0, 0.5, 0.25, 0.0],
            "smoothness_valid": 1.0,
        }]

        update = ppo_update(
            net, opt, samples,
            ppo_epochs=1,
            clip=0.2,
            imitation_weight=0.5,
            minibatch_size=1,
            target_kl=0.03,
            max_grad_norm=0.5,
            smoothness_weight=0.5,
        )

        self.assertGreater(update["ail_smoothness_loss"], 0.0)
        self.assertEqual(update["smoothness_coverage_pct"], 100.0)
        self.assertTrue(math.isfinite(update["loss"]))

    def test_no_eligible_candidate_still_returns_request(self):
        state = {
            "curr": 0,
            "duration": 2.0,
            "bandwidth_mbps": 4.0,
            "curr_buffer": 10.0,
            "buffer_max": 10.0,
            "min_play_prob": 0.1,
            "rates_kbps": [300.0, 750.0],
            "candidates": [{
                "video": 0,
                "chunk": 5,
                "priority": 0,
                "play_prob": 0.0,
                "buffer": 10.0,
            }],
        }
        decision = adjust_decision(state, GamoraDecision(0, 1, "test"))
        self.assertEqual(decision.candidate, 0)
        self.assertGreaterEqual(decision.rep, 0)

    def test_first_chunk_is_forced_to_lowest_representation(self):
        state = {
            "curr": 0,
            "duration": 2.0,
            "bandwidth_mbps": 10.0,
            "curr_buffer": 0.0,
            "buffer_max": 24.0,
            "min_play_prob": 0.1,
            "rates_kbps": [300.0, 750.0, 1200.0],
            "candidates": [{
                "video": 0,
                "chunk": 0,
                "priority": 0,
                "play_prob": 1.0,
                "buffer": 0.0,
            }],
        }
        decision = adjust_decision(state, GamoraDecision(0, 2, "test"))
        self.assertEqual(decision.rep, 0)
        self.assertEqual(decision.reason, "initial-chunk")

    def test_pair_features_use_selected_representation_size(self):
        state = {
            "curr": 1,
            "duration": 2.0,
            "bandwidth_mbps": 2.0,
            "queue_size": 1,
            "rates_kbps": [300.0, 1200.0],
        }
        candidate = {
            "video": 1,
            "chunk": 2,
            "play_prob": 1.0,
            "rep_chunk_mbits": [0.6, 2.4],
        }
        low = candidate_features(state, candidate, CANDIDATE_FEATURE_DIM, rep=0)
        high = candidate_features(state, candidate, CANDIDATE_FEATURE_DIM, rep=1)
        self.assertAlmostEqual(low[10], math.log1p(0.6))
        self.assertAlmostEqual(high[10], math.log1p(2.4))
        self.assertLess(low[11], high[11])
        self.assertEqual(low[12], 0.0)
        self.assertEqual(high[12], 1.0)

    def test_dashlet_mpc_chooses_lowest_when_stall_dominates(self):
        state = {
            "curr": 0,
            "duration": 2.0,
            "bandwidth_mbps": 1.0,
            "dashlet_horizon_s": 10.0,
            "dashlet_candidate_count": 1,
            "dashlet_ordered_candidates": [0],
            "dashlet_start_samples": {0: [0.0]},
            "dashlet_threshold": 0.1,
            "rates_kbps": [300.0, 1200.0, 4300.0],
            "candidates": [{
                "video": 0,
                "chunk": 1,
                "buffer": 0.0,
                "last_rep": -1,
                "dashlet_included": 1,
                "dashlet_gain": 1.0,
                "dashlet_penalty_horizon": 1.0,
            }],
        }
        decision = expert_decision(state)
        self.assertEqual(decision.rep, 0)
        self.assertEqual(decision.source, "dashlet-expert")

    def test_dashlet_mpc_chooses_highest_with_sufficient_buffer(self):
        state = {
            "curr": 0,
            "duration": 2.0,
            "bandwidth_mbps": 10.0,
            "dashlet_horizon_s": 10.0,
            "dashlet_candidate_count": 1,
            "dashlet_ordered_candidates": [0],
            "dashlet_start_samples": {0: [0.0]},
            "dashlet_threshold": 0.1,
            "rates_kbps": [300.0, 1200.0, 4300.0],
            "candidates": [{
                "video": 0,
                "chunk": 1,
                "buffer": 10.0,
                "last_rep": -1,
                "dashlet_included": 1,
                "dashlet_gain": 1.0,
                "dashlet_penalty_horizon": 1.0,
            }],
        }
        self.assertEqual(expert_decision(state).rep, 2)

    def test_dashlet_mpc_smoothness_keeps_previous_quality(self):
        state = {
            "curr": 0,
            "duration": 2.0,
            "bandwidth_mbps": 1.0,
            "dashlet_horizon_s": 10.0,
            "dashlet_candidate_count": 1,
            "dashlet_ordered_candidates": [0],
            "dashlet_start_samples": {0: [0.0]},
            "dashlet_threshold": 0.1,
            "rates_kbps": [300.0, 1200.0, 4300.0],
            "candidates": [{
                "video": 0,
                "chunk": 1,
                "buffer": 2.0,
                "last_rep": 2,
                "dashlet_included": 1,
                "dashlet_gain": 1.0,
                "dashlet_penalty_horizon": 1.0,
            }],
        }
        self.assertEqual(expert_decision(state).rep, 1)

    def test_dashlet_mpc_uses_full_buffer_sequence(self):
        state = {
            "curr": 0,
            "duration": 2.0,
            "bandwidth_mbps": 10.0,
            "frame_rate": 30.0,
            "dashlet_horizon_s": 10.0,
            "dashlet_candidate_count": 2,
            "dashlet_ordered_candidates": [0],
            "dashlet_start_samples": {0: [0.0]},
            "dashlet_threshold": 0.1,
            "rates_kbps": [300.0, 1200.0, 4300.0],
            "candidates": [{
                "video": 0,
                "chunk": 1,
                "buffer": 10.0,
                "last_rep": 0,
                "dashlet_included": 1,
                "dashlet_gain": 1.0,
                "dashlet_penalty_horizon": 1.0,
            }],
            "dashlet_mpc_queue": [
                {"video": 0, "chunk": 1, "buffer": 10.0,
                 "last_rep": 0},
                {"video": 0, "chunk": 2, "buffer": 10.0,
                 "last_rep": 0},
            ],
        }
        self.assertEqual(expert_decision(state).rep, 2)

    def test_dashlet_empty_candidate_fallback_still_uses_mpc(self):
        state = {
            "curr": 0,
            "duration": 2.0,
            "bandwidth_mbps": 10.0,
            "dashlet_horizon_s": 10.0,
            "dashlet_candidate_count": 0,
            "dashlet_ordered_candidates": [],
            "dashlet_start_samples": {0: [0.0]},
            "dashlet_threshold": 0.1,
            "rates_kbps": [300.0, 1200.0, 4300.0],
            "candidates": [{
                "video": 0,
                "chunk": 5,
                "buffer": 10.0,
                "last_rep": 2,
                "dashlet_included": 0,
                "dashlet_gain": 0.0,
                "dashlet_penalty_horizon": 0.0,
            }],
        }
        self.assertEqual(expert_decision(state).rep, 2)

    def test_dashlet_expert_uses_greedy_rebuffer_gain(self):
        state = {
            "curr": 0,
            "duration": 2.0,
            "bandwidth_mbps": 2.0,
            "dashlet_horizon_s": 10.0,
            "dashlet_candidate_count": 2,
            "dashlet_threshold": 0.1,
            "rates_kbps": [300.0],
            "candidates": [
                {
                    "video": 0,
                    "chunk": 1,
                    "dashlet_included": 1,
                    "dashlet_gain": 0.1,
                    "dashlet_penalty_horizon": 2.0,
                },
                {
                    "video": 1,
                    "chunk": 0,
                    "dashlet_included": 1,
                    "dashlet_gain": 0.5,
                    "dashlet_penalty_horizon": 1.0,
                },
            ],
        }
        self.assertEqual(expert_decision(state).candidate, 1)

    def test_training_observation_contains_dashlet_metrics(self):
        env = make_env(bits=0.6e6, bandwidth_mbps=3.0, switch_s=4.0)
        obs = env.observe()
        self.assertEqual(obs["dashlet_horizon_s"], 10.0)
        self.assertGreater(obs["dashlet_candidate_count"], 0)
        self.assertIn("dashlet_gain", obs["candidates"][0])
        self.assertIn("dashlet_penalty_horizon", obs["candidates"][0])
        self.assertTrue(obs["dashlet_ordered_candidates"])
        self.assertGreaterEqual(
            len(obs["dashlet_mpc_queue"]),
            len(obs["dashlet_ordered_candidates"]),
        )
        self.assertIn(env.state.curr, obs["dashlet_start_samples"])
        self.assertEqual(obs["frame_rate"], 30.0)

    def test_joint_checkpoint_round_trip(self):
        net = make_actor_critic(max_rates=2)
        with tempfile.NamedTemporaryFile(suffix=".pt", delete=False) as tmp:
            path = tmp.name
        try:
            save_checkpoint_state(
                path,
                net.state_dict(),
                rates=[300.0, 750.0],
                hidden=64,
                max_rates=2,
                meta={},
                quiet=True,
            )
            policy = TorchPolicy(path)
            self.assertEqual(policy.arch, GAMORA_POLICY_ARCH)
            self.assertFalse(hasattr(policy.net, "idle"))
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
