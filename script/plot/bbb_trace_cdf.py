#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Plot bandwidth and RTT distributions for the BBB trace set."""

from __future__ import annotations

import argparse
import math
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np
from scipy import stats as sp_stats


EXP_ROOT = Path(__file__).resolve().parents[1]
if str(EXP_ROOT) not in sys.path:
    sys.path.insert(0, str(EXP_ROOT))

from experiments.config import MIN_TRACE_TOTAL_BPS  # noqa: E402
from experiments.dataset import (  # noqa: E402
    find_video_mpd,
    mpd_min_video_bitrate_bps,
    packaged_network_trace_dir,
)
from experiments.traces import (  # noqa: E402
    calc_avg_bps,
    filter_trace_pairs_by_min_bitrate,
    scan_paired_trace_dir,
)


GLOBAL_FONT_SIZE = 20
AXIS_LABEL_FONTSIZE = 30
AXIS_TICK_FONTSIZE = 24
LEGEND_FONTSIZE = 22
AXES_LINEWIDTH = 2.0
CDF_LINEWIDTH = 7.0
REFERENCE_LINEWIDTH = 3.4
FIGSIZE = (6.0, 5.0)

WIFI_COLOR = "#305089"
CELLULAR_COLOR = "#A43337"
AGGREGATE_COLOR = "#567A52"
REFERENCE_COLOR = "#696969"
GRID_COLOR = "#DDDDDD"


@dataclass(frozen=True)
class TraceDistributions:
    wifi_bandwidth_mbps: np.ndarray
    cellular_bandwidth_mbps: np.ndarray
    wifi_mean_rtt_ms: np.ndarray
    cellular_mean_rtt_ms: np.ndarray
    wifi_rtt_variation_ms: np.ndarray
    cellular_rtt_variation_ms: np.ndarray
    paired_total_bandwidth_mbps: np.ndarray
    pairing_seed: int
    pair_count: int
    dropped_pair_count: int
    max_bitrate_mbps: float
    min_total_bps: int


def configure_style() -> None:
    plt.rcParams["font.family"] = "sans-serif"
    plt.rcParams["font.sans-serif"] = ["Calibri", "Arial", "DejaVu Sans"]
    plt.rcParams["font.size"] = GLOBAL_FONT_SIZE
    plt.rcParams["axes.linewidth"] = AXES_LINEWIDTH
    plt.rcParams["xtick.labelsize"] = AXIS_TICK_FONTSIZE
    plt.rcParams["ytick.labelsize"] = AXIS_TICK_FONTSIZE
    plt.rcParams["legend.fontsize"] = LEGEND_FONTSIZE
    plt.rcParams["axes.unicode_minus"] = False


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Plot aggregate bandwidth, mean RTT, and within-trace RTT "
            "variation CDFs using qoe_test.py's trace pairing rules."
        )
    )
    parser.add_argument(
        "dataset_root",
        nargs="?",
        type=Path,
        default=EXP_ROOT / "bbb",
        help="BBB dataset root; default: script/bbb",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=123456,
        help="pairing seed, matching qoe_test.py's default",
    )
    parser.add_argument(
        "--min-total-bps",
        type=int,
        default=None,
        help=(
            "minimum paired median-5s bandwidth; default is max(MPD minimum "
            "bitrate, qoe_test MIN_TRACE_TOTAL_BPS)"
        ),
    )
    parser.add_argument(
        "--max-bitrate-mbps",
        type=float,
        default=None,
        help="override the maximum bitrate parsed from the MPD",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=EXP_ROOT,
        help="output directory; default: exp",
    )
    parser.add_argument(
        "--prefix",
        default="bbb_trace",
        help="output filename prefix; default: bbb_trace",
    )
    parser.add_argument("--dpi", type=int, default=500)
    return parser.parse_args()


