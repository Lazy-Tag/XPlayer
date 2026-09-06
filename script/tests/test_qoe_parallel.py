import io
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import Future
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest import mock


EXP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EXP_DIR))

from qoe_test import (
    ProgressReporter,
    VideoResource,
    assign_parallel_run_indices,
    cancel_parallel_work,
    choose_parallel_layout,
    default_gamora_model,
    format_group_ids,
    order_parallel_group_specs,
    parse_args,
    parse_video_resource,
    repeat_qoe_seed,
    repeat_sample_group,
    resolve_repeat_seeds,
    select_video_mpd,
    select_video_resources,
)
from experiments.runner import ActiveProcessRegistry
from experiments.config import (
    BBB_CHUNK_DATASET_DIR,
    BBB_CHUNK_DURATIONS,
    DEFAULT_VIDEO_RESOURCE_SWEEP,
    VIDEO_FIXED_BBB_DIR,
)
from experiments.report import build_table_headers


class VideoSourceDefaultTest(unittest.TestCase):
    @staticmethod
    def args(*, video="bbb", resource=None):
        return SimpleNamespace(
            video=video,
            resource=resource,
        )

    def test_default_is_one_bbb_mpd(self):
        with mock.patch(
                "qoe_test.find_video_mpd", return_value="/bbb/manifest.mpd"
        ) as find_mpd:
            path, label = select_video_mpd(self.args(), "/bbb")
        self.assertEqual((path, label), ("/bbb/manifest.mpd", "bbb"))
        find_mpd.assert_called_once_with("/bbb")

    def test_named_video_uses_fixed_bbb_ladder_root(self):
        with mock.patch(
                "qoe_test.find_video_unit_mpd",
                return_value="/fixed-bbb/coffee-run/manifest.mpd",
        ) as find_unit:
            path, label = select_video_mpd(
                self.args(video="coffee-run"), "/unused/bbb")
        self.assertEqual(
            (path, label), ("/fixed-bbb/coffee-run/manifest.mpd", "bbb"))
        find_unit.assert_called_once_with(VIDEO_FIXED_BBB_DIR, "coffee-run")

    def test_no_resource_flag_keeps_single_video_selection(self):
        expected = VideoResource(
            "coffee-run",
            "/fixed-bbb/coffee-run/manifest.mpd",
            "bbb",
        )
        args = self.args(video="coffee-run")
        with mock.patch(
                "qoe_test._video_resource", return_value=expected
        ) as select:
            resources = select_video_resources(args, "/unused/bbb")
        self.assertEqual(resources, [expected])
        select.assert_called_once_with("coffee-run", "/unused/bbb")

    def test_empty_resource_list_selects_default_representatives(self):
        args = self.args(resource=[])

        def make_resource(token, _dataset_root):
            return VideoResource(token, f"/{token}.mpd", "bbb")

        with mock.patch(
                "qoe_test.parse_video_resource", side_effect=make_resource
        ) as parse:
            resources = select_video_resources(args, "/unused/bbb")
        self.assertEqual(
            [resource.label for resource in resources],
            ["BBB", "Daily", "Charge", "Coffee"],
        )
        self.assertEqual(
            [call.args[0] for call in parse.call_args_list],
            list(DEFAULT_VIDEO_RESOURCE_SWEEP),
        )

    def test_resource_bbb_uses_original_fixed_ladder(self):
        with mock.patch(
                "qoe_test.find_video_mpd",
                return_value="/native/bbb/manifest.mpd",
        ) as find_mpd:
            resource = parse_video_resource("bbb", "/native/bbb")
        self.assertEqual(
            resource,
            VideoResource(
                "bbb",
                "/native/bbb/manifest.mpd",
                "bbb",
            ),
        )
        find_mpd.assert_called_once_with("/native/bbb")

    def test_resource_list_uses_only_requested_sources(self):
        tokens = ["coffee-run", "charge"]
        args = self.args(resource=tokens)

        def make_resource(token, _dataset_root):
            return VideoResource(token, f"/{token}.mpd", "bbb")

        with mock.patch(
                "qoe_test.parse_video_resource", side_effect=make_resource
        ):
            resources = select_video_resources(args, "/unused/bbb")
        self.assertEqual([resource.label for resource in resources], tokens)

    def test_mix_resource_is_rejected_without_playlist_support(self):
        with self.assertRaisesRegex(RuntimeError, "requires playlist support"):
            parse_video_resource("mix", "/unused/bbb")

    def test_catalog_prefix_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "bare video id"):
            parse_video_resource("1080p:coffee-run", "/unused/bbb")

    def test_resource_cli_accepts_zero_or_multiple_sources(self):
        with mock.patch.object(sys, "argv", ["qoe_test.py", "--resource"]):
            self.assertEqual(parse_args().resource, [])
        with mock.patch.object(
            sys,
            "argv",
            ["qoe_test.py", "--resource", "coffee-run", "charge"],
        ):
            self.assertEqual(
                parse_args().resource,
                ["coffee-run", "charge"],
            )

    def test_gamora_model_uses_fixed_trace_set_checkpoint(self):
        self.assertEqual(
            default_gamora_model(),
            os.path.join("rl", "models", "gamora", "policy.pt"),
        )

    def test_resource_sweep_adds_resource_result_column(self):
        with mock.patch.object(sys, "argv", ["qoe_test.py", "--resource"]):
            args = parse_args()
        for header in build_table_headers(args).values():
            self.assertIn("resource", header)

    def test_chunk_duration_defaults_to_one_through_five_seconds(self):
        with mock.patch.object(
            sys, "argv", ["qoe_test.py", "--chunk_duration"]
        ):
            args = parse_args()

        self.assertEqual(args.dataset_root, BBB_CHUNK_DATASET_DIR)
        self.assertEqual(args.chunk_durations, list(BBB_CHUNK_DURATIONS))

        with mock.patch(
            "qoe_test.find_video_mpd",
            side_effect=lambda root: os.path.join(
                root, "video_set", "manifest.mpd"),
        ) as find_mpd:
            resources = select_video_resources(args, args.dataset_root)

        self.assertEqual(
            [resource.label for resource in resources],
            ["1s", "2s", "3s", "4s", "5s"],
        )
        self.assertEqual(
            [call.args[0] for call in find_mpd.call_args_list],
            [
                os.path.join(BBB_CHUNK_DATASET_DIR, f"{seconds}s")
                for seconds in BBB_CHUNK_DURATIONS
            ],
        )
        for header in build_table_headers(args).values():
            self.assertIn("resource", header)

    def test_chunk_duration_accepts_selected_seconds_and_custom_root(self):
        with mock.patch.object(
            sys,
            "argv",
            [
                "qoe_test.py", "/tmp/chunks", "--chunk-duration", "2", "4",
            ],
        ):
            args = parse_args()

        self.assertEqual(args.dataset_root, "/tmp/chunks")
        self.assertEqual(args.chunk_durations, [2, 4])


