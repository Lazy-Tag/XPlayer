#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
"""Plot client (including policy) and server CPU and memory in separate figures."""

from __future__ import annotations

import argparse
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Sequence, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.patches import Patch
from scipy import stats as scipy_stats

try:
    from plot_config import (
        AXIS_LABEL_FONTSIZE,
        COLORS,
        FIGURE_SIZES,
        apply_fixed_layout,
        HATCHES,
        HATCH_LINEWIDTH,
        LEGEND_FONTSIZE,
        XTICK_FONTSIZE,
        YTICK_FONTSIZE,
        apply_plot_style,
        enable_quiet_mode,
    )
except ImportError:
    from .plot_config import (
        AXIS_LABEL_FONTSIZE,
        COLORS,
        FIGURE_SIZES,
        apply_fixed_layout,
        HATCHES,
        HATCH_LINEWIDTH,
        LEGEND_FONTSIZE,
        XTICK_FONTSIZE,
        YTICK_FONTSIZE,
        apply_plot_style,
        enable_quiet_mode,
    )


EXP_ROOT = Path(__file__).resolve().parents[2] / "result"
RESOURCE_RESULTS_ROOT = EXP_ROOT / "sensitivity_analyze"
RESULT_DIR_NAMES = ("resource_usage", "cpu_usage", "cpu_useage")
DEFAULT_STATS_DIR = RESOURCE_RESULTS_ROOT / "resource_usage"
METHOD_ORDER = ("Dashlet", "DeLoad", "Gamora", "Amphi")
METHOD_ALIASES = {
    "Dashlet": "Dashlet",
    "DA-X": "Dashlet",
    "Dashlet-XLINK": "Dashlet",
    "Dashlet-Chorus": "Dashlet",
    "DeLoad": "DeLoad",
    "DE-X": "DeLoad",
    "DeLoad-XLINK": "DeLoad",
    "DeLoad-Chorus": "DeLoad",
    "Gamora": "Gamora",
    "GA-X": "Gamora",
    "Gamora-XLINK": "Gamora",
    "Gamora-Chorus": "Gamora",
    "Amphi": "Amphi",
}
METHOD_ALIASES_CASEFOLD = {
    alias.casefold(): canonical for alias, canonical in METHOD_ALIASES.items()
}
METHOD_COLORS = {method: COLORS[method] for method in METHOD_ORDER}
METHOD_HATCHES = {method: HATCHES[method] for method in METHOD_ORDER}
SOURCE_METRICS = {
    "player": ("client_cpu_usage_pct", "Player CPU Usage (%)"),
    "server": ("server_cpu_usage_pct", "Server CPU Usage (%)"),
    "policy": ("policy_cpu_usage_pct", "Policy CPU Usage (%)"),
    "total": ("total_cpu_usage_pct", "CPU Usage (%)"),
}
MEMORY_COLUMNS = {
    "player": "client_peak_rss_mib",
    "server": "server_peak_rss_mib",
    "policy": "policy_peak_rss_mib",
}
METRIC_LABELS = {
    "client": "Client CPU Usage (%)",
    **{name: label for name, (_column, label) in SOURCE_METRICS.items()},
}

Y_BREAK_LOW = 15.0
Y_BREAK_HIGH = 45.0
Y_BROKEN_AXIS_MAX = 55.0
MEMORY_BREAK_LOW = 100.0
MEMORY_BREAK_HIGH = 260.0
MEMORY_BREAK_DISPLAY_SPAN = 20.0
MEMORY_BROKEN_AXIS_MIN = 320.0
# Match the memory gap's fraction of the axes height for the CPU-only plot.
Y_BREAK_DISPLAY_SPAN = (
    (Y_BREAK_LOW + Y_BROKEN_AXIS_MAX - Y_BREAK_HIGH)
    * MEMORY_BREAK_DISPLAY_SPAN
    / (MEMORY_BREAK_LOW + MEMORY_BROKEN_AXIS_MIN - MEMORY_BREAK_HIGH)
)


@dataclass(frozen=True)
class Estimate:
    mean: float
    ci95: float


@dataclass(frozen=True)
class Summary:
    method: str
    n: int
    player: Estimate
    client: Estimate
    server: Estimate
    policy: Estimate
    total: Estimate


@dataclass(frozen=True)
class MemorySummary:
    method: str
    client_n: int
    server_n: int
    client: Estimate
    server: Estimate


