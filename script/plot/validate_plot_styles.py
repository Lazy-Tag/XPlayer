#!/usr/bin/env python3
"""Reject local font-size literals in the unified figure scripts."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import List, Sequence


PLOT_ROOT = Path(__file__).resolve().parent
PLOT_SCRIPTS = (
    "ablation.py",
    "ack_owd.py",
    "assembling_delay.py",
    "preload_switch_mismatch.py",
    "overall_performance.py",
    "real_world_bitrate_rebuffer.py",
    "real_world_bandwidth_distribution.py",
    "real_world_qoe_breakdown.py",
    "cca_performance.py",
    "chunk_duration_performance.py",
    "loss_rate_performance.py",
    "owd_measurement.py",
    "cold_start_performance.py",
    "cpu_usage.py",
    "single_path_performance.py",
    "param_setting_horizon.py",
    "param_setting_lambda.py",
    "param_setting_smdp_k.py",
    "same_abr_performance.py",
    "user_interaction_performance.py",
    "qoe_breakdown.py",
)
FONT_KEYWORDS = {"fontsize", "labelsize", "title_fontsize"}


def is_numeric_literal(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, (int, float))


def local_font_literals(path: Path) -> List[int]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    lines: List[int] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for keyword in node.keywords:
                if (
                    keyword.arg in FONT_KEYWORDS
                    and is_numeric_literal(keyword.value)
                ):
                    lines.append(keyword.value.lineno)
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if (
                    isinstance(key, ast.Constant)
                    and key.value in FONT_KEYWORDS
                    and is_numeric_literal(value)
                ):
                    lines.append(value.lineno)
    return sorted(set(lines))


def format_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    widths = [
        max(len(str(row[index])) for row in [headers, *rows])
        for index in range(len(headers))
    ]

    def format_row(row: Sequence[str]) -> str:
        return "  ".join(
            str(value).ljust(widths[index])
            for index, value in enumerate(row)
        )

    separator = ["-" * width for width in widths]
    return "\n".join([
        format_row(headers),
        format_row(separator),
        *(format_row(row) for row in rows),
    ])


def main() -> None:
    rows: List[List[str]] = []
    offenders: List[str] = []
    for script_name in PLOT_SCRIPTS:
        path = PLOT_ROOT / script_name
        lines = local_font_literals(path)
        status = "PASS" if not lines else "FAIL"
        rows.append([script_name, "-" if not lines else ",".join(map(str, lines)), status])
        offenders.extend(f"{script_name}:{line}" for line in lines)

    print("[validate_plot_styles] shared typography validation")
    print(format_table(["Script", "Local font literals", "Status"], rows))
    if offenders:
        raise AssertionError(
            "plot scripts must use plot_config typography: " + ", ".join(offenders)
        )


if __name__ == "__main__":
    main()
