import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd


EXP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EXP_DIR / "plot"))

from print_qoe_waste_sweep import (
    INPUT_SOURCE_COLUMN,
    load_results,
    resolve_test_name,
)


class MultipleInputTest(unittest.TestCase):
    @staticmethod
    def write_result(root: Path, qoe: float, waste: float) -> None:
        pd.DataFrame({
            "test_name": ["Amphi"],
            "group": [1],
            "scene": ["scene"],
            "avg_qoe": [qoe],
            "avg_bitrate": [1.0],
            "avg_waste_rate": [waste],
            "lambda": [0.5],
        }).drop(columns=["avg_waste_rate"]).to_csv(
            root / "qoe.csv", index=False
        )
        pd.DataFrame({
            "test_name": ["Amphi"],
            "group": [1],
            "scene": ["scene"],
            "avg_waste_rate": [waste],
            "lambda": [0.5],
        }).to_csv(root / "waste_rate.csv", index=False)

    def test_same_group_from_two_inputs_remains_two_samples(self):
        with tempfile.TemporaryDirectory() as tmp:
            roots = [Path(tmp) / "stats_a", Path(tmp) / "stats_b"]
            for root in roots:
                root.mkdir()
            self.write_result(roots[0], 1.0, 0.1)
            self.write_result(roots[1], 3.0, 0.2)

            result = load_results(roots)

        self.assertEqual(len(result), 2)
        self.assertEqual(sorted(result["avg_qoe"]), [1.0, 3.0])
        self.assertEqual(result[INPUT_SOURCE_COLUMN].nunique(), 2)

    def test_default_test_name_falls_back_to_all_without_amphi(self):
        frame = pd.DataFrame({"test_name": ["MS", "MS+DS"]})
        self.assertEqual(resolve_test_name(frame, None), "all")

    def test_default_test_name_keeps_amphi_compatibility(self):
        frame = pd.DataFrame({"test_name": ["Amphi", "MS"]})
        self.assertEqual(resolve_test_name(frame, None), "Amphi")


if __name__ == "__main__":
    unittest.main()
