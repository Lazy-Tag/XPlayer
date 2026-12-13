#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
"""Validate Data OWD, ACK OWD, and SRTT estimates against host-clock truth.

Data OWD is sampled from the server's data-path estimate and matched to the
client receive timestamp for the same STREAM packet. ACK OWD is sampled from
the client's ACK-scheduler estimate and matched to the server receive timestamp
for the same ACK_MP packet. SRTT is snapshotted when a sampled STREAM packet is
sent and matched to that packet's ACK reception time. Both endpoints run on the
same host clock, so all ground-truth values include mpshell queueing.
"""

from __future__ import annotations

import argparse
import glob
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Sequence, Tuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import stats as scipy_stats

try:
    from plot_config import (
        AXIS_LABEL_FONTSIZE,
        CDF_LEGEND_FONTSIZE,
        CDF_LEGEND_HANDLE_LENGTH,
        FIGURE_SIZES,
        apply_fixed_layout,
        XTICK_FONTSIZE,
        add_named_better_arrow,
        apply_plot_style,
        enable_quiet_mode,
        save_figure,
    )
except ImportError:
    from .plot_config import (
        AXIS_LABEL_FONTSIZE,
        CDF_LEGEND_FONTSIZE,
        CDF_LEGEND_HANDLE_LENGTH,
        FIGURE_SIZES,
        apply_fixed_layout,
        XTICK_FONTSIZE,
        add_named_better_arrow,
        apply_plot_style,
        enable_quiet_mode,
        save_figure,
    )


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_LOG_DIR = (
    SCRIPT_DIR.parent.parent
    / "result"
    / "sensitivity_analyze"
    / "owd_measurement"
    / "run_logs"
)
TAG_RE = re.compile(
    r"\[(DATA OWD|ACK OWD|RTT) MEASUREMENT (SEND|RECV|ACK)\]\s+(.*)"
)
FIELD_RE = re.compile(r"([A-Za-z0-9_]+)=(-?[0-9]+)")
LOG_NAME_RE = re.compile(r"^(?P<group>\d+)-(?P<method>.+)$")

ESTIMATOR_STYLES = (
    ("Data OWD", "data_owd_relative_error_pct", "#A43337", "-"),
    ("ACK OWD", "ack_owd_relative_error_pct", "#F4B664", "-."),
    ("RTT", "rtt_relative_error_pct", "#305089", "--"),
)

SUMMARY_METRICS = (
    (
        "Data OWD",
        "actual_data_owd_ms",
        "estimated_data_owd_ms",
        "data_owd_error_ms",
        "data_owd_abs_error_ms",
        "data_owd_relative_error_pct",
    ),
    (
        "ACK OWD",
        "actual_ack_owd_ms",
        "estimated_ack_owd_ms",
        "ack_owd_error_ms",
        "ack_owd_abs_error_ms",
        "ack_owd_relative_error_pct",
    ),
    (
        "SRTT",
        "actual_rtt_ms",
        "srtt_ms",
        "rtt_error_ms",
        "rtt_abs_error_ms",
        "rtt_relative_error_pct",
    ),
)

METRIC_COLUMNS = [
    column
    for _, *columns in SUMMARY_METRICS
    for column in columns
]
SAMPLE_COLUMNS = [
    "source",
    "group",
    "method",
    "sample_type",
    "path_id",
    "pns",
    "pkt_num",
    "size",
    "data_send_us",
    "data_recv_us",
    "rtt_ack_recv_us",
    "ack_send_us",
    "ack_recv_us",
    "ack_delay_ms",
    *METRIC_COLUMNS,
]

apply_plot_style()


@dataclass(frozen=True)
class ParseCounts:
    source: str
    data_sends: int
    data_receives: int
    data_matches: int
    data_valid: int
    rtt_acks: int
    rtt_matches: int
    rtt_valid: int
    ack_sends: int
    ack_receives: int
    ack_matches: int
    ack_valid: int


@dataclass(frozen=True)
class MetricSummary:
    method: str
    estimator: str
    n_runs: int
    actual: float
    actual_ci: float
    estimated: float
    estimated_ci: float
    error: float
    error_ci: float
    abs_error: float
    abs_error_ci: float
    relative_error_pct: float
    relative_error_pct_ci: float


def resolve_log_paths(inputs: Sequence[str]) -> List[Path]:
    paths = set()
    for raw in inputs:
        matches = [Path(item) for item in glob.glob(raw)]
        if not matches and Path(raw).exists():
            matches = [Path(raw)]
        for path in matches:
            if path.is_dir():
                paths.update(item for item in path.rglob("*.log") if item.is_file())
            elif path.is_file():
                paths.add(path)
    return sorted(paths)


