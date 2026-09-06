#!/usr/bin/env python3

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from experiments.runner import ServerOutputDrainer, start_client_process


EXP_DIR = Path(__file__).resolve().parents[1]


class ClientProcessTest(unittest.TestCase):
    @mock.patch("experiments.runner.subprocess.Popen")
    def test_client_starts_in_a_new_session(self, popen):
        expected = mock.sentinel.process
        popen.return_value = expected

        result = start_client_process(
            ["client", "--flag"],
            12,
            {"TEST_ENV": "1"},
            cwd="/tmp/run",
        )

        self.assertIs(result, expected)
        popen.assert_called_once_with(
            ["client", "--flag"],
            stdin=subprocess.DEVNULL,
            stdout=12,
            stderr=12,
            close_fds=True,
            env={"TEST_ENV": "1"},
            cwd="/tmp/run",
            start_new_session=True,
        )


class KillScriptTest(unittest.TestCase):
    @staticmethod
    def write_fake_sudo(directory: Path, body: str) -> None:
        fake_sudo = directory / "sudo"
        fake_sudo.write_text(
            "#!/usr/bin/env bash\n" + body,
            encoding="utf-8",
        )
        fake_sudo.chmod(0o755)

    def test_cleanup_uses_exact_names_and_graceful_signal_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            call_log = tmp_path / "sudo.log"
            self.write_fake_sudo(
                tmp_path,
                'printf "%s\\n" "$*" >> "$KILL_TEST_LOG"\nexit 0\n',
            )
            env = os.environ.copy()
            env["PATH"] = f"{tmp_path}:{env['PATH']}"
            env["KILL_TEST_LOG"] = str(call_log)

            result = subprocess.run(
                ["bash", str(EXP_DIR / "analysis" / "kill.sh")],
                cwd=EXP_DIR,
                env=env,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            calls = call_log.read_text(encoding="utf-8")
            self.assertIn("-n pkill -TERM -x -- mpshell", calls)
            self.assertIn("-n pkill -KILL -x -- player", calls)
            self.assertNotIn(" -f ", calls)

    def test_cleanup_fails_fast_without_noninteractive_sudo(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            self.write_fake_sudo(tmp_path, "exit 1\n")
            env = os.environ.copy()
            env["PATH"] = f"{tmp_path}:{env['PATH']}"

            result = subprocess.run(
                ["bash", str(EXP_DIR / "analysis" / "kill.sh")],
                cwd=EXP_DIR,
                env=env,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )

            self.assertEqual(result.returncode, 1)
            self.assertIn(
                "requires non-interactive sudo",
                result.stderr,
            )


class ServerOutputDrainerTest(unittest.TestCase):
    def start_writer(self, script: str):
        return subprocess.Popen(
            [sys.executable, "-c", script],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )

    def test_wait_for_text_wakes_when_fragmented_marker_arrives(self):
        proc = self.start_writer(
            "import os, time; "
            "os.write(1, b'create ipv6 '); "
            "time.sleep(0.02); "
            "os.write(1, b'socket fd: 10\\n')"
        )
        drainer = ServerOutputDrainer(proc)
        try:
            self.assertTrue(
                drainer.wait_for_text("create ipv6 socket fd:", 0.5)
            )
            self.assertEqual(proc.wait(timeout=1), 0)
            self.assertIn("socket fd: 10", drainer.take())
        finally:
            if proc.poll() is None:
                proc.kill()
            drainer.close()

    def test_wait_for_text_returns_immediately_after_marker(self):
        proc = self.start_writer(
            "import os, time; "
            "os.write(1, b'avg_allocation_ack_delay:12.3\\n'); "
            "time.sleep(0.2)"
        )
        drainer = ServerOutputDrainer(proc)
        try:
            self.assertTrue(
                drainer.wait_for_text("avg_allocation_ack_delay:", 0.5)
            )
            started = time.monotonic()
            self.assertTrue(
                drainer.wait_for_text("avg_allocation_ack_delay:", 0.5)
            )
            self.assertLess(time.monotonic() - started, 0.05)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=1)
            drainer.close()

    def test_wait_for_text_times_out_without_marker(self):
        proc = self.start_writer("import time; time.sleep(0.2)")
        drainer = ServerOutputDrainer(proc)
        try:
            started = time.monotonic()
            self.assertFalse(drainer.wait_for_text("missing", 0.03))
            elapsed = time.monotonic() - started
            self.assertGreaterEqual(elapsed, 0.02)
            self.assertLess(elapsed, 0.15)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=1)
            drainer.close()


if __name__ == "__main__":
    unittest.main()