def mpd_max_video_bitrate_bps(mpd_path: str) -> int:
    try:
        tree = ET.parse(mpd_path)
    except ET.ParseError as exc:
        raise RuntimeError(f"failed to parse MPD: {mpd_path}") from exc

    bitrates: List[int] = []
    for element in tree.iter():
        if element.tag.rsplit("}", 1)[-1] != "Representation":
            continue
        raw = element.attrib.get("bandwidth")
        if raw is None:
            continue
        try:
            bitrate = int(float(raw))
        except ValueError:
            continue
        if bitrate > 0:
            bitrates.append(bitrate)
    if not bitrates:
        raise RuntimeError(
            f"no valid Representation@bandwidth found in MPD: {mpd_path}"
        )
    return max(bitrates)


def paired_down_traces(directory: Path) -> List[Path]:
    traces: List[Path] = []
    if not directory.is_dir():
        raise FileNotFoundError(f"trace directory not found: {directory}")
    for down_path in sorted(directory.glob("*.down")):
        if down_path.with_suffix(".up").is_file():
            traces.append(down_path)
    if not traces:
        raise RuntimeError(f"no paired .up/.down traces under {directory}")
    return traces


def trace_average_bandwidth_mbps(paths: Sequence[Path]) -> np.ndarray:
    values = np.asarray(
        [calc_avg_bps(str(path)) / 1_000_000.0 for path in paths],
        dtype=float,
    )
    values = values[np.isfinite(values) & (values > 0.0)]
    if values.size != len(paths):
        raise RuntimeError("one or more bandwidth traces contain no valid packets")
    return values


def read_rtt_trace(path: Path) -> Tuple[np.ndarray, np.ndarray]:
    """Return RTT values and how long each value persists within one loop."""
    loop_ms: float | None = None
    events: Dict[float, float] = {}
    with path.open(encoding="utf-8") as trace_file:
        for line in trace_file:
            parts = line.strip().split()
            if not parts:
                continue
            key = parts[0].lower()
            if key == "rtt-trace-v1":
                continue
            if key == "loop_ms":
                if len(parts) >= 2:
                    try:
                        loop_ms = float(parts[1])
                    except ValueError:
                        pass
                continue
            if len(parts) < 2:
                continue
            try:
                timestamp_ms = float(parts[0])
                rtt_ms = float(parts[1])
            except ValueError:
                continue
            if timestamp_ms >= 0.0 and rtt_ms > 0.0:
                events[timestamp_ms] = rtt_ms

    if not events:
        raise RuntimeError(f"no valid RTT events in {path}")

    timestamps = np.asarray(sorted(events), dtype=float)
    values = np.asarray([events[timestamp] for timestamp in timestamps], dtype=float)
    if timestamps[0] > 0.0:
        timestamps = np.insert(timestamps, 0, 0.0)
        values = np.insert(values, 0, values[0])

    if loop_ms is None:
        if timestamps.size == 1:
            loop_ms = timestamps[0] + 1.0
        else:
            loop_ms = timestamps[-1] + float(np.median(np.diff(timestamps)))
    if loop_ms <= 0.0:
        raise RuntimeError(f"invalid loop duration in {path}: {loop_ms}")

    within_loop = timestamps < loop_ms
    timestamps = timestamps[within_loop]
    values = values[within_loop]
    if timestamps.size == 0:
        raise RuntimeError(f"no RTT events inside loop in {path}")

    durations = np.diff(np.append(timestamps, loop_ms))
    valid = durations > 0.0
    durations = durations[valid]
    values = values[valid]
    if durations.size == 0:
        raise RuntimeError(f"no positive RTT intervals in {path}")
    return values, durations


def trace_rtt_moments_ms(
    paths: Sequence[Path],
) -> Tuple[np.ndarray, np.ndarray]:
    means: List[float] = []
    standard_deviations: List[float] = []
    for path in paths:
        values, durations = read_rtt_trace(path)
        mean = float(np.average(values, weights=durations))
        variance = float(np.average((values - mean) ** 2, weights=durations))
        means.append(mean)
        standard_deviations.append(math.sqrt(max(variance, 0.0)))
    return np.asarray(means, dtype=float), np.asarray(
        standard_deviations, dtype=float
    )


