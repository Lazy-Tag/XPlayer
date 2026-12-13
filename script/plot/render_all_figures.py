#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
"""Clear old PNG/PDF outputs, then render figures from the experiment results."""

from __future__ import annotations

import argparse
import csv
import shlex
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import List, Sequence, Tuple

from PIL import Image, ImageChops
from tqdm import tqdm

try:
    from plot_config import (
        AXES_LINEWIDTH,
        AXIS_LABEL_FONTSIZE,
        BASE_FONT_SIZE,
        CDF_LEGEND_FONTSIZE,
        DENSE_XTICK_FONTSIZE,
        FIGURE_SIZES,
        FIXED_LAYOUT_MARGINS_INCHES,
        FONT_SANS_SERIF,
        GRID_ALPHA,
        GRID_COLOR,
        GRID_LINEWIDTH,
        LEGEND_FONTSIZE,
        PNG_DPI,
        BETTER_REFERENCE_FIGURE_HEIGHT,
        BETTER_TEXT_FONTSIZE,
        SCATTER_CAPSIZE,
        SCATTER_ERRORBAR_WIDTH,
        SCATTER_MARKER_EDGE_WIDTH,
        SCATTER_MARKER_SIZE,
        TITLE_FONTSIZE,
        WIDE_BAR_LEGEND_FONTSIZE,
        XTICK_FONTSIZE,
        YTICK_FONTSIZE,
    )
except ImportError:
    from .plot_config import (
        AXES_LINEWIDTH,
        AXIS_LABEL_FONTSIZE,
        BASE_FONT_SIZE,
        CDF_LEGEND_FONTSIZE,
        DENSE_XTICK_FONTSIZE,
        FIGURE_SIZES,
        FIXED_LAYOUT_MARGINS_INCHES,
        FONT_SANS_SERIF,
        GRID_ALPHA,
        GRID_COLOR,
        GRID_LINEWIDTH,
        LEGEND_FONTSIZE,
        PNG_DPI,
        BETTER_REFERENCE_FIGURE_HEIGHT,
        BETTER_TEXT_FONTSIZE,
        SCATTER_CAPSIZE,
        SCATTER_ERRORBAR_WIDTH,
        SCATTER_MARKER_EDGE_WIDTH,
        SCATTER_MARKER_SIZE,
        TITLE_FONTSIZE,
        WIDE_BAR_LEGEND_FONTSIZE,
        XTICK_FONTSIZE,
        YTICK_FONTSIZE,
    )


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RESULT_ROOT = REPO_ROOT / "result"
EVALUATION_ROOT = DEFAULT_RESULT_ROOT / "fig_evaluation"
SUPPLEMENTARY_ROOT = EVALUATION_ROOT / "supplementary_experiments"
PLOT_ROOT = REPO_ROOT / "script" / "plot"
MIN_CONTENT_PADDING_PX = 4
FIGURE_SUFFIXES = {".png", ".pdf"}
LEGACY_OUTPUT_STEMS = {
    "resource_usage": (
        "resource_usage", "resource_usage_cpu", "resource_usage_memory",
        "cpu_useage", "memory_useage",
    ),
}

FIGURE_TYPE_FIGURES = {
    "scatter": "RW/Cold/SP/SameABR/UI",
    "wide_scatter": "Overall",
    "narrow_bar": "Ablation/CPU",
    "wide_bar": "Overall-BD",
    "rw_wide_bar": "RW-BD",
    "line": "CCA/Chunk/Loss",
    "parameter": "Horizon/Lambda/K/Interval",
    "cdf": "ACK/Delay/RW-QoE/OWD/Motivation",
    "box": "ACK",
    "table": "RW-BW",
}

TASK_FIGURE_TYPES = {
    "ablation": ("narrow_bar",),
    "ack_owd": ("box", "cdf"),
    "assembling_delay": ("cdf",),
    "preload_switch_mismatch": ("cdf",),
    "overall_performance": ("wide_scatter",),
    "overall_breakdown": ("wide_bar",),
    "real_world_scatter": ("scatter", "scatter"),
    "real_world_bandwidth_distribution": ("table",),
    "real_world_breakdown": ("rw_wide_bar", "cdf"),
    "cca_performance": ("line", "line"),
    "chunk_duration_performance": ("line", "line"),
    "loss_rate_performance": ("line", "line"),
    "owd_measurement": ("cdf",),
    "cold_start_performance": ("scatter",),
    "resource_usage": ("narrow_bar", "narrow_bar"),
    "single_path_performance": ("scatter",),
    "horizon": ("parameter",),
    "lambda": ("parameter",),
    "smdp_k": ("parameter",),
    "interval": ("parameter",),
    "same_abr": ("scatter", "scatter"),
    "user_interaction": ("scatter",),
}


