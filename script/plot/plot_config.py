#!/usr/bin/env python3
"""Shared visual configuration for the NSDI'27 evaluation figures."""

from __future__ import annotations

import math
import os
import sys
from pathlib import Path
from typing import Any, Dict, Tuple

import matplotlib as mpl
import numpy as np
from matplotlib.patches import FancyArrowPatch


_QUIET_STREAM: Any = None


PNG_DPI = 600

FONT_FAMILY = "sans-serif"
FONT_SANS_SERIF = ["DejaVu Sans"]
BASE_FONT_SIZE = 16
AXIS_LABEL_FONTSIZE = 24
XTICK_FONTSIZE = 20
YTICK_FONTSIZE = 20
DENSE_XTICK_FONTSIZE = 16
LEGEND_FONTSIZE = 18
WIDE_BAR_LEGEND_FONTSIZE = 22
CDF_LEGEND_FONTSIZE = 18
CDF_LEGEND_HANDLE_LENGTH = 3.2
TITLE_FONTSIZE = 24
ANNOTATION_FONTSIZE = 22
INSET_TITLE_FONTSIZE = 18
INSET_TICK_FONTSIZE = 16
TABLE_FONTSIZE = 18

AXES_LINEWIDTH = 1.2
HATCH_LINEWIDTH = 3.0
GRID_COLOR = "#D9D9D9"
GRID_LINEWIDTH = 0.9
GRID_ALPHA = 0.75

FIGURE_SIZES: Dict[str, Tuple[float, float]] = {
    "scatter": (5.0, 4.0),
    "wide_scatter": (9.0, 4.4),
    "narrow_bar": (5.0, 4.0),
    "ablation_breakdown": (7.0, 4.0),
    "wide_bar": (13.2, 4.6),
    "rw_wide_bar": (12.0, 4.6),
    "line": (5.0, 4.0),
    "parameter": (5.0, 4.0),
    "cdf": (5.0, 4.0),
    "box": (5.0, 4.0),
    "table": (4.6, 2.6),
}

# Fixed physical margins keep the axes rectangle identical for figures that
# share a canvas size.  The standard 5 x 4 figures deliberately reuse the
# same margins across scatter, bar, line, parameter, CDF, and box plots.
STANDARD_MARGINS_INCHES = (1.20, 0.28, 0.85, 0.16)
FIXED_LAYOUT_MARGINS_INCHES: Dict[str, Tuple[float, float, float, float]] = {
    "scatter": STANDARD_MARGINS_INCHES,
    "wide_scatter": (1.05, 3.00, 0.85, 0.16),
    "narrow_bar": STANDARD_MARGINS_INCHES,
    "ablation_breakdown": STANDARD_MARGINS_INCHES,
    "wide_bar": (1.05, 0.18, 0.55, 0.16),
    "rw_wide_bar": (1.05, 0.18, 0.55, 0.16),
    "line": STANDARD_MARGINS_INCHES,
    "parameter": STANDARD_MARGINS_INCHES,
    "cdf": STANDARD_MARGINS_INCHES,
    "box": STANDARD_MARGINS_INCHES,
    "table": (0.0, 0.0, 0.0, 0.0),
}

COLORS = {
    "Dashlet": "#305089",
    "DeLoad": "#F4B664",
    "Gamora": "#7373B9",
    "Amphi": "#A43337",
    "Baseline": "#8064A2",
    "Equal": "#5D9FC4",
    "RU": "#9A8A45",
    "MS": "#305089",
    "MS+DS": "#99C09C",
    "MS+AS": "#F4B664",
    "MS+DS+AS": "#A43337",
}

MARKERS = {
    "Dashlet": "s",
    "DeLoad": "^",
    "Gamora": "D",
    "Amphi": "o",
}

OVERALL_SCATTER_STYLES = {
    "Amphi": {"marker": "*", "color": "#A43337"},
    "Dashlet-MinRTT": {"marker": "v", "color": "#C946A1"},
    "Dashlet-XLINK": {"marker": "X", "color": "#7F483D"},
    "Dashlet-Chorus": {"marker": "P", "color": "#06590D"},
    "DeLoad-MinRTT": {"marker": "D", "color": "#D2B48C"},
    "DeLoad-XLINK": {"marker": "s", "color": "#7373B9"},
    "DeLoad-Chorus": {"marker": "^", "color": "#5D9FC4"},
    "Gamora-MinRTT": {"marker": "o", "color": "#99C09C"},
    "Gamora-XLINK": {"marker": ">", "color": "#F4B664"},
    "Gamora-Chorus": {"marker": "<", "color": "#305089"},
}

