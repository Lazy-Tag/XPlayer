#!/usr/bin/env python3
"""Validate every registered Better arrow after rendering the figures."""

from __future__ import annotations

import ast
import math
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import colors as mpl_colors

from plot_config import (
    BETTER_ARROW_COLOR,
    BETTER_ARROW_MUTATION_SCALE,
    BETTER_ARROW_SPECS,
    BETTER_REFERENCE_FIGURE_HEIGHT,
    BETTER_TEXT_FONTSIZE,
    FONT_SANS_SERIF,
    add_named_better_arrow,
    resolved_better_arrow_geometry,
)


PLOT_ROOT = Path(__file__).resolve().parent
EXPECTED_DIRECTIONS = {
    "assembling_delay": "upper-left",
    "owd_measurement": "upper-left",
    "ack_owd": "upper-left",
    "overall_performance": "upper-left",
    "qoe_waste": "upper-left",
    "bitrate_rebuffer": "upper-left",
    "same_abr_bitrate_rebuffer": "upper-left",
    "qoe_cdf": "lower-right",
    "preload_switch_mismatch": "upper-left",
}


def parallel_error_degrees(first: float, second: float) -> float:
    return abs((first - second + 90.0) % 180.0 - 90.0)


def upright_text(rotation: float) -> bool:
    signed_rotation = (rotation + 180.0) % 360.0 - 180.0
    return -90.0 <= signed_rotation <= 90.0


def direction_matches(
    direction: str,
    start: Tuple[float, float],
    end: Tuple[float, float],
) -> bool:
    delta_x = end[0] - start[0]
    delta_y = end[1] - start[1]
    expected_signs = {
        "upper-left": (-1, 1),
        "upper-right": (1, 1),
        "lower-left": (-1, -1),
        "lower-right": (1, -1),
    }
    sign_x, sign_y = expected_signs[direction]
    return sign_x * delta_x > 0.0 and sign_y * delta_y > 0.0


def placement_matches(
    placement: str,
    start: Tuple[float, float],
    end: Tuple[float, float],
) -> bool:
    midpoint_x = (start[0] + end[0]) / 2.0
    midpoint_y = (start[1] + end[1]) / 2.0
    if placement == "upper-left":
        return midpoint_x < 0.5 and midpoint_y > 0.5
    if placement == "upper-right":
        return midpoint_x > 0.5 and midpoint_y > 0.5
    if placement == "middle-right":
        return midpoint_x > 0.5 and 0.4 <= midpoint_y <= 0.65
    if placement == "lower-right":
        return midpoint_x > 0.5 and midpoint_y < 0.5
    return False


def private_arrow_calls() -> List[str]:
    offenders: List[str] = []
    for path in sorted(PLOT_ROOT.glob("*.py")):
        if path.name in {"plot_config.py", "validate_plot_arrows.py"}:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            function = node.func
            is_private_arrow = (
                isinstance(function, ast.Name)
                and function.id == "FancyArrowPatch"
            ) or (
                isinstance(function, ast.Attribute)
                and function.attr == "FancyArrowPatch"
            )
            if is_private_arrow:
                offenders.append(f"{path.name}:{node.lineno}")
    return offenders


def format_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    widths = [
        max(len(str(row[index])) for row in [headers, *rows])
        for index in range(len(headers))
    ]

    def format_row(row: Sequence[str]) -> str:
        return "  ".join(
            str(value).ljust(widths[index])
            if index < 3
            else str(value).rjust(widths[index])
            for index, value in enumerate(row)
        )

    separator = ["-" * width for width in widths]
    return "\n".join([
        format_row(headers),
        format_row(separator),
        *(format_row(row) for row in rows),
    ])