def mean_ci95(values: Iterable[float]) -> Tuple[float, float, int]:
    data = np.asarray(list(values), dtype=np.float64)
    data = data[np.isfinite(data)]
    n = int(data.size)
    if n == 0:
        return math.nan, math.nan, 0
    mean = float(data.mean())
    if n == 1:
        return mean, 0.0, n
    sem = float(data.std(ddof=1)) / math.sqrt(n)
    ci95 = float(scipy_stats.t.ppf(0.975, n - 1)) * sem
    return mean, ci95, n


def resolve_stats_dir(path: Path) -> Path:
    """Prefer the requested directory, with read-only legacy-name fallback."""
    candidates = [path]
    if path.name in RESULT_DIR_NAMES:
        candidates.extend(path.parent / name for name in RESULT_DIR_NAMES)
    for parent in (path, path / "sensitivity_analyze", path / "sensitivity"):
        candidates.extend(parent / name for name in RESULT_DIR_NAMES)
    for candidate in candidates:
        if (candidate / "others.csv").is_file():
            return candidate
    raise FileNotFoundError(f"cannot find resource-usage others.csv under {path}")


def load_results(stats_dir: Path) -> pd.DataFrame:
    path = stats_dir / "others.csv"
    if not path.is_file():
        raise FileNotFoundError(f"missing result table: {path}")
    frame = pd.read_csv(path)
    required = {"test_name", "group"}
    required.update(column for column, _label in SOURCE_METRICS.values())
    if missing := required - set(frame.columns):
        raise KeyError(f"{path} missing columns: {sorted(missing)}")

    frame["method"] = (
        frame["test_name"].astype(str).str.strip().str.casefold()
        .map(METHOD_ALIASES_CASEFOLD)
    )
    frame["group"] = pd.to_numeric(frame["group"], errors="coerce")
    for column, _label in SOURCE_METRICS.values():
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.dropna(subset=["method", "group", "total_cpu_usage_pct"])
    return frame


def summarize(frame: pd.DataFrame) -> List[Summary]:
    summaries: List[Summary] = []
    for method, group in frame.groupby("method", sort=False):
        estimates: Dict[str, Estimate] = {}
        n = 0
        for metric, (column, _label) in SOURCE_METRICS.items():
            mean, ci95, count = mean_ci95(group[column])
            estimates[metric] = Estimate(mean, ci95)
            if metric == "total":
                n = count

        client_samples = (
            group["client_cpu_usage_pct"]
            + group["policy_cpu_usage_pct"]
        )
        client_mean, client_ci95, _client_count = mean_ci95(client_samples)
        summaries.append(Summary(
            method=str(method),
            n=n,
            player=estimates["player"],
            client=Estimate(client_mean, client_ci95),
            server=estimates["server"],
            policy=estimates["policy"],
            total=estimates["total"],
        ))
    rank = {name: index for index, name in enumerate(METHOD_ORDER)}
    summaries.sort(key=lambda item: (
        rank.get(item.method, len(rank)), item.method.lower()))
    return summaries


def resolve_metric(frame: pd.DataFrame, metric: str) -> str:
    """Keep legacy CPU-only tables usable, without inventing RSS samples."""
    if metric not in {"auto", "resources"}:
        return metric
    missing = set(MEMORY_COLUMNS.values()) - set(frame.columns)
    if missing:
        if metric == "resources":
            raise KeyError(f"memory results missing columns: {sorted(missing)}")
        print(
            "[resource_usage] memory columns unavailable; plotting CPU only "
            f"(missing: {', '.join(sorted(missing))})"
        )
        return "breakdown"
    return "resources"


def summarize_memory(frame: pd.DataFrame) -> List[MemorySummary]:
    """Average per-run peaks; client is the sum of player and policy peaks.

    Component peaks need not occur simultaneously. Sum samples BEFORE computing
    their CI, not component CIs. A missing policy measurement is not a zero.
    """
    resolve_metric(frame, "resources")
    summaries = []
    for method in METHOD_ORDER:
        group = frame.loc[frame["method"] == method]
        if group.empty:
            continue
        samples = group[list(MEMORY_COLUMNS.values())].apply(
            pd.to_numeric, errors="coerce")
        samples = samples.where(np.isfinite(samples) & (samples >= 0.0))
        client = samples[MEMORY_COLUMNS["player"]] + samples[MEMORY_COLUMNS["policy"]]
        client_mean, client_ci, client_n = mean_ci95(client)
        server_mean, server_ci, server_n = mean_ci95(samples[MEMORY_COLUMNS["server"]])
        if not client_n or not server_n:
            raise ValueError(
                f"{method} has no valid client or server peak RSS samples; "
                "use --metric breakdown to plot CPU only"
            )
        summaries.append(MemorySummary(
            method, client_n, server_n,
            Estimate(client_mean, client_ci), Estimate(server_mean, server_ci),
        ))
    return summaries