@dataclass(frozen=True)
class FigureTask:
    name: str
    script: str
    arguments: Tuple[str, ...]
    outputs: Tuple[str, ...]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--result-root",
        type=Path,
        default=DEFAULT_RESULT_ROOT,
        help=f"input root; default: {DEFAULT_RESULT_ROOT}",
    )
    parser.add_argument(
        "--only",
        default="",
        help="comma-separated task names; empty renders every figure",
    )
    parser.add_argument(
        "--show-ms-as",
        action="store_true",
        help="Include MS+AS in the ablation plot and its summaries (default: hidden).",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="list task names without rendering",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="preview cleanup and render commands without deleting files, running commands, or creating directories",
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=1,
        help="number of figure tasks to render concurrently; default: 1",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="show child-script summaries; default rendering is quiet",
    )
    parser.add_argument(
        "--show-config",
        "--print-config",
        dest="show_config",
        action="store_true",
        help="print shared canvas and style settings without rendering",
    )
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    return args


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


def print_shared_config() -> None:
    figure_rows = []
    for figure_type, (width, height) in FIGURE_SIZES.items():
        margins = FIXED_LAYOUT_MARGINS_INCHES[figure_type]
        if figure_type in {"wide_bar", "rw_wide_bar"}:
            legend_fontsize = WIDE_BAR_LEGEND_FONTSIZE
        elif figure_type == "cdf":
            legend_fontsize = CDF_LEGEND_FONTSIZE
        else:
            legend_fontsize = LEGEND_FONTSIZE
        figure_rows.append([
            figure_type,
            f"{width:.1f} × {height:.1f}",
            str(AXIS_LABEL_FONTSIZE),
            f"{XTICK_FONTSIZE}/{YTICK_FONTSIZE}",
            str(legend_fontsize),
            str(PNG_DPI),
            "/".join(f"{margin:g}" for margin in margins),
            FIGURE_TYPE_FIGURES.get(figure_type, "-"),
        ])

    common_rows = [
        ["Font", FONT_SANS_SERIF[0]],
        ["Base/Title font", f"{BASE_FONT_SIZE}/{TITLE_FONTSIZE} pt"],
        ["Dense x tick", f"{DENSE_XTICK_FONTSIZE} pt"],
        ["Axes linewidth", f"{AXES_LINEWIDTH:g} pt"],
        [
            "Grid",
            f"{GRID_COLOR}, {GRID_LINEWIDTH:g} pt, alpha={GRID_ALPHA:g}",
        ],
        [
            "Scatter marker",
            f"size={SCATTER_MARKER_SIZE:g}, edge={SCATTER_MARKER_EDGE_WIDTH:g}",
        ],
        [
            "Scatter errorbar",
            f"width={SCATTER_ERRORBAR_WIDTH:g}, cap={SCATTER_CAPSIZE:g}",
        ],
        [
            "Better reference",
            (
                f"height={BETTER_REFERENCE_FIGURE_HEIGHT:g} in, "
                f"font={BETTER_TEXT_FONTSIZE:g} pt; scale by canvas height"
            ),
        ],
    ]

    print("[render_all_figures] figure-type configuration")
    print(format_table(
        [
            "Figure Type",
            "Canvas (inch)",
            "Axis Font",
            "Tick X/Y",
            "Legend",
            "PNG DPI",
            "Margins L/R/B/T (in)",
            "Figures",
        ],
        figure_rows,
    ))
    print("\n[render_all_figures] shared configuration")
    print(format_table(["Setting", "Value"], common_rows))


def paired_outputs(base: Path) -> Tuple[str, str]:
    return str(base.with_suffix(".png")), str(base.with_suffix(".pdf"))