def log_identity(path: Path) -> Tuple[int, str]:
    match = LOG_NAME_RE.match(path.stem)
    if not match:
        return -1, path.stem
    method = match.group("method")
    for marker in ("-loss", "-res-", "-r"):
        position = method.find(marker)
        if position >= 0:
            method = method[:position]
    return int(match.group("group")), method


def int_field(fields: Dict[str, str], name: str) -> int:
    if name not in fields:
        raise KeyError(name)
    return int(fields[name])


def bounded_relative_error_pct(actual: float, estimated: float) -> float:
    """Return symmetric estimation error on the closed interval [0, 100]."""
    denominator = max(abs(actual), abs(estimated))
    if denominator == 0:
        return 0.0
    return abs(estimated - actual) / denominator * 100.0


def empty_sample(
    path: Path,
    group: int,
    method: str,
    sample_type: str,
    key: Tuple[int, int, int],
) -> Dict[str, object]:
    row: Dict[str, object] = {column: math.nan for column in SAMPLE_COLUMNS}
    row.update({
        "source": str(path),
        "group": group,
        "method": method,
        "sample_type": sample_type,
        "path_id": key[0],
        "pns": key[1],
        "pkt_num": key[2],
    })
    return row


def parse_log(path: Path) -> Tuple[pd.DataFrame, ParseCounts]:
    data_sends: Dict[Tuple[int, int, int], Dict[str, int]] = {}
    data_receives: Dict[Tuple[int, int, int], Dict[str, int]] = {}
    rtt_acks: Dict[Tuple[int, int, int], Dict[str, int]] = {}
    ack_sends: Dict[Tuple[int, int, int], Dict[str, int]] = {}
    ack_receives: Dict[Tuple[int, int, int], Dict[str, int]] = {}

    with path.open("r", encoding="utf-8", errors="ignore") as handle:
        for line in handle:
            match = TAG_RE.search(line)
            if not match:
                continue
            measurement, event, payload = match.groups()
            fields = dict(FIELD_RE.findall(payload))
            try:
                key = (
                    int_field(fields, "path_id"),
                    int_field(fields, "pns"),
                    int_field(fields, "pkt_num"),
                )
                if measurement == "DATA OWD" and event == "SEND":
                    data_sends.setdefault(key, {
                        "send_us": int_field(fields, "send_us"),
                        "srtt_us": int_field(fields, "srtt_us"),
                        "estimated_us": int_field(
                            fields, "estimated_data_owd_us"
                        ),
                        "size": int_field(fields, "size"),
                    })
                elif measurement == "DATA OWD" and event == "RECV":
                    record = {"recv_us": int_field(fields, "recv_us")}
                    old = data_receives.get(key)
                    if old is None or record["recv_us"] < old["recv_us"]:
                        data_receives[key] = record
                elif measurement == "RTT" and event == "ACK":
                    record = {
                        "ack_recv_us": int_field(fields, "ack_recv_us"),
                        "actual_rtt_us": int_field(fields, "actual_rtt_us"),
                        "ack_delay_us": int_field(fields, "ack_delay_us"),
                    }
                    old = rtt_acks.get(key)
                    if old is None or record["ack_recv_us"] < old["ack_recv_us"]:
                        rtt_acks[key] = record
                elif measurement == "ACK OWD" and event == "SEND":
                    ack_sends.setdefault(key, {
                        "send_us": int_field(fields, "send_us"),
                        "estimated_us": int_field(
                            fields, "estimated_ack_owd_us"
                        ),
                        "size": int_field(fields, "size"),
                    })
                elif measurement == "ACK OWD" and event == "RECV":
                    record = {"recv_us": int_field(fields, "recv_us")}
                    old = ack_receives.get(key)
                    if old is None or record["recv_us"] < old["recv_us"]:
                        ack_receives[key] = record
            except (KeyError, ValueError):
                continue

    group, method = log_identity(path)
    rows: List[Dict[str, object]] = []
    data_matches = data_valid = 0
    rtt_matches = rtt_valid = 0

    for key, send in data_sends.items():
        receive = data_receives.get(key)
        rtt_ack = rtt_acks.get(key)
        if receive is None and rtt_ack is None:
            continue

        row = empty_sample(path, group, method, "data", key)
        row["size"] = send["size"]
        row["data_send_us"] = send["send_us"]

        if receive is not None:
            data_matches += 1
            actual_us = receive["recv_us"] - send["send_us"]
            estimated_us = send["estimated_us"]
            row["data_recv_us"] = receive["recv_us"]
            if actual_us > 0 and estimated_us > 0:
                error_us = estimated_us - actual_us
                row.update({
                    "actual_data_owd_ms": actual_us / 1000.0,
                    "estimated_data_owd_ms": estimated_us / 1000.0,
                    "data_owd_error_ms": error_us / 1000.0,
                    "data_owd_abs_error_ms": abs(error_us) / 1000.0,
                    "data_owd_relative_error_pct": (
                        bounded_relative_error_pct(actual_us, estimated_us)
                    ),
                })
                data_valid += 1

        if rtt_ack is not None:
            rtt_matches += 1
            actual_us = rtt_ack["actual_rtt_us"]
            estimated_us = send["srtt_us"]
            row["rtt_ack_recv_us"] = rtt_ack["ack_recv_us"]
            row["ack_delay_ms"] = rtt_ack["ack_delay_us"] / 1000.0
            if actual_us > 0 and estimated_us > 0:
                error_us = estimated_us - actual_us
                row.update({
                    "actual_rtt_ms": actual_us / 1000.0,
                    "srtt_ms": estimated_us / 1000.0,
                    "rtt_error_ms": error_us / 1000.0,
                    "rtt_abs_error_ms": abs(error_us) / 1000.0,
                    "rtt_relative_error_pct": bounded_relative_error_pct(
                        actual_us, estimated_us
                    ),
                })
                rtt_valid += 1

        rows.append(row)

    ack_matches = ack_valid = 0
    for key, send in ack_sends.items():
        receive = ack_receives.get(key)
        if receive is None:
            continue
        ack_matches += 1
        actual_us = receive["recv_us"] - send["send_us"]
        estimated_us = send["estimated_us"]
        row = empty_sample(path, group, method, "ack", key)
        row.update({
            "size": send["size"],
            "ack_send_us": send["send_us"],
            "ack_recv_us": receive["recv_us"],
        })
        if actual_us > 0 and estimated_us > 0:
            error_us = estimated_us - actual_us
            row.update({
                "actual_ack_owd_ms": actual_us / 1000.0,
                "estimated_ack_owd_ms": estimated_us / 1000.0,
                "ack_owd_error_ms": error_us / 1000.0,
                "ack_owd_abs_error_ms": abs(error_us) / 1000.0,
                "ack_owd_relative_error_pct": bounded_relative_error_pct(
                    actual_us, estimated_us
                ),
            })
            ack_valid += 1
        rows.append(row)

    return pd.DataFrame(rows, columns=SAMPLE_COLUMNS), ParseCounts(
        source=str(path),
        data_sends=len(data_sends),
        data_receives=len(data_receives),
        data_matches=data_matches,
        data_valid=data_valid,
        rtt_acks=len(rtt_acks),
        rtt_matches=rtt_matches,
        rtt_valid=rtt_valid,
        ack_sends=len(ack_sends),
        ack_receives=len(ack_receives),
        ack_matches=ack_matches,
        ack_valid=ack_valid,
    )