HATCHES = {
    "Dashlet": "++",
    "DeLoad": "xx",
    "Gamora": "oo",
    "Amphi": "",
    "Baseline": "///",
    "Equal": "oo",
    "RU": "..",
    "MS": "++",
    "MS+DS": "*",
    "MS+AS": "xx",
    "MS+DS+AS": "",
}

SCATTER_MARKER_SIZE = 18.0
SCATTER_MARKER_EDGE_WIDTH = 5.5
SCATTER_ERRORBAR_WIDTH = 5.0
SCATTER_CAPSIZE = 10.0
SCATTER_PADDING = 0.08

PARAMETER_MARKER_SIZE = 12.0
PARAMETER_STAR_SIZE = 500.0
PARAMETER_LINEWIDTH = 2.6
# The overall figure has many nearby methods; use lighter marks and CIs.
OVERALL_SCATTER_MARKER_SIZE = 14.4
OVERALL_SCATTER_MARKER_EDGE_WIDTH = 4.4
OVERALL_SCATTER_ERRORBAR_WIDTH = 4.0
OVERALL_SCATTER_CAPSIZE = 8.0
OVERALL_AMPHI_MARKER_SIZE = 19.2

BETTER_ARROW_STYLE = (
    "Simple, tail_width=2.1, head_width=3.4, head_length=1.7"
)
BETTER_ARROW_MUTATION_SCALE = 17
BETTER_ARROW_COLOR = "lightgray"
BETTER_TEXT_COLOR = "gray"
BETTER_TEXT_FONTSIZE = 22
BETTER_REFERENCE_FIGURE_SIZE = (6.0, 5.0)
BETTER_REFERENCE_FIGURE_HEIGHT = BETTER_REFERENCE_FIGURE_SIZE[1]
BETTER_REFERENCE_AXES_SIZE = (0.7655787037037036, 0.8027555555555554)
BETTER_REFERENCE_VECTOR_HEIGHT_FRACTION = (
    0.28
    * BETTER_REFERENCE_AXES_SIZE[0]
    * BETTER_REFERENCE_FIGURE_SIZE[0]
    / BETTER_REFERENCE_FIGURE_SIZE[1],
    0.15 * BETTER_REFERENCE_AXES_SIZE[1],
)

BETTER_ARROW_SPECS = {
    "param_setting_interval": (
        "upper-left", "lower-right", FIGURE_SIZES["parameter"]
    ),
    "assembling_delay": ("upper-left", "lower-right", FIGURE_SIZES["cdf"]),
    "owd_measurement": ("upper-left", "lower-right", FIGURE_SIZES["cdf"]),
    "ack_owd": ("upper-left", "middle-right", FIGURE_SIZES["cdf"]),
    "overall_performance": (
        "upper-left", "lower-right", FIGURE_SIZES["wide_scatter"]
    ),
    "qoe_waste": ("upper-left", "lower-right", FIGURE_SIZES["scatter"]),
    "bitrate_rebuffer": (
        "upper-left", "lower-right", FIGURE_SIZES["scatter"]
    ),
    "same_abr_bitrate_rebuffer": (
        "upper-left", "lower-right", FIGURE_SIZES["scatter"]
    ),
    "qoe_cdf": ("lower-right", "lower-right", FIGURE_SIZES["cdf"]),
    "preload_switch_mismatch": (
        "upper-left", "lower-right", FIGURE_SIZES["cdf"]
    ),
}

def apply_plot_style() -> None:
    """Apply the common paper style without changing plot-specific legends."""

    mpl.rcParams.update({
        "font.family": FONT_FAMILY,
        "font.sans-serif": FONT_SANS_SERIF,
        "font.size": BASE_FONT_SIZE,
        "axes.labelsize": AXIS_LABEL_FONTSIZE,
        "axes.linewidth": AXES_LINEWIDTH,
        "axes.unicode_minus": False,
        "xtick.labelsize": XTICK_FONTSIZE,
        "ytick.labelsize": YTICK_FONTSIZE,
        "legend.fontsize": LEGEND_FONTSIZE,
        "hatch.linewidth": HATCH_LINEWIDTH,
        "mathtext.fontset": "dejavusans",
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
    })


