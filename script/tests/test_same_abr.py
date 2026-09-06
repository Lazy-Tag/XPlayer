from contextlib import redirect_stdout
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import pandas as pd


PLOT_DIR = Path(__file__).resolve().parents[1] / "plot"
sys.path.insert(0, str(PLOT_DIR))
import same_abr_performance as plot
import render_all_figures as render


class SameAbrInputTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def tables(self, directory):
        directory.mkdir(parents=True, exist_ok=True)
        keys = {"test_name": ["Amphi", "Amphi"], "group": [1, 2], "scene": ["", ""]}
        pd.DataFrame({
            **keys, "avg_qoe": [1.0, 3.0], "avg_bitrate": [2.0, 4.0],
            "rebuffering_time": [0.1, 0.2],
        }).to_csv(directory / "qoe.csv", index=False)
        pd.DataFrame({
            **keys, "avg_waste_rate": [0.2, 0.4],
        }).iloc[::-1].to_csv(directory / "waste_rate.csv", index=False)

    def test_direct_stats_directory(self):
        self.tables(self.root)
        self.assertEqual(plot.resolve_same_abr_dir(self.root), self.root)
        metrics = plot.load_metrics(plot.resolve_same_abr_dir(self.root))
        self.assertEqual(metrics["qoe"].tolist(), [1.0, 3.0])
        self.assertEqual(metrics["waste"].tolist(), [0.2, 0.4])

    def test_legacy_result_root(self):
        nested = self.root / "sensitivity_analyze" / "same_abr"
        self.tables(nested)
        self.assertEqual(plot.resolve_same_abr_dir(self.root), nested)

    def test_explicit_override_wins(self):
        self.tables(self.root)
        override = self.root / "override"
        self.tables(override)
        self.assertEqual(plot.resolve_same_abr_dir(self.root, override), override)

    def test_incomplete_direct_input_reports_missing_table(self):
        (self.root / "qoe.csv").touch()
        with self.assertRaisesRegex(FileNotFoundError, "waste_rate.csv"):
            plot.load_metrics(plot.resolve_same_abr_dir(self.root))

    def test_cli_inputs_emit_both_scatter_figures(self):
        for layout in ("direct", "nested", "override"):
            with self.subTest(layout=layout):
                root = self.root / layout
                data = root if layout == "direct" else root / "sensitivity_analyze/same_abr"
                self.tables(data)
                # An overall directory must not be read or add another condition.
                (root / "overall_performance").mkdir()
                (root / "overall_performance/qoe.csv").touch()
                qoe_output = root / "qoe_waste"
                bitrate_output = root / "bitrate_rebuffer"
                argv = [
                    "same_abr_performance.py", str(root), "--preloads", "Amphi",
                    "--max-group", "1", "--dpi", "60",
                    "--qoe-waste-out", str(qoe_output),
                    "--bitrate-rebuffer-out", str(bitrate_output),
                ]
                if layout == "override":
                    argv[1] = str(root / "unused")
                    argv.extend(["--same-abr-dir", str(data)])
                output = io.StringIO()
                with mock.patch.object(sys, "argv", argv), redirect_stdout(output):
                    with mock.patch.object(plot, "draw_metric_plot",
                                           wraps=plot.draw_metric_plot) as draw:
                        plot.main()
                self.assertNotIn("Default ABR", output.getvalue())
                self.assertIn("mean ± 95%CI", output.getvalue())
                self.assertEqual(draw.call_count, 2)
                for call, axes in zip(draw.call_args_list, (("waste", "qoe"), ("rebuffer", "bitrate"))):
                    self.assertEqual((call.kwargs["x_name"], call.kwargs["y_name"]), axes)
                    points = call.args[0]
                    self.assertEqual(len(points), 1)
                    self.assertEqual(points[0].n, 1)
                    self.assertEqual(points[0].qoe, 1.0)
                for base in (qoe_output, bitrate_output):
                    for extension in (".png", ".pdf"):
                        self.assertGreater(base.with_suffix(extension).stat().st_size, 1000)

    def test_render_task_tracks_both_figures(self):
        task = next(task for task in render.build_tasks(self.root) if task.name == "same_abr")
        self.assertIn("--qoe-waste-out", task.arguments)
        self.assertIn("--bitrate-rebuffer-out", task.arguments)
        self.assertEqual(len(task.outputs), 4)
        self.assertEqual(render.TASK_FIGURE_TYPES["same_abr"], ("scatter", "scatter"))


