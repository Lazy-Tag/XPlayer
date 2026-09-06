from contextlib import redirect_stdout
import io
from pathlib import Path
import shlex
import sys
import unittest
from unittest import mock

EXP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EXP_ROOT))
from plot import render_all_figures as render


class RenderDryRunTest(unittest.TestCase):
    def dry_run(self, *flags):
        output = io.StringIO()
        argv = ["render_all_figures.py", "--dry-run", *flags]
        with mock.patch.object(sys, "argv", argv), redirect_stdout(output), \
                mock.patch.object(render.subprocess, "run") as run, \
                mock.patch.object(Path, "mkdir") as mkdir, \
                mock.patch.object(render, "run_task") as task, \
                mock.patch.object(render, "validate_png_canvas") as validate, \
                mock.patch.object(render, "ThreadPoolExecutor") as executor:
            render.main()
            run.assert_not_called()
            mkdir.assert_not_called()
            task.assert_not_called()
            validate.assert_not_called()
            executor.assert_not_called()
        return output.getvalue()

    def commands(self, output):
        return [shlex.split(line) for line in output.splitlines()
                if line and not line.startswith("#")]

    def test_only_filters_tasks_and_includes_validators_without_side_effects(self):
        output = self.dry_run("--only", "ablation")
        tasks = render.build_tasks(render.DEFAULT_RESULT_ROOT)
        ablation = next(task for task in tasks if task.name == "ablation")
        expected = [render.task_command(ablation)] + [
            render.script_command(script) for _, script in render.VALIDATORS]
        self.assertEqual(self.commands(output), expected)
        self.assertIn(str(render.REPO_ROOT), output)
        self.assertIn("--baseline-input", output)

    def test_all_commands_match_execution_builders(self):
        tasks = render.build_tasks(render.DEFAULT_RESULT_ROOT)
        commands = self.commands(self.dry_run())
        self.assertEqual(commands, [render.task_command(task) for task in tasks] + [
            render.script_command(script) for _, script in render.VALIDATORS])

    def test_parallel_preview_preserves_quoting_and_overridden_root(self):
        root = Path("result data 'quoted' $literal").resolve()
        output = self.dry_run("--result-root", str(root), "--jobs", "4",
                              "--only", "user_interaction,ablation", "--verbose")
        tasks = [task for task in render.build_tasks(root)
                 if task.name in {"user_interaction", "ablation"}]
        self.assertEqual(self.commands(output)[:2], [render.task_command(task) for task in tasks])
        self.assertIn("4 concurrent processes", output)
        self.assertTrue(all("--quiet" in command for command in self.commands(output)[:2]))

    def test_unknown_task_is_rejected_before_execution(self):
        with mock.patch.object(render.subprocess, "run") as run, \
                mock.patch.object(Path, "mkdir") as mkdir, \
                mock.patch.object(sys, "argv", ["render_all_figures.py", "--dry-run", "--only", "bad_task"]):
            with self.assertRaisesRegex(ValueError, "unknown --only tasks: bad_task"):
                render.main()
            run.assert_not_called()
            mkdir.assert_not_called()

    def test_run_task_uses_exact_preview_command(self):
        task = render.FigureTask("example", "example.py", ("input with spaces",), ())
        with mock.patch.object(render.subprocess, "run") as run, \
                mock.patch.object(render, "validate_png_canvas"):
            render.run_task(task, False)
        run.assert_called_once_with(render.task_command(task), cwd=render.REPO_ROOT,
                                    check=True, stdout=render.subprocess.DEVNULL)


if __name__ == "__main__":
    unittest.main()
