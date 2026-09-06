from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
from pathlib import Path
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import pandas as pd

EXP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EXP_DIR))
import qoe_test as runner


SERVER_CODE = """
import socket, sys, time
path, init_delay, listen_delay, exit_code = sys.argv[1:]
time.sleep(float(init_delay))
srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
srv.bind(path)
if int(exit_code):
    sys.exit(int(exit_code))
time.sleep(float(listen_delay))
srv.listen(8)
print('listening', flush=True)
while True:
    conn, _ = srv.accept()
    conn.close()
"""


class GamoraStartupTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="gamora_start_")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.logs = self.root / "logs"
        self.logs.mkdir()
        self.processes = []
        self.addCleanup(self.clean_processes)
        patcher = mock.patch.object(runner, "LOG_DIR", str(self.logs))
        patcher.start()
        self.addCleanup(patcher.stop)

    def clean_processes(self):
        for proc in self.processes:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=2)

    def fake_policy_process(self, init_delay=0, listen_delay=0, exit_code=0):
        real_popen = subprocess.Popen

        def launch(cmd, **kwargs):
            self.assertEqual(Path(cmd[1]), EXP_DIR / "rl/gamora_policy_server.py")
            self.assertEqual(kwargs["cwd"], str(EXP_DIR))
            sock_path = cmd[cmd.index("--socket") + 1]
            proc = real_popen([sys.executable, "-c", SERVER_CODE, sock_path,
                               str(init_delay), str(listen_delay), str(exit_code)], **kwargs)
            self.processes.append(proc)
            return proc

        return mock.patch.object(runner.subprocess, "Popen", side_effect=launch)

    def test_cli_default_override_and_invalid_timeout(self):
        for flags, expected in (([], 15.), (["--gamora-startup-timeout", "30"], 30.)):
            with mock.patch.object(sys, "argv", ["qoe_test.py", *flags]):
                self.assertEqual(runner.parse_args().gamora_startup_timeout, expected)
        for value in ("0", "-1", "nan", "inf"):
            with mock.patch.object(sys, "argv", ["qoe_test.py", "--gamora-startup-timeout", value]), \
                    redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    runner.parse_args()

    def test_default_allows_startup_longer_than_old_two_second_limit(self):
        started = time.monotonic()
        with self.fake_policy_process(init_delay=2.15), \
                mock.patch.object(runner.time, "time", side_effect=AssertionError("use monotonic time")):
            handle = runner.start_gamora_policy_server(str(self.root), "unused.pt", instance="slow")
        try:
            self.assertGreaterEqual(time.monotonic() - started, 2.15)
            self.assertIsNone(handle[0].poll())
            self.assertFalse(handle[3])
            self.assertTrue(Path(handle[2]).exists())
        finally:
            runner.stop_gamora_policy_server(handle)
        self.assertIsNotNone(handle[0].poll())
        self.assertTrue(handle[1].closed)
        self.assertFalse(Path(handle[2]).exists())

    def test_bound_socket_is_not_ready_until_listening(self):
        started = time.monotonic()
        with self.fake_policy_process(listen_delay=.25):
            handle = runner.start_gamora_policy_server(str(self.root), "unused.pt", instance="bound")
        try:
            self.assertGreaterEqual(time.monotonic() - started, .25)
        finally:
            runner.stop_gamora_policy_server(handle)

    def test_timeout_and_early_exit_clean_up_process_socket_and_log(self):
        cases = ((10., 0, "timed out after 0.1s"), (0., 7, "exited with status 7"))
        for init_delay, exit_code, message in cases:
            with self.subTest(message=message), \
                    self.fake_policy_process(init_delay=init_delay, exit_code=exit_code), \
                    mock.patch.object(runner, "stop_gamora_policy_server", wraps=runner.stop_gamora_policy_server) as stop:
                with self.assertRaises(RuntimeError) as raised:
                    runner.start_gamora_policy_server(
                        str(self.root), "unused.pt", instance="failure", startup_timeout=.1 if init_delay else 3.)
            self.assertIn(message, str(raised.exception))
            self.assertIn("gamora_policy-failure.log", str(raised.exception))
            proc, log, sock_path, _ = stop.call_args.args[0]
            self.assertIsNotNone(proc.poll())
            self.assertTrue(log.closed)
            self.assertFalse(Path(sock_path).exists())

    def test_stale_socket_is_replaced_but_active_and_regular_files_are_preserved(self):
        path = self.root / "gamora/stale/policy.sock"
        path.parent.mkdir(parents=True)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.bind(str(path))
        with self.fake_policy_process():
            handle = runner.start_gamora_policy_server(str(self.root), "unused.pt", instance="stale")
        runner.stop_gamora_policy_server(handle)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.bind(str(path))
            sock.listen(1)
            with mock.patch.object(runner.subprocess, "Popen") as launch:
                with self.assertRaisesRegex(RuntimeError, "already active"):
                    runner.start_gamora_policy_server(str(self.root), "unused.pt", instance="stale")
                launch.assert_not_called()
            self.assertTrue(path.exists())
        path.unlink()
        path.write_text("preserve user file")
        with self.assertRaisesRegex(RuntimeError, "not a socket"):
            runner.start_gamora_policy_server(str(self.root), "unused.pt", instance="stale")
        self.assertEqual(path.read_text(), "preserve user file")

    def test_popen_failure_closes_log(self):
        opened = []
        real_open = open

        def track_open(*args, **kwargs):
            fh = real_open(*args, **kwargs)
            opened.append(fh)
            return fh

        with mock.patch("builtins.open", side_effect=track_open), \
                mock.patch.object(runner.subprocess, "Popen", side_effect=OSError("spawn failed")):
            with self.assertRaisesRegex(OSError, "spawn failed"):
                runner.start_gamora_policy_server(str(self.root), "unused.pt", instance="spawn")
        self.assertEqual(len(opened), 1)
        self.assertTrue(opened[0].closed)

    def test_interrupted_startup_cleans_up(self):
        proc = mock.Mock()
        proc.poll.return_value = None
        with mock.patch.object(runner.subprocess, "Popen", return_value=proc), \
                mock.patch.object(runner.socket, "socket", side_effect=KeyboardInterrupt), \
                mock.patch.object(runner, "stop_gamora_policy_server", wraps=runner.stop_gamora_policy_server) as stop:
            with self.assertRaises(KeyboardInterrupt):
                runner.start_gamora_policy_server(str(self.root), "unused.pt", instance="interrupt")
        proc.terminate.assert_called_once()
        self.assertTrue(stop.call_args.args[0][1].closed)

    def test_kill_is_followed_by_wait_and_cleanup(self):
        proc = mock.Mock()
        proc.poll.return_value = None
        proc.wait.side_effect = [subprocess.TimeoutExpired("policy", 2), 0]
        log = mock.Mock()
        runner.stop_gamora_policy_server((proc, log, str(self.root / "absent.sock"), False))
        proc.kill.assert_called_once()
        self.assertEqual(proc.wait.call_args_list, [mock.call(timeout=2), mock.call(timeout=2)])
        log.close.assert_called_once()

    def test_environment_is_exported_only_for_default_instance(self):
        with mock.patch.dict(os.environ, {}, clear=False), self.fake_policy_process():
            handle = runner.start_gamora_policy_server(str(self.root), "unused.pt")
            try:
                self.assertEqual(os.environ["XQC_GAMORA_SOCKET"], handle[2])
                self.assertTrue(handle[3])
            finally:
                runner.stop_gamora_policy_server(handle)
            self.assertNotIn("XQC_GAMORA_SOCKET", os.environ)


