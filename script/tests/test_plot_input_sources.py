#!/usr/bin/env python3

import argparse
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd


PLOT_DIR = Path(__file__).resolve().parents[1] / "plot"
if str(PLOT_DIR) not in sys.path:
    sys.path.insert(0, str(PLOT_DIR))

import param_setting_lambda as lambda_plot
import qoe_breakdown


class PlotInputSourceTest(unittest.TestCase):
    def test_lambda_keeps_matching_groups_from_different_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "first.csv"
            second = root / "second.csv"
            pd.DataFrame({
                "test_name": ["Amphi", "Amphi"],
                "group": [1, 1],
                "lambda": [0.5, 0.5],
                "qoe": [1.0, 3.0],
                "waste_rate": [0.0, 0.0],
            }).to_csv(first, index=False)
            pd.DataFrame({
                "test_name": ["Amphi"],
                "group": [1],
                "lambda": [0.5],
                "qoe": [5.0],
                "waste_rate": [0.0],
            }).to_csv(second, index=False)

            args = argparse.Namespace(
                inputs=[str(first), str(second)],
                max_group=None,
                test_name="Amphi",
                scene_col="group",
                icol="lambda",
                qcol=None,
                wcol=None,
                per_video_score=False,
                norm_qoe="none",
                norm_score="none",
            )
            rows, _qcol, _wcol, _ack_owd_col = (
                lambda_plot.build_score_dataframe(args)
            )
            points, summary = lambda_plot.aggregate_for_plot(rows)

            self.assertEqual(len(points), 2)
            self.assertEqual(sorted(points["n_runs"].tolist()), [1, 2])
            self.assertEqual(int(summary.iloc[0]["n_group"]), 2)
            self.assertAlmostEqual(float(summary.iloc[0]["score_mean"]), 3.5)

    def test_repeat_median_keeps_matching_groups_from_different_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "first.csv"
            second = root / "second.csv"
            common = {
                "test_name": ["Amphi", "Amphi"],
                "group": [1, 1],
                "repeat": [1, 2],
            }
            pd.DataFrame({**common, "qoe": [1.0, 3.0]}).to_csv(
                first, index=False
            )
            pd.DataFrame({**common, "qoe": [10.0, 20.0]}).to_csv(
                second, index=False
            )

            rows = qoe_breakdown.load_results([str(first), str(second)])
            collapsed = qoe_breakdown.collapse_repeat_median(rows)

            self.assertEqual(len(collapsed), 2)
            self.assertEqual(
                sorted(collapsed["qoe"].tolist()),
                [2.0, 15.0],
            )
            self.assertEqual(
                collapsed[qoe_breakdown.INPUT_SOURCE_COLUMN].nunique(),
                2,
            )


if __name__ == "__main__":
    unittest.main()
