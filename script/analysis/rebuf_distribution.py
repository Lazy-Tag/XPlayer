#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Print rebuffering distribution by group from qoe_test results."""

from __future__ import annotations

import argparse
import csv
import glob
import json
import math
import os
import signal
from pathlib import Path
from typing import Iterable, Sequence

import matplotlib as mpl
mpl.use("Agg")
from matplotlib import font_manager
import matplotlib.pyplot as plt

try:
    from scipy import stats
except Exception:
    stats = None

try:
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
except (AttributeError, ValueError):
    pass


DEFAULT_KEY = "test"
BASE_COLORS = [
    "#D8BFD8", "#DEB887", "#9ACD32", "#8B0000",
    "#87CEFA", "#708090", "#694880", "#006400",
]

mpl.rcParams["font.size"] = 18
mpl.rcParams["axes.linewidth"] = 1.2
mpl.rcParams["font.family"] = "serif"
mpl.rcParams["font.serif"] = ["Times New Roman", "Times", "serif"]

font_path = Path(__file__).resolve().parents[1] / "plot" / "Times New Roman.ttf"
try:
    font_manager.fontManager.addfont(str(font_path))
    mpl.rcParams["font.family"] = font_manager.FontProperties(
        fname=str(font_path)
    ).get_name()
except Exception:
    pass


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description=(
            "Print rebuffering distribution from stats_*/qoe.csv or legacy "
            "single-result CSV files. Values are assumed to be seconds."
        )
    )
    ap.add_argument(
        "inputs",
        nargs="*",
        help=(
            "stats_* directory, qoe.csv/result.csv file, or glob. "
            "Default: latest script/stats_* directory."
        ),
    )
    ap.add_argument(
        "--by",
        default=DEFAULT_KEY,
        help=(
            "summary key: group, test, group-test, scene, file, or any CSV "
            f"column. Default: {DEFAULT_KEY}"
        ),
    )
    ap.add_argument(
        "--scope",
        choices=("row", "video"),
        default="row",
        help=(
            "row uses rebuffering_time per run; video expands details JSON and "
            "uses per-video rebuffering. Default: row"
        ),
    )
    ap.add_argument(
        "--test-name",
        default="all",
        help="optional test_name filter; default all",
    )
    ap.add_argument(
        "--max-group",
        type=int,
        default=None,
        help="only include rows with numeric group <= MAX_GROUP",
    )
    ap.add_argument(
        "--unit",
        choices=("s", "ms"),
        default="s",
        help="print values in seconds or milliseconds. Default: s",
    )
    ap.add_argument(
        "--hist",
        action="store_true",
        help="also print histogram buckets",
    )
    ap.add_argument(
        "--buckets",
        default=None,
        help=(
            "comma-separated histogram upper bounds in output units, e.g. "
            "'0,10,50,100,500'. Overrides default buckets."
        ),
    )
    ap.add_argument(
        "--top",
        type=int,
        default=0,
        help="print largest TOP samples after summary; 0 disables",
    )
    ap.add_argument(
        "--cdf-out",
        default=None,
        help="optional CDF PNG output path, e.g. script/plot/result_rebuf_cdf.png",
    )
    ap.add_argument(
        "--percentile",
        type=float,
        default=95.0,
        help="percentile to annotate in the CDF plot. Default: 95",
    )
    return ap.parse_args()


def repo_exp_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def latest_stats_dir() -> Path | None:
    exp_dir = repo_exp_dir()
    candidates = sorted(exp_dir.glob("stats_*"))
    if not candidates:
        candidates = sorted((exp_dir / "tmp").glob("stats_*"))
    return candidates[-1] if candidates else None


def expand_inputs(inputs: Iterable[str]) -> list[Path]:
    items = list(inputs)
    if not items:
        latest = latest_stats_dir()
        if latest:
            items = [str(latest)]

    files: list[Path] = []
    for item in items:
        matches = glob.glob(item)
        if not matches:
            exp_item = repo_exp_dir() / item
            matches = glob.glob(str(exp_item))
        if not matches:
            tmp_item = repo_exp_dir() / "tmp" / item
            matches = glob.glob(str(tmp_item))
        if not matches:
            matches = [item]
        for match in matches:
            path = Path(match)
            if path.is_dir():
                qoe = path / "qoe.csv"
                if qoe.exists():
                    files.append(qoe)
            elif path.is_file():
                files.append(path)

    out: list[Path] = []
    seen: set[str] = set()
    for path in files:
        real = os.path.realpath(path)
        if real in seen:
            continue
        seen.add(real)
        out.append(path)
    return out