def matching_rtt_paths(down_paths: Sequence[Path]) -> List[Path]:
    rtt_paths = [path.with_suffix(".rtt") for path in down_paths]
    missing = [path for path in rtt_paths if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"RTT trace not found: {missing[0]}")
    return rtt_paths


def load_distributions(args: argparse.Namespace) -> TraceDistributions:
    dataset_root = args.dataset_root.resolve()
    trace_root = Path(packaged_network_trace_dir())
    wifi_down = paired_down_traces(trace_root / "wifi")
    cellular_down = paired_down_traces(trace_root / "cellular")

    bandwidth_cache: Dict[str, float] = {}

    def average_mbps(path: str) -> float:
        if path not in bandwidth_cache:
            bandwidth_cache[path] = calc_avg_bps(path) / 1_000_000.0
        return bandwidth_cache[path]

    wifi_bandwidth = trace_average_bandwidth_mbps(wifi_down)
    cellular_bandwidth = trace_average_bandwidth_mbps(cellular_down)
    bandwidth_cache.update(
        (str(path), float(value))
        for path, value in zip(wifi_down, wifi_bandwidth)
    )
    bandwidth_cache.update(
        (str(path), float(value))
        for path, value in zip(cellular_down, cellular_bandwidth)
    )

    wifi_mean_rtt, wifi_rtt_variation = trace_rtt_moments_ms(
        matching_rtt_paths(wifi_down)
    )
    cellular_mean_rtt, cellular_rtt_variation = trace_rtt_moments_ms(
        matching_rtt_paths(cellular_down)
    )

    mpd_path = find_video_mpd(str(dataset_root))
    min_total_bps = args.min_total_bps
    if min_total_bps is None:
        min_total_bps = max(
            mpd_min_video_bitrate_bps(mpd_path),
            MIN_TRACE_TOTAL_BPS,
        )
    if min_total_bps < 0:
        raise ValueError("--min-total-bps must be non-negative")

    pairs = scan_paired_trace_dir(
        str(trace_root),
        seed=args.seed,
        min_total_bps=min_total_bps,
    )
    pairs, dropped_pairs = filter_trace_pairs_by_min_bitrate(
        pairs, min_total_bps
    )
    if not pairs:
        raise RuntimeError("no trace pairs satisfy the test pairing rules")
    paired_total = np.asarray([
        average_mbps(wifi_down_path) + average_mbps(cellular_down_path)
        for (
            _scene,
            _wifi_up,
            wifi_down_path,
            _cellular_up,
            cellular_down_path,
        ) in pairs
    ])

    max_bitrate_mbps = args.max_bitrate_mbps
    if max_bitrate_mbps is None:
        max_bitrate_mbps = mpd_max_video_bitrate_bps(mpd_path) / 1_000_000.0
    if max_bitrate_mbps <= 0.0:
        raise ValueError("--max-bitrate-mbps must be positive")

    return TraceDistributions(
        wifi_bandwidth_mbps=wifi_bandwidth,
        cellular_bandwidth_mbps=cellular_bandwidth,
        wifi_mean_rtt_ms=wifi_mean_rtt,
        cellular_mean_rtt_ms=cellular_mean_rtt,
        wifi_rtt_variation_ms=wifi_rtt_variation,
        cellular_rtt_variation_ms=cellular_rtt_variation,
        paired_total_bandwidth_mbps=paired_total,
        pairing_seed=args.seed,
        pair_count=len(pairs),
        dropped_pair_count=dropped_pairs,
        max_bitrate_mbps=float(max_bitrate_mbps),
        min_total_bps=int(min_total_bps),
    )


def mean_ci95(values: np.ndarray) -> Tuple[float, float]:
    if values.size == 0:
        return math.nan, math.nan
    mean = float(np.mean(values))
    if values.size == 1:
        return mean, 0.0
    sem = float(np.std(values, ddof=1) / math.sqrt(values.size))
    critical = float(sp_stats.t.ppf(0.975, values.size - 1))
    return mean, critical * sem