def first_repeat_args(table: Path) -> Tuple[str, ...]:
    """Single-run tables have no repeat column. Keep the paper selection for archived tables."""
    if table.is_file():
        with table.open(encoding="utf-8-sig", newline="") as source:
            if "repeat" in next(csv.reader(source), ()):
                return ("--repeat", "1")
    return ()


def build_tasks(result_root: Path, *, show_ms_as: bool = False) -> List[FigureTask]:
    evaluation = EVALUATION_ROOT
    supplementary = SUPPLEMENTARY_ROOT
    sensitivity = result_root / "sensitivity_analyze"
    sensitivity_figures = evaluation / "sensitiviti_analyze"

    ablation = result_root / "ablation_study"
    transport_args = first_repeat_args(ablation / "transport.csv")
    preload_switch_replay = (
        result_root / "motivation" / "preload_switch_replay.csv"
    )
    overall = result_root / "overall_performance"
    real_world = result_root / "real_world" / "result.csv"

    ablation_out = evaluation / "ablation_study" / "ablation"
    ack_owd_out = evaluation / "ablation_study" / "ack_owd"
    ack_owd_cdf_out = evaluation / "ablation_study" / "ack_owd_cdf"
    delay_out = evaluation / "ablation_study" / "delay"
    preload_switch_mismatch_out = (
        evaluation / "motivation" / "preload_switch_mismatch"
    )
    overall_out = evaluation / "overall_performance" / "overall_performance"
    overall_breakdown_out = (
        evaluation / "overall_performance" / "performance_breakdown"
    )
    real_world_scatter_out = evaluation / "real_world" / "bitrate_rebuffer"
    real_world_bandwidth_out = (
        evaluation / "real_world" / "bandwidth_distribution"
    )
    real_world_breakdown_out = evaluation / "real_world" / "performance_breakdown"
    real_world_cdf_out = evaluation / "real_world" / "qoe_cdf"

    cca_out = sensitivity_figures / "cca_performance"
    chunk_duration_out = sensitivity_figures / "chunk_duration_performance"
    loss_rate_out = sensitivity_figures / "loss_rate_performance"
    cold_start_out = sensitivity_figures / "cold_start_performance"
    cpu_out = sensitivity_figures / "cpu_usage"
    memory_out = sensitivity_figures / "memory_usage"
    owd_measurement_out = sensitivity_figures / "owd_measurement"
    single_path_out = sensitivity_figures / "single_path_performance"

    same_qoe_out = supplementary / "same_abr_qoe_waste"
    same_bitrate_out = supplementary / "same_abr_bitrate_rebuffer"
    interaction_out = supplementary / "user_interaction_performance"
    horizon_out = supplementary / "result_horizon"
    lambda_out = supplementary / "result_lambda"
    smdp_k_out = supplementary / "result_smdp_k"
    interval_out = supplementary / "result_interval"

    chunk_duration_input = sensitivity / "chunk_duration"
    legacy_chunk_duration_input = sensitivity / "chunk_size"
    if (
        not chunk_duration_input.is_dir()
        and legacy_chunk_duration_input.is_dir()
    ):
        chunk_duration_input = legacy_chunk_duration_input

    return [
        FigureTask(
            "ablation",
            "ablation.py",
            (str(ablation), "--baseline-input", str(overall),
             *first_repeat_args(ablation / "qoe.csv"),
             "-o", str(ablation_out), *(["--show-ms-as"] if show_ms_as else [])),
            paired_outputs(ablation_out),
        ),
        FigureTask(
            "ack_owd",
            "ack_owd.py",
            (
                str(ablation),
                *transport_args,
                "-o",
                str(ack_owd_out),
                "--cdf-out",
                str(ack_owd_cdf_out),
            ),
            (
                *paired_outputs(ack_owd_out),
                *paired_outputs(ack_owd_cdf_out),
            ),
        ),
        FigureTask(
            "assembling_delay",
            "assembling_delay.py",
            (
                str(ablation),
                *transport_args,
                "--test-names",
                "MS,MS+DS",
                "--cdf-out",
                str(delay_out),
            ),
            paired_outputs(delay_out),
        ),
        FigureTask(
            "preload_switch_mismatch",
            "preload_switch_mismatch.py",
            (
                str(preload_switch_replay),
                "--out",
                str(preload_switch_mismatch_out),
            ),
            paired_outputs(preload_switch_mismatch_out),
        ),
        FigureTask(
            "overall_performance",
            "overall_performance.py",
            (str(overall), "--out", str(overall_out), "--dpi", "600"),
            paired_outputs(overall_out),
        ),
        FigureTask(
            "overall_breakdown",
            "overall_performance.py",
            (
                str(overall),
                "--performance-breakdown",
                "--groups",
                "Dashlet-XLINK,DeLoad-XLINK,Gamora-XLINK,Amphi",
                "--out",
                str(overall_breakdown_out),
                "--dpi",
                "600",
            ),
            paired_outputs(overall_breakdown_out),
        ),
        FigureTask(
            "real_world_scatter",
            "real_world_bitrate_rebuffer.py",
            (str(real_world), "-o", str(real_world_scatter_out), "--dpi", "600"),
            (
                *paired_outputs(real_world_scatter_out.with_name("bitrate_rebuffer_normal")),
                *paired_outputs(real_world_scatter_out.with_name("bitrate_rebuffer_weak")),
            ),
        ),
        FigureTask(
            "real_world_bandwidth_distribution",
            "real_world_bandwidth_distribution.py",
            (str(real_world), "-o", str(real_world_bandwidth_out)),
            paired_outputs(real_world_bandwidth_out),
        ),
        FigureTask(
            "real_world_breakdown",
            "real_world_qoe_breakdown.py",
            (
                str(real_world),
                "-o",
                str(real_world_breakdown_out),
                "--qoe-cdf-out",
                str(real_world_cdf_out),
            ),
            (
                *paired_outputs(real_world_breakdown_out),
                *paired_outputs(real_world_cdf_out),
            ),
        ),
        FigureTask(
            "cca_performance",
            "cca_performance.py",
            (str(sensitivity / "ccas"), "--out", str(cca_out), "--dpi", "600"),
            (
                *paired_outputs(cca_out.with_name("cca_performance_qoe")),
                *paired_outputs(cca_out.with_name("cca_performance_waste")),
            ),
        ),
        FigureTask(
            "chunk_duration_performance",
            "chunk_duration_performance.py",
            (
                str(chunk_duration_input),
                "--out",
                str(chunk_duration_out),
                "--dpi",
                "600",
            ),
            (
                *paired_outputs(
                    chunk_duration_out.with_name(
                        "chunk_duration_performance_qoe"
                    )
                ),
                *paired_outputs(
                    chunk_duration_out.with_name(
                        "chunk_duration_performance_waste"
                    )
                ),
            ),
        ),
        FigureTask(
            "loss_rate_performance",
            "loss_rate_performance.py",
            (
                str(sensitivity / "loss_rate"),
                "--out",
                str(loss_rate_out),
            ),
            (
                *paired_outputs(
                    loss_rate_out.with_name("loss_rate_performance_qoe")
                ),
                *paired_outputs(
                    loss_rate_out.with_name("loss_rate_performance_waste")
                ),
            ),
        ),
        FigureTask(
            "owd_measurement",
            "owd_measurement.py",
            (
                str(sensitivity / "owd_measurement"),
                "--out",
                str(owd_measurement_out),
            ),
            paired_outputs(
                owd_measurement_out.with_name("owd_measurement_cdf")
            ),
        ),
        FigureTask(
            "cold_start_performance",
            "cold_start_performance.py",
            (str(result_root), "--out", str(cold_start_out), "--dpi", "600"),
            paired_outputs(cold_start_out),
        ),
        FigureTask(
            "resource_usage",
            "resource_usage.py",
            (
                str(sensitivity / "resource_usage"),
                "--metric",
                "resources",
                "--cpu-output",
                str(cpu_out),
                "--memory-output",
                str(memory_out),
                "--dpi",
                "600",
            ),
            paired_outputs(cpu_out) + paired_outputs(memory_out),
        ),
        FigureTask(
            "single_path_performance",
            "single_path_performance.py",
            (
                str(sensitivity / "single_path"),
                "--out",
                str(single_path_out),
                "--legend-inside",
                "--dpi",
                "600",
            ),
            paired_outputs(single_path_out),
        ),
        FigureTask(
            "horizon",
            "param_setting_horizon.py",
            (str(sensitivity / "smdp_horizon"), "-o", str(horizon_out), "--dpi", "600"),
            paired_outputs(horizon_out),
        ),
        FigureTask(
            "lambda",
            "param_setting_lambda.py",
            (str(sensitivity / "lambda"), "-o", str(lambda_out), "--dpi", "600"),
            paired_outputs(lambda_out),
        ),
        FigureTask(
            "smdp_k",
            "param_setting_smdp_k.py",
            (str(sensitivity / "smdp_k"), "-o", str(smdp_k_out), "--dpi", "600"),
            paired_outputs(smdp_k_out),
        ),
        FigureTask(
            "interval",
            "param_setting_interval.py",
            (str(sensitivity / "interval"), "-o", str(interval_out), "--dpi", "600"),
            paired_outputs(interval_out),
        ),
        FigureTask(
            "same_abr",
            "same_abr_performance.py",
            (
                str(result_root),
                "--qoe-waste-out",
                str(same_qoe_out),
                "--bitrate-rebuffer-out",
                str(same_bitrate_out),
                "--dpi",
                "600",
            ),
            (*paired_outputs(same_qoe_out), *paired_outputs(same_bitrate_out)),
        ),
        FigureTask(
            "user_interaction",
            "user_interaction_performance.py",
            (str(result_root), "--out", str(interaction_out), "--dpi", "600"),
            paired_outputs(interaction_out),
        ),
    ]


