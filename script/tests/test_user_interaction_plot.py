from contextlib import redirect_stdout
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np
import pandas as pd

EXP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EXP_ROOT))
from plot import user_interaction_performance as plot


class UserInteractionInputTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def write_tables(self, root, keys, legacy=False):
        root.mkdir(parents=True, exist_ok=True)
        count = len(keys["group"])
        values = list(range(1, count + 1))
        pd.DataFrame({**keys, "qoe" if legacy else "avg_qoe": values}).to_csv(
            root / "qoe.csv", index=False)
        # Reverse one table to verify matching does not depend on row order.
        pd.DataFrame({**keys, "waste_rate" if legacy else "avg_waste_rate":
                      [value * 0.1 for value in values]}).iloc[::-1].to_csv(
            root / "waste_rate.csv", index=False)

    def test_multiple_resources_repeats_and_nullable_keys_match_one_to_one(self):
        keys = {
            "test_name": ["Dashlet-XLINK"] * 8, "group": [1] * 8,
            "scene": [np.nan] * 8, "amphi_min_play_prob": [np.nan] * 8,
            "resource": [name for name in ("BBB", "Daily", "Charge", "Coffee") for _ in range(2)],
            "repeat": [1, 2] * 4,
        }
        self.write_tables(self.root, keys)
        originals = {path: path.read_bytes() for path in self.root.glob("*.csv")}
        result = plot.load_metrics(self.root)
        self.assertEqual(len(result), 8)
        self.assertEqual(set(keys) - set(result.columns), set())
        np.testing.assert_allclose(result["waste"], result["qoe"] * 0.1)
        point = plot.summarize(result, "Dashlet", "Dashlet-XLINK", .95)
        self.assertEqual(point.n, 8)
        self.assertEqual(point.qoe, 4.5)
        self.assertGreater(point.qoe_ci, 0.0)
        for path, content in originals.items():
            self.assertEqual(path.read_bytes(), content)

    def test_sweep_settings_are_part_of_identity(self):
        for column in plot.RESULT_KEY_COLUMNS:
            if column in {"test_name", "group", "scene", "resource", "repeat"}:
                continue
            with self.subTest(column=column):
                keys = {"test_name": ["Amphi"] * 2, "group": [1] * 2,
                        "resource": ["BBB"] * 2, column: [1, 2]}
                self.write_tables(self.root, keys)
                result = plot.load_metrics(self.root)
                np.testing.assert_allclose(result["waste"], [0.1, 0.2])

    def test_legacy_tables_without_optional_keys_still_work(self):
        keys = {"test_name": ["Amphi"] * 2, "group": [1, 2]}
        self.write_tables(self.root, keys, legacy=True)
        result = plot.load_metrics(self.root)
        self.assertEqual(result["qoe"].tolist(), [1, 2])
        np.testing.assert_allclose(result["waste"], [0.1, 0.2])

    def test_true_duplicate_keys_are_still_rejected_in_either_table(self):
        for filename, error in (("qoe.csv", "duplicate QoE keys"),
                                ("waste_rate.csv", "duplicate waste-rate keys")):
            with self.subTest(filename=filename):
                keys = {"test_name": ["Amphi"], "group": [1],
                        "resource": ["BBB"], "repeat": [1]}
                self.write_tables(self.root, keys)
                frame = pd.read_csv(self.root / filename)
                pd.concat([frame, frame], ignore_index=True).to_csv(
                    self.root / filename, index=False)
                with self.assertRaisesRegex(ValueError, error):
                    plot.load_metrics(self.root)

    def test_cli_accepts_result_root_with_multiple_resources(self):
        self.write_tables(self.root / "overall_performance",
                          {"test_name": ["Amphi"] * 2, "group": [1, 2]})
        self.write_tables(self.root / "sensitivity_analyze/user_interaction", {
            "test_name": ["Amphi"] * 4, "group": [1, 1, 2, 2],
            "resource": ["BBB", "Daily"] * 2, "repeat": [1] * 4,
        })
        output = self.root / "interaction"
        argv = ["user_interaction_performance.py", str(self.root),
                "--preloads", "Amphi", "--max-group", "1",
                "--out", str(output), "--dpi", "60"]
        with mock.patch.object(sys, "argv", argv), redirect_stdout(io.StringIO()):
            with mock.patch.object(plot, "plot_points", wraps=plot.plot_points) as draw:
                plot.main()
        points = draw.call_args.args[0]
        self.assertTrue(draw.call_args.kwargs["show_ci"])
        self.assertEqual(points["Amphi"]["User Interaction"].n, 2)
        self.assertEqual(points["Amphi"]["Overall"].n, 1)
        for suffix in (".png", ".pdf"):
            self.assertGreater(output.with_suffix(suffix).stat().st_size, 1000)