class ParallelLayoutTest(unittest.TestCase):
    def test_single_case_per_group_parallelizes_across_groups(self):
        scope, jobs = choose_parallel_layout(4, 1, [1] * 89)
        self.assertEqual(scope, "across-groups")
        self.assertEqual(jobs, 4)

    def test_parameter_sweep_uses_next_group_to_fill_jobs(self):
        scope, jobs = choose_parallel_layout(4, 1, [3, 3])
        self.assertEqual(scope, "mixed-groups")
        self.assertEqual(jobs, 4)

    def test_across_group_jobs_are_capped_by_group_count(self):
        scope, jobs = choose_parallel_layout(4, 1, [1, 1])
        self.assertEqual(scope, "across-groups")
        self.assertEqual(jobs, 2)

    def test_multiple_modes_use_mixed_groups(self):
        scope, jobs = choose_parallel_layout(4, 10, [10] * 89)
        self.assertEqual(scope, "mixed-groups")
        self.assertEqual(jobs, 4)

    def test_multiple_modes_use_two_groups_to_fill_jobs(self):
        scope, jobs = choose_parallel_layout(4, 2, [2] * 89)
        self.assertEqual(scope, "mixed-groups")
        self.assertEqual(jobs, 4)

    def test_one_group_still_caps_jobs_by_its_case_count(self):
        scope, jobs = choose_parallel_layout(4, 2, [2])
        self.assertEqual(scope, "mixed-groups")
        self.assertEqual(jobs, 2)

    def test_single_mode_one_group_uses_within_group(self):
        scope, jobs = choose_parallel_layout(4, 1, [2])
        self.assertEqual(scope, "within-group")
        self.assertEqual(jobs, 2)

    def test_distinct_parameters_are_ordered_before_later_repeats(self):
        specs = [
            {"run_idx": 0, "repeat_idx": 1, "horizon": 1},
            {"run_idx": 1, "repeat_idx": 2, "horizon": 1},
            {"run_idx": 2, "repeat_idx": 3, "horizon": 1},
            {"run_idx": 3, "repeat_idx": 1, "horizon": 2},
            {"run_idx": 4, "repeat_idx": 2, "horizon": 2},
            {"run_idx": 5, "repeat_idx": 3, "horizon": 2},
        ]

        ordered = order_parallel_group_specs(specs)

        self.assertEqual(
            [(spec["horizon"], spec["repeat_idx"]) for spec in ordered],
            [(1, 1), (2, 1), (1, 2), (2, 2), (1, 3), (2, 3)],
        )