def enable_quiet_mode(quiet: bool) -> None:
    """Suppress script stdout after argument parsing when requested."""

    global _QUIET_STREAM
    if not quiet:
        return
    if _QUIET_STREAM is None:
        _QUIET_STREAM = open(os.devnull, "w", encoding="utf-8")
    sys.stdout = _QUIET_STREAM


def algorithm_name(label: str) -> str:
    """Return the base ABR name for scheduler-qualified labels."""

    normalized = str(label).strip()
    lowered = normalized.lower()
    aliases = {
        "da": "Dashlet",
        "de": "DeLoad",
        "ga": "Gamora",
        "amphi": "Amphi",
    }
    for name in ("Dashlet", "DeLoad", "Gamora", "Amphi"):
        if lowered.startswith(name.lower()):
            return name
    prefix = lowered.split("-", 1)[0]
    return aliases.get(prefix, normalized)


def scatter_style(label: str) -> Dict[str, str]:
    name = algorithm_name(label)
    lowered = str(label).strip().lower()
    scheduler_markers = {
        "minrtt": "v",
        "xlink": "X",
        "chorus": "P",
    }
    marker = MARKERS.get(name, "o")
    for scheduler, scheduler_marker in scheduler_markers.items():
        if scheduler in lowered:
            marker = scheduler_marker
            break
    return {
        "marker": marker,
        "color": COLORS.get(name, "#305089"),
    }


def overall_scatter_style(label: str) -> Dict[str, str]:
    """Return a unique color and marker for every overall test group."""

    return dict(OVERALL_SCATTER_STYLES.get(label, scatter_style(label)))


def bar_style(label: str) -> Tuple[str, str]:
    if label in COLORS:
        return COLORS[label], HATCHES.get(label, "")
    name = algorithm_name(label)
    return COLORS.get(name, "#305089"), HATCHES.get(name, "")


def output_paths(output: str | Path) -> Tuple[Path, Path]:
    path = Path(output)
    base = path.with_suffix("") if path.suffix.lower() in {".png", ".pdf"} else path
    base.parent.mkdir(parents=True, exist_ok=True)
    return base.with_suffix(".png"), base.with_suffix(".pdf")


def apply_fixed_layout(figure: Any, figure_type: str) -> None:
    """Apply the shared fixed axes rectangle for a configured canvas type."""

    if figure_type not in FIGURE_SIZES:
        raise ValueError(f"unknown figure type: {figure_type}")
    expected_width, expected_height = FIGURE_SIZES[figure_type]
    actual_width, actual_height = map(float, figure.get_size_inches())
    if not np.allclose(
        (actual_width, actual_height),
        (expected_width, expected_height),
        rtol=0.0,
        atol=1e-6,
    ):
        raise ValueError(
            f"{figure_type} canvas is {actual_width:g} x {actual_height:g}, "
            f"expected {expected_width:g} x {expected_height:g}"
        )

    left, right, bottom, top = FIXED_LAYOUT_MARGINS_INCHES[figure_type]
    figure.subplots_adjust(
        left=left / expected_width,
        right=1.0 - right / expected_width,
        bottom=bottom / expected_height,
        top=1.0 - top / expected_height,
    )


def reserve_lower_right_space(
    axis: Any,
    right_fraction: float = 0.12,
    bottom_fraction: float = 0.08,
) -> None:
    """Add modest lower-right arrow room, accepting some overlap to stay compact.

    Opt-in only: use the existing visible-data limits (including visible CIs).
    Keep a nonnegative lower bound when all visible data already lie above zero.
    """
    x0, x1 = axis.get_xlim()
    y0, y1 = axis.get_ylim()
    lower = y0 - bottom_fraction * (y1 - y0)
    if y0 >= 0:
        lower = max(0.0, lower)
    axis.set_xlim(x0, x1 + right_fraction * (x1 - x0))
    axis.set_ylim(lower, y1)


