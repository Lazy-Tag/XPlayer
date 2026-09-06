from pathlib import Path
import sys
import unittest

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plot.plot_config import reserve_lower_right_space


class ScatterCornerPaddingTest(unittest.TestCase):
    def setUp(self):
        self.fig, self.ax = plt.subplots()
        self.addCleanup(plt.close, self.fig)

    def test_modest_padding_keeps_upper_limit_and_data_unchanged(self):
        points = self.ax.errorbar([.4], [3.0], xerr=[.02], yerr=[.3])
        original_data = points.lines[0].get_xydata().copy()
        original_segments = [bars.get_segments() for bars in points.lines[2]]
        self.ax.set_xlim(.3, .5)
        self.ax.set_ylim(2, 4)

        reserve_lower_right_space(self.ax)

        np.testing.assert_allclose(self.ax.get_xlim(), (.3, .524))
        np.testing.assert_allclose(self.ax.get_ylim(), (1.84, 4))
        np.testing.assert_array_equal(points.lines[0].get_xydata(), original_data)
        for bars, segments in zip(points.lines[2], original_segments):
            np.testing.assert_array_equal(bars.get_segments(), segments)

    def test_positive_range_does_not_expand_below_zero(self):
        self.ax.set_ylim(.01, 4)
        reserve_lower_right_space(self.ax)
        self.assertEqual(self.ax.get_ylim(), (0, 4))

    def test_negative_qoe_remains_visible(self):
        self.ax.set_ylim(-1, 3)
        reserve_lower_right_space(self.ax)
        np.testing.assert_allclose(self.ax.get_ylim(), (-1.32, 3))


if __name__ == "__main__":
    unittest.main()
