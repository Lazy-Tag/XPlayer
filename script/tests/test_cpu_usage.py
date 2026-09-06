import os
import math
import subprocess
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from experiments.cpu_usage import (
    CpuUsageRecorder,
    CpuTimes,
    TimedCommand,
    _parse_proc_stat,
    build_cpu_metrics,
    read_process_cpu_times,
    read_process_rss_mib,
    read_timed_command,
)
from experiments.report import build_result_rows, build_table_headers


class CpuUsageTest(unittest.TestCase):
    def test_parse_proc_stat_with_spaces_in_command(self):
        fields = ["R"] + ["0"] * 12
        fields[11] = "250"
        fields[12] = "75"
        times = _parse_proc_stat(
            "123 (worker thread) " + " ".join(fields), 100)
        self.assertEqual(times, CpuTimes(user_s=2.5, system_s=0.75))

    def test_read_timed_command(self):
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", delete=False
        ) as fh:
            fh.write("user_s=1.25 system_s=0.75 elapsed_s=4.00\n")
            path = fh.name
        try:
            timed = read_timed_command(path)
        finally:
            os.unlink(path)
        self.assertEqual(timed.cpu, CpuTimes(1.25, 0.75))
        self.assertEqual(timed.elapsed_s, 4.0)
        self.assertIsNone(timed.max_rss_kib)
        self.assertTrue(math.isnan(
            build_cpu_metrics(timed, CpuTimes(0.0, 0.0))["client_peak_rss_mib"]))

    def test_gnu_time_records_real_player_peak_rss(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "client.time")
            subprocess.run([
                "/usr/bin/time", "-f",
                "user_s=%U system_s=%S elapsed_s=%e max_rss_kib=%M",
                "-o", path, "--", sys.executable, "-c",
                "import time; data = bytearray(16 * 1024 * 1024); time.sleep(0.05)",
            ], check=True)
            timed = read_timed_command(path)
        self.assertGreater(timed.max_rss_kib, 16 * 1024)
        metrics = build_cpu_metrics(timed, CpuTimes(0.0, 0.0))
        self.assertEqual(metrics["client_peak_rss_mib"], timed.max_rss_kib / 1024.0)

    def test_recorder_resets_reused_policy_peak_between_runs(self):
        timed = TimedCommand(CpuTimes(1.0, 0.0), 2.0, max_rss_kib=8192)
        with mock.patch("experiments.cpu_usage.read_process_cpu_times", return_value=CpuTimes(0.0, 0.0)), \
                mock.patch("experiments.cpu_usage.read_timed_command", return_value=timed), \
                mock.patch("experiments.cpu_usage.MEMORY_SAMPLE_INTERVAL_S", 60.0), \
                mock.patch("experiments.cpu_usage.read_process_rss_mib") as rss:
            rss.side_effect = [10.0, 20.0, 30.0, 50.0]
            first = CpuUsageRecorder(server_pid=1, policy_pid=2)
            try:
                metrics = first.finish("client.time")
            finally:
                first.close()
            self.assertEqual(metrics["client_peak_rss_mib"], 8.0)
            self.assertEqual(metrics["server_peak_rss_mib"], 30.0)
            self.assertEqual(metrics["policy_peak_rss_mib"], 50.0)
            self.assertFalse(first._thread.is_alive())

            rss.side_effect = [5.0, 10.0, 4.0, 8.0]
            second = CpuUsageRecorder(server_pid=1, policy_pid=2)
            try:
                metrics = second.finish("client.time")
            finally:
                second.close()
            self.assertEqual(metrics["server_peak_rss_mib"], 5.0)
            self.assertEqual(metrics["policy_peak_rss_mib"], 10.0)

    def test_recorder_samples_during_run_and_no_policy_is_zero(self):
        sampled = threading.Event()

        def read_rss(_pid):
            if sampled.is_set():
                return 5.0
            sampled.set()
            return 30.0

        with mock.patch("experiments.cpu_usage.read_process_rss_mib", return_value=5.0) as rss, \
                mock.patch("experiments.cpu_usage.MEMORY_SAMPLE_INTERVAL_S", 0.01), \
                mock.patch("experiments.cpu_usage.read_timed_command",
                           return_value=TimedCommand(CpuTimes(0.0, 0.0), 1.0, 1024)):
            recorder = CpuUsageRecorder(os.getpid())
            try:
                rss.side_effect = read_rss
                self.assertTrue(sampled.wait(1.0), "sampler did not run")
                metrics = recorder.finish("client.time")
            finally:
                recorder.close()
            self.assertEqual(metrics["server_peak_rss_mib"], 30.0)
            self.assertEqual(metrics["policy_peak_rss_mib"], 0.0)

    def test_finish_failure_stops_sampler(self):
        recorder = CpuUsageRecorder(os.getpid())
        try:
            with mock.patch("experiments.cpu_usage.read_timed_command", side_effect=ValueError("bad time")):
                with self.assertRaisesRegex(ValueError, "bad time"):
                    recorder.finish("client.time")
            self.assertFalse(recorder._thread.is_alive())
        finally:
            recorder.close()

    def test_build_cpu_metrics_uses_common_wall_time(self):
        metrics = build_cpu_metrics(
            TimedCommand(CpuTimes(2.0, 1.0), elapsed_s=10.0),
            CpuTimes(1.0, 0.5),
            CpuTimes(0.25, 0.25),
        )
        self.assertAlmostEqual(metrics["client_cpu_usage_pct"], 30.0)
        self.assertAlmostEqual(metrics["server_cpu_usage_pct"], 15.0)
        self.assertAlmostEqual(metrics["policy_cpu_usage_pct"], 5.0)
        self.assertAlmostEqual(metrics["total_cpu_usage_pct"], 50.0)

    def test_reads_current_process(self):
        times = read_process_cpu_times(os.getpid())
        self.assertGreaterEqual(times.user_s, 0.0)
        self.assertGreaterEqual(times.system_s, 0.0)
        self.assertGreater(read_process_rss_mib(os.getpid()), 0.0)

    def test_cpu_result_columns_align_with_others_header(self):
        args = SimpleNamespace(
            h_sweep=False,
            loss=False,
            link_buf=False,
            recv_win=False,
            k_sweep=False,
            smdp_k_sweep=False,
            amphi_prob_sweep=False,
            cold_start=False,
            cca_sweep=False,
            repeat=1,
            cpu_usage=True,
        )
        cpu_metrics = {
            "cpu_wall_time_s": 10.0,
            "cpu_measurement_time_s": 11.0,
            "client_cpu_time_s": 2.0,
            "server_cpu_time_s": 1.0,
            "policy_cpu_time_s": 0.5,
            "client_cpu_usage_pct": 20.0,
            "server_cpu_usage_pct": 10.0,
            "policy_cpu_usage_pct": 5.0,
            "total_cpu_usage_pct": 35.0,
            "client_peak_rss_mib": 12.0,
            "server_peak_rss_mib": 5.0,
            "policy_peak_rss_mib": 120.0,
        }
        rows = build_result_rows(
            args,
            "Amphi",
            1,
            "",
            True,
            {},
            "",
            0.0,
            [],
            "",
            "",
            3,
            16,
            0.7,
            3,
            0.0,
            3,
            0.2,
            cpu_metrics=cpu_metrics,
        )
        header = build_table_headers(args)["others"]
        self.assertEqual(len(header), len(rows["others"]))
        values = dict(zip(header, rows["others"]))
        self.assertEqual(values["total_cpu_usage_pct"], "35.000000")
        self.assertEqual(values["client_peak_rss_mib"], "12.000000")
        self.assertEqual(values["server_peak_rss_mib"], "5.000000")
        self.assertEqual(values["policy_peak_rss_mib"], "120.000000")


if __name__ == "__main__":
    unittest.main()
