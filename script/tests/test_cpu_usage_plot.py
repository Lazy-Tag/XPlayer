from contextlib import redirect_stdout
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np
import pandas as pd
from PIL import Image

EXP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EXP_ROOT))
from plot import cpu_usage as plot


def sample_frame():
    rows = []
    for method in reversed(plot.METHOD_ORDER):
        for index in range(3):
            policy_cpu = 44.0 if method == "Gamora" else 0.0
            rows.append({
                "test_name": method + ("-XLINK" if method != "Amphi" else ""),
                "method": method,
                "group": index + 1,
                "client_cpu_usage_pct": 2.0 + index,
                "server_cpu_usage_pct": 3.0,
                "policy_cpu_usage_pct": policy_cpu,
                "total_cpu_usage_pct": 5.0 + index + policy_cpu,
                "client_peak_rss_mib": 70.0 + index * 2,
                "policy_peak_rss_mib": 220.0 - index * 2 if method == "Gamora" else 0.0,
                "server_peak_rss_mib": 10.0 + index,
            })
    return pd.DataFrame(rows)


class ResourceStatisticsTest(unittest.TestCase):
    def test_client_memory_ci_is_computed_on_per_run_sums(self):
        frame = sample_frame()
        before = frame.copy(deep=True)
        summaries = plot.summarize_memory(frame)
        self.assertEqual([item.method for item in summaries], list(plot.METHOD_ORDER))
        gamora = summaries[2]
        self.assertEqual(gamora.client_n, 3)
        self.assertEqual(gamora.client.mean, 290.0)
        # Component values vary but their paired sum is constant.
        self.assertEqual(gamora.client.ci95, 0.0)
        self.assertGreater(summaries[0].client.ci95, 0.0)
        self.assertEqual(summaries[0].client.mean, 72.0)
        pd.testing.assert_frame_equal(frame, before)

    def test_cpu_client_still_includes_policy(self):
        gamora = plot.summarize(sample_frame())[2]
        self.assertEqual(gamora.client.mean, 47.0)
        self.assertEqual(gamora.server.mean, 3.0)
        self.assertEqual(gamora.total.mean, 50.0)

    def test_invalid_memory_is_not_treated_as_zero(self):
        frame = sample_frame().query("method == 'Gamora'").reset_index(drop=True)
        frame.loc[0, "policy_peak_rss_mib"] = np.nan
        frame.loc[1, "client_peak_rss_mib"] = -1.0
        frame.loc[0, "server_peak_rss_mib"] = np.inf
        result = plot.summarize_memory(frame)[0]
        self.assertEqual(result.client_n, 1)
        self.assertEqual(result.client.mean, 290.0)
        self.assertEqual(result.server_n, 2)
        self.assertEqual(result.server.mean, 11.5)

    def test_method_without_memory_fails_clearly(self):
        frame = sample_frame()
        frame.loc[frame.method == "Gamora", "policy_peak_rss_mib"] = np.nan
        with self.assertRaisesRegex(ValueError, "Gamora.*--metric breakdown"):
            plot.summarize_memory(frame)

    def test_legacy_and_partial_schemas_fall_back_only_in_auto_mode(self):
        for columns in (list(plot.MEMORY_COLUMNS.values()), ["policy_peak_rss_mib"]):
            with self.subTest(columns=columns):
                frame = sample_frame().drop(columns=columns)
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(plot.resolve_metric(frame, "auto"), "breakdown")
                self.assertIn("memory columns unavailable", out.getvalue())
                with self.assertRaisesRegex(KeyError, "missing columns"):
                    plot.resolve_metric(frame, "resources")
                self.assertEqual(plot.resolve_metric(frame, "player"), "player")

    def test_memory_table_reports_counts_and_peak_semantics(self):
        out = io.StringIO()
        with redirect_stdout(out):
            plot.print_memory_summaries(plot.summarize_memory(sample_frame()))
        self.assertIn("mean ± 95%CI", out.getvalue())
        self.assertIn("n client", out.getvalue())
        self.assertIn("not a simultaneous combined peak", out.getvalue())

    def test_compression_round_trip_including_error_bars_in_gap(self):
        for low, high, span in ((15, 45, 8), (100, 260, 20)):
            compress, expand = plot.compressed_scale(low, high, span)
            values = np.linspace(-1.0, high * 2, 1000)
            np.testing.assert_allclose(expand(compress(values)), values)
            self.assertTrue(np.all(np.diff(compress(values)) > 0.0))
            np.testing.assert_allclose(compress([low, high]), [low, low + span])


class ResourcePlotTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.frame = sample_frame()

    def test_compact_panels_share_groups_and_one_legend(self):
        with mock.patch.object(plot.plt, "close"):
            paths = plot.plot_resources(
                plot.summarize(self.frame), plot.summarize_memory(self.frame),
                str(self.root / "resources"), True, 100, True,
            )
            fig = plot.plt.gcf()
        try:
            np.testing.assert_allclose(fig.get_size_inches(), [5.0, 4.0])
            self.assertEqual(len(fig.axes), 2)
            top, bottom = fig.axes
            self.assertEqual(len(fig.legends), 0)
            legend = top.get_legend()
            self.assertIsNotNone(legend)
            self.assertIsNone(bottom.get_legend())
            self.assertEqual([t.get_text() for t in legend.get_texts()],
                             list(plot.METHOD_ORDER))
            self.assertEqual(bottom.get_ylabel(), "Memory (MiB)")
            self.assertTrue(top.get_shared_x_axes().joined(top, bottom))
            self.assertEqual([t.get_text() for t in bottom.get_xticklabels()], ["Client", "Server"])
            self.assertEqual(top.get_yscale(), "function")
            self.assertEqual(bottom.get_yscale(), "function")
            self.assertIn(15.0, top.get_yticks())
            self.assertEqual(len(top.containers), 22)  # 14 bars + 8 error bars
            fig.canvas.draw()
            renderer = fig.canvas.get_renderer()
            labels = [legend, top.yaxis.label, bottom.yaxis.label,
                      *top.get_yticklabels(), *bottom.get_yticklabels(),
                      *bottom.get_xticklabels()]
            for artist in labels:
                bounds = artist.get_window_extent(renderer)
                self.assertGreaterEqual(bounds.x0, 0)
                self.assertGreaterEqual(bounds.y0, 0)
                self.assertLessEqual(bounds.x1, fig.bbox.width)
                self.assertLessEqual(bounds.y1, fig.bbox.height)
            legend_bounds = legend.get_window_extent(renderer)
            axes_bounds = top.get_window_extent(renderer)
            self.assertGreater(legend_bounds.x0, axes_bounds.x0)
            self.assertLess(legend_bounds.x1, axes_bounds.x1)
            self.assertLess(legend_bounds.y1, axes_bounds.y1)
            server_top = max(item.server.mean + item.server.ci95
                             for item in plot.summarize(self.frame))
            self.assertGreater(legend_bounds.y0, top.transData.transform((1.1, server_top))[1])
        finally:
            plot.plt.close(fig)
        with Image.open(paths[0]) as image:
            self.assertEqual(image.size, (500, 400))
        self.assertGreater(paths[1].stat().st_size, 1000)

    def test_linear_axes_and_no_ci(self):
        with mock.patch.object(plot.plt, "close"):
            plot.plot_resources(
                plot.summarize(self.frame), plot.summarize_memory(self.frame),
                str(self.root / "linear"), False, 60, False,
            )
            fig = plot.plt.gcf()
        try:
            for ax in fig.axes:
                self.assertEqual(ax.get_yscale(), "linear")
                self.assertEqual(len(ax.containers), 14)
        finally:
            plot.plt.close(fig)

    def test_missing_memory_method_is_not_silently_omitted(self):
        with self.assertRaisesRegex(ValueError, "missing memory summaries.*Amphi"):
            plot.plot_resources(
                plot.summarize(self.frame), plot.summarize_memory(self.frame)[:-1],
                str(self.root / "incomplete"), True, 60, True,
            )

    def test_cli_auto_and_explicit_cpu_modes_do_not_change_input(self):
        for mode in ("auto", "breakdown", "legacy"):
            with self.subTest(mode=mode):
                frame = self.frame.drop(columns="method")
                if mode == "legacy":
                    frame = frame.drop(columns=list(plot.MEMORY_COLUMNS.values()))
                path = self.root / "others.csv"
                frame.to_csv(path, index=False)
                original = path.read_bytes()
                argv = ["cpu_usage.py", str(self.root), "--dpi", "60",
                        "--output", str(self.root / mode)]
                if mode == "breakdown":
                    argv.extend(["--metric", "breakdown"])
                with mock.patch.object(sys, "argv", argv), redirect_stdout(io.StringIO()):
                    with mock.patch.object(plot, "plot_resources", wraps=plot.plot_resources) as draw:
                        plot.main()
                self.assertEqual(draw.call_count, 1 if mode == "auto" else 0)
                self.assertEqual(path.read_bytes(), original)
                for suffix in (".png", ".pdf"):
                    self.assertGreater((self.root / (mode + suffix)).stat().st_size, 1000)


if __name__ == "__main__":
    unittest.main()