def print_memory_summaries(summaries: Sequence[MemorySummary]) -> None:
    print("[resource_usage] peak RSS mean ± 95%CI across runs")
    print_aligned_table(
        ["Method", "n client", "Client incl. policy (MiB)", "n server", "Server (MiB)"],
        [[item.method, str(item.client_n),
          f"{item.client.mean:.2f} ± {item.client.ci95:.2f}", str(item.server_n),
          f"{item.server.mean:.2f} ± {item.server.ci95:.2f}"] for item in summaries],
    )
    print(
        "[resource_usage] client RSS = per-run player peak + policy peak; "
        "not a simultaneous combined peak or time-average RSS"
    )


def print_aligned_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
) -> None:
    widths = [
        max(len(str(row[index])) for row in [headers, *rows])
        for index in range(len(headers))
    ]

    def format_row(row: Sequence[str]) -> str:
        return "  ".join(
            str(value).ljust(widths[index])
            if index == 0
            else str(value).rjust(widths[index])
            for index, value in enumerate(row)
        )

    print(format_row(headers))
    print(format_row(["-" * width for width in widths]))
    for row in rows:
        print(format_row(row))


def print_summaries(summaries: Sequence[Summary]) -> None:
    def cell(value: Estimate) -> str:
        return f"{value.mean:.2f} ± {value.ci95:.2f}"

    rows = [[
        item.method,
        str(item.n),
        cell(item.client),
        cell(item.server),
        cell(item.total),
    ] for item in summaries]
    print("[resource_usage] mean ± 95%CI; aggregate single-core equivalent")
    print_aligned_table(
        ["Method", "n", "Client incl. policy (%)", "Server (%)", "Total (%)"],
        rows,
    )

    amphi = next((item for item in summaries if item.method == "Amphi"), None)
    if amphi is None:
        return
    reductions = []
    for item in summaries:
        if item.method == "Amphi" or item.total.mean <= 0.0:
            continue
        reduction = 100.0 * (item.total.mean - amphi.total.mean) / item.total.mean
        reductions.append([item.method, f"{reduction:+.2f}%"])
    if reductions:
        print("[resource_usage] Amphi total CPU reduction vs baseline")
        print_aligned_table(["Baseline", "Reduction"], reductions)


def output_paths(output: str) -> Tuple[Path, Path]:
    path = Path(output)
    base = path.with_suffix("") if path.suffix.lower() in {".png", ".pdf"} else path
    return base.with_suffix(".png"), base.with_suffix(".pdf")


def draw_estimate_bar(ax, x_pos, estimate, width, method, show_ci, capsize=8):
    color = METHOD_COLORS[method]
    hatch = METHOD_HATCHES[method]
    ax.bar(
        x_pos, estimate.mean, width,
        facecolor="white" if hatch else color,
        edgecolor=color if hatch else "black",
        hatch=hatch,
        linewidth=1.4,
    )
    if hatch:
        ax.bar(
            x_pos, estimate.mean, width,
            facecolor="none", edgecolor="black", linewidth=1.4,
        )
    if show_ci:
        ax.errorbar(
            x_pos, estimate.mean, yerr=estimate.ci95, fmt="none",
            ecolor="black", capsize=capsize, linewidth=1.5, capthick=1.5,
        )


def method_legend_handles(methods: Sequence[str]) -> List[Patch]:
    return [Patch(
        facecolor="white" if METHOD_HATCHES[method] else METHOD_COLORS[method],
        edgecolor=METHOD_COLORS[method] if METHOD_HATCHES[method] else "black",
        hatch=METHOD_HATCHES[method], label=method, linewidth=1.2,
    ) for method in methods]