class UserInteractionStyleTest(unittest.TestCase):
    def test_with_ci_is_on_by_default_and_explicit_flags_still_work(self):
        for flags, expected in (([], True), (["--no-ci"], False), (["--with-ci"], True)):
            with self.subTest(flags=flags), mock.patch.object(
                sys, "argv", ["user_interaction_performance.py", *flags]
            ):
                self.assertEqual(plot.parse_args().show_ci, expected)

    def test_points_have_no_connecting_lines_and_legend_uses_fill(self):
        points = {"Amphi": {
            # Very large hidden CIs must not expand the axes.
            "Overall": plot.Point("Amphi", "Amphi", 10, 3.0, 200, .3, 20),
            "User Interaction": plot.Point("Amphi", "Amphi", 10, 4.0, .3, .4, .03),
        }}
        for show_ci in (True, False):
            with self.subTest(show_ci=show_ci), tempfile.TemporaryDirectory() as directory:
                with mock.patch.object(plot.plt, "close"):
                    plot.plot_points(
                        points, ["Amphi"], Path(directory) / "points",
                        show_ci, 60, 5, .4,
                    )
                    fig = plot.plt.gcf()
                try:
                    np.testing.assert_allclose(fig.get_size_inches(), [5.0, 4.0])
                    ax = fig.axes[0]
                    self.assertEqual(len(ax.containers), 2)
                    expected_lines = []
                    for container, filled in zip(ax.containers, (False, True)):
                        marker, caps, _bars = container.lines
                        self.assertEqual(marker.get_linestyle(), "None")
                        self.assertEqual(marker.get_alpha(), 1.0 if filled else .4)
                        self.assertEqual(marker.get_markerfacecolor(),
                                         plot.PLOT_STYLE["Amphi"]["color"] if filled else "white")
                        self.assertEqual(container.has_xerr, show_ci and filled)
                        self.assertEqual(container.has_yerr, show_ci and filled)
                        expected_lines.extend([marker, *caps])
                    self.assertEqual(list(ax.lines), expected_lines)
                    x0, x1 = (.2896, .4404) if show_ci else (.292, .408)
                    y0, y1 = (2.896, 4.404) if show_ci else (2.92, 4.08)
                    np.testing.assert_allclose(
                        ax.get_xlim(), (x0, x1 + .12 * (x1 - x0)))
                    np.testing.assert_allclose(
                        ax.get_ylim(), (y0 - .08 * (y1 - y0), y1))
                    legend = ax.get_legend()
                    self.assertEqual(legend.get_title().get_text(), "Interaction")
                    self.assertEqual([text.get_text() for text in legend.get_texts()],
                                     ["With", "W/O"])
                    for handle, filled in zip(legend.get_lines(), (True, False)):
                        self.assertEqual(handle.get_linestyle(), "None")
                        self.assertEqual(handle.get_marker(), "o")
                        self.assertEqual(handle.get_markerfacecolor(), "#555555" if filled else "white")
                        self.assertEqual(handle.get_alpha(), 1.0)
                finally:
                    plot.plt.close(fig)


if __name__ == "__main__":
    unittest.main()
