#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
"""Plot the CPU/QoE tradeoff of allocation intervals, without CI error bars.

Read run_test.py split results or merged CSVs. Pool all repeats, first averaging
within each (input, group, interval), then weighting those points equally.
Score uses the same row-level QoE/waste formula as param_setting_lambda.py.
The default scatter reads qoe.csv + others.csv from --resource-usage runs.
Use --plot interval for the original equally spaced QoE/Score curve.

Example:
    python3 script/plot/param_setting_interval.py result/stats_* \
        --test-name Amphi -o /tmp/interval_cpu_qoe
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib.ticker as mticker
from matplotlib.transforms import Bbox
from matplotlib.text import Text

try:
    import param_setting_lambda as parameter
    import plot_config as style
except ImportError:
    from . import param_setting_lambda as parameter
    from . import plot_config as style


INTERVAL_COLUMN = "smdp_run_interval_ms"
DEFAULT_INTERVAL_MS = 100


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", help="stats directories, merged CSVs, or globs")
    parser.add_argument("--test-name", default="Amphi",
                        help="method to plot (default: Amphi; 'all' pools methods)")
    parser.add_argument("--scene-col", default="group",
                        help="equal-weight group column (default: group)")
    parser.add_argument("--max-group", type=int, default=None)
    parser.add_argument("--plot", choices=("cpu-qoe", "interval"), default="cpu-qoe")
    parser.add_argument("--cpu-scope", choices=("client", "total"), default="client",
                        help="CPU accounting scope for scatter (default: player process)")
    parser.add_argument("--metric", choices=("qoe", "score"), default="qoe")
    parser.add_argument("--norm-qoe", choices=("none", "max", "p99", "p95"), default="none")
    parser.add_argument("--norm-score", choices=("none", "max", "p99", "p95"), default="none")
    parser.add_argument("--with-ci", action="store_true", help="draw 95%% CI error bars")
    parser.add_argument("--ylim", default=None, help="optional Y limits as MIN,MAX")
    parser.add_argument("--dpi", type=int, default=600)
    parser.add_argument("-o", "--out", default=str(
        (Path(__file__).resolve().parents[2] / "result") / "result_interval"))
    parser.add_argument("--quiet", action="store_true")
    parser.set_defaults(icol=INTERVAL_COLUMN, qcol=None, wcol=None, per_video_score=False)
    args = parser.parse_args()
    if args.dpi <= 0:
        parser.error("--dpi must be positive")
    if args.plot == "cpu-qoe" and (args.with_ci or args.metric != "qoe"
                                   or args.norm_qoe != "none" or args.norm_score != "none"):
        parser.error("CPU/QoE scatter uses raw QoE without CI lines; curve options require --plot interval")
    return args


def load_cpu_summary(args):
    frames = []
    seen = set()
    cpu_column = f"{args.cpu_scope}_cpu_usage_pct"
    for path in parameter.expand_inputs(args.inputs):
        root = path if path.is_dir() else path.parent
        split = path.is_dir() or path.name in ("qoe.csv", "others.csv")
        source = str((root if split else path).resolve())
        if source in seen:
            continue
        seen.add(source)
        if split:
            qoe = parameter.read_csv_table(root / "qoe.csv", "qoe")
            resources = parameter.read_csv_table(root / "others.csv", "others")
            keys = [key for key in parameter.RESULT_KEY_COLUMNS
                    if key in qoe.columns and key in resources.columns]
            if INTERVAL_COLUMN not in keys:
                raise ValueError(f"{root}: both tables must contain {INTERVAL_COLUMN}")
            # Match each resource observation to exactly the same QoE run.
            columns = [column for column in resources
                       if column in keys or column not in qoe]
            data = qoe.merge(resources[columns], on=keys, how="outer",
                             validate="one_to_one", indicator=True)
            if not data["_merge"].eq("both").all():
                raise ValueError(f"{root}: qoe.csv and others.csv contain unmatched runs")
            data = data.drop(columns="_merge")
        else:
            data = parameter.normalize_columns(pd.read_csv(path))
        if cpu_column not in data:
            raise ValueError(f"{path}: missing {cpu_column}; rerun with --resource-usage")
        data[parameter.INPUT_SOURCE_COLUMN] = source
        frames.append(data)
    if not frames:
        raise ValueError("no input data loaded")
    data = parameter.filter_max_group(pd.concat(frames, ignore_index=True), args.max_group)
    if args.test_name.lower() != "all":
        data = data.loc[data["test_name"].eq(args.test_name)].copy()
    qcol = parameter.pick_column(data, None, ("qoe", "avg_qoe"), "QoE")
    for column in (INTERVAL_COLUMN, qcol, cpu_column):
        data[column] = pd.to_numeric(data[column], errors="coerce")
    if data.empty:
        raise ValueError("no matching runs")
    valid = (np.isfinite(data[[INTERVAL_COLUMN, qcol, cpu_column]]).all(axis=1)
             & data[INTERVAL_COLUMN].gt(0) & data[cpu_column].ge(0)
             & data[args.scene_col].notna())
    if not valid.all():
        raise ValueError("CPU/QoE runs must have a group, positive interval, finite QoE and nonnegative CPU usage")
    data["plot_group"] = data[args.scene_col].astype(str)
    grouped = data.groupby([parameter.INPUT_SOURCE_COLUMN, "plot_group", INTERVAL_COLUMN],
                           as_index=False).agg(
        qoe=(qcol, "mean"), cpu=(cpu_column, "mean"), n_runs=(qcol, "count"))
    rows = []
    for interval, points in grouped.groupby(INTERVAL_COLUMN, sort=True):
        qoe, qoe_ci, n = parameter.mean_ci95(points["qoe"])
        cpu, cpu_ci, _ = parameter.mean_ci95(points["cpu"])
        rows.append({INTERVAL_COLUMN: interval, "qoe_mean": qoe, "qoe_ci95": qoe_ci,
                     "cpu_mean": cpu, "cpu_ci95": cpu_ci, "n_group": n,
                     "n_runs": int(points["n_runs"].sum())})
    return data, grouped, pd.DataFrame(rows)


def plot_cpu_qoe(summary, args):
    fig, axis = parameter.plt.subplots(figsize=style.FIGURE_SIZES["parameter"], dpi=args.dpi)
    try:
        for row in summary.itertuples(index=False):
            interval = getattr(row, INTERVAL_COLUMN)
            default = interval == DEFAULT_INTERVAL_MS
            axis.plot(row.cpu_mean, row.qoe_mean, linestyle="none",
                      marker="*" if default else "o",
                      color=parameter.STAR if default else parameter.COLOR,
                      markersize=(np.sqrt(style.PARAMETER_STAR_SIZE) if default
                                  else style.PARAMETER_MARKER_SIZE),
                      zorder=4 if default else 3)
        axis.set_xlabel("CPU Usage (%)", fontsize=style.AXIS_LABEL_FONTSIZE, labelpad=8)
        axis.set_ylabel("QoE", fontsize=style.AXIS_LABEL_FONTSIZE, labelpad=8)
        axis.tick_params(axis="both", labelsize=style.XTICK_FONTSIZE, width=1.5, length=6)
        axis.xaxis.set_major_locator(mticker.MaxNLocator(5))
        axis.yaxis.set_major_locator(mticker.MaxNLocator(5))
        axis.grid(axis="y", linestyle="--", linewidth=1.5, alpha=.55)
        axis.margins(x=.15, y=.15)
        ylim = parameter.parse_ylim(args.ylim)
        if ylim is not None:
            axis.set_ylim(*ylim)
        style.apply_fixed_layout(fig, "parameter")
        annotate_intervals(fig, axis, summary)
        style.add_named_better_arrow(axis, "param_setting_interval")
        png, pdf = parameter.output_paths(args.out)
        fig.savefig(png, dpi=args.dpi)
        fig.savefig(pdf)
        return png, pdf
    finally:
        parameter.plt.close(fig)


def annotate_intervals(fig, axis, summary):
    """Choose a joint layout with no text/marker collisions, in display units."""
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    bounds = axis.get_window_extent(renderer)
    pixels_per_pt = fig.dpi / 72
    padding = .5 * pixels_per_pt
    rows = list(summary.itertuples(index=False))
    marker_boxes = []
    for row in rows:
        x, y = axis.transData.transform((row.cpu_mean, row.qoe_mean))
        size = (np.sqrt(style.PARAMETER_STAR_SIZE)
                if getattr(row, INTERVAL_COLUMN) == DEFAULT_INTERVAL_MS
                else style.PARAMETER_MARKER_SIZE)
        radius = size / 2 * pixels_per_pt + padding
        marker_boxes.append(Bbox.from_extents(x-radius, y-radius, x+radius, y+radius))

    labels, choices = [], []
    directions = ((0, 1, "center", "bottom"), (1, 0, "left", "center"),
                  (-1, 0, "right", "center"), (0, -1, "center", "top"),
                  (1, 1, "left", "bottom"), (-1, 1, "right", "bottom"),
                  (1, -1, "left", "top"), (-1, -1, "right", "top"))
    for row in rows:
        interval = getattr(row, INTERVAL_COLUMN)
        color = parameter.STAR if interval == DEFAULT_INTERVAL_MS else "black"
        label = axis.annotate(f"{interval:g} ms", (row.cpu_mean, row.qoe_mean),
                              textcoords="offset points", xytext=(0, 12),
                              fontsize=style.BASE_FONT_SIZE,
                              color=color,
                              zorder=5)
        labels.append(label)
        candidates = []
        # Prefer a small gap from the marker and only move farther to avoid text.
        for distance in (7.5, 8, 9, 10, 12.5, 14, 18, 22, 26):
            for dx, dy, ha, va in directions:
                position = (dx * distance, dy * distance)
                if np.hypot(*position) > 26:
                    continue
                label.set_position(position)
                label.set_ha(ha)
                label.set_va(va)
                label.update_positions(renderer)
                box = Text.get_window_extent(label, renderer).padded(padding)
                if (box.x0 < bounds.x0 or box.x1 > bounds.x1
                        or box.y0 < bounds.y0 or box.y1 > bounds.y1
                        or any(box.overlaps(other) for other in marker_boxes)):
                    continue
                candidates.append((position, ha, va, box))
        choices.append(candidates)

    # Place the most constrained label first and backtrack instead of accepting
    # the least-bad overlap. Seven interval labels need only a small search.
    selected = {}
    remaining_budget = 20000

    def place(remaining, max_offset):
        nonlocal remaining_budget
        if not remaining:
            return True
        remaining_budget -= 1
        if remaining_budget < 0:
            return False
        available = {i: [c for c in choices[i]
                         if np.hypot(*c[0]) <= max_offset
                         and all(not c[3].overlaps(other[3]) for other in selected.values())]
                     for i in remaining}
        index = min(remaining, key=lambda i: len(available[i]))
        for candidate in available[index]:
            selected[index] = candidate
            if place([i for i in remaining if i != index], max_offset):
                return True
            del selected[index]
        return False

    # Minimize the largest displacement to keep labels close to their points.
    for max_offset in (7.5, 8, 9, 10, 12.5, 14, 18, 22, 26):
        remaining_budget = 20000
        if place(list(range(len(labels))), max_offset):
            break
    else:
        raise ValueError("interval labels cannot fit without overlap; plot fewer interval values")
    for index, label in enumerate(labels):
        position, ha, va, _ = selected[index]
        label.set_position(position)
        label.set_ha(ha)
        label.set_va(va)
    return labels


def print_cpu_summary(args, data, grouped, summary):
    print(f"test_name: {args.test_name}; CPU: {args.cpu_scope}; repeats: all; "
          f"rows: {len(data)}; points: {len(grouped)}; 100% CPU = one core")
    rows = [[parameter.fmt_value(getattr(row, INTERVAL_COLUMN)), str(int(row.n_runs)),
             str(int(row.n_group)), parameter.fmt_mean_ci(row.cpu_mean, row.cpu_ci95, 3),
             parameter.fmt_mean_ci(row.qoe_mean, row.qoe_ci95, 3)]
            for row in summary.itertuples(index=False)]
    parameter.print_table(["Interval (ms)", "n_run", "n_point",
                           "CPU % (mean ± 95%CI)", "QoE (mean ± 95%CI)"], rows)


def load_summary(args):
    data, _qcol, _wcol, _ack_col = parameter.build_score_dataframe(args)
    intervals = data["K_val"].to_numpy(dtype=float)
    if not np.all(np.isfinite(intervals) & (intervals > 0)):
        raise ValueError("smdp_run_interval_ms must contain finite positive intervals")
    grouped, summary = parameter.aggregate_for_plot(data)
    return data, grouped, summary.rename(columns={"K_val": INTERVAL_COLUMN})


def plot(summary, args):
    intervals = summary[INTERVAL_COLUMN].to_numpy(dtype=float)
    x = np.arange(len(intervals), dtype=float)
    y = summary[f"{args.metric}_mean"].to_numpy(dtype=float)
    ci = summary[f"{args.metric}_ci95"].to_numpy(dtype=float)
    fig, axis = parameter.plt.subplots(figsize=parameter.FIGURE_SIZES["parameter"])
    try:
        axis.plot(x, y, color=parameter.COLOR,
                  linewidth=parameter.PARAMETER_LINEWIDTH, marker="o",
                  markersize=parameter.PARAMETER_MARKER_SIZE, zorder=3)
        if args.with_ci:
            axis.errorbar(x, y, yerr=ci, fmt="none", ecolor="black",
                          elinewidth=3, capsize=6, capthick=3, zorder=2)
        default = np.flatnonzero(np.isclose(intervals, DEFAULT_INTERVAL_MS, rtol=0, atol=1e-6))
        if default.size:
            index = default[0]
            axis.scatter([x[index]], [y[index]], marker="*", color=parameter.STAR,
                         s=parameter.PARAMETER_STAR_SIZE, zorder=5)
            axis.text(.05, .94, f"{DEFAULT_INTERVAL_MS} ms", transform=axis.transAxes,
                      color=parameter.STAR, fontsize=parameter.ANNOTATION_FONTSIZE,
                      ha="left", va="top", zorder=6)
        axis.set_xticks(x, labels=[f"{value:g}" for value in intervals])
        axis.xaxis.set_minor_locator(mticker.NullLocator())
        padding = max((len(intervals) - 1) * .06, .25)
        axis.set_xlim(x[0] - padding, x[-1] + padding)
        axis.set_xlabel("Interval (ms)", fontsize=parameter.AXIS_LABEL_FONTSIZE, labelpad=8)
        axis.set_ylabel(parameter.LABELS[args.metric],
                        fontsize=parameter.AXIS_LABEL_FONTSIZE, labelpad=8)
        axis.tick_params(axis="both", labelsize=parameter.XTICK_FONTSIZE, width=1.5, length=6)
        axis.tick_params(axis="x", labelsize=parameter.XTICK_FONTSIZE - 4)
        axis.yaxis.set_major_locator(mticker.MaxNLocator(nbins=5))
        axis.grid(axis="y", linestyle="--", alpha=.55, linewidth=1.5)
        ylim = parameter.parse_ylim(args.ylim)
        if ylim is not None:
            axis.set_ylim(*ylim)
        parameter.apply_fixed_layout(fig, "parameter")
        png, pdf = parameter.output_paths(args.out)
        fig.savefig(png, dpi=args.dpi)
        fig.savefig(pdf)
        return png, pdf
    finally:
        parameter.plt.close(fig)


def print_summary(args, data, grouped, summary):
    print(f"test_name: {args.test_name}; repeats: all; rows: {len(data)}; points: {len(grouped)}")
    headers = ["Interval (ms)", "n_point", "QoE (mean ± 95%CI)",
               "Score (mean ± 95%CI)", "Waste (mean ± 95%CI)"]
    rows = []
    for row in summary.itertuples(index=False):
        rows.append([
            parameter.fmt_value(getattr(row, INTERVAL_COLUMN)), str(int(row.n_group)),
            parameter.fmt_mean_ci(row.qoe_mean, row.qoe_ci95, 3),
            parameter.fmt_mean_ci(row.score_mean, row.score_ci95, 3),
            parameter.fmt_mean_ci(row.waste_mean, row.waste_ci95, 3),
        ])
    parameter.print_table(headers, rows)


def main():
    args = parse_args()
    parameter.enable_quiet_mode(args.quiet)
    parameter.setup_style()
    if args.plot == "cpu-qoe":
        data, grouped, summary = load_cpu_summary(args)
        png, pdf = plot_cpu_qoe(summary, args)
        if not args.quiet:
            print_cpu_summary(args, data, grouped, summary)
    else:
        data, grouped, summary = load_summary(args)
        png, pdf = plot(summary, args)
        if not args.quiet:
            print_summary(args, data, grouped, summary)
    print(f"Saved PNG: {png}")
    print(f"Saved PDF: {pdf}")


if __name__ == "__main__":
    main()