def load_samples(paths: Sequence[Path]) -> Tuple[pd.DataFrame, List[ParseCounts]]:
    frames: List[pd.DataFrame] = []
    counts: List[ParseCounts] = []
    for path in paths:
        frame, parsed = parse_log(path)
        counts.append(parsed)
        if not frame.empty:
            frames.append(frame)
    if not frames:
        raise ValueError(
            "no OWD/RTT samples matched; rebuild xquic and rerun "
            "run_test.py with --owd-measurement"
        )

    samples = pd.concat(frames, ignore_index=True)
    missing = [
        label
        for label, column, _, _ in ESTIMATOR_STYLES
        if not np.isfinite(samples[column].to_numpy(dtype=float)).any()
    ]
    if missing:
        raise ValueError(
            "missing valid samples for " + ", ".join(missing)
            + "; rebuild both player and demo_server, then rerun "
            "run_test.py with --owd-measurement"
        )
    return samples, counts


def build_run_means(samples: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (source, group, method), run in samples.groupby(
        ["source", "group", "method"], sort=False
    ):
        paired = run[
            np.isfinite(run["data_owd_relative_error_pct"].to_numpy(dtype=float))
            & np.isfinite(run["rtt_relative_error_pct"].to_numpy(dtype=float))
        ]
        row = {"source": source, "group": group, "method": method}
        for estimator, *columns in SUMMARY_METRICS:
            population = paired if estimator in ("Data OWD", "SRTT") else run
            for column in columns:
                row[column] = population[column].mean()
        rows.append(row)
    return pd.DataFrame(rows, columns=["source", "group", "method", *METRIC_COLUMNS])


def mean_ci95(values: Iterable[float]) -> Tuple[float, float, int]:
    array = np.asarray(list(values), dtype=np.float64)
    array = array[np.isfinite(array)]
    n = int(array.size)
    if n == 0:
        return math.nan, math.nan, 0
    mean = float(array.mean())
    if n == 1:
        return mean, 0.0, n
    sem = float(array.std(ddof=1)) / math.sqrt(n)
    ci = float(scipy_stats.t.ppf(0.975, n - 1)) * sem
    return mean, ci, n


def summarize(run_means: pd.DataFrame) -> List[MetricSummary]:
    summaries: List[MetricSummary] = []
    for method, group in run_means.groupby("method", sort=True):
        for (estimator, actual_column, estimated_column, error_column,
             abs_error_column, relative_error_column) in SUMMARY_METRICS:
            actual, actual_ci, _ = mean_ci95(group[actual_column])
            estimated, estimated_ci, _ = mean_ci95(group[estimated_column])
            error, error_ci, _ = mean_ci95(group[error_column])
            abs_error, abs_error_ci, _ = mean_ci95(group[abs_error_column])
            relative_error, relative_error_ci, n_runs = mean_ci95(
                group[relative_error_column]
            )
            summaries.append(MetricSummary(
                method=str(method),
                estimator=estimator,
                n_runs=n_runs,
                actual=actual,
                actual_ci=actual_ci,
                estimated=estimated,
                estimated_ci=estimated_ci,
                error=error,
                error_ci=error_ci,
                abs_error=abs_error,
                abs_error_ci=abs_error_ci,
                relative_error_pct=relative_error,
                relative_error_pct_ci=relative_error_ci,
            ))
    return summaries


def print_aligned_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    widths = [
        max(len(str(row[index])) for row in [headers, *rows])
        for index in range(len(headers))
    ]

    def format_row(row: Sequence[str]) -> str:
        cells = [str(row[0]).ljust(widths[0])]
        cells.extend(
            str(row[index]).rjust(widths[index])
            for index in range(1, len(headers))
        )
        return "  ".join(cells)

    print(format_row(headers))
    print(format_row(["-" * width for width in widths]))
    for row in rows:
        print(format_row(row))


def print_summaries(
    summaries: Sequence[MetricSummary], counts: Sequence[ParseCounts]
) -> None:
    rows = [[
        item.method,
        item.estimator,
        str(item.n_runs),
        f"{item.actual:.3f} ± {item.actual_ci:.3f}",
        f"{item.estimated:.3f} ± {item.estimated_ci:.3f}",
        f"{item.error:.3f} ± {item.error_ci:.3f}",
        f"{item.abs_error:.3f} ± {item.abs_error_ci:.3f}",
        (
            f"{item.relative_error_pct:.3f} ± "
            f"{item.relative_error_pct_ci:.3f}"
        ),
    ] for item in summaries]
    print("[owd_measurement] run-level mean ± 95%CI")
    print_aligned_table(
        [
            "Method",
            "Estimator",
            "n",
            "Actual (ms)",
            "Estimated (ms)",
            "Signed Error (ms)",
            "Absolute Error (ms)",
            "Relative Error (%)",
        ],
        rows,
    )

    data_sends = sum(item.data_sends for item in counts)
    data_matches = sum(item.data_matches for item in counts)
    data_valid = sum(item.data_valid for item in counts)
    rtt_matches = sum(item.rtt_matches for item in counts)
    rtt_valid = sum(item.rtt_valid for item in counts)
    ack_sends = sum(item.ack_sends for item in counts)
    ack_matches = sum(item.ack_matches for item in counts)
    ack_valid = sum(item.ack_valid for item in counts)
    data_coverage = 100.0 * data_matches / data_sends if data_sends else 0.0
    rtt_coverage = 100.0 * rtt_matches / data_sends if data_sends else 0.0
    ack_coverage = 100.0 * ack_matches / ack_sends if ack_sends else 0.0
    print(
        f"[owd_measurement] logs={len(counts)} "
        f"data={data_valid}/{data_matches}/{data_sends} "
        f"({data_coverage:.1f}% matched) "
        f"rtt={rtt_valid}/{rtt_matches}/{data_sends} "
        f"({rtt_coverage:.1f}% matched) "
        f"ack={ack_valid}/{ack_matches}/{ack_sends} "
        f"({ack_coverage:.1f}% matched)"
    )


def summary_frame(summaries: Sequence[MetricSummary]) -> pd.DataFrame:
    return pd.DataFrame([item.__dict__ for item in summaries])


def plot_prediction_cdf(samples: pd.DataFrame, output: str) -> None:
    fig, ax = plt.subplots(figsize=FIGURE_SIZES["cdf"])
    percentile_rows = []
    paired_data_rtt = (
        np.isfinite(samples["data_owd_relative_error_pct"].to_numpy(dtype=float))
        & np.isfinite(samples["rtt_relative_error_pct"].to_numpy(dtype=float))
    )
    for label, column, color, linestyle in ESTIMATOR_STYLES:
        estimator_samples = samples
        if label in ("Data OWD", "RTT"):
            # SRTT ground truth only exists when the sampled packet is ACKed
            # on the same path.  Comparing it with Data OWD from every path
            # would give SRTT an easier, selectively sampled population.
            estimator_samples = samples.loc[paired_data_rtt]
        values = np.sort(estimator_samples[column].to_numpy(dtype=float))
        values = values[np.isfinite(values)]
        if values.size == 0:
            raise ValueError(f"no finite relative errors for {label}")
        y = np.arange(1, values.size + 1, dtype=float) / values.size
        ax.plot(
            values,
            y,
            color=color,
            linestyle=linestyle,
            linewidth=7.0,
            label=label,
        )
        p50, p90, p95 = np.percentile(values, [50, 90, 95])
        percentile_rows.append([
            label,
            str(values.size),
            f"{p50:.3f}%",
            f"{p90:.3f}%",
            f"{p95:.3f}%",
        ])

    ax.set_xlabel("Estimation Error (%)", fontsize=AXIS_LABEL_FONTSIZE)
    ax.set_ylabel("CDF", fontsize=AXIS_LABEL_FONTSIZE)
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 1.01)
    ax.tick_params(axis="both", labelsize=XTICK_FONTSIZE)
    ax.grid(True, linestyle="--", alpha=0.4)
    add_named_better_arrow(ax, "owd_measurement")
    legend = ax.legend(
        loc="lower right",
        bbox_to_anchor=(1.0, 0.32),
        fontsize=CDF_LEGEND_FONTSIZE,
        handlelength=CDF_LEGEND_HANDLE_LENGTH,
        frameon=True,
        framealpha=1.0,
        facecolor="white",
        borderaxespad=0.25,
    )
    legend.set_zorder(10)
    apply_fixed_layout(fig, "cdf")
    paths = save_figure(fig, f"{output}_cdf")
    plt.close(fig)

    print(
        "[owd_measurement] packet-level bounded relative error "
        "(Data OWD/SRTT use identical packets)"
    )
    print_aligned_table(
        ["Estimator", "n", "p50", "p90", "p95"], percentile_rows
    )
    print(f"[owd_measurement] wrote {paths[0]} and {paths[1]}")


