from pathlib import Path
import sys
import unittest
from unittest import mock

import pandas as pd

EXP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EXP_ROOT))
from plot import cca_performance, cold_start_performance, overall_performance
from plot import render_all_figures, same_abr_performance, user_interaction_performance


class XlinkDefaultsTest(unittest.TestCase):
    def test_breakdown_and_renderer_use_same_xlink_groups(self):
        expected = ["Dashlet-XLINK", "DeLoad-XLINK", "Gamora-XLINK", "Amphi"]
        self.assertEqual(overall_performance.DEFAULT_PRINT_GROUPS, expected)
        for root in (render_all_figures.DEFAULT_RESULT_ROOT, Path("custom_results")):
            task = next(task for task in render_all_figures.build_tasks(root)
                        if task.name == "overall_breakdown")
            index = task.arguments.index("--groups")
            self.assertEqual(task.arguments[index + 1].split(","), expected)

    def test_scheduler_defaults_select_xlink_even_when_chorus_is_present(self):
        frame = pd.DataFrame({"test_name": [
            "Dashlet-Chorus", "Dashlet-MinRTT", "Dashlet-XLINK", "Amphi"]})
        for module in (cold_start_performance, same_abr_performance, user_interaction_performance):
            with self.subTest(module=module.__name__), mock.patch.object(sys, "argv", ["plot.py"]):
                args = module.parse_args()
                self.assertEqual(args.scheduler, "XLINK")
                self.assertEqual(module.select_mode(frame, "Dashlet", args.scheduler), "Dashlet-XLINK")
                self.assertEqual(module.select_mode(frame, "Amphi", args.scheduler), "Amphi")
            with mock.patch.object(sys, "argv", ["plot.py", "--scheduler", "Chorus"]):
                args = module.parse_args()
                self.assertEqual(module.select_mode(frame, "Dashlet", args.scheduler), "Dashlet-Chorus")

    def test_cca_defaults_exclude_chorus_but_keep_explicit_override(self):
        with mock.patch.object(sys, "argv", ["cca_performance.py"]):
            args = cca_performance.parse_args()
        self.assertEqual(args.methods, "Dashlet,DeLoad,Gamora,Amphi")
        for name in ("Dashlet", "DeLoad", "Gamora"):
            self.assertEqual(cca_performance.METHOD_ALIASES[f"{name}-XLINK"], name)
        with mock.patch.object(sys, "argv", ["cca_performance.py", "--methods", "Dashlet-Chorus,Amphi"]):
            self.assertEqual(cca_performance.parse_args().methods, "Dashlet-Chorus,Amphi")


if __name__ == "__main__":
    unittest.main()