def print_aligned_table(
    headers: Sequence[str], rows: Sequence[Sequence[str]]
) -> None:
    widths = [
        max(len(str(row[index])) for row in [headers, *rows])
        for index in range(len(headers))
    ]

    def format_row(row: Sequence[str]) -> str:
        cells = [str(row[0]).ljust(widths[0])]
        cells.extend(
            str(row[index]).rjust(widths[index])
            for index in range(1, len(row))
        )
        return "  ".join(cells)

    print(format_row(headers))
    print(format_row(["-" * width for width in widths]))
    for row in rows:
        print(format_row(row))


def print_summary(distributions: TraceDistributions) -> None:
    series = [
        ("Bandwidth", "Wi-Fi", distributions.wifi_bandwidth_mbps, "Mbps"),
        (
            "Bandwidth",
            "Cellular",
            distributions.cellular_bandwidth_mbps,
            "Mbps",
        ),
        ("Mean RTT", "Wi-Fi", distributions.wifi_mean_rtt_ms, "ms"),
        (
            "Mean RTT",
            "Cellular",
            distributions.cellular_mean_rtt_ms,
            "ms",
        ),
        (
            "RTT variation",
            "Wi-Fi",
            distributions.wifi_rtt_variation_ms,
            "ms",
        ),
        (
            "RTT variation",
            "Cellular",
            distributions.cellular_rtt_variation_ms,
            "ms",
        ),
        (
            "Paired total BW",
            "Wi-Fi + Cellular",
            distributions.paired_total_bandwidth_mbps,
            "Mbps",
        ),
    ]
    rows: List[List[str]] = []
    for metric, label, values, unit in series:
        mean, ci95 = mean_ci95(values)
        rows.append([
            metric,
            label,
            str(values.size),
            f"{mean:.3f} ± {ci95:.3f} {unit}",
            f"{np.median(values):.3f}",
            f"{np.percentile(values, 90):.3f}",
            f"{np.min(values):.3f}",
            f"{np.max(values):.3f}",
        ])

    print("\nBBB trace summary:")
    print_aligned_table(
        ["Metric", "Series", "n", "mean ± 95%CI", "median", "p90", "min", "max"],
        rows,
    )
    print(
        f"\nTest pairing: seed={distributions.pairing_seed} "
        f"pairs={distributions.pair_count} "
        f"dropped={distributions.dropped_pair_count} "
        f"min_total={distributions.min_total_bps / 1e6:.3f} Mbps"
    )
    print(f"MPD maximum bitrate: {distributions.max_bitrate_mbps:.3f} Mbps")


