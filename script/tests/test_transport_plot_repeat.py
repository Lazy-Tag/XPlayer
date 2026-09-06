from contextlib import redirect_stdout
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import pandas as pd

EXP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EXP_ROOT))
from plot import ack_owd, assembling_delay, render_all_figures


class TransportPlotRepeatTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.path = self.root / "transport.csv"
        self.frame = pd.DataFrame({
            "test_name": [method for method in ("MS", "MS+AS", "MS+DS") for _ in range(2)],
            # Repeat must be selected by metadata, not by a group <= 89 shortcut.
            "group": [99, 1] * 3,
            "repeat": [1, 2] * 3,
            "avg_ack_owd": [10., 100.] * 3,
            "avg_allocation_ack_delay": [20., 200.] * 3,
            "ack_owd": ["1 3 0 -1 nan inf bad", "100 300"] * 3,
            "assembling_delay": ["0 1000 3000 bad", "100000 300000"] * 3,
            "delay": [2000., 200000.] * 3,
        })
        self.frame.to_csv(self.path, index=False)

    def load_delays(self, paths=None, **kwargs):
        options = dict(use_delay_col=False, delay_col_name="delay",
                       assembling_col_name="assembling_delay", group=None, max_group=None)
        options.update(kwargs)
        return assembling_delay.load_delays(paths or [str(self.path)], **options)

    def test_cli_defaults_and_explicit_repeat(self):
        for module in (ack_owd, assembling_delay):
            for flags, expected in (([], None), (["--repeat", "1"], 1), (["--repeat", "2"], 2)):
                with self.subTest(module=module.__name__, flags=flags), mock.patch.object(
                    sys, "argv", ["plot.py", *flags]
                ):
                    self.assertEqual(module.parse_args().repeat, expected)
            for value in ("0", "-1", "1.5"):
                with mock.patch.object(sys, "argv", ["plot.py", "--repeat", value]), \
                        mock.patch.object(sys, "stderr"):
                    with self.assertRaises(SystemExit) as raised:
                        module.parse_args()
                    self.assertEqual(raised.exception.code, 2)

    def test_filters_combine_repeat_with_group_without_mutating_input(self):
        frame = self.frame.assign(repeat=self.frame["repeat"].astype(str))
        original = frame.copy(deep=True)
        for module in (ack_owd, assembling_delay):
            with self.subTest(module=module.__name__):
                selected = module.filter_group_rows(frame, "99", 99, str(self.path), repeat=1)
                self.assertEqual(len(selected), 3)
                self.assertEqual(selected["group"].unique().tolist(), [99])
                self.assertTrue(module.filter_group_rows(frame, None, 89, str(self.path), repeat=1).empty)
                self.assertIs(module.filter_group_rows(frame, None, None, str(self.path)), frame)
        pd.testing.assert_frame_equal(frame, original)

    def test_ack_averages_and_raw_samples_use_same_repeat(self):
        original = self.path.read_bytes()
        for column, expected in ((ack_owd.ACK_OWD_COLUMN, 10.),
                                 (ack_owd.ALLOCATION_DELAY_COLUMN, 20.)):
            values = ack_owd.load_avg_metric([str(self.path)], None, None, column, repeat=1)
            self.assertEqual(values, {method: [expected] for method in ("MS", "MS+AS", "MS+DS")})
            pooled = ack_owd.load_avg_metric([str(self.path)], None, None, column)
            self.assertEqual(pooled["MS"], [expected, expected * 10])
        samples = ack_owd.load_ack_owd_samples([str(self.path)], None, None, repeat=1)
        self.assertEqual(samples["MS"], [1., 3.])
        pooled = ack_owd.load_ack_owd_samples([str(self.path)], None, None)
        self.assertEqual(pooled["MS"], [1., 3., 100., 300.])
        self.assertEqual(self.path.read_bytes(), original)

    def test_assembling_samples_and_scalar_mode_preserve_units_and_zero(self):
        original = self.path.read_bytes()
        selected = self.load_delays(repeat=1)
        self.assertEqual(selected["MS"], [0., 1., 3.])
        self.assertEqual(self.load_delays()["MS"], [0., 1., 3., 100., 300.])
        self.assertEqual(self.load_delays(repeat=1, use_delay_col=True)["MS"], [2.])
        self.assertEqual(self.load_delays(repeat=2, use_delay_col=True)["MS"], [200.])
        stats = assembling_delay.calc_stats(selected)
        self.assertEqual(stats.loc["MS", "n"], 3)
        self.assertAlmostEqual(stats.loc["MS", "mean"], 4. / 3.)
        self.assertEqual(self.path.read_bytes(), original)

    def test_multiple_files_skip_nonmatching_repeats_and_keep_legacy_default(self):
        extra = self.root / "repeat2.csv"
        self.frame[self.frame["repeat"] == 2].to_csv(extra, index=False)
        paths = [str(self.path), str(extra)]
        self.assertEqual(self.load_delays(paths, repeat=1)["MS"], [0., 1., 3.])
        self.assertEqual(ack_owd.load_ack_owd_samples(paths, None, None, repeat=1)["MS"], [1., 3.])
        self.assertEqual(ack_owd.load_avg_metric(paths, None, None, "avg_ack_owd", repeat=1)["MS"], [10.])
        self.assertFalse(self.load_delays(repeat=3))
        self.assertFalse(ack_owd.load_ack_owd_samples(paths, None, None, repeat=3))
        self.frame.drop(columns="repeat").to_csv(self.path, index=False)
        self.assertEqual(self.load_delays()["MS"], [0., 1., 3., 100., 300.])
        self.assertEqual(ack_owd.load_ack_owd_samples([str(self.path)], None, None)["MS"], [1., 3., 100., 300.])
        for loader in (
            lambda: self.load_delays(repeat=1),
            lambda: ack_owd.load_avg_metric([str(self.path)], None, None, "avg_ack_owd", repeat=1),
            lambda: ack_owd.load_ack_owd_samples([str(self.path)], None, None, repeat=1),
        ):
            with self.assertRaisesRegex(KeyError, "missing required column: repeat"):
                loader()

    def test_ack_cli_filters_boxplot_cdf_and_allocation_summary(self):
        with mock.patch.object(sys, "argv", ["ack_owd.py", str(self.root), "--repeat", "1"]), \
                redirect_stdout(io.StringIO()), \
                mock.patch.object(ack_owd, "print_summary") as summary, \
                mock.patch.object(ack_owd, "plot_ack_owd", return_value=("box.png", "box.pdf")) as box, \
                mock.patch.object(ack_owd, "plot_ack_owd_cdf", return_value=("cdf.png", "cdf.pdf")) as cdf:
            ack_owd.main()
        self.assertEqual(box.call_args.args[0]["MS"], [10.])
        self.assertEqual(cdf.call_args.args[0]["MS"], [1., 3.])
        self.assertEqual(summary.call_args.args[1]["MS"], [20.])

    def test_assembling_cli_filters_cdf_bar_summary_and_tail_report(self):
        with mock.patch.object(sys, "argv", ["assembling_delay.py", str(self.root),
                                           "--repeat", "1", "--bar-out", "bar.png"]), \
                redirect_stdout(io.StringIO()), \
                mock.patch.object(assembling_delay, "plot_cdf", return_value=(None, "cdf.png", "cdf.pdf")) as cdf, \
                mock.patch.object(assembling_delay, "plot_bar") as bar, \
                mock.patch.object(assembling_delay, "print_summary") as summary, \
                mock.patch.object(assembling_delay, "print_tail_report") as tail:
            assembling_delay.main()
        self.assertEqual(cdf.call_args.args[0]["MS"], [0., 1., 3.])
        self.assertEqual(bar.call_args.args[0].loc["MS", "n"], 3)
        self.assertEqual(summary.call_args.args[0].loc["MS+AS", "n"], 3)
        self.assertEqual(tail.call_args.kwargs["repeat"], 1)

    def test_tail_report_filters_repeat_suffix_and_single_run_logs(self):
        line = ("[00:00:001 INFO Transport] Stream=4 | Video=0 | Chunk=0 | Cost=1.0s | "
                "Throughput=1.0Mbps/s | Out of order=1 | Delay=[300000]\n")
        for name in ("99-MS-r1.log", "1-MS-r2.log", "3-MS.log"):
            (self.root / name).write_text(line)
        events = assembling_delay.collect_tail_events(str(self.root), 200., 8, repeat=1)
        self.assertEqual({event["group"] for event in events}, {"99", "3"})
        events = assembling_delay.collect_tail_events(str(self.root), 200., 8, repeat=2)
        self.assertEqual([event["group"] for event in events], ["1"])
        self.assertEqual(len(assembling_delay.collect_tail_events(str(self.root), 200., 8)), 3)

    def test_renderer_passes_repeat_one_to_both_scripts(self):
        scripts = {"ack_owd": ack_owd, "assembling_delay": assembling_delay}
        for task in render_all_figures.build_tasks(render_all_figures.DEFAULT_RESULT_ROOT):
            if task.name not in scripts:
                continue
            with self.subTest(task=task.name), mock.patch.object(sys, "argv", [task.script, *task.arguments]):
                args = scripts[task.name].parse_args()
                self.assertEqual(args.repeat, 1)


if __name__ == "__main__":
    unittest.main()