class SameAbrConditionTest(SameAbrInputTest):
    def paired_tables(self):
        self.tables(self.root)
        for filename in ("qoe.csv", "waste_rate.csv"):
            path = self.root / filename
            original = pd.read_csv(path)
            default = original.copy()
            if filename == "qoe.csv":
                default["avg_qoe"] = [10.0, 30.0]
            else:
                default["avg_waste_rate"] = [0.8, 0.6]
            pd.concat([
                original.assign(abr_mode="throughput"),
                default.assign(abr_mode="default"),
            ], ignore_index=True).to_csv(path, index=False)

    def test_conditions_remain_separate(self):
        self.paired_tables()
        metrics = plot.load_metrics(self.root)
        self.assertEqual(len(metrics), 4)
        same = plot.select_abr_mode(metrics, "throughput")
        default = plot.select_abr_mode(metrics, "default")
        self.assertEqual(same["qoe"].tolist(), [1.0, 3.0])
        self.assertEqual(same["waste"].tolist(), [0.2, 0.4])
        self.assertEqual(default["qoe"].tolist(), [10.0, 30.0])
        self.assertEqual(default["waste"].tolist(), [0.6, 0.8])
        self.assertEqual(plot.summarize(same, "Amphi", "Amphi", .95).qoe, 2.0)
        self.assertEqual(plot.summarize(default, "Amphi", "Amphi", .95).qoe, 20.0)

    def test_missing_condition_column_rejected(self):
        self.paired_tables()
        path = self.root / "waste_rate.csv"
        pd.read_csv(path).drop(columns="abr_mode").to_csv(path, index=False)
        with self.assertRaisesRegex(KeyError, "missing abr_mode"):
            plot.load_metrics(self.root)

    def test_unknown_condition_rejected(self):
        self.paired_tables()
        path = self.root / "qoe.csv"
        pd.read_csv(path).assign(abr_mode="unknown").to_csv(path, index=False)
        with self.assertRaisesRegex(ValueError, "unsupported abr_mode"):
            plot.load_metrics(self.root)

    def test_duplicate_within_condition_rejected(self):
        self.paired_tables()
        path = self.root / "qoe.csv"
        frame = pd.read_csv(path)
        pd.concat([frame, frame.iloc[:1]]).to_csv(path, index=False)
        with self.assertRaisesRegex(ValueError, "duplicate QoE keys"):
            plot.load_metrics(self.root)

    def test_legacy_results_are_not_default_abr(self):
        self.tables(self.root)
        with self.assertRaisesRegex(ValueError, "requires results with an abr_mode"):
            plot.select_abr_mode(plot.load_metrics(self.root), "default")

    def test_cli_selects_one_condition_for_both_figures(self):
        self.paired_tables()
        for abr_mode, expected in (("throughput", 2.0), ("default", 20.0)):
            with self.subTest(abr_mode=abr_mode), mock.patch.object(sys, "argv", [
                "same_abr_performance.py", str(self.root), "--preloads", "Amphi",
                "--abr-mode", abr_mode,
            ]), redirect_stdout(io.StringIO()):
                with mock.patch.object(plot, "draw_metric_plot", return_value=("", "")) as draw:
                    plot.main()
                self.assertEqual(draw.call_count, 2)
                for call in draw.call_args_list:
                    self.assertEqual(len(call.args[0]), 1)
                    self.assertEqual(call.args[0][0].n, 2)
                    self.assertEqual(call.args[0][0].qoe, expected)

    def test_auto_cli_compares_conditions_without_mixing_samples(self):
        self.paired_tables()
        with mock.patch.object(sys, "argv", [
            "same_abr_performance.py", str(self.root), "--preloads", "Amphi",
            "--abr-mode", "auto",
        ]), redirect_stdout(io.StringIO()):
            with mock.patch.object(plot, "draw_metric_plot", return_value=("", "")) as draw:
                plot.main()
        self.assertEqual(draw.call_count, 2)
        for index, call in enumerate(draw.call_args_list):
            points = call.args[0]
            self.assertEqual([point.abr_mode for point in points], ["throughput", "default"])
            self.assertEqual([point.qoe for point in points], [2.0, 20.0])
            self.assertEqual([point.n for point in points], [2, 2])
            self.assertEqual(call.kwargs["show_legend"], index == 1)
            self.assertEqual(call.kwargs["overall_alpha"], 1.0)
            if index == 1:
                self.assertEqual(call.kwargs["legend_kind"], "combined")

    def test_explicit_both_rejects_missing_default(self):
        self.tables(self.root)
        with self.assertRaisesRegex(ValueError, "requires results with an abr_mode"):
            plot.build_points(plot.load_metrics(self.root), ["Amphi"], "Chorus", .95, "both")

    def test_default_cli_omits_default_abr_and_keeps_bitrate_legend(self):
        self.paired_tables()
        output = io.StringIO()
        with mock.patch.object(sys, "argv", [
            "same_abr_performance.py", str(self.root), "--preloads", "Amphi",
        ]), redirect_stdout(output):
            with mock.patch.object(plot, "draw_metric_plot", return_value=("", "")) as draw:
                plot.main()
        self.assertNotIn("Default ABR", output.getvalue())
        self.assertEqual(draw.call_count, 2)
        for index, call in enumerate(draw.call_args_list):
            points = call.args[0]
            self.assertEqual(len(points), 1)
            self.assertEqual(points[0].abr_mode, "throughput")
            self.assertEqual(points[0].qoe, 2.0)
            self.assertEqual(points[0].n, 2)
            self.assertEqual(call.kwargs["show_legend"], index == 1)
            if index == 1:
                self.assertEqual(call.kwargs["legend_kind"], "auto")

    def test_comparison_uses_same_scheduler_for_both_conditions(self):
        self.paired_tables()
        for filename in ("qoe.csv", "waste_rate.csv"):
            path = self.root / filename
            frame = pd.read_csv(path).assign(test_name="Dashlet-XLINK")
            extra = frame[frame["abr_mode"] == "default"].assign(test_name="Dashlet-Chorus")
            pd.concat([frame, extra]).to_csv(path, index=False)
        points = plot.build_points(plot.load_metrics(self.root), ["Dashlet"], "Chorus", .95)
        self.assertEqual([point.mode for point in points], ["Dashlet-XLINK"] * 2)


