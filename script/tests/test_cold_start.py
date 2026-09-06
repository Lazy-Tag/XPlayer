from collections import defaultdict
from contextlib import ExitStack, redirect_stdout
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import pandas as pd
import numpy as np


EXP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EXP_DIR))
sys.path.insert(0, str(EXP_DIR / "plot"))

import cold_start_performance as plot
import qoe_test as runner
from experiments.report import build_result_rows, build_table_headers


class ColdStartRunnerTest(unittest.TestCase):
    def args(self, *options):
        with mock.patch.object(sys, "argv", ["qoe_test.py", *options]):
            return runner.parse_args()

    def test_prior_sweep_multiplies_resource_and_repeat_cases(self):
        args = self.args("-m", "5", "--cold-start", "--resource", "bbb", "coffee-run")
        args.resource_count = 2
        args.repeat = 3
        args.only_groups = {1, 2}
        modes = runner.select_modes(args)
        self.assertEqual(runner.compute_total_runs(args, modes, 89), 96)
        args.cold_start = False
        self.assertEqual(runner.compute_total_runs(args, modes, 89), 48)

    def test_each_prior_has_distinct_rows_and_log_tags(self):
        args = self.args("--cold-start")
        args.repeat = 3
        tags = []
        for prior in runner.cold_start_modes(args):
            rows = build_result_rows(
                args, "Amphi", 138, "wifi_48", False, {}, "", 0.0, [],
                "", "", 1, 16, 0.5, 3, 0.0, 3, 0.2,
                repeat_idx=2, cold_start_mode=prior,
            )
            for table, header in build_table_headers(args).items():
                self.assertEqual(len(header), len(rows[table]))
                record = dict(zip(header, rows[table]))
                self.assertEqual(record["cold_start"], prior)
                self.assertEqual(record["group"], 138)
                self.assertEqual(record["repeat"], "2")
            tags.append(runner.build_sweep_log_tag(
                args, "Amphi", 1, 16, 0.5, 3, 0.0, 3, 0.2, prior,
            ))
        self.assertEqual(set(tags), {"-cold-all_video", "-cold-per_video"})

    def test_main_expands_both_priors_in_serial_and_parallel(self):
        # Exercise real case expansion, result writing and log archiving, but
        # never start/kill network processes or access shared runtime logs.
        for jobs in (1, 4):
            for mode in ("3", "5"):
                with self.subTest(jobs=jobs, mode=mode), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    logs = root / "logs"
                    logs.mkdir()
                    output = root / "stats"
                    runs = []

                    def fake_run(*args, **kwargs):
                        cli = dict(args[7])
                        runs.append(cli)
                        Path(kwargs["log_path"]).write_text("isolated test client\n")
                        qoe = 80.0 if "-g" in cli else 90.0
                        return {"qoe": qoe}, "", 0.0, "", []

                    def fake_pairs(*args, **kwargs):
                        return ([(1, "wifi_1", "/wifi-up", "/wifi-down",
                                  "/cell-up", "/cell-down", 20, 40,
                                  kwargs["seed"] + 100)], True, "/network")

                    mocks = {
                        "clear_runtime_log_files": None,
                        "cleanup_runtime_processes": None,
                        "prepare_measurement_logs": None,
                        "start_demo_server": (object(), object()),
                        "stop_demo_server": None,
                        "wait_for_server_summary": None,
                        "read_server_delta": "",
                        "read_transport_logs": ("", ""),
                        "start_gamora_policy_server": (None, None, "/policy.sock", False),
                        "stop_gamora_policy_server": None,
                        "select_video_resources": [runner.VideoResource("bbb", "/video.mpd", "bbb")],
                        "require_fixed_video_ladder": None,
                        "mpd_min_video_bitrate_bps": 300_000,
                        "mpd_url_from_video_mpd": "https://example.invalid/video.mpd",
                        "resolve_network_trace_dir": "/network",
                        "resolve_video_distribution_dir": "/priors/per_video",
                        "build_global_switch_trace": "/priors/all_video",
                    }
                    argv = ["qoe_test.py", "-m", mode, "--cold-start", "--repeat", "11", "22",
                            "--only-group", "1", "--jobs", str(jobs), "--out-dir", str(output)]
                    with ExitStack() as stack:
                        stack.enter_context(mock.patch.object(sys, "argv", argv))
                        stack.enter_context(mock.patch.object(runner, "SCRIPT_DIR", str(root)))
                        stack.enter_context(mock.patch.object(runner, "LOG_DIR", str(logs)))
                        stack.enter_context(mock.patch.object(runner, "tqdm", None))
                        stack.enter_context(mock.patch.object(runner.subprocess, "Popen",
                                                              side_effect=AssertionError("unexpected subprocess")))
                        for name, value in mocks.items():
                            stack.enter_context(mock.patch.object(runner, name, return_value=value))
                        stack.enter_context(mock.patch.object(runner, "run_shell", side_effect=fake_run))
                        stack.enter_context(mock.patch.object(runner, "build_trace_pairs", side_effect=fake_pairs))
                        stack.enter_context(redirect_stdout(io.StringIO()))
                        runner.main()

                    self.assertEqual(len(runs), 16)  # 4 methods × 2 repeats × 2 priors
                    self.assertEqual(len(list((output / "run_logs").glob("*.log"))), 16)
                    paired_runs = defaultdict(list)
                    for cli in runs:
                        self.assertEqual(cli["-G"], "/priors/per_video")
                        paired_runs[(cli["-Q"], cli["-E"])].append(cli)
                    self.assertEqual(len(paired_runs), 8)
                    for pair in paired_runs.values():
                        self.assertEqual(len(pair), 2)
                        self.assertEqual({cli.get("-g") for cli in pair}, {None, "/priors/all_video"})
                        self.assertEqual(runner.urlsplit(pair[0]["-U"]).path,
                                         runner.urlsplit(pair[1]["-U"]).path)
                    for table in runner.TABLE_NAMES:
                        frame = pd.read_csv(output / f"{table}.csv")
                        self.assertEqual(len(frame), 16)
                        self.assertEqual(set(frame["cold_start"]), {"all_video", "per_video"})
                        self.assertFalse(frame.duplicated(["test_name", "group", "cold_start"]).any())
                        self.assertEqual(set(frame["repeat"]), {1, 2})
                        self.assertEqual(set(frame["group"]), {1, 2})
                    qoe = pd.read_csv(output / "qoe.csv")
                    self.assertTrue((qoe[qoe["cold_start"] == "all_video"]["avg_qoe"] == 80).all())
                    self.assertTrue((qoe[qoe["cold_start"] == "per_video"]["avg_qoe"] == 90).all())
                    if jobs == 4 and mode == "5":
                        # Smoke-test the plot CLI directly on newly emitted tables.
                        with mock.patch.object(sys, "argv", [
                            "cold_start_performance.py", str(output), "--dpi", "72",
                            "--out", str(root / "paired_plot"),
                        ]), redirect_stdout(io.StringIO()):
                            plot.main()
                        for suffix in ("png", "pdf"):
                            self.assertGreater((root / f"paired_plot.{suffix}").stat().st_size, 1000)


