import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import paths
from experiments import dataset, runner


class ProjectLayoutTest(unittest.TestCase):
    def test_dependencies_are_gitlinks_with_exact_trace_tree(self):
        result = subprocess.check_output(
            ["git", "ls-files", "--stage", "third_party"],
            cwd=paths.PROJECT_ROOT, text=True)
        self.assertIn("160000", result)
        for name in ("xquic", "mpshell", "short-video_streaming_trace_set"):
            self.assertIn(f"third_party/{name}", result)
        tree = subprocess.check_output(
            ["git", "rev-parse", "HEAD:trace_set"],
            cwd=paths.TRACE_REPOSITORY, text=True).strip()
        self.assertEqual(tree, "8b73f9abf5c70718a58b43afab1d7e69e4302672")

    def test_paths_are_independent_of_caller_directory(self):
        with tempfile.TemporaryDirectory() as other:
            env = dict(os.environ, PYTHONPATH=str(paths.SCRIPT_DIR))
            env.pop("XPLAYER_BUILD_DIR", None)
            actual = subprocess.check_output(
                [sys.executable, "-B", "-c",
                 "from paths import player_binary; print(player_binary())"],
                cwd=other, env=env, text=True).strip()
        self.assertEqual(actual, str(paths.PROJECT_ROOT / "build/player/player"))

    def test_build_override_and_invalid_player_variant(self):
        with mock.patch.dict(os.environ, {"XPLAYER_BUILD_DIR": "build/custom"}):
            self.assertEqual(paths.player_binary("debug"),
                             paths.PROJECT_ROOT / "build/custom/player/player_debug")
            self.assertEqual(paths.server_binary(),
                             paths.PROJECT_ROOT / "build/custom/demo/demo_server")
        with self.assertRaisesRegex(ValueError, "unsupported player variant"):
            paths.player_binary("unknown")

    def test_missing_trace_submodule_has_initialization_hint(self):
        with tempfile.TemporaryDirectory() as missing:
            with mock.patch.object(dataset, "PACKAGED_DATASET_DIR", missing):
                with self.assertRaisesRegex(RuntimeError, "README.md"):
                    dataset.packaged_trace_set_dir()

    def test_incomplete_trace_submodule_rejects_missing_switches(self):
        with tempfile.TemporaryDirectory() as root:
            for name in ("wifi", "cellular"):
                Path(root, "trace_set", name).mkdir(parents=True)
            with mock.patch.object(dataset, "PACKAGED_DATASET_DIR", root):
                with self.assertRaisesRegex(RuntimeError, "no switch_trace"):
                    dataset.packaged_trace_set_dir()

    def test_missing_xquic_fails_before_dependency_discovery(self):
        with tempfile.TemporaryDirectory() as root:
            result = subprocess.run(
                ["cmake", "-S", str(paths.PROJECT_ROOT), "-B", root,
                 f"-DXPLAYER_XQUIC_DIR={root}/missing"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("XQUIC submodule missing", result.stdout)
        self.assertIn("README.md", result.stdout)

    def test_missing_nested_boringssl_has_initialization_hint(self):
        with tempfile.TemporaryDirectory() as root:
            xquic = Path(root, "xquic")
            xquic.mkdir()
            (xquic / "CMakeLists.txt").write_text("")
            result = subprocess.run(
                ["cmake", "-S", str(paths.PROJECT_ROOT), "-B", root,
                 f"-DXPLAYER_XQUIC_DIR={xquic}",
                 "-DSSL_TYPE=boringssl", f"-DSSL_PATH={root}/missing"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("BoringSSL source missing", result.stdout)
        self.assertIn("docs/development.md", result.stdout)

    def test_server_uses_build_binary_in_isolated_run(self):
        with tempfile.TemporaryDirectory() as root:
            binary = Path(root, "demo_server")
            binary.write_text("#!/bin/sh\nexit 0\n")
            binary.chmod(0o755)
            proc = mock.Mock()
            proc.poll.return_value = None
            with mock.patch.object(runner, "server_binary", return_value=binary), \
                    mock.patch.object(runner.subprocess, "Popen", return_value=proc) as spawn, \
                    mock.patch.object(runner, "ServerOutputDrainer"):
                runner.start_demo_server(quiet=True, run_dir=str(Path(root, "run")))
            self.assertIn(str(binary), spawn.call_args.args[0])
            self.assertEqual(spawn.call_args.kwargs["cwd"], str(Path(root, "run")))

    def test_missing_server_does_not_launch_process(self):
        with tempfile.TemporaryDirectory() as root:
            with mock.patch.object(runner, "server_binary", return_value=Path(root, "missing")), \
                    mock.patch.object(runner.subprocess, "Popen") as spawn:
                with self.assertRaisesRegex(RuntimeError, "validate.sh build"):
                    runner.start_demo_server(quiet=True)
                spawn.assert_not_called()

    def test_replay_resolves_logs_from_before_the_move(self):
        from analysis.preload_switch_replay import resolve_logged_path
        old = "/former/checkout/exp/datasets/trace_sets/v1/wifi/00.down"
        self.assertEqual(resolve_logged_path(old),
                         paths.TRACE_SET_DIR / "wifi/00.down")
        self.assertEqual(resolve_logged_path("/former/checkout/exp/models/gamora/policy.pt"),
                         paths.MODEL_DIR / "gamora/policy.pt")

    def test_global_switch_output_preserves_bytes_outside_dependency(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root, "dependency", "switch_trace")
            source.mkdir(parents=True)
            trace = source / "video_1.txt"
            trace.write_text("10\n1 2\n3 4\n")
            runtime = Path(root, "script")
            with mock.patch.object(dataset, "SCRIPT_DIR", str(runtime)):
                output = Path(dataset.build_global_switch_trace(str(source)))
            self.assertTrue(output.is_relative_to(runtime / "tmp"))
            self.assertEqual((output / "video_global.txt").read_text(),
                             "10\n1 2\n3 4\n")
            self.assertEqual(list(source.iterdir()), [trace])
            self.assertEqual(list(source.parent.iterdir()), [source])

    def test_invalid_global_switch_trace_does_not_create_runtime_output(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root, "dependency")
            source.mkdir()
            (source / "video_1.txt").write_text("invalid\n")
            runtime = Path(root, "script")
            with mock.patch.object(dataset, "SCRIPT_DIR", str(runtime)):
                with self.assertRaisesRegex(RuntimeError, "invalid switch trace"):
                    dataset.build_global_switch_trace(str(source))
            self.assertFalse(runtime.exists())


if __name__ == "__main__":
    unittest.main()
