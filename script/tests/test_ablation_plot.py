from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import pandas as pd

EXP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EXP_ROOT))
from plot import ablation
from plot import render_all_figures as render


class AblationBaselineTest(unittest.TestCase):
    def test_standalone_defaults_to_0901_overall(self):
        with mock.patch.object(sys, "argv", ["ablation.py", "ablation_results"]):
            args = ablation.parse_args()
        self.assertEqual(args.baseline_input,
                         [str(EXP_ROOT / "result_nsdi27_0901/overall_performance")])
        self.assertEqual(args.baseline_scheduler, "XLINK")
        self.assertIsNone(args.repeat)

    def test_renderer_uses_overall_from_selected_result_root(self):
        for root in (render.DEFAULT_RESULT_ROOT, Path("custom_results")):
            with self.subTest(root=root):
                task = next(task for task in render.build_tasks(root) if task.name == "ablation")
                with mock.patch.object(sys, "argv", ["ablation.py", *task.arguments]):
                    args = ablation.parse_args()
                self.assertEqual(args.inputs, [str(root / "ablation_study")])
                self.assertEqual(args.baseline_input, [str(root / "overall_performance")])
                self.assertEqual(args.repeat, 1)

    def test_qoe_and_waste_use_same_best_non_amphi_method(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keys = {"test_name": ["Gamora-XLINK"] * 2 + ["DeLoad-Chorus"] * 2 + ["Amphi"] * 2,
                    "group": [1, 2] * 3}
            pd.DataFrame({**keys, "avg_qoe": [3.0, 5.0, 6.0, 8.0, 9.0, 10.0]}).to_csv(
                root / "qoe.csv", index=False)
            pd.DataFrame({**keys, "avg_waste_rate": [.4, .6, .1, .2, .01, .02]}).iloc[::-1].to_csv(
                root / "waste_rate.csv", index=False)
            selected = ablation.select_baseline_metrics([str(root)], None, None)
            chorus = ablation.select_baseline_metrics([str(root)], None, None, "Chorus")
            all_schedulers = ablation.select_baseline_metrics([str(root)], None, None, "all")
            with self.assertRaisesRegex(ValueError, "no baseline methods for scheduler MinRTT"):
                ablation.select_baseline_metrics([str(root)], None, None, "MinRTT")
        self.assertEqual(selected["qoe"].method, "Gamora-XLINK")
        self.assertEqual(selected["waste_rate"].method, "Gamora-XLINK")
        self.assertEqual(selected["qoe"].stats.mean, 4.0)
        self.assertEqual(selected["waste_rate"].stats.mean, .5)
        for alternative in (chorus, all_schedulers):
            self.assertEqual(alternative["qoe"].method, "DeLoad-Chorus")
            self.assertEqual(alternative["qoe"].stats.mean, 7.0)
            self.assertEqual(alternative["waste_rate"].method, "DeLoad-Chorus")

    def test_scheduler_filter_accepts_full_and_legacy_xlink_names(self):
        for method in ("Dashlet-XLINK", "DeLoad-XLINK", "Gamora-XLINK", "DA-X", "DE-X", "GA-X"):
            with self.subTest(method=method):
                self.assertTrue(ablation.is_baseline_candidate(method))
        for method in ("Amphi", "Amphi-XLINK", "Dashlet-Chorus", "DE-C", "Gamora-MinRTT", "MS", "Baseline"):
            with self.subTest(method=method):
                self.assertFalse(ablation.is_baseline_candidate(method))


class AblationRepeatTest(unittest.TestCase):
    def test_cli_accepts_repeat_and_rejects_nonpositive_repeat(self):
        with mock.patch.object(sys, "argv", ["ablation.py", "results", "--repeat", "1"]):
            self.assertEqual(ablation.parse_args().repeat, 1)
        for value in ("0", "-1", "1.5"):
            with self.subTest(value=value), mock.patch.object(
                sys, "argv", ["ablation.py", "results", "--repeat", value]
            ), mock.patch.object(sys, "stderr"):
                with self.assertRaises(SystemExit) as raised:
                    ablation.parse_args()
                self.assertEqual(raised.exception.code, 2)

    def test_filter_uses_repeat_column_not_group_number(self):
        frame = pd.DataFrame({"repeat": ["1", "2", None, "bad"], "group": [99, 1, 2, 3]})
        original = frame.copy(deep=True)
        self.assertEqual(ablation.filter_repeat(frame, 1)["group"].tolist(), [99])
        self.assertIs(ablation.filter_repeat(frame, None), frame)
        pd.testing.assert_frame_equal(frame, original)
        with self.assertRaisesRegex(ValueError, "no rows for repeat 3"):
            ablation.filter_repeat(frame, 3)
        with self.assertRaisesRegex(KeyError, "must contain repeat"):
            ablation.filter_repeat(frame.drop(columns="repeat"), 1)

    def test_ms_as_override_uses_same_repeat(self):
        main = pd.DataFrame({
            "test_name": ["MS", "MS", "MS+AS", "MS+AS"],
            "repeat": [1, 2, 1, 2], "group": [1, 1, 1, 1],
            "qoe": [1.0, 20.0, 3.0, 40.0],
        })
        override = main[main["test_name"] == "MS+AS"].assign(qoe=[5.0, 60.0])
        with mock.patch.object(ablation, "load_results", side_effect=[main, override]):
            selected = ablation.load_selected_results(["main"], ["override"], None, repeat=1)
        self.assertEqual(selected["repeat"].tolist(), [1, 1])
        self.assertEqual(selected["qoe"].tolist(), [1.0, 5.0])

    def test_baseline_is_reselected_within_requested_repeat(self):
        frame = pd.DataFrame({
            "test_name": ["Dashlet-XLINK", "Dashlet-XLINK", "Gamora-XLINK", "Gamora-XLINK"],
            "repeat": [1, 2, 1, 2], "group": [1, 1, 1, 1],
            "qoe": [5.0, 1.0, 2.0, 100.0], "waste_rate": [.3, .4, .5, .6],
        })
        with mock.patch.object(ablation, "load_results", return_value=frame):
            selected = ablation.select_baseline_metrics(["baseline"], None, None, repeat=1)
            pooled = ablation.select_baseline_metrics(["baseline"], None, None)
        self.assertEqual(selected["qoe"].method, "Dashlet-XLINK")
        self.assertEqual(selected["qoe"].stats.mean, 5.0)
        self.assertEqual(selected["qoe"].stats.n, 1)
        self.assertEqual(selected["waste_rate"].method, "Dashlet-XLINK")
        self.assertEqual(selected["waste_rate"].stats.mean, .3)
        self.assertEqual(pooled["qoe"].method, "Gamora-XLINK")

    def test_cli_filters_split_tables_before_statistics_and_normalization(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keys = {"test_name": ["MS", "MS", "MS+DS+AS", "MS+DS+AS",
                                  "Dashlet-XLINK", "Dashlet-XLINK"],
                    "group": [1] * 6, "repeat": [1, 2] * 3}
            pd.DataFrame({**keys, "avg_qoe": [1., 20., 3., 40., 2., 100.]}).to_csv(
                root / "qoe.csv", index=False)
            pd.DataFrame({**keys, "avg_waste_rate": [.1, .8, .2, .9, .3, .7]}).iloc[::-1].to_csv(
                root / "waste_rate.csv", index=False)
            original = {path: path.read_bytes() for path in root.glob("*.csv")}
            with mock.patch.object(sys, "argv", ["ablation.py", str(root), "--baseline-input",
                                               str(root), "--repeat", "1"]), \
                    mock.patch("builtins.print"), \
                    mock.patch.object(ablation, "plot_ablation", return_value=("plot.png", "plot.pdf")) as draw:
                ablation.main()
            stats, normalizers = draw.call_args.args[:2]
            self.assertEqual(stats["qoe"]["MS"].mean, 1.)
            self.assertEqual(stats["qoe"]["MS+DS+AS"].mean, 3.)
            self.assertEqual(stats["qoe"]["Baseline"].mean, 2.)
            self.assertTrue(all(item.n == 1 for item in stats["qoe"].values()))
            self.assertLessEqual(normalizers["qoe"], 3.)
            self.assertEqual(stats["waste_rate"]["MS"].mean, .1)
            for path, content in original.items():
                self.assertEqual(path.read_bytes(), content)


if __name__ == "__main__":
    unittest.main()