def script_command(script: str, arguments: Sequence[str] = ()) -> List[str]:
    return [str(PLOT_ROOT / script), *arguments]


def task_command(task: FigureTask) -> List[str]:
    return script_command(task.script, (*task.arguments, "--quiet"))


def old_figure_paths(tasks: Sequence[FigureTask], *, all_figures: bool) -> List[Path]:
    """Limit cleanup to generated images, never result tables or linked directories."""
    root = EVALUATION_ROOT.absolute()
    if root.name != "fig_evaluation" or root.is_symlink():
        raise ValueError(f"unsafe figure cleanup root: {root}")
    resolved_root = root.resolve()
    candidates = set(root.rglob("*")) if all_figures else set()
    if not all_figures:
        for task in tasks:
            outputs = [Path(output).absolute() for output in task.outputs]
            candidates.update(outputs)
            for parent in {output.parent for output in outputs}:
                for stem in LEGACY_OUTPUT_STEMS.get(task.name, ()):
                    candidates.update(parent / (stem + suffix) for suffix in FIGURE_SUFFIXES)
    figures = []
    for path in sorted(candidates):
        if path.suffix.lower() not in FIGURE_SUFFIXES:
            continue
        # Unlink a file symlink itself, but never traverse a directory symlink.
        try:
            relative_parent = path.parent.relative_to(root)
            path.parent.resolve().relative_to(resolved_root)
        except ValueError as exc:
            raise ValueError(f"figure cleanup path outside {root}: {path}") from exc
        parent = root
        for part in relative_parent.parts:
            parent = parent / part
            if parent.is_symlink():
                raise ValueError(f"figure cleanup refuses linked directory: {parent}")
        if path.is_file() or path.is_symlink():
            figures.append(path)
    return figures