class GamoraRetryIntegrationTest(unittest.TestCase):
    def test_parallel_startup_and_client_failures_are_retried_and_cleaned(self):
        cases = (
            ("startup", "gamora", 1, 2, 1),
            ("client", "gamora", 1, 2, 2),
            ("startup", "gamora", 0, 1, 0),
            ("none", "amphi", 1, 0, 1),
        )
        for failure, preload, retries, expected_starts, expected_runs in cases:
            with self.subTest(failure=failure, preload=preload, retries=retries), \
                    tempfile.TemporaryDirectory(prefix="gamora_retry_") as directory:
                root = Path(directory)
                logs = root / "logs"
                logs.mkdir()
                events = []
                starts = []
                runs = []

                def start(*args, **kwargs):
                    starts.append(kwargs)
                    events.append("start")
                    if failure == "startup" and len(starts) == 1:
                        raise RuntimeError("simulated startup timeout")
                    return (None, None, "/isolated-policy.sock", False)

                def stop(handle):
                    if handle:
                        events.append("stop")

                def run(*args, **kwargs):
                    runs.append(dict(args[7]))
                    events.append("run")
                    Path(kwargs["log_path"]).write_text("isolated test client\n")
                    if failure == "client" and len(runs) == 1:
                        raise RuntimeError("simulated client failure")
                    return {"qoe": 80.}, "", 0., "", []

                def pairs(*args, **kwargs):
                    return ([(1, "wifi_1", "/wifi-up", "/wifi-down", "/cell-up", "/cell-down",
                              20, 40, kwargs["seed"] + 100)], True, "/network")

                mocks = {
                    "clear_runtime_log_files": None, "cleanup_runtime_processes": None,
                    "prepare_measurement_logs": None,
                    "start_demo_server": (object(), object()), "stop_demo_server": None,
                    "wait_for_server_summary": None, "read_server_delta": "",
                    "read_transport_logs": ("", ""),
                    "select_modes": [("Gamora-XLINK" if preload == "gamora" else "Amphi", {"-Q": preload})],
                    "select_video_resources": [runner.VideoResource("bbb", "/video.mpd", "bbb")],
                    "require_fixed_video_ladder": None, "mpd_min_video_bitrate_bps": 300_000,
                    "mpd_url_from_video_mpd": "https://example.invalid/video.mpd",
                    "resolve_network_trace_dir": "/network",
                    "resolve_video_distribution_dir": "/priors/per_video",
                    "build_global_switch_trace": "/priors/all_video",
                }
                argv = ["qoe_test.py", "--only-group", "1", "--jobs", "2", "--retries", str(retries),
                        "--gamora-startup-timeout", "17", "--out-dir", str(root / "stats")]
                with ExitStack() as stack:
                    stack.enter_context(mock.patch.object(sys, "argv", argv))
                    stack.enter_context(mock.patch.object(runner, "SCRIPT_DIR", str(root)))
                    stack.enter_context(mock.patch.object(runner, "LOG_DIR", str(logs)))
                    stack.enter_context(mock.patch.object(runner, "tqdm", None))
                    stack.enter_context(mock.patch.object(runner.subprocess, "Popen",
                                                          side_effect=AssertionError("unexpected subprocess")))
                    for name, value in mocks.items():
                        stack.enter_context(mock.patch.object(runner, name, return_value=value))
                    stack.enter_context(mock.patch.object(runner, "run_shell", side_effect=run))
                    stack.enter_context(mock.patch.object(runner, "build_trace_pairs", side_effect=pairs))
                    stack.enter_context(mock.patch.object(runner, "start_gamora_policy_server", side_effect=start))
                    stack.enter_context(mock.patch.object(runner, "stop_gamora_policy_server", side_effect=stop))
                    stack.enter_context(redirect_stdout(io.StringIO()))
                    stack.enter_context(redirect_stderr(io.StringIO()))
                    if failure == "startup" and retries == 0:
                        with self.assertRaisesRegex(RuntimeError, "simulated startup timeout"):
                            runner.main()
                    else:
                        runner.main()
                        self.assertEqual(len(pd.read_csv(root / "stats/qoe.csv")), 1)
                self.assertEqual(len(starts), expected_starts)
                self.assertEqual(len(runs), expected_runs)
                self.assertTrue(all(call["startup_timeout"] == 17 for call in starts))
                if failure == "client":
                    self.assertEqual(events, ["start", "run", "stop", "start", "run", "stop"])
                elif failure == "startup" and retries:
                    self.assertEqual(events, ["start", "start", "run", "stop"])


if __name__ == "__main__":
    unittest.main()
