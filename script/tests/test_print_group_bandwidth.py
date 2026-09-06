import csv
import sys
import tempfile
import unittest
from pathlib import Path


EXP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EXP_DIR / "analysis"))

from print_group_bandwidth import (
    aggregate_rows,
    load_rows,
    resolve_transport_csv,
    split_inputs_and_groups,
)


class MultipleBandwidthInputTest(unittest.TestCase):
    @staticmethod
    def write_transport(root: Path, bandwidth: float) -> None:
        with (root / "transport.csv").open("w", newline="") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=["test_name", "group", "bandwidth"],
            )
            writer.writeheader()
            writer.writerow({
                "test_name": "MS",
                "group": "1",
                "bandwidth": str(bandwidth),
            })

    def test_multiple_inputs_keep_same_group_as_distinct_samples(self):
        with tempfile.TemporaryDirectory() as tmp:
            roots = [Path(tmp) / "stats_a", Path(tmp) / "stats_b"]
            for root, bandwidth in zip(roots, (10.0, 20.0)):
                root.mkdir()
                self.write_transport(root, bandwidth)

            rows = []
            for root in roots:
                rows.extend(load_rows(
                    resolve_transport_csv(root), None, [], "test_name"
                ))

        self.assertEqual(len(rows), 2)
        self.assertEqual(
            aggregate_rows(rows, "test_name"),
            [["MS", "2", "15.000 ± 63.531"]],
        )

    def test_legacy_last_positional_value_is_a_group_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "stats"
            root.mkdir()
            paths, groups = split_inputs_and_groups(
                [str(root), "1,3,7-9"], None
            )

        self.assertEqual(paths, [root])
        self.assertEqual(groups, "1,3,7-9")


if __name__ == "__main__":
    unittest.main()
