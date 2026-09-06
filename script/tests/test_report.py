import unittest
from types import SimpleNamespace

from experiments.report import (
    build_result_rows,
    build_table_headers,
    extract_allocation_ack_delays,
    extract_server_metrics,
)


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.args = SimpleNamespace(
            h_sweep=False,
            loss=False,
            link_buf=False,
            recv_win=False,
            k_sweep=False,
            smdp_k_sweep=False,
            amphi_prob_sweep=False,
            cold_start=False,
            cca_sweep=False,
            repeat=1,
            cpu_usage=False,
        )

    def test_extracts_aggregate_allocation_ack_delay(self):
        metrics = extract_server_metrics(
            "send_count:10, avg_allocation_ack_delay:12.375, conn_err:0\n"
        )
        self.assertEqual(metrics["avg_allocation_ack_delay"], 12.375)

    def test_result_prefers_update_to_receive_samples(self):
        client_transport_log = (
            "[01:02:100000 CLIENT QoE Allocation] "
            "version=1 streams=0 buffered=0.000s\n"
        )
        server_transport_log = (
            "[01:02:130000 SERVER QoE Allocation] "
            "version=1 streams=0 buffered=0.000s\n"
        )
        server_summary = (
            "send_count:10, avg_allocation_ack_delay:12.375, conn_err:0\n"
        )
        rows = build_result_rows(
            self.args, "Amphi", 1, "", True, {}, "", 0.0, [],
            "", server_summary, 3, 16, 0.7, 3, 0.0, 3, 0.2,
            client_transport_log=client_transport_log,
            server_transport_log=server_transport_log,
        )
        values = dict(zip(
            build_table_headers(self.args)["transport"],
            rows["transport"],
        ))
        self.assertEqual(values["avg_allocation_ack_delay"], "30.000")
        self.assertEqual(values["allocation_ack_delay"], "30.000")

    def test_result_falls_back_to_stack_aggregate(self):
        rows = build_result_rows(
            self.args, "Amphi", 1, "", True, {}, "", 0.0, [],
            "", "send_count:10, avg_allocation_ack_delay:12.375, conn_err:0\n",
            3, 16, 0.7, 3, 0.0, 3, 0.2,
        )
        values = dict(zip(
            build_table_headers(self.args)["transport"],
            rows["transport"],
        ))
        self.assertEqual(values["avg_allocation_ack_delay"], "12.375")
        self.assertEqual(values["allocation_ack_delay"], "")

    def test_legacy_allocation_log_pairing_remains_available(self):
        client_log = (
            "[01:02:100000 CLIENT QoE Allocation] "
            "version=1 streams=0 buffered=0.000s\n"
        )
        server_log = (
            "[01:02:130000 SERVER QoE Allocation] "
            "version=1 streams=0 buffered=0.000s\n"
        )
        self.assertEqual(
            extract_allocation_ack_delays(client_log, server_log),
            [30.0],
        )

    def test_transport_allocation_log_pairing_uses_monotonic_timestamps(self):
        client_log = (
            "[CLIENT QoE Allocation] version=7 timestamp_us=1000000\n"
        )
        server_log = (
            "[SERVER QoE Allocation] version=7 timestamp_us=1023456\n"
        )
        self.assertEqual(
            extract_allocation_ack_delays(client_log, server_log),
            [23.456],
        )

    def test_transport_allocation_log_pairing_accepts_legacy_lu_suffix(self):
        client_log = (
            "[CLIENT QoE Allocation] version=7lu timestamp_us=1000000lu\n"
        )
        server_log = (
            "[SERVER QoE Allocation] version=7lu timestamp_us=1023456lu\n"
        )
        self.assertEqual(
            extract_allocation_ack_delays(client_log, server_log),
            [23.456],
        )

    def test_ack_path_ratio_uses_exact_counts_across_streams(self):
        server_log = (
            "[ACK OWD] 10 20 30|\n"
            "[ACK on Same Path]: 0.667|same:2|total:3|\n"
            "[ACK on Wi-Fi Path]: 0.333|wifi:1|total:3|\n"
            "[ACK OWD]|\n"
            "[ACK on Same Path]: 0.000|same:0|total:0|\n"
            "[ACK on Wi-Fi Path]: 0.000|wifi:0|total:0|\n"
            "[ACK OWD] 40|\n"
            "[ACK on Same Path]: 1.000|same:1|total:1|\n"
            "[ACK on Wi-Fi Path]: 1.000|wifi:1|total:1|\n"
        )
        metrics = extract_server_metrics(server_log)
        self.assertEqual(metrics["ack_sp_str"], "0.750")
        self.assertEqual(metrics["ack_on_wifi_path"], "0.500")

    def test_legacy_ack_path_ratio_skips_empty_windows_and_weights_samples(self):
        server_log = (
            "[ACK OWD] 10 20 30|\n"
            "[ACK on Same Path]: 0.667|\n"
            "[ACK on Wi-Fi Path]: 0.333|\n"
            "[ACK OWD]|\n"
            "[ACK on Same Path]: 0.000|\n"
            "[ACK on Wi-Fi Path]: 0.000|\n"
            "[ACK OWD] 40|\n"
            "[ACK on Same Path]: 1.000|\n"
            "[ACK on Wi-Fi Path]: 1.000|\n"
        )
        metrics = extract_server_metrics(server_log)
        self.assertEqual(metrics["ack_sp_str"], "0.750")
        self.assertEqual(metrics["ack_on_wifi_path"], "0.500")


if __name__ == "__main__":
    unittest.main()