def cleanup_old_figures(paths: Sequence[Path], *, dry_run: bool) -> None:
    if dry_run:
        print(f"# Cleanup: would remove {len(paths)} old PNG/PDF files")
        for path in paths:
            print(f"# Remove: {shlex.quote(str(path))}")
        return
    for path in paths:
        path.unlink()
    if paths:
        print(f"[render_all_figures] removed {len(paths)} old PNG/PDF files", flush=True)


def print_dry_run(tasks: Sequence[FigureTask], jobs: int) -> None:
    print(f"# Working directory: {shlex.quote(str(REPO_ROOT))}")
    if jobs > 1:
        print(f"# Figure tasks: up to {jobs} concurrent processes; listed in submission order")
    for task in tasks:
        print(f"# {task.name}")
        print(shlex.join(task_command(task)))


def run_task(task: FigureTask, verbose: bool) -> None:
    command = task_command(task)
    if verbose:
        print(f"[render_all_figures] START {task.name}", flush=True)
    subprocess.run(
        command,
        cwd=REPO_ROOT,
        check=True,
        stdout=None if verbose else subprocess.DEVNULL,
    )
    missing = [output for output in task.outputs if not Path(output).is_file()]
    if missing:
        raise FileNotFoundError(
            f"{task.name} did not generate: {', '.join(missing)}"
        )
    validate_png_canvas(task)
    if verbose:
        print(
            f"[render_all_figures] DONE  {task.name} ({len(task.outputs)} files)",
            flush=True,
        )