def parse_float(value: object) -> float:
    try:
        x = float(value)
    except (TypeError, ValueError):
        return math.nan
    return x if math.isfinite(x) else math.nan


def parse_int(value: object) -> int | None:
    x = parse_float(value)
    if not math.isfinite(x):
        return None
    return int(x)


def mean_ci95(values: Sequence[float]) -> tuple[float, float]:
    vals = [v for v in values if math.isfinite(v)]
    n = len(vals)
    if n == 0:
        return math.nan, math.nan
    mean = sum(vals) / n
    if n <= 1:
        return mean, 0.0
    var = sum((v - mean) * (v - mean) for v in vals) / (n - 1)
    tcrit = float(stats.t.ppf(0.975, n - 1)) if stats else 1.96
    return mean, tcrit * math.sqrt(var) / math.sqrt(n)


def percentile(values: Sequence[float], pct: float) -> float:
    vals = sorted(v for v in values if math.isfinite(v))
    if not vals:
        return math.nan
    if len(vals) == 1:
        return vals[0]
    rank = (len(vals) - 1) * pct / 100.0
    lo = int(rank)
    hi = min(lo + 1, len(vals) - 1)
    frac = rank - lo
    return vals[lo] * (1.0 - frac) + vals[hi] * frac


def stddev(values: Sequence[float]) -> float:
    vals = [v for v in values if math.isfinite(v)]
    n = len(vals)
    if n <= 1:
        return 0.0
    mean = sum(vals) / n
    return math.sqrt(sum((v - mean) * (v - mean) for v in vals) / (n - 1))


