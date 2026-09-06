from contextlib import redirect_stdout
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import paths
from experiments import config, overall, qoe


class ScriptEntrypointTest(unittest.TestCase):
    def run_entry(self, relative, argument, cwd):
        return subprocess.run(
            [sys.executable, "-B", str(paths.SCRIPT_DIR / relative), argument],
            cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, timeout=30)

    def test_compatible_and_canonical_help_match_from_another_directory(self):
        for legacy, canonical in (
                ("qoe_test.py", "experiments/qoe.py"),
                ("test_overall.py", "experiments/overall.py")):
            with self.subTest(entry=legacy), tempfile.TemporaryDirectory() as cwd:
                old = self.run_entry(legacy, "--help", cwd)
                new = self.run_entry(canonical, "--help", cwd)
                self.assertEqual(old.returncode, 0, old.stderr)
                self.assertEqual(new.returncode, 0, new.stderr)
                normalize = lambda text: text.replace(Path(legacy).name, "ENTRY").replace(
                    Path(canonical).name, "ENTRY")
                self.assertEqual(normalize(old.stdout), normalize(new.stdout))
                self.assertIn("--jobs", old.stdout)
                self.assertEqual(list(Path(cwd).iterdir()), [])

    def test_invalid_arguments_fail_without_creating_experiment_outputs(self):
        for entry in ("qoe_test.py", "test_overall.py",
                      "experiments/qoe.py", "experiments/overall.py"):
            with self.subTest(entry=entry), tempfile.TemporaryDirectory() as cwd:
                result = self.run_entry(entry, "--xplayer-invalid-option", cwd)
                self.assertEqual(result.returncode, 2)
                self.assertIn("unrecognized arguments", result.stderr)
                self.assertEqual(list(Path(cwd).iterdir()), [])

    def test_legacy_imports_share_the_canonical_runtime(self):
        import qoe_test
        import test_overall
        self.assertIs(qoe_test, qoe)
        self.assertIs(test_overall, overall)

    def test_runtime_inputs_and_overall_launcher_keep_the_script_root(self):
        self.assertEqual(Path(config.SCRIPT_DIR), paths.SCRIPT_DIR)
        self.assertEqual(Path(config.VIDEO_RESOURCE_DIR), paths.VIDEO_RESOURCE_DIR)
        self.assertEqual(Path(config.PACKAGED_DATASET_DIR), paths.TRACE_REPOSITORY)
        self.assertEqual(overall.EXP_DIR, paths.SCRIPT_DIR)
        self.assertEqual(overall.QOE_TEST, paths.SCRIPT_DIR / "qoe_test.py")
        self.assertTrue(overall.QOE_TEST.is_file())

    def test_qoe_interrupt_preserves_exit_status(self):
        with mock.patch.object(qoe, "main", side_effect=KeyboardInterrupt), \
                redirect_stdout(io.StringIO()) as output:
            with self.assertRaises(SystemExit) as raised:
                qoe.cli()
        self.assertEqual(raised.exception.code, 130)
        self.assertIn("QoE run stopped", output.getvalue())


if __name__ == "__main__":
    unittest.main()