def validate_registered_arrows() -> List[List[str]]:
    if set(BETTER_ARROW_SPECS) != set(EXPECTED_DIRECTIONS):
        missing = sorted(set(EXPECTED_DIRECTIONS) - set(BETTER_ARROW_SPECS))
        extra = sorted(set(BETTER_ARROW_SPECS) - set(EXPECTED_DIRECTIONS))
        raise AssertionError(f"arrow registry mismatch: missing={missing}, extra={extra}")

    rows: List[List[str]] = []
    failures: List[str] = []
    expected_facecolor = mpl_colors.to_rgba(BETTER_ARROW_COLOR)
    reference_angle: float | None = None

    for figure_name, expected_direction in EXPECTED_DIRECTIONS.items():
        direction, placement, figure_size = BETTER_ARROW_SPECS[figure_name]
        figure, axis = plt.subplots(figsize=figure_size)
        figure.tight_layout()
        arrow, label = add_named_better_arrow(axis, figure_name)
        figure.canvas.draw()

        visual_scale = figure_size[1] / BETTER_REFERENCE_FIGURE_HEIGHT
        start, end = resolved_better_arrow_geometry(
            axis,
            direction,
            placement,
        )
        start_display = axis.transAxes.transform(start)
        end_display = axis.transAxes.transform(end)
        arrow_angle = math.degrees(math.atan2(
            end_display[1] - start_display[1],
            end_display[0] - start_display[0],
        ))
        if reference_angle is None:
            reference_angle = arrow_angle
        reference_error = parallel_error_degrees(arrow_angle, reference_angle)
        label_angle = float(label.get_rotation())
        parallel_error = parallel_error_degrees(label_angle, arrow_angle)
        renderer = figure.canvas.get_renderer()
        text_width, _text_height, _descent = renderer.get_text_width_height_descent(
            label.get_text(), label.get_fontproperties(), ismath=False
        )
        arrow_length = math.hypot(
            end_display[0] - start_display[0],
            end_display[1] - start_display[1],
        )
        length_ratio = arrow_length / max(text_width, 1.0)

        arrow_style = arrow.get_arrowstyle()
        style_ok = (
            arrow_style.__class__.__name__ == "Simple"
            and math.isclose(arrow_style.tail_width, 2.1)
            and math.isclose(arrow_style.head_width, 3.4)
            and math.isclose(arrow_style.head_length, 1.7)
            and math.isclose(
                arrow.get_mutation_scale(),
                BETTER_ARROW_MUTATION_SCALE * visual_scale,
            )
            and all(
                math.isclose(actual, expected, abs_tol=1e-9)
                for actual, expected in zip(arrow.get_facecolor(), expected_facecolor)
            )
        )
        expected_fontsize = BETTER_TEXT_FONTSIZE * visual_scale
        font_ok = (
            label.get_fontproperties().get_name() == FONT_SANS_SERIF[0]
            and math.isclose(label.get_fontsize(), expected_fontsize)
        )
        direction_ok = (
            direction == expected_direction
            and direction_matches(direction, start, end)
            and placement_matches(placement, start, end)
        )
        parallel_ok = (
            not label.get_transform_rotates_text()
            and parallel_error <= 0.05
            and reference_error <= 1.0
        )
        upright_ok = upright_text(label_angle)
        text_fits = length_ratio >= 1.45
        status = "PASS" if all(
            (
                style_ok,
                font_ok,
                direction_ok,
                parallel_ok,
                upright_ok,
                text_fits,
            )
        ) else "FAIL"
        if status == "FAIL":
            failures.append(figure_name)
        rows.append([
            figure_name,
            direction,
            placement,
            f"{visual_scale:.2f}",
            f"{reference_error:.4f}",
            f"{parallel_error:.4f}",
            f"{length_ratio:.2f}",
            "yes" if upright_ok else "no",
            label.get_fontproperties().get_name(),
            status,
        ])
        plt.close(figure)

    if failures:
        raise AssertionError(f"Better-arrow validation failed: {', '.join(failures)}")
    return rows


def main() -> None:
    offenders = private_arrow_calls()
    if offenders:
        raise AssertionError(
            "private FancyArrowPatch calls bypass plot_config: "
            + ", ".join(offenders)
        )
    rows = validate_registered_arrows()
    print("[validate_plot_arrows] Better-arrow validation")
    print(format_table(
        [
            "Figure",
            "Direction",
            "Placement",
            "Visual Scale",
            "Master Err (deg)",
            "Parallel Err (deg)",
            "Length/Text",
            "Upright",
            "Font",
            "Status",
        ],
        rows,
    ))


if __name__ == "__main__":
    main()