def compressed_scale(low: float, high: float, span: float):
    """Continuous, invertible compression: error bars in the gap stay visible."""
    def compress(values: object) -> np.ndarray:
        data = np.asarray(values, dtype=float)
        return np.where(
            data <= low, data,
            np.where(data < high, low + (data - low) * span / (high - low),
                     low + span + data - high),
        )

    def expand(values: object) -> np.ndarray:
        data = np.asarray(values, dtype=float)
        return np.where(
            data <= low, data,
            np.where(data < low + span, low + (data - low) * (high - low) / span,
                     high + data - low - span),
        )

    return compress, expand


def set_compressed_axis(ax, low, high, span, top, ticks):
    compress, expand = compressed_scale(low, high, span)
    ax.set_yscale("function", functions=(compress, expand))
    ax.set_ylim(0.0, top)
    ax.set_yticks(ticks)
    ax.axhspan(low, high, facecolor="white", edgecolor="none", zorder=0.8)
    mapped_top = float(compress([top])[0])
    marker_low, marker_high = low / mapped_top, (low + span) / mapped_top
    ax.plot(
        (0.0, 0.0), (marker_low, marker_high), transform=ax.transAxes,
        color="white", linewidth=4.0, solid_capstyle="butt", clip_on=False, zorder=9,
    )
    marker_size = 0.012
    for marker_y in (marker_low, marker_high):
        ax.plot(
            (-marker_size, marker_size),
            (marker_y - marker_size, marker_y + marker_size),
            transform=ax.transAxes, color="black", clip_on=False,
            linewidth=1.4, zorder=10,
        )


def plot_resources(
    summaries: Sequence[Summary],
    memory: Sequence[MemorySummary],
    output: str,
    show_ci: bool,
    dpi: int,
    broken_y_axis: bool,
    *,
    cpu_output: str | None = None,
    memory_output: str | None = None,
) -> Tuple[Path, ...]:
    """Separate 5 x 4 inch CPU and memory figures with identical grouping."""
    cpu_by_method = {item.method: item for item in summaries}
    memory_by_method = {item.method: item for item in memory}
    methods = [method for method in METHOD_ORDER if method in cpu_by_method]
    if not methods:
        raise ValueError("no supported methods found in CPU results")
    if missing := set(methods) - set(memory_by_method):
        raise ValueError(f"missing memory summaries for: {sorted(missing)}")

    apply_plot_style()
    output_base = output_paths(output)[0].with_suffix("")
    memory_max = max(
        estimate.mean + (estimate.ci95 if show_ci else 0.0)
        for method in methods
        for estimate in (memory_by_method[method].client, memory_by_method[method].server)
    )
    memory_top = max(
        MEMORY_BROKEN_AXIS_MIN, math.ceil(memory_max * 1.08 / 20.0) * 20.0,
    )
    paths: List[Path] = []
    centers = np.array([0.0, 1.1])
    bar_width = 0.96 / len(methods)
    for component_name, data, label, component_output in (
        ("cpu", cpu_by_method, "CPU (%)", cpu_output),
        ("memory", memory_by_method, "Memory (MiB)", memory_output),
    ):
        fig, ax = plt.subplots(figsize=FIGURE_SIZES["narrow_bar"])
        y_max = 0.0
        for center, component in zip(centers, ("client", "server")):
            for index, method in enumerate(methods):
                estimate = getattr(data[method], component)
                x_pos = center - 0.48 + (index + 0.5) * bar_width
                draw_estimate_bar(
                    ax, x_pos, estimate, bar_width, method, show_ci, capsize=4,
                )
                y_max = max(y_max, estimate.mean + (estimate.ci95 if show_ci else 0.0))
        ax.set_xlim(centers[0] - 0.6, centers[-1] + 0.6)
        ax.set_ylabel(label, fontsize=AXIS_LABEL_FONTSIZE)
        ax.tick_params(axis="y", labelsize=YTICK_FONTSIZE, pad=3)
        ax.grid(axis="y", linestyle="-", alpha=0.3, linewidth=0.8)
        ax.set_axisbelow(True)
        ax.set_ylim(0.0, max(1.0, y_max * 1.2))
        ax.locator_params(axis="y", nbins=3)
        if broken_y_axis and component_name == "cpu" and y_max > Y_BREAK_HIGH:
            top = max(Y_BROKEN_AXIS_MAX, math.ceil(y_max * 1.05 / 5.0) * 5.0)
            # Equal axes fractions give equal physical gaps on both canvases.
            span = (
                (Y_BREAK_LOW + top - Y_BREAK_HIGH) * MEMORY_BREAK_DISPLAY_SPAN
                / (MEMORY_BREAK_LOW + memory_top - MEMORY_BREAK_HIGH)
            )
            set_compressed_axis(
                ax, Y_BREAK_LOW, Y_BREAK_HIGH, span,
                top, [0.0, Y_BREAK_LOW, top - 5.0],
            )
        elif broken_y_axis and component_name == "memory" and y_max > MEMORY_BREAK_HIGH:
            top = memory_top
            set_compressed_axis(
                ax, MEMORY_BREAK_LOW, MEMORY_BREAK_HIGH, MEMORY_BREAK_DISPLAY_SPAN,
                top, [0.0, 50.0, MEMORY_BREAK_LOW, top - 20.0],
            )

        ax.set_xticks(centers)
        ax.set_xticklabels(["Client", "Server"], fontsize=XTICK_FONTSIZE)
        if component_name == "cpu":
            ax.legend(
                handles=method_legend_handles(methods), loc="upper right",
                ncol=1, frameon=False,
                fontsize=LEGEND_FONTSIZE, handlelength=1.3,
                handletextpad=0.5, columnspacing=1.0, labelspacing=0.25,
            )
        apply_fixed_layout(fig, "narrow_bar")
        png_path, pdf_path = output_paths(
            component_output or f"{output_base}_{component_name}"
        )
        png_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fig.savefig(png_path, dpi=dpi, facecolor="white", edgecolor="none")
            fig.savefig(pdf_path, facecolor="white", edgecolor="none")
        finally:
            plt.close(fig)
        paths.extend((png_path, pdf_path))
    return tuple(paths)


