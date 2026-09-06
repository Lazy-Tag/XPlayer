#!/usr/bin/env python3

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd


EXP_DIR = Path(__file__).resolve().parents[1]
PLOT_DIR = EXP_DIR / "plot"
for directory in (EXP_DIR, PLOT_DIR):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

from qoe_test import path_loss_rates, select_loss_path
from experiments.config import MODE_GROUPS
import loss_rate_performance
import owd_measurement


class LossPathSelectionTest(unittest.TestCase):
    def test_loss_group_contains_three_baselines_and_amphi(self):
        self.assertEqual(
            MODE_GROUPS[6],
            [
                "Dashlet-Chorus",
                "DeLoad-Chorus",
                "Gamora-Chorus",
                "Amphi",
            ],
        )

    def test_selects_wifi_when_wifi_has_lower_p50_bandwidth(self):
        with mock.patch(
            "qoe_test.calc_p50_bps",
            side_effect=[1_000_000, 2_000_000, 1_000_000, 2_000_000],
        ):
            self.assertEqual(select_loss_path("wifi", "cell"), "wifi")
            self.assertEqual(
                path_loss_rates(True, 0.05, "wifi", "cell"),
                (0.05, 0.0),
            )

    def test_selects_cell_when_cell_has_lower_p50_bandwidth(self):
        with mock.patch(
            "qoe_test.calc_p50_bps", side_effect=[2_000_000, 1_000_000]
        ):
            self.assertEqual(select_loss_path("wifi", "cell"), "lte")
        with mock.patch(
            "qoe_test.calc_p50_bps", side_effect=[2_000_000, 1_000_000]
        ):
            self.assertEqual(
                path_loss_rates(True, 0.05, "wifi", "cell"),
                (0.0, 0.05),
            )

    def test_equal_p50_bandwidth_uses_wifi_deterministically(self):
        with mock.patch(
            "qoe_test.calc_p50_bps", side_effect=[1_000_000, 1_000_000]
        ):
            self.assertEqual(select_loss_path("wifi", "cell"), "wifi")

    def test_disabled_loss_clears_both_paths(self):
        self.assertEqual(
            path_loss_rates(False, 0.1, "wifi", "cell"),
            (0.0, 0.0),
        )


class LossRatePlotInputTest(unittest.TestCase):
    def test_split_tables_merge_and_baseline_is_fixed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            common = {
                "test_name": [
                    "Dashlet-Chorus", "DeLoad-Chorus", "Gamora-Chorus", "Amphi",
                    "Dashlet-Chorus", "DeLoad-Chorus", "Gamora-Chorus", "Amphi",
                ],
                "group": [1, 1, 1, 1, 2, 2, 2, 2],
                "scene": ["a", "a", "a", "a", "b", "b", "b", "b"],
                "loss_rate": [0.01] * 8,
            }
            pd.DataFrame({
                **common,
                "avg_qoe": [1.0, 2.0, 3.0, 4.0, 2.0, 3.0, 4.0, 5.0],
            }).to_csv(root / "qoe.csv", index=False)
            pd.DataFrame({
                **common,
                "avg_waste_rate": [
                    0.1, 0.2, 0.3, 0.4, 0.2, 0.3, 0.4, 0.5,
                ],
            }).to_csv(root / "waste_rate.csv", index=False)

            rows = loss_rate_performance.load_results(root)
            summaries = loss_rate_performance.summarize(rows)
            by_method = {item.method: item for item in summaries}

            self.assertEqual(
                set(rows["method"]),
                {"Dashlet", "DeLoad", "Gamora", "Amphi"},
            )
            self.assertTrue(all(item.n == 2 for item in summaries))
            self.assertAlmostEqual(by_method["Dashlet"].qoe, 1.5)
            self.assertAlmostEqual(by_method["DeLoad"].qoe, 2.5)
            self.assertAlmostEqual(by_method["Gamora"].qoe, 3.5)
            self.assertAlmostEqual(by_method["Amphi"].waste, 0.45)