def validate_png_canvas(task: FigureTask) -> None:
    """Require rendered PNGs to retain their configured fixed canvas."""

    png_paths = [Path(output) for output in task.outputs if output.endswith(".png")]
    figure_types = TASK_FIGURE_TYPES[task.name]
    if len(png_paths) != len(figure_types):
        raise ValueError(
            f"{task.name}: {len(png_paths)} PNGs but "
            f"{len(figure_types)} configured figure types"
        )

    png_signature = b"\x89PNG\r\n\x1a\n"
    for png_path, figure_type in zip(png_paths, figure_types):
        header = png_path.read_bytes()[:24]
        if len(header) < 24 or header[:8] != png_signature:
            raise ValueError(f"invalid PNG output: {png_path}")
        actual = (
            int.from_bytes(header[16:20], "big"),
            int.from_bytes(header[20:24], "big"),
        )
        width, height = FIGURE_SIZES[figure_type]
        expected = (round(width * PNG_DPI), round(height * PNG_DPI))
        if actual != expected:
            raise ValueError(
                f"{task.name}: {png_path.name} is {actual[0]}x{actual[1]}, "
                f"expected {expected[0]}x{expected[1]} for {figure_type}"
            )

        with Image.open(png_path) as image:
            rgb_image = image.convert("RGB")
        content_bounds = ImageChops.difference(
            rgb_image,
            Image.new("RGB", rgb_image.size, "white"),
        ).getbbox()
        if content_bounds is None:
            raise ValueError(f"empty PNG output: {png_path}")
        left, top, right, bottom = content_bounds
        content_padding = (
            left,
            rgb_image.height - bottom,
            rgb_image.width - right,
            top,
        )
        if min(content_padding) < MIN_CONTENT_PADDING_PX:
            raise ValueError(
                f"{task.name}: {png_path.name} content touches the canvas "
                f"(L/B/R/T={content_padding}); text may be clipped"
            )


def main() -> None:
    args = parse_args()
    if args.show_config:
        print_shared_config()
        return
    result_root = args.result_root.resolve()
    tasks = build_tasks(result_root, show_ms_as=args.show_ms_as)
    if args.list:
        for task in tasks:
            print(task.name)
        return

    selected = {item.strip() for item in args.only.split(",") if item.strip()}
    known = {task.name for task in tasks}
    unknown = sorted(selected - known)
    if unknown:
        raise ValueError(f"unknown --only tasks: {', '.join(unknown)}")
    if selected:
        tasks = [task for task in tasks if task.name in selected]

    old_figures = old_figure_paths(tasks, all_figures=not selected)
    if args.dry_run:
        cleanup_old_figures(old_figures, dry_run=True)
        print_dry_run(tasks, args.jobs)
        return

    cleanup_old_figures(old_figures, dry_run=False)
    for root in (EVALUATION_ROOT, SUPPLEMENTARY_ROOT):
        root.mkdir(parents=True, exist_ok=True)

    progress = None if args.verbose else tqdm(
        total=len(tasks),
        desc="render",
        unit="task",
        dynamic_ncols=True,
    )
    try:
        if args.jobs == 1:
            for task in tasks:
                if progress:
                    progress.set_postfix_str(task.name)
                run_task(task, args.verbose)
                if progress:
                    progress.update(1)
        else:
            with ThreadPoolExecutor(max_workers=args.jobs) as executor:
                pending = {
                    executor.submit(run_task, task, args.verbose): task
                    for task in tasks
                }
                for future in as_completed(pending):
                    task = pending[future]
                    if progress:
                        progress.set_postfix_str(task.name)
                    future.result()
                    if progress:
                        progress.update(1)
    finally:
        if progress:
            progress.close()
    if args.verbose:
        print(
            f"[render_all_figures] rendered {len(tasks)} tasks from {result_root}",
            flush=True,
        )


if __name__ == "__main__":
    main()