def plot(
    summaries: Sequence[Summary],
    metric: str,
    output: str,
    show_ci: bool,
    dpi: int,
    broken_y_axis: bool,
) -> Tuple[Path, Path]:
    available = [item for item in summaries if item.method in METHOD_ORDER]
    if not available:
        raise ValueError("no supported methods found in CPU results")

    apply_plot_style()

    fig, ax = plt.subplots(figsize=FIGURE_SIZES["narrow_bar"])
    y_max_seen = 0.0

    def draw_bar(
        x_pos: float,
        mean: float,
        ci95: float,
        width: float,
        method: str,
    ) -> None:
        nonlocal y_max_seen
        draw_estimate_bar(ax, x_pos, Estimate(mean, ci95), width, method, show_ci)
        y_max_seen = max(y_max_seen, mean + (ci95 if show_ci else 0.0))

    if metric == "breakdown":
        components = (("client", "Client"), ("server", "Server"))
        centers = np.arange(len(components), dtype=float) * 1.1
        group_width = 1.20
        slot_width = group_width / len(available)
        bar_width = slot_width * 0.80
        bar_group_width = bar_width * len(available)

        for component_index, (component, _label) in enumerate(components):
            center = centers[component_index]
            for method_index, item in enumerate(available):
                estimate = getattr(item, component)
                x_pos = (
                    center - bar_group_width / 2
                    + (method_index + 0.5) * bar_width
                )
                draw_bar(
                    x_pos, estimate.mean, estimate.ci95,
                    bar_width, item.method,
                )

        ax.set_xticks(centers)
        ax.set_xticklabels(
            [label for _component, label in components],
            fontsize=XTICK_FONTSIZE,
        )
        ax.set_xlim(centers[0] - 0.6, centers[-1] + 0.6)

        ax.legend(
            handles=method_legend_handles([item.method for item in available]),
            loc="upper right",
            ncol=1,
            frameon=False,
            fontsize=LEGEND_FONTSIZE,
            handlelength=1.5,
            handletextpad=0.5,
            columnspacing=0.6,
        )
    else:
        centers = np.arange(len(available), dtype=float) * 1.1
        for x_pos, item in zip(centers, available):
            estimate = getattr(item, metric)
            draw_bar(x_pos, estimate.mean, estimate.ci95, 0.80, item.method)
        ax.set_xticks(centers)
        ax.set_xticklabels(
            [item.method for item in available],
            fontsize=XTICK_FONTSIZE,
        )
        ax.set_xlim(centers[0] - 0.6, centers[-1] + 0.6)

    ylabel = "CPU Usage (%)" if metric == "breakdown" else METRIC_LABELS[metric]
    ax.set_ylabel(ylabel, fontsize=AXIS_LABEL_FONTSIZE)
    ax.tick_params(
        axis="x", which="major", labelsize=XTICK_FONTSIZE
    )
    ax.tick_params(
        axis="y", which="major", labelsize=YTICK_FONTSIZE
    )
    ax.grid(axis="y", linestyle="-", alpha=0.3, linewidth=0.8)
    ax.set_axisbelow(True)
    y_top = y_max_seen * 1.2 if y_max_seen > 0.0 else 1.0
    if broken_y_axis:
        if y_max_seen > Y_BROKEN_AXIS_MAX:
            plt.close(fig)
            raise ValueError(
                f"plotted value {y_max_seen:.2f}% exceeds configured "
                f"Y-axis maximum {Y_BROKEN_AXIS_MAX:.2f}%"
            )
        y_top = Y_BROKEN_AXIS_MAX
        if y_top <= Y_BREAK_HIGH:
            plt.close(fig)
            raise ValueError(
                f"cannot break {Y_BREAK_LOW:g}-{Y_BREAK_HIGH:g}%: "
                f"plotted maximum is only {y_max_seen:.2f}%"
            )

        upper_ticks = np.arange(
            Y_BREAK_HIGH + 5.0, y_top, 5.0).tolist()
        set_compressed_axis(
            ax, Y_BREAK_LOW, Y_BREAK_HIGH, Y_BREAK_DISPLAY_SPAN,
            y_top, [0.0, 10.0, Y_BREAK_LOW, *upper_ticks],
        )
    else:
        ax.set_ylim(0.0, y_top)

    apply_fixed_layout(fig, "narrow_bar")
    png_path, pdf_path = output_paths(output)
    png_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(
        png_path,
        dpi=dpi,
        facecolor="white",
        edgecolor="none",
    )
    fig.savefig(
        pdf_path,
        facecolor="white",
        edgecolor="none",
    )
    plt.close(fig)
    return png_path, pdf_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stats_dir", nargs="?", default=str(DEFAULT_STATS_DIR))
    parser.add_argument(
        "--metric",
        choices=("auto", "resources", "breakdown", "client", "server", "player", "policy", "total"),
        default="auto",
        help=("default: separate CPU and memory figures when memory is recorded; "
              "resources requires memory, breakdown keeps the CPU-only client/server plot"),
    )
    parser.add_argument(
        "--output", default=None,
        help="output prefix; CPU + memory mode adds _cpu and _memory (PNG and PDF)",
    )
    parser.add_argument("--cpu-output", default=None, help="CPU figure output prefix")
    parser.add_argument("--memory-output", default=None, help="memory figure output prefix")
    parser.add_argument("--no-ci", action="store_true")
    y_axis_group = parser.add_mutually_exclusive_group()
    y_axis_group.add_argument(
        "--broken-y-axis",
        dest="broken_y_axis",
        action="store_true",
        help=(f"compress CPU {Y_BREAK_LOW:g}-{Y_BREAK_HIGH:g}%% and memory "
              f"{MEMORY_BREAK_LOW:g}-{MEMORY_BREAK_HIGH:g} MiB intervals; enabled by default"),
    )
    y_axis_group.add_argument(
        "--no-broken-y-axis",
        dest="broken_y_axis",
        action="store_false",
        help="use linear Y axes without compression",
    )
    parser.set_defaults(broken_y_axis=True)
    parser.add_argument("--dpi", type=int, default=600)
    parser.add_argument("--quiet", action="store_true", help="Only write figures.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    enable_quiet_mode(args.quiet)
    stats_dir = resolve_stats_dir(Path(args.stats_dir).resolve())
    output = args.output or str(EXP_ROOT / "cpu_usage")
    frame = load_results(stats_dir)
    metric = resolve_metric(frame, args.metric)
    summaries = summarize(frame)
    print_summaries(summaries)
    if metric == "resources":
        memory = summarize_memory(frame)
        print_memory_summaries(memory)
        paths = plot_resources(
            summaries, memory, output, not args.no_ci, args.dpi, args.broken_y_axis,
            cpu_output=args.cpu_output or (
                str(EXP_ROOT / "cpu_usage") if args.output is None else None
            ),
            memory_output=args.memory_output or (
                str(EXP_ROOT / "memory_usage") if args.output is None else None
            ),
        )
    else:
        paths = plot(
            summaries, metric, args.cpu_output or output,
            not args.no_ci, args.dpi, args.broken_y_axis,
        )
    for path in paths:
        print(f"[resource_usage] wrote {path}")


if __name__ == "__main__":
    main()