class OwdMeasurementParserTest(unittest.TestCase):
    @staticmethod
    def log_text(
        send_us: int,
        recv_us: int,
        estimated_data_us: int,
        actual_rtt_us: int = 100_000,
        ack_send_us: int = 2_000_000,
        ack_recv_us: int = 2_060_000,
        estimated_ack_us: int = 50_000,
    ) -> str:
        return (
            "[stats] |xqc_conn_process_packet|"
            "[DATA OWD MEASUREMENT RECV] "
            f"recv_us={recv_us} path_id=0 pns=2 pkt_num=7 size=1200\n"
            "[stats] |xqc_send_packet_with_pn|"
            "[DATA OWD MEASUREMENT SEND] "
            f"send_us={send_us} path_id=0 pns=2 pkt_num=7 "
            f"srtt_us=90000 estimated_data_owd_us={estimated_data_us} "
            "size=1200|\n"
            "[stats] |xqc_send_ctl_on_ack_received|[RTT MEASUREMENT ACK] "
            f"ack_recv_us={send_us + actual_rtt_us} send_us={send_us} "
            f"actual_rtt_us={actual_rtt_us} ack_delay_us=10000 "
            "path_id=0 pns=2 pkt_num=7 size=1200|\n"
            "[stats] |xqc_send_packet_with_pn|"
            "[ACK OWD MEASUREMENT SEND] "
            f"send_us={ack_send_us} path_id=1 pns=2 pkt_num=50 "
            f"estimated_ack_owd_us={estimated_ack_us} size=80|\n"
            "[stats] |xqc_conn_process_packet|"
            "[ACK OWD MEASUREMENT RECV] "
            f"recv_us={ack_recv_us} path_id=1 pns=2 pkt_num=50 size=80|\n"
        )

    def test_matches_packet_and_computes_host_clock_ground_truth(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "3-Amphi.log"
            path.write_text(
                self.log_text(1_000_000, 1_050_000, 40_000),
                encoding="utf-8",
            )
            frame, counts = owd_measurement.parse_log(path)

            self.assertEqual(counts.data_matches, 1)
            self.assertEqual(counts.data_valid, 1)
            self.assertEqual(counts.rtt_matches, 1)
            self.assertEqual(counts.rtt_valid, 1)
            self.assertEqual(counts.ack_matches, 1)
            self.assertEqual(counts.ack_valid, 1)
            data = frame.loc[frame["sample_type"] == "data"].iloc[0]
            ack = frame.loc[frame["sample_type"] == "ack"].iloc[0]
            self.assertEqual(data["group"], 3)
            self.assertEqual(data["method"], "Amphi")
            self.assertAlmostEqual(data["actual_data_owd_ms"], 50.0)
            self.assertAlmostEqual(data["estimated_data_owd_ms"], 40.0)
            self.assertAlmostEqual(data["actual_rtt_ms"], 100.0)
            self.assertAlmostEqual(data["srtt_ms"], 90.0)
            self.assertAlmostEqual(data["data_owd_error_ms"], -10.0)
            self.assertAlmostEqual(data["data_owd_relative_error_pct"], 20.0)
            self.assertAlmostEqual(
                data["rtt_relative_error_pct"], 10.0
            )
            self.assertAlmostEqual(ack["actual_ack_owd_ms"], 60.0)
            self.assertAlmostEqual(ack["estimated_ack_owd_ms"], 50.0)
            self.assertAlmostEqual(
                ack["ack_owd_relative_error_pct"], 100.0 / 6.0
            )

    def test_relative_error_is_bounded_at_one_hundred_percent(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "3-Amphi.log"
            path.write_text(
                self.log_text(1_000_000, 1_050_000, 150_000),
                encoding="utf-8",
            )
            frame, _ = owd_measurement.parse_log(path)

            data = frame.loc[frame["sample_type"] == "data"].iloc[0]
            self.assertAlmostEqual(
                data["data_owd_relative_error_pct"], 200.0 / 3.0
            )
            self.assertLessEqual(
                data["data_owd_relative_error_pct"], 100.0
            )
        self.assertEqual(
            owd_measurement.bounded_relative_error_pct(50_000, 50_000), 0.0
        )
        self.assertEqual(
            owd_measurement.bounded_relative_error_pct(50_000, 0), 100.0
        )

    def test_summary_combines_paths_and_uses_runs_as_samples(self):
        records = []
        data_values = (
            ("one", 1, 0, 10.0, 20.0, 30.0, 33.0),
            ("one", 1, 1, 20.0, 30.0, 40.0, 44.0),
            ("two", 1, 1, 30.0, 40.0, 50.0, 45.0),
        )
        for source, group, path_id, actual, estimated, actual_rtt, srtt in data_values:
            row = {column: float("nan") for column in owd_measurement.METRIC_COLUMNS}
            row.update({
                "source": source,
                "group": group,
                "method": "Amphi",
                "path_id": path_id,
                "actual_data_owd_ms": actual,
                "estimated_data_owd_ms": estimated,
                "data_owd_error_ms": estimated - actual,
                "data_owd_abs_error_ms": abs(estimated - actual),
                "data_owd_relative_error_pct": (
                    owd_measurement.bounded_relative_error_pct(actual, estimated)
                ),
                "actual_rtt_ms": actual_rtt,
                "srtt_ms": srtt,
                "rtt_error_ms": srtt - actual_rtt,
                "rtt_abs_error_ms": abs(srtt - actual_rtt),
                "rtt_relative_error_pct": (
                    owd_measurement.bounded_relative_error_pct(actual_rtt, srtt)
                ),
            })
            records.append(row)
        for source, group, path_id, actual, estimated in (
            ("one", 1, 0, 12.0, 10.0),
            ("two", 1, 1, 20.0, 25.0),
        ):
            row = {column: float("nan") for column in owd_measurement.METRIC_COLUMNS}
            row.update({
                "source": source,
                "group": group,
                "method": "Amphi",
                "path_id": path_id,
                "actual_ack_owd_ms": actual,
                "estimated_ack_owd_ms": estimated,
                "ack_owd_error_ms": estimated - actual,
                "ack_owd_abs_error_ms": abs(estimated - actual),
                "ack_owd_relative_error_pct": (
                    owd_measurement.bounded_relative_error_pct(actual, estimated)
                ),
            })
            records.append(row)
        rows = pd.DataFrame(records)
        run_means = owd_measurement.build_run_means(rows)
        summaries = {
            item.estimator: item
            for item in owd_measurement.summarize(run_means)
        }

        self.assertEqual(len(run_means), 2)
        self.assertEqual(set(summaries), {"Data OWD", "ACK OWD", "SRTT"})
        self.assertEqual(summaries["Data OWD"].n_runs, 2)
        self.assertAlmostEqual(summaries["Data OWD"].actual, 22.5)
        self.assertAlmostEqual(
            summaries["Data OWD"].relative_error_pct, 100.0 / 3.0
        )
        self.assertAlmostEqual(summaries["SRTT"].actual, 42.5)
        self.assertAlmostEqual(summaries["SRTT"].estimated, 41.75)
        self.assertAlmostEqual(
            summaries["SRTT"].relative_error_pct, 105.0 / 11.0
        )
        self.assertEqual(summaries["ACK OWD"].n_runs, 2)


if __name__ == "__main__":
    unittest.main()