class ProgressReporterTest(unittest.TestCase):
    def test_tqdm_reporter_serializes_messages_and_updates(self):
        events = []

        class FakeBar:
            def write(self, message):
                events.append(("message", message))

            def update(self, count):
                events.append(("update", count))

            def close(self):
                events.append(("close", None))

        def progress_factory(**kwargs):
            events.append(("create", kwargs))
            return FakeBar()

        progress = ProgressReporter(3, progress_factory)
        progress.message("[RUN] group=7 mode=Amphi")
        progress.update()
        progress.close()

        self.assertEqual(events[0][0], "create")
        self.assertEqual(events[0][1]["total"], 3)
        self.assertIn(("message", "[RUN] group=7 mode=Amphi"), events)
        self.assertIn(("update", 1), events)
        self.assertEqual(events[-1], ("close", None))

    def test_missing_tqdm_falls_back_to_flushed_text_progress(self):
        output = io.StringIO()
        with redirect_stdout(output):
            progress = ProgressReporter(2, None)
            progress.message("[RUN] group=1 mode=Dashlet-Chorus")
            progress.update()
            progress.close()

        self.assertIn("[RUN] group=1 mode=Dashlet-Chorus", output.getvalue())
        self.assertIn("[PROGRESS] qoe 1/2", output.getvalue())

    def test_group_ids_are_rendered_as_compact_ranges(self):
        self.assertEqual(format_group_ids([4, 2, 1, 4, 7, 3]), "1-4,7")


class ParallelCancellationTest(unittest.TestCase):
    @staticmethod
    def start_process(ignore_sigterm=False):
        setup = (
            "signal.signal(signal.SIGTERM, signal.SIG_IGN);"
            if ignore_sigterm
            else ""
        )
        proc = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import signal,time;"
                + setup
                + "print('ready', flush=True);time.sleep(30)",
            ],
            stdout=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        assert proc.stdout is not None
        if proc.stdout.readline().strip() != "ready":
            proc.kill()
            raise RuntimeError("cancellation test child failed to start")
        return proc

    @staticmethod
    def cleanup_process(proc):
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        proc.wait(timeout=2)
        if proc.stdout is not None:
            proc.stdout.close()

    def test_registry_terminates_active_process_group(self):
        registry = ActiveProcessRegistry()
        proc = self.start_process()
        registry.register(proc)
        try:
            self.assertEqual(registry.terminate_all(grace_sec=0.5), 1)
            self.assertEqual(proc.wait(timeout=2), -signal.SIGTERM)
        finally:
            registry.unregister(proc)
            self.cleanup_process(proc)

    def test_registry_force_kills_process_ignoring_sigterm(self):
        registry = ActiveProcessRegistry()
        proc = self.start_process(ignore_sigterm=True)
        registry.register(proc)
        try:
            self.assertEqual(registry.terminate_all(grace_sec=0.05), 1)
            self.assertEqual(proc.wait(timeout=2), -signal.SIGKILL)
        finally:
            registry.unregister(proc)
            self.cleanup_process(proc)

    def test_cancel_parallel_work_cancels_queue_and_active_processes(self):
        cancel_event = threading.Event()
        pending = Future()
        running = Future()
        running.set_running_or_notify_cancel()
        registry = mock.Mock()
        registry.terminate_all.return_value = 2

        cancelled, terminated = cancel_parallel_work(
            cancel_event,
            [pending, running],
            registry,
        )

        self.assertTrue(cancel_event.is_set())
        self.assertEqual((cancelled, terminated), (1, 2))
        registry.terminate_all.assert_called_once_with()