def save_figure(
    figure: Any,
    output: str | Path,
    *,
    bbox_inches: str | None = None,
    facecolor: str = "white",
) -> Tuple[Path, Path]:
    """Emit a fixed-canvas 600-dpi PNG and a vector PDF."""

    png_path, pdf_path = output_paths(output)
    save_kwargs: Dict[str, Any] = {
        "bbox_inches": bbox_inches,
        "facecolor": facecolor,
        "edgecolor": "none",
    }
    figure.savefig(png_path, dpi=PNG_DPI, **save_kwargs)
    figure.savefig(pdf_path, **save_kwargs)
    return png_path, pdf_path


def better_arrow_geometry(
    direction: str,
    placement: str,
    scale: float = 1.0,
) -> Tuple[Tuple[float, float], Tuple[float, float]]:
    """Return the standardized Better-arrow endpoints in axes coordinates."""

    if direction not in {"upper-left", "upper-right", "lower-left", "lower-right"}:
        raise ValueError(f"unknown Better-arrow direction: {direction}")
    if placement not in {
        "upper-left", "upper-right", "middle-right", "lower-right"
    }:
        raise ValueError(f"unknown Better-arrow placement: {placement}")
    if not 0.0 < scale <= 1.0:
        raise ValueError(f"Better-arrow scale must be in (0, 1]: {scale}")

    if placement == "upper-left":
        boxes = {
            "upper-left": ((0.43, 0.70), (0.15, 0.85)),
            "upper-right": ((0.15, 0.70), (0.43, 0.85)),
            "lower-left": ((0.43, 0.85), (0.15, 0.70)),
            "lower-right": ((0.15, 0.85), (0.43, 0.70)),
        }
    elif placement == "upper-right":
        boxes = {
            "upper-left": ((0.94, 0.70), (0.66, 0.85)),
            "upper-right": ((0.66, 0.70), (0.94, 0.85)),
            "lower-left": ((0.94, 0.85), (0.66, 0.70)),
            "lower-right": ((0.66, 0.85), (0.94, 0.70)),
        }
    elif placement == "middle-right":
        boxes = {
            "upper-left": ((0.90, 0.47), (0.62, 0.62)),
            "upper-right": ((0.62, 0.47), (0.90, 0.62)),
            "lower-left": ((0.90, 0.62), (0.62, 0.47)),
            "lower-right": ((0.62, 0.62), (0.90, 0.47)),
        }
    else:
        boxes = {
            "upper-left": ((0.94, 0.08), (0.66, 0.23)),
            "upper-right": ((0.66, 0.08), (0.94, 0.23)),
            "lower-left": ((0.94, 0.23), (0.66, 0.08)),
            "lower-right": ((0.66, 0.23), (0.94, 0.08)),
        }
    start, end = boxes[direction]
    if math.isclose(scale, 1.0):
        return start, end
    midpoint = (
        (start[0] + end[0]) / 2.0,
        (start[1] + end[1]) / 2.0,
    )
    scaled_start = (
        midpoint[0] + (start[0] - midpoint[0]) * scale,
        midpoint[1] + (start[1] - midpoint[1]) * scale,
    )
    scaled_end = (
        midpoint[0] + (end[0] - midpoint[0]) * scale,
        midpoint[1] + (end[1] - midpoint[1]) * scale,
    )
    return scaled_start, scaled_end


def resolved_better_arrow_geometry(
    axis: Any,
    direction: str,
    placement: str,
    scale: float = 1.0,
) -> Tuple[Tuple[float, float], Tuple[float, float]]:
    """Resolve the master arrow into axes coordinates at draw time."""

    base_start, base_end = better_arrow_geometry(direction, placement)
    midpoint = (
        (base_start[0] + base_end[0]) / 2.0,
        (base_start[1] + base_end[1]) / 2.0,
    )
    sign_x = 1.0 if base_end[0] > base_start[0] else -1.0
    sign_y = 1.0 if base_end[1] > base_start[1] else -1.0
    figure_height = max(float(axis.figure.bbox.height), 1.0)
    axis_width = max(float(axis.bbox.width), 1.0)
    axis_height = max(float(axis.bbox.height), 1.0)
    delta_x = (
        sign_x
        * BETTER_REFERENCE_VECTOR_HEIGHT_FRACTION[0]
        * figure_height
        / axis_width
        * scale
    )
    delta_y = (
        sign_y
        * BETTER_REFERENCE_VECTOR_HEIGHT_FRACTION[1]
        * figure_height
        / axis_height
        * scale
    )
    start = (midpoint[0] - delta_x / 2.0, midpoint[1] - delta_y / 2.0)
    end = (midpoint[0] + delta_x / 2.0, midpoint[1] + delta_y / 2.0)
    return start, end