def empirical_cdf(values: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    x = np.sort(np.asarray(values, dtype=float))
    y = np.arange(1, x.size + 1, dtype=float) / float(x.size)
    return x, y


def output_paths(out_dir: Path, basename: str) -> Tuple[Path, Path]:
    base = out_dir / basename
    return base.with_suffix(".png"), base.with_suffix(".pdf")


def style_axes(ax: plt.Axes, xlabel: str) -> None:
    ax.set_ylim(0.0, 1.0)
    ax.yaxis.set_major_locator(
        mticker.FixedLocator([0.0, 0.2, 0.4, 0.6, 0.8, 1.0])
    )
    ax.yaxis.set_major_formatter(mticker.FormatStrFormatter("%.1f"))
    ax.xaxis.set_major_locator(mticker.MaxNLocator(6))
    ax.set_xlabel(xlabel, fontsize=AXIS_LABEL_FONTSIZE)
    ax.set_ylabel("CDF", fontsize=AXIS_LABEL_FONTSIZE)
    ax.grid(
        True,
        which="major",
        axis="both",
        linestyle="-",
        linewidth=1.0,
        color=GRID_COLOR,
        alpha=1.0,
    )
    ax.set_axisbelow(True)


def save_figure(
    fig: plt.Figure, png_path: Path, pdf_path: Path, dpi: int
) -> None:
    png_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(png_path, dpi=dpi)
    fig.savefig(pdf_path)
    plt.close(fig)


def plot_two_series_cdf(
    wifi_values: np.ndarray,
    cellular_values: np.ndarray,
    xlabel: str,
    png_path: Path,
    pdf_path: Path,
    dpi: int,
) -> None:
    fig, ax = plt.subplots(figsize=FIGSIZE)
    for label, values, color, linestyle in (
        ("Wi-Fi", wifi_values, WIFI_COLOR, "--"),
        ("Cellular", cellular_values, CELLULAR_COLOR, "-"),
    ):
        x, y = empirical_cdf(values)
        ax.step(
            x,
            y,
            where="post",
            label=label,
            color=color,
            linestyle=linestyle,
            linewidth=CDF_LINEWIDTH,
        )
    x_max = max(float(np.max(wifi_values)), float(np.max(cellular_values)))
    ax.set_xlim(0.0, x_max * 1.04)
    style_axes(ax, xlabel)
    ax.legend(
        loc="lower right",
        frameon=True,
        fontsize=LEGEND_FONTSIZE,
        borderaxespad=0.25,
    )
    save_figure(fig, png_path, pdf_path, dpi)


def plot_bandwidth_cdf(
    wifi_values: np.ndarray,
    cellular_values: np.ndarray,
    aggregate_values: np.ndarray,
    max_bitrate_mbps: float,
    png_path: Path,
    pdf_path: Path,
    dpi: int,
) -> None:
    fig, ax = plt.subplots(figsize=FIGSIZE)
    for label, values, color, linestyle in (
        ("Wi-Fi", wifi_values, WIFI_COLOR, "--"),
        ("Cellular", cellular_values, CELLULAR_COLOR, "-"),
        ("Aggregate", aggregate_values, AGGREGATE_COLOR, "-."),
    ):
        x, y = empirical_cdf(values)
        ax.step(
            x,
            y,
            where="post",
            label=label,
            color=color,
            linestyle=linestyle,
            linewidth=CDF_LINEWIDTH,
        )
    ax.axvline(
        max_bitrate_mbps,
        label="Max Bitrate",
        color=REFERENCE_COLOR,
        linestyle="--",
        linewidth=REFERENCE_LINEWIDTH,
    )
    x_max = max(
        float(np.max(wifi_values)),
        float(np.max(cellular_values)),
        float(np.max(aggregate_values)),
        max_bitrate_mbps,
    )
    ax.set_xlim(0.0, x_max * 1.04)
    style_axes(ax, "Avg. Bandwidth (Mbps)")
    ax.legend(
        loc="lower right",
        ncol=2,
        frameon=True,
        fontsize=18,
        borderaxespad=0.25,
        columnspacing=0.8,
        handlelength=1.8,
        handletextpad=0.45,
    )
    save_figure(fig, png_path, pdf_path, dpi)


def main() -> None:
    args = parse_args()
    distributions = load_distributions(args)
    print_summary(distributions)
    configure_style()

    bandwidth_paths = output_paths(
        args.out_dir, f"{args.prefix}_bandwidth_cdf"
    )
    mean_rtt_paths = output_paths(
        args.out_dir, f"{args.prefix}_rtt_mean_cdf"
    )
    rtt_variation_paths = output_paths(
        args.out_dir, f"{args.prefix}_rtt_variation_cdf"
    )
    plot_bandwidth_cdf(
        distributions.wifi_bandwidth_mbps,
        distributions.cellular_bandwidth_mbps,
        distributions.paired_total_bandwidth_mbps,
        distributions.max_bitrate_mbps,
        *bandwidth_paths,
        args.dpi,
    )
    plot_two_series_cdf(
        distributions.wifi_mean_rtt_ms,
        distributions.cellular_mean_rtt_ms,
        "Avg. RTT (ms)",
        *mean_rtt_paths,
        args.dpi,
    )
    plot_two_series_cdf(
        distributions.wifi_rtt_variation_ms,
        distributions.cellular_rtt_variation_ms,
        "RTT Std. Dev. (ms)",
        *rtt_variation_paths,
        args.dpi,
    )

    for png_path, pdf_path in (
        bandwidth_paths,
        mean_rtt_paths,
        rtt_variation_paths,
    ):
        print(f"Wrote {png_path}")
        print(f"Wrote {pdf_path}")


if __name__ == "__main__":
    main()