class RepeatSamplingTest(unittest.TestCase):
    def test_single_repeat_value_is_a_count_with_the_same_seed(self):
        self.assertEqual(
            resolve_repeat_seeds(["3"], 123456),
            [123456, 123456, 123456],
        )

    def test_multiple_repeat_values_are_explicit_seeds(self):
        seeds = resolve_repeat_seeds(["123456", "142348", "7"], 999)
        self.assertEqual(seeds, [123456, 142348, 7])
        self.assertEqual(repeat_qoe_seed(seeds, 2), 142348)

    def test_comma_separated_repeat_seed_list_is_supported(self):
        self.assertEqual(
            resolve_repeat_seeds(["123456,142348", "7"], 999),
            [123456, 142348, 7],
        )

    def test_omitted_repeat_uses_the_base_seed_once(self):
        self.assertEqual(resolve_repeat_seeds(None, 142348), [142348])

    def test_repeat_count_must_be_positive(self):
        with self.assertRaisesRegex(ValueError, "count must be >= 1"):
            resolve_repeat_seeds(["0"], 123456)

    def test_repeat_seed_batches_have_independent_sample_groups(self):
        self.assertEqual(
            [
                repeat_sample_group(2, repeat_idx, 3)
                for repeat_idx in range(1, 4)
            ],
            [2, 5, 8],
        )
        self.assertEqual(repeat_sample_group(3, 2, 3), 6)

    def test_single_repeat_preserves_original_group(self):
        self.assertEqual(repeat_sample_group(7, 1, 10), 7)

    def test_parallel_indices_follow_repeat_seed_group_order(self):
        specs_by_group = {
            1: [
                {"run_idx": 0, "repeat_idx": 1, "name": "a"},
                {"run_idx": 5, "repeat_idx": 1, "name": "b"},
            ],
            90: [
                {"run_idx": 1, "repeat_idx": 2, "name": "a"},
                {"run_idx": 6, "repeat_idx": 2, "name": "b"},
            ],
            179: [
                {"run_idx": 2, "repeat_idx": 3, "name": "a"},
                {"run_idx": 7, "repeat_idx": 3, "name": "b"},
            ],
        }

        count = assign_parallel_run_indices(specs_by_group)

        self.assertEqual(count, 6)
        self.assertEqual(
            [
                spec["run_idx"]
                for group_idx in sorted(specs_by_group)
                for spec in specs_by_group[group_idx]
            ],
            list(range(6)),
        )


class MpshellIsolationTest(unittest.TestCase):
    def test_client_uses_its_own_host_peer(self):
        script = EXP_DIR / "network" / "mahimahi_qoe_test.sh"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bin_dir = tmp_path / "bin"
            run_dir = tmp_path / "run"
            bin_dir.mkdir()
            run_dir.mkdir()

            fake_ip = bin_dir / "ip"
            fake_ip.write_text(
                """#!/usr/bin/env bash
if [[ "$*" == "addr" ]]; then
  cat <<'EOF'
1: lo: <LOOPBACK>
2: ingress-cell: <UP>
3: ingress-wifi: <UP>
EOF
elif [[ "$*" == "-4 -o addr show dev ingress-cell" ]]; then
  echo "2: ingress-cell inet 100.64.0.6 peer 100.64.0.5/32 scope global ingress-cell"
else
  exit 1
fi
""",
                encoding="utf-8",
            )
            fake_ip.chmod(0o755)

            fake_sudo = bin_dir / "sudo"
            fake_sudo.write_text(
                "#!/usr/bin/env bash\nexec \"$@\"\n",
                encoding="utf-8",
            )
            fake_sudo.chmod(0o755)

            ready_file = tmp_path / "ready"
            status_file = tmp_path / "status"
            env = os.environ.copy()
            env.update({
                "PATH": f"{bin_dir}:{env['PATH']}",
                "XQC_PARALLEL_RUN": "1",
                "XQC_RUN_DIR": str(run_dir),
                "XQC_PLAYER_BIN": "/bin/true",
                "XQC_MPSHELL_READY_FILE": str(ready_file),
                "XQC_MPSHELL_STATUS_FILE": str(status_file),
                "XQC_HOST_NETNS": "net:[not-this-process]",
            })
            proc = subprocess.run(
                [
                    str(script),
                    "-a", "100.64.0.1",
                    "-p", "8443",
                    "-U", "https://100.64.0.1:8443/video/manifest.mpd",
                ],
                cwd=EXP_DIR,
                env=env,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                check=False,
            )

            self.assertEqual(proc.returncode, 0, proc.stdout)
            self.assertIn(
                "Isolated server address: 100.64.0.5",
                proc.stdout,
            )
            self.assertIn("-a 100.64.0.5", proc.stdout)
            self.assertIn(
                "-U https://100.64.0.5:8443/video/manifest.mpd",
                proc.stdout,
            )
            self.assertIn(
                "server_addr=100.64.0.5",
                ready_file.read_text(encoding="utf-8"),
            )


if __name__ == "__main__":
    unittest.main()