def write_tables(
    samples: pd.DataFrame,
    run_means: pd.DataFrame,
    summaries: Sequence[MetricSummary],
    output: str,
) -> None:
    prefix = Path(output)
    prefix.parent.mkdir(parents=True, exist_ok=True)
    samples.to_csv(f"{prefix}_samples.csv", index=False)
    run_means.to_csv(f"{prefix}_run_means.csv", index=False)
    summary_frame(summaries).to_csv(f"{prefix}_summary.csv", index=False)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Plot combined-path relative-error CDFs for Data OWD, ACK OWD, "
            "and SRTT host-clock measurements."
        )
    )
    parser.add_argument(
        "inputs",
        nargs="*",
        default=[str(DEFAULT_LOG_DIR)],
        help="run log(s), glob(s), or directories; searched recursively",
    )
    parser.add_argument("-o", "--out", default="owd_measurement")
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    enable_quiet_mode(args.quiet)
    paths = resolve_log_paths(args.inputs)
    if not paths:
        raise FileNotFoundError(f"no log files resolved from: {args.inputs}")
    samples, counts = load_samples(paths)
    run_means = build_run_means(samples)
    summaries = summarize(run_means)
    print_summaries(summaries, counts)
    write_tables(samples, run_means, summaries, args.out)
    plot_prediction_cdf(samples, args.out)


if __name__ == "__main__":
    main()