class _BetterArrowPatch(FancyArrowPatch):
    """Keep every Better arrow aligned with the assembling-delay master."""

    def __init__(
        self,
        axis: Any,
        direction: str,
        placement: str,
        scale: float,
        **kwargs: Any,
    ) -> None:
        self._better_axis = axis
        self._better_direction = direction
        self._better_placement = placement
        self._better_scale = scale
        self._better_label: Any = None
        start, end = resolved_better_arrow_geometry(
            axis,
            direction,
            placement,
            scale,
        )
        super().__init__(start, end, transform=axis.transAxes, **kwargs)

    def _sync_geometry(self) -> None:
        start, end = resolved_better_arrow_geometry(
            self._better_axis,
            self._better_direction,
            self._better_placement,
            self._better_scale,
        )
        self.set_positions(start, end)
        if self._better_label is None:
            return
        midpoint = (
            (start[0] + end[0]) / 2.0,
            (start[1] + end[1]) / 2.0,
        )
        start_display = self._better_axis.transAxes.transform(start)
        end_display = self._better_axis.transAxes.transform(end)
        angle = math.degrees(math.atan2(
            end_display[1] - start_display[1],
            end_display[0] - start_display[0],
        ))
        if angle > 90:
            angle -= 180
        elif angle < -90:
            angle += 180
        self._better_label.set_position(midpoint)
        self._better_label.set_rotation(angle)

    def draw(self, renderer: Any) -> None:
        self._sync_geometry()
        super().draw(renderer)


def add_better_arrow(
    axis: Any,
    direction: str = "upper-left",
    *,
    placement: str = "lower-right",
    scale: float = 1.0,
    text_fontsize: float = BETTER_TEXT_FONTSIZE,
    mutation_scale: float = BETTER_ARROW_MUTATION_SCALE,
    text: str = "Better",
) -> Tuple[Any, Any]:
    """Draw the assembling-delay Better arrow in axes coordinates."""

    start, end = resolved_better_arrow_geometry(
        axis,
        direction,
        placement,
        scale,
    )
    arrow = _BetterArrowPatch(
        axis,
        direction,
        placement,
        scale,
        arrowstyle=BETTER_ARROW_STYLE,
        mutation_scale=mutation_scale,
        facecolor=BETTER_ARROW_COLOR,
        edgecolor=BETTER_ARROW_COLOR,
        linewidth=0,
        zorder=1,
    )
    arrow.set_gid(f"better-arrow:{direction}:{placement}")
    axis.add_patch(arrow)

    midpoint = ((start[0] + end[0]) / 2.0, (start[1] + end[1]) / 2.0)
    start_display = axis.transAxes.transform(start)
    end_display = axis.transAxes.transform(end)
    angle = math.degrees(math.atan2(
        end_display[1] - start_display[1],
        end_display[0] - start_display[0],
    ))
    if angle > 90:
        angle -= 180
    elif angle < -90:
        angle += 180
    label = axis.text(
        midpoint[0],
        midpoint[1],
        text,
        transform=axis.transAxes,
        fontsize=text_fontsize,
        color=BETTER_TEXT_COLOR,
        ha="center",
        va="center",
        rotation=angle,
        rotation_mode="anchor",
        transform_rotates_text=False,
        zorder=2,
    )
    label.set_gid(f"better-label:{direction}:{placement}")
    arrow._better_label = label
    arrow._sync_geometry()
    return arrow, label


def add_named_better_arrow(axis: Any, figure_name: str) -> Tuple[Any, Any]:
    """Draw the validated Better arrow registered for a figure."""

    if figure_name not in BETTER_ARROW_SPECS:
        raise ValueError(f"unknown Better-arrow figure: {figure_name}")
    direction, placement, figure_size = BETTER_ARROW_SPECS[figure_name]
    visual_scale = figure_size[1] / BETTER_REFERENCE_FIGURE_HEIGHT
    return add_better_arrow(
        axis,
        direction,
        placement=placement,
        text_fontsize=BETTER_TEXT_FONTSIZE * visual_scale,
        mutation_scale=BETTER_ARROW_MUTATION_SCALE * visual_scale,
    )


apply_plot_style()