class ColdStartPlotInputTest(unittest.TestCase):
    def write_tables(self, root, conditions, qoe_values=None):
        root.mkdir(parents=True, exist_ok=True)
        count = len(conditions)
        common = {"test_name": ["Amphi"] * count, "group": [1] * count}
        if any(value is not None for value in conditions):
            common["cold_start"] = conditions
        qoe_values = qoe_values if qoe_values is not None else list(range(1, count + 1))
        pd.DataFrame({**common, "avg_qoe": qoe_values}).to_csv(root / "qoe.csv", index=False)
        # Reverse the waste rows to ensure matching is by keys, not position.
        pd.DataFrame({**common, "avg_waste_rate": [0.1 * value for value in qoe_values]})[
            ::-1
        ].to_csv(root / "waste_rate.csv", index=False)

    def test_paired_directory_separates_same_group_and_matches_waste(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_tables(root, ["all_video", "per_video"])
            per, all_video = plot.load_conditions(root)
            self.assertEqual(per["qoe"].tolist(), [2])
            self.assertEqual(all_video["qoe"].tolist(), [1])
            self.assertEqual(per["waste_rate"].tolist(), [0.2])
            self.assertEqual(all_video["waste_rate"].tolist(), [0.1])
            points, _ = plot.build_points(per, all_video, ["Amphi"], "XLINK", 0.95)
            self.assertEqual(points["Amphi"]["per_video"].n, 1)
            self.assertEqual(points["Amphi"]["all_video"].qoe, 1)

    def test_result_root_uses_both_conditions_from_cold_start_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_tables(root / "sensitivity_analyze" / "cold_start",
                              ["all_video", "per_video"])
            # A legacy overall directory must not replace the new paired data.
            self.write_tables(root / "overall_performance", [None], [9])
            per, all_video = plot.load_conditions(root)
            self.assertEqual(per["qoe"].tolist(), [2])
            self.assertEqual(all_video["qoe"].tolist(), [1])

    def test_legacy_root_with_numeric_or_absent_condition(self):
        for condition in (1, None):
            with self.subTest(condition=condition), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self.write_tables(root / "sensitivity_analyze" / "cold_start", [condition], [3])
                self.write_tables(root / "overall_performance", [None], [4])
                per, all_video = plot.load_conditions(root)
                self.assertEqual(per["qoe"].tolist(), [4])
                self.assertEqual(all_video["qoe"].tolist(), [3])

    def test_legacy_single_directory_accepts_explicit_overall(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_tables(root / "cold", [1])
            self.write_tables(root / "overall", [None], [3])
            per, _ = plot.load_conditions(root / "cold", overall_dir=root / "overall")
            self.assertEqual(per["qoe"].tolist(), [3])

    def test_duplicate_condition_key_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_tables(root, ["all_video", "all_video"])
            with self.assertRaisesRegex(ValueError, "duplicate QoE keys"):
                plot.load_conditions(root)

    def test_missing_condition_column_in_one_table_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_tables(root, ["all_video", "per_video"])
            table = pd.read_csv(root / "waste_rate.csv").drop(columns="cold_start")
            table.to_csv(root / "waste_rate.csv", index=False)
            with self.assertRaisesRegex(KeyError, "missing cold_start"):
                plot.load_metrics(root)

    def test_repeat_and_resource_are_preserved_as_merge_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            common = {
                "test_name": ["Amphi"] * 4, "group": [1] * 4,
                "cold_start": ["all_video"] * 4,
                "repeat": [1, 2, 1, 2], "resource": ["bbb", "bbb", "charge", "charge"],
            }
            pd.DataFrame({**common, "avg_qoe": [1, 2, 3, 4]}).to_csv(root / "qoe.csv", index=False)
            pd.DataFrame({**common, "avg_waste_rate": [0.1, 0.2, 0.3, 0.4]})[
                ::-1
            ].to_csv(root / "waste_rate.csv", index=False)
            result = plot.load_metrics(root)
            self.assertEqual(len(result), 4)
            self.assertEqual(result["waste_rate"].tolist(), [0.1, 0.2, 0.3, 0.4])


class ColdStartScatterStyleTest(unittest.TestCase):
    def point(self, condition):
        return plot.Point("Amphi", condition, "Amphi", 10, 0.4, 4.0, 0.02, 0.3)

    def test_only_all_video_draws_ci_and_markers_are_preserved(self):
        for condition in ("per_video", "all_video"):
            with self.subTest(condition=condition):
                fig, ax = plot.plt.subplots()
                try:
                    point = self.point(condition)
                    alpha = 0.4 if condition == "per_video" else 1.0
                    plot.draw_point(ax, point, "red", "o", True, alpha)
                    marker, caps, bars = ax.containers[0].lines
                    self.assertEqual(marker.get_alpha(), alpha)
                    self.assertEqual(marker.get_markersize(), 18.0)
                    self.assertEqual(marker.get_markeredgewidth(), 5.5)
                    self.assertEqual(marker.get_linestyle(), "None")
                    self.assertEqual(marker.get_markerfacecolor(),
                                     "white" if condition == "per_video" else "red")
                    self.assertEqual(list(marker.get_xdata()), [point.waste])
                    self.assertEqual(list(marker.get_ydata()), [point.qoe])
                    if condition == "per_video":
                        self.assertFalse(caps)
                        self.assertFalse(bars)
                    else:
                        np.testing.assert_allclose(bars[0].get_segments()[0], [[0.38, 4.0], [0.42, 4.0]])
                        np.testing.assert_allclose(bars[1].get_segments()[0], [[0.4, 3.7], [0.4, 4.3]])
                    for artist in (*caps, *bars):
                        self.assertEqual(artist.get_alpha(), alpha)
                    for bar in bars:
                        np.testing.assert_allclose(bar.get_linewidths(), [plot.SCATTER_ERRORBAR_WIDTH])
                finally:
                    plot.plt.close(fig)

    def test_no_ci_is_preserved(self):
        for condition in ("per_video", "all_video"):
            fig, ax = plot.plt.subplots()
            try:
                alpha = 0.4 if condition == "per_video" else 1.0
                plot.draw_point(ax, self.point(condition), "red", "o", False, alpha)
                marker, caps, bars = ax.containers[0].lines
                self.assertFalse(caps)
                self.assertFalse(bars)
                self.assertEqual(marker.get_alpha(), alpha)
            finally:
                plot.plt.close(fig)

    def test_conditions_have_no_connecting_lines_or_arrows(self):
        points = {"Amphi": {
            "per_video": self.point("per_video"),
            "all_video": plot.Point("Amphi", "all_video", "Amphi", 10, 0.45, 3.9, 0.02, 0.3),
        }}
        fig, ax = plot.plt.subplots(figsize=plot.SCATTER_FIGSIZE)
        try:
            with tempfile.TemporaryDirectory() as directory, \
                    mock.patch.object(plot.plt, "subplots", return_value=(fig, ax)), \
                    mock.patch.object(fig, "savefig"), \
                    mock.patch.object(plot, "add_better_arrow"):
                plot.plot_pairs(points, ["Amphi"], str(Path(directory) / "plot"),
                                True, True, None, 1.02, 1.0, 72, 6, 0.4)
            self.assertEqual(len(ax.containers), 2)
            self.assertFalse(ax.containers[0].has_xerr)
            self.assertFalse(ax.containers[0].has_yerr)
            self.assertTrue(ax.containers[1].has_xerr)
            self.assertTrue(ax.containers[1].has_yerr)
            padding = plot.SCATTER_PADDING
            x0, x1 = 0.4 - 0.07 * padding, 0.47 + 0.07 * padding
            y0, y1 = 3.6 - 0.6 * padding, 4.2 + 0.6 * padding
            np.testing.assert_allclose(ax.get_xlim(), [x0, x1 + 0.12 * (x1 - x0)])
            np.testing.assert_allclose(ax.get_ylim(), [y0 - 0.08 * (y1 - y0), y1])
            self.assertTrue(all(len(line.get_xdata()) == 1 for line in ax.lines))
            self.assertFalse(ax.texts)
            legend = ax.get_legend()
            self.assertEqual([text.get_text() for text in legend.get_texts()],
                             ["All-video", "Per-video"])
            solid, hollow = legend.get_lines()
            self.assertEqual(solid.get_markerfacecolor(), solid.get_markeredgecolor())
            self.assertEqual(hollow.get_markerfacecolor(), "white")
            for handle in (solid, hollow):
                self.assertEqual(handle.get_marker(), "o")
                self.assertEqual(handle.get_linestyle(), "None")
                self.assertEqual(handle.get_alpha(), 1.0)
        finally:
            plot.plt.close(fig)


if __name__ == "__main__":
    unittest.main()