class SameAbrStyleTest(unittest.TestCase):
    def test_bitrate_rebuffer_combines_method_and_condition_legends(self):
        points = [
            plot.Point(name, name, 3, 2, .1, .4, .01, 1.5, .2, .1, .03, mode)
            for name in plot.DEFAULT_PRELOADS for mode in ("throughput", "default")
        ]
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(plot.plt, "close"):
                plot.draw_metric_plot(
                    points, "rebuffer", "rebuffer_ci", "Rebuffering Time (s)",
                    "bitrate", "bitrate_ci", "Bitrate (Mbps)",
                    Path(directory) / "plot", True, True, True, 60, 5,
                    legend_kind="combined",
                )
                fig = plot.plt.gcf()
            try:
                ax = fig.axes[0]
                self.assertEqual(
                    [text.get_text() for text in ax.get_legend().get_texts()],
                    ["Dashlet", "DeLoad", "Same ABR", "Gamora", "Amphi", "Default ABR"],
                )
                fig.canvas.draw()
                renderer = fig.canvas.get_renderer()
                legend_box = ax.get_legend().get_window_extent(renderer)
                self.assertGreaterEqual(legend_box.x0, ax.bbox.x0)
                self.assertLessEqual(legend_box.x1, ax.bbox.x1)
                for container in ax.containers:
                    marker_box = container.lines[0].get_window_extent(renderer)
                    self.assertFalse(legend_box.overlaps(marker_box))
            finally:
                plot.plt.close(fig)

    def test_qoe_waste_method_legend_deduplicates_conditions(self):
        points = [
            plot.Point(name, name, 3, 2, .1, .4, .01, 1.5, .2, .1, .03, mode)
            for name in plot.DEFAULT_PRELOADS for mode in ("throughput", "default")
        ]
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(plot.plt, "close"):
                plot.draw_metric_plot(
                    points, "waste", "waste_ci", "Waste Rate", "qoe", "qoe_ci", "QoE",
                    Path(directory) / "plot", True, True, True, 60, 5,
                    legend_kind="methods",
                )
                fig = plot.plt.gcf()
            try:
                ax = fig.axes[0]
                self.assertEqual(len(ax.containers), 8)
                self.assertEqual([text.get_text() for text in ax.get_legend().get_texts()],
                                 list(plot.DEFAULT_PRELOADS))
                fig.canvas.draw()
                renderer = fig.canvas.get_renderer()
                legend_box = ax.get_legend().get_window_extent(renderer)
                for container in ax.containers:
                    marker_box = container.lines[0].get_window_extent(renderer)
                    self.assertFalse(legend_box.overlaps(marker_box))
            finally:
                plot.plt.close(fig)

    def test_hidden_default_ci_does_not_expand_axes(self):
        points = [
            plot.Point("Amphi", "Amphi", 3, 2, .1, .4, .01, 1.5, .2, .1, .03),
            plot.Point("Amphi", "Amphi", 3, 2, .1, .4, .01, 1.5, .2, .1, 100, "default"),
        ]
        self.assertEqual(
            plot.axis_bounds(points, "rebuffer", "rebuffer_ci", True),
            plot.axis_bounds(points[:1], "rebuffer", "rebuffer_ci", True),
        )

    def test_paired_style_uses_opaque_hollow_markers(self):
        points = [
            plot.Point("Amphi", "Amphi", 3, 2, .1, .4, .01, 1.5, .2, .1, .03, mode)
            for mode in ("throughput", "default")
        ]
        for show_ci in (True, False):
            for x_name, y_name in (("waste", "qoe"), ("rebuffer", "bitrate")):
                with self.subTest(show_ci=show_ci, axes=(x_name, y_name)):
                    with tempfile.TemporaryDirectory() as directory:
                        with mock.patch.object(plot.plt, "close"):
                            plot.draw_metric_plot(
                                points, x_name, x_name + "_ci", x_name,
                                y_name, y_name + "_ci", y_name,
                                Path(directory) / "plot", show_ci, True, True, 60, 5,
                            )
                            fig = plot.plt.gcf()
                        try:
                            ax = fig.axes[0]
                            self.assertEqual(len(ax.containers), 2)
                            for container, point in zip(ax.containers, points):
                                marker, caps, bars = container.lines
                                filled = point.abr_mode == "throughput"
                                self.assertEqual(marker.get_markerfacecolor(),
                                                 plot.PLOT_STYLE["Amphi"]["color"] if filled else "white")
                                self.assertEqual(marker.get_markeredgecolor(), plot.PLOT_STYLE["Amphi"]["color"])
                                self.assertEqual(marker.get_alpha(), 1.0)
                                self.assertEqual(marker.get_linestyle(), "None")
                                self.assertEqual(bool(bars), show_ci and filled)
                                if not filled:
                                    self.assertFalse(caps)
                            self.assertEqual([text.get_text() for text in ax.get_legend().get_texts()],
                                             ["Same ABR", "Default ABR"])
                        finally:
                            plot.plt.close(fig)

    def test_solid_markers_ci_and_original_method_legend(self):
        points = [
            plot.Point(name, name, 3, 2, .1, .4, .01, 1.5, .2, .1, .03)
            for name in plot.DEFAULT_PRELOADS
        ]
        for show_ci in (True, False):
            with self.subTest(show_ci=show_ci), tempfile.TemporaryDirectory() as directory:
                with mock.patch.object(plot.plt, "close"):
                    plot.draw_metric_plot(
                        points, "rebuffer", "rebuffer_ci", "Rebuffering Time (s)",
                        "bitrate", "bitrate_ci", "Bitrate (Mbps)",
                        Path(directory) / "plot", show_ci, True, True, 60, 5,
                    )
                    fig = plot.plt.gcf()
                try:
                    ax = fig.axes[0]
                    self.assertEqual(len(ax.containers), len(points))
                    for container, point in zip(ax.containers, points):
                        marker, caps, bars = container.lines
                        self.assertEqual(marker.get_linestyle(), "None")
                        self.assertEqual(marker.get_markerfacecolor(),
                                         plot.PLOT_STYLE[point.preload]["color"])
                        self.assertEqual(bool(bars), show_ci)
                    self.assertEqual([text.get_text() for text in ax.get_legend().get_texts()],
                                     list(plot.DEFAULT_PRELOADS))
                    y0, y1 = plot.axis_bounds(points, "bitrate", "bitrate_ci", show_ci)
                    x0, x1 = plot.axis_bounds(points, "rebuffer", "rebuffer_ci", show_ci)
                    self.assertEqual(ax.get_ylim(), (max(0.0, y0 - .08 * (y1 - y0)), y1))
                    self.assertEqual(ax.get_xlim(), (x0, x1 + .12 * (x1 - x0)))
                    self.assertEqual(ax.get_legend().columnspacing, 0.6)
                    self.assertEqual(ax.get_legend().handletextpad, 0.7)
                    fig.canvas.draw()
                    renderer = fig.canvas.get_renderer()
                    labels = ax.get_legend().get_texts()
                    self.assertEqual(len(labels), 4)
                    self.assertEqual(
                        len({round(label.get_window_extent(renderer).x0, 5) for label in labels}),
                        1,
                    )
                    self.assertEqual(
                        len({round(label.get_window_extent(renderer).y0, 5) for label in labels}),
                        4,
                    )
                finally:
                    plot.plt.close(fig)


if __name__ == "__main__":
    unittest.main()