def read_rows(paths: Sequence[Path]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for path in paths:
        with path.open("r", encoding="utf-8", errors="ignore", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                row["_file"] = str(path)
                row["_stats_dir"] = str(path.parent) if path.name == "qoe.csv" else ""
                rows.append(row)
    return rows


def details_column(row: dict[str, str]) -> str | None:
    for col in ("details", "qoe_details"):
        value = row.get(col)
        if value:
            return value
    return None


def row_key(row: dict[str, str], by: str) -> str:
    group = row.get("group", "")
    test = row.get("test_name", "")
    if by == "group":
        return str(group)
    if by == "test":
        return str(test)
    if by == "group-test":
        return f"{group}-{test}" if test else str(group)
    if by == "file":
        return Path(row.get("_file", "")).name
    return str(row.get(by, ""))


def include_row(row: dict[str, str],
                test_name: str,
                max_group: int | None) -> bool:
    if test_name.lower() != "all" and row.get("test_name") != test_name:
        return False
    if max_group is not None:
        group = parse_int(row.get("group"))
        if group is None or group > max_group:
            return False
    return True


def collect_samples(rows: Sequence[dict[str, str]],
                    scope: str,
                    by: str,
                    unit: str) -> list[dict[str, object]]:
    scale = 1000.0 if unit == "ms" else 1.0
    samples: list[dict[str, object]] = []

    for row in rows:
        key = row_key(row, by)
        if scope == "row":
            value = parse_float(row.get("rebuffering_time"))
            if not math.isfinite(value):
                value = parse_float(row.get("rebuffering"))
            if math.isfinite(value):
                samples.append({
                    "key": key,
                    "value": value * scale,
                    "group": row.get("group", ""),
                    "test_name": row.get("test_name", ""),
                    "video": "",
                    "file": row.get("_file", ""),
                })
            continue

        details = details_column(row)
        if not details:
            continue
        try:
            items = json.loads(details)
        except json.JSONDecodeError:
            continue
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            value = parse_float(item.get("rebuffering"))
            if math.isfinite(value):
                samples.append({
                    "key": key,
                    "value": value * scale,
                    "group": row.get("group", ""),
                    "test_name": row.get("test_name", ""),
                    "video": item.get("video", ""),
                    "file": row.get("_file", ""),
                })

    return samples


def fmt_float(value: float, digits: int = 3) -> str:
    if not math.isfinite(value):
        return "nan"
    return f"{value:.{digits}f}"


def format_summary_row(label: str, values: Sequence[float]) -> list[str]:
    vals = [v for v in values if math.isfinite(v)]
    mean, ci = mean_ci95(vals)
    zero = sum(1 for v in vals if abs(v) <= 1e-12)
    n = len(vals)
    zero_pct = 100.0 * zero / n if n else 0.0
    return [
        label,
        str(n),
        f"{fmt_float(mean)} ± {fmt_float(ci)}",
        fmt_float(stddev(vals)),
        f"{zero_pct:.1f}",
        fmt_float(percentile(vals, 50)),
        fmt_float(percentile(vals, 75)),
        fmt_float(percentile(vals, 90)),
        fmt_float(percentile(vals, 95)),
        fmt_float(percentile(vals, 99)),
        fmt_float(max(vals) if vals else math.nan),
    ]


def print_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    if not rows:
        return
    widths = [
        max(len(str(row[i])) for row in [headers, *rows])
        for i in range(len(headers))
    ]

    def fmt(row: Sequence[str]) -> str:
        cells = [str(row[0]).ljust(widths[0])]
        cells.extend(str(row[i]).rjust(widths[i]) for i in range(1, len(row)))
        return "  ".join(cells)

    print(fmt(headers))
    print(fmt(["-" * w for w in widths]))
    for row in rows:
        print(fmt(row))


def default_buckets(unit: str) -> list[float]:
    if unit == "ms":
        return [0.0, 1.0, 5.0, 10.0, 50.0, 100.0, 200.0, 500.0,
                1000.0, 2000.0, 5000.0]
    return [0.0, 0.001, 0.005, 0.01, 0.05, 0.1, 0.2, 0.5, 1.0, 2.0, 5.0]


def parse_buckets(text: str | None, unit: str) -> list[float]:
    if not text:
        return default_buckets(unit)
    buckets = []
    for part in text.split(","):
        value = parse_float(part.strip())
        if math.isfinite(value):
            buckets.append(value)
    buckets = sorted(set(buckets))
    if not buckets:
        raise ValueError("--buckets did not contain any numeric bounds")
    return buckets


def hist_bucket_label(index: int, buckets: Sequence[float]) -> str:
    if index == 0:
        return f"<= {buckets[0]:g}"
    if index < len(buckets):
        return f"({buckets[index - 1]:g}, {buckets[index]:g}]"
    return f"> {buckets[-1]:g}"


def histogram_rows(samples: Sequence[dict[str, object]],
                   buckets: Sequence[float]) -> list[list[str]]:
    by_key: dict[str, list[float]] = {}
    for sample in samples:
        by_key.setdefault(str(sample["key"]), []).append(float(sample["value"]))

    rows: list[list[str]] = []
    for key in sorted(by_key, key=sort_key):
        vals = by_key[key]
        counts = [0] * (len(buckets) + 1)
        for value in vals:
            idx = 0
            while idx < len(buckets) and value > buckets[idx]:
                idx += 1
            counts[idx] += 1
        total = len(vals)
        for idx, count in enumerate(counts):
            pct = 100.0 * count / total if total else 0.0
            rows.append([key, hist_bucket_label(idx, buckets),
                         str(count), f"{pct:.2f}"])
    return rows


def sort_key(value: str) -> tuple[int, object]:
    head = value.split("-", 1)[0]
    try:
        return (0, float(head))
    except ValueError:
        return (1, value)


def print_summary(samples: Sequence[dict[str, object]], unit: str) -> None:
    by_key: dict[str, list[float]] = {}
    for sample in samples:
        by_key.setdefault(str(sample["key"]), []).append(float(sample["value"]))

    rows = [
        format_summary_row(key, by_key[key])
        for key in sorted(by_key, key=sort_key)
    ]
    all_values = [float(s["value"]) for s in samples]
    if all_values:
        rows.append(format_summary_row("ALL", all_values))

    print_table(
        [
            "group",
            "n",
            f"mean_{unit} ± 95%CI",
            f"std_{unit}",
            "zero_pct",
            f"p50_{unit}",
            f"p75_{unit}",
            f"p90_{unit}",
            f"p95_{unit}",
            f"p99_{unit}",
            f"max_{unit}",
        ],
        rows,
    )


def print_top(samples: Sequence[dict[str, object]], top: int, unit: str) -> None:
    if top <= 0:
        return
    ordered = sorted(samples, key=lambda s: float(s["value"]), reverse=True)
    rows: list[list[str]] = []
    for sample in ordered[:top]:
        rows.append([
            str(sample["key"]),
            fmt_float(float(sample["value"])),
            str(sample.get("group", "")),
            str(sample.get("test_name", "")),
            str(sample.get("video", "")),
            Path(str(sample.get("file", ""))).name,
        ])
    if rows:
        print()
        print_table(["group", f"rebuf_{unit}", "raw_group", "test",
                     "video", "file"], rows)


def grouped_values(samples: Sequence[dict[str, object]]) -> dict[str, list[float]]:
    out: dict[str, list[float]] = {}
    for sample in samples:
        out.setdefault(str(sample["key"]), []).append(float(sample["value"]))
    return out


def plot_cdf(samples: Sequence[dict[str, object]],
             unit: str,
             out_path: str,
             percentile_to_mark: float) -> None:
    values_by_key = grouped_values(samples)
    labels = sorted(values_by_key, key=sort_key)
    if not labels:
        return

    fig, ax = plt.subplots(figsize=(7.2, 4.8))
    colors = (BASE_COLORS * ((len(labels) + len(BASE_COLORS) - 1)
                             // len(BASE_COLORS)))[:len(labels)]
    y_mark = max(0.0, min(1.0, percentile_to_mark / 100.0))

    percentile_rows: list[list[str]] = []
    for idx, label in enumerate(labels):
        vals = sorted(v for v in values_by_key[label] if math.isfinite(v))
        if not vals:
            continue
        n = len(vals)
        y = [(i + 1) / n for i in range(n)]
        color = colors[idx]
        ax.step(vals, y, where="post", linewidth=2.4, label=label,
                color=color)

        pval = percentile(vals, percentile_to_mark)
        percentile_rows.append([label, str(n), fmt_float(pval)])
        if math.isfinite(pval):
            ax.plot([pval], [y_mark], marker="o", markersize=5,
                    color=color, zorder=5)

    ax.axhline(y_mark, linestyle="--", linewidth=1.0,
               color="#BBBBBB", zorder=0)
    ax.grid(True, linestyle="-", linewidth=0.8, color="#DDDDDD", alpha=1.0)
    ax.set_ylim(0.0, 1.0)
    ax.set_xlabel(f"Rebuffering ({unit})", fontsize=22)
    ax.set_ylabel("CDF", fontsize=22)
    ax.legend(loc="lower right", fontsize=12, frameon=True)

    fig.tight_layout()
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=400)
    plt.close(fig)

    print()
    print(f"cdf_out: {out}")
    print(f"cdf_percentile: p{percentile_to_mark:g}")
    print_table(["group", "n", f"p{percentile_to_mark:g}_{unit}"],
                percentile_rows)


def main() -> None:
    args = parse_args()
    paths = expand_inputs(args.inputs)
    if not paths:
        raise SystemExit("no input files found")

    rows = [
        row for row in read_rows(paths)
        if include_row(row, args.test_name, args.max_group)
    ]
    if not rows:
        raise SystemExit("no rows matched filters")

    samples = collect_samples(rows, args.scope, args.by, args.unit)
    if not samples:
        raise SystemExit("no finite rebuffering samples found")

    print(f"inputs: {len(paths)} file(s)")
    print(f"scope: {args.scope}")
    print(f"group_by: {args.by}")
    print(f"unit: {args.unit}")
    if args.test_name.lower() != "all":
        print(f"test_name: {args.test_name}")
    if args.max_group is not None:
        print(f"max_group: {args.max_group}")
    print()

    print_summary(samples, args.unit)

    if args.hist:
        print()
        print_table(
            ["group", f"bucket_{args.unit}", "count", "pct"],
            histogram_rows(samples, parse_buckets(args.buckets, args.unit)),
        )

    print_top(samples, args.top, args.unit)

    if args.cdf_out:
        plot_cdf(samples, args.unit, args.cdf_out, args.percentile)


if __name__ == "__main__":
    main()
