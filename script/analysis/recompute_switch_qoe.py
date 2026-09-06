#!/usr/bin/env python3
"""Recompute duration-normalized switch penalties from archived run logs."""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import shutil
import statistics
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Iterable

try:
    from scipy import stats
except Exception:
    stats = None


DURATION_RE = re.compile(r"^(?P<duration>\d+(?:\.\d+)?)s$")
LOG_RE = re.compile(r"^(?P<group>\d+)-(?P<test_name>.+)\.log$")
BACKUP_NAME = "qoe.before_switch_duration_normalization.csv"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Recompute qoe.csv switch penalties using "
            "chunk_duration / norm_duration from run_logs."
        )
    )
    parser.add_argument(
        "result_dir",
        type=Path,
        help="duration result directory or its parent, e.g. cs_*/ or cs_*/1s",
    )
    parser.add_argument("--norm-duration", type=float, default=2.0)
    parser.add_argument("--smooth-penalty", type=float, default=1.0)
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def extract_last_json_array(text: str, key: str) -> list[dict]:
    marker = f"{key}="
    marker_pos = text.rfind(marker)
    if marker_pos < 0:
        raise ValueError(f"missing {marker}")

    start = text.find("[", marker_pos + len(marker))
    if start < 0:
        raise ValueError(f"missing JSON array after {marker}")

    depth = 0
    for pos in range(start, len(text)):
        if text[pos] == "[":
            depth += 1
        elif text[pos] == "]":
            depth -= 1
            if depth == 0:
                value = json.loads(text[start : pos + 1])
                if not isinstance(value, list) or not value:
                    raise ValueError(f"invalid {key} array")
                return value
    raise ValueError(f"unterminated {key} array")


def duration_dirs(root: Path) -> list[tuple[float, Path]]:
    direct_match = DURATION_RE.match(root.name)
    if direct_match and (root / "qoe.csv").is_file():
        return [(float(direct_match.group("duration")), root)]

    found: list[tuple[float, Path]] = []
    for child in root.iterdir():
        match = DURATION_RE.match(child.name)
        if not match or not child.is_dir():
            continue
        if (child / "qoe.csv").is_file() and (child / "run_logs").is_dir():
            found.append((float(match.group("duration")), child))
    if not found:
        raise FileNotFoundError(f"no duration result directories under {root}")
    return sorted(found)


def load_log_details(run_logs: Path) -> dict[tuple[str, int], list[dict]]:
    result: dict[tuple[str, int], list[dict]] = {}
    for log_path in sorted(run_logs.glob("*.log")):
        match = LOG_RE.match(log_path.name)
        if not match:
            continue
        key = (match.group("test_name"), int(match.group("group")))
        text = log_path.read_text(encoding="utf-8", errors="replace")
        try:
            details = extract_last_json_array(text, "qoe_details")
        except (ValueError, json.JSONDecodeError) as exc:
            raise ValueError(f"{log_path}: {exc}") from exc
        if key in result:
            raise ValueError(f"duplicate run log for {key}: {log_path}")
        result[key] = details
    return result


def mean_ci95(values: Iterable[float]) -> tuple[float, float]:
    data = [value for value in values if math.isfinite(value)]
    if not data:
        return math.nan, math.nan
    mean = statistics.fmean(data)
    if len(data) == 1:
        return mean, 0.0
    critical = float(stats.t.ppf(0.975, len(data) - 1)) if stats else 1.96
    ci = critical * statistics.stdev(data) / math.sqrt(len(data))
    return mean, ci


def close_to_csv(value: str, expected: float) -> bool:
    try:
        return abs(float(value) - expected) <= 0.002
    except (TypeError, ValueError):
        return False


def normalize_details(
    details: list[dict], factor: float, smooth_penalty: float
) -> tuple[list[dict], float, float, float, float]:
    updated: list[dict] = []
    old_qoes: list[float] = []
    old_switches: list[float] = []
    new_qoes: list[float] = []
    new_switches: list[float] = []

    for detail in details:
        if "qoe" not in detail or "switch" not in detail:
            raise ValueError("qoe_details entry is missing qoe or switch")
        old_qoe = float(detail["qoe"])
        old_switch = float(detail["switch"])
        new_switch = old_switch * factor
        new_qoe = old_qoe - smooth_penalty * (new_switch - old_switch)

        item = dict(detail)
        item["qoe"] = round(new_qoe, 6)
        item["switch"] = round(new_switch, 6)
        updated.append(item)
        old_qoes.append(old_qoe)
        old_switches.append(old_switch)
        new_qoes.append(new_qoe)
        new_switches.append(new_switch)

    return (
        updated,
        statistics.fmean(old_qoes),
        statistics.fmean(old_switches),
        statistics.fmean(new_qoes),
        statistics.fmean(new_switches),
    )


def write_rows(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", newline="", dir=path.parent, delete=False
    ) as output:
        writer = csv.DictWriter(output, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
        temp_path = Path(output.name)
    temp_path.replace(path)


def recompute_directory(
    directory: Path,
    duration_s: float,
    norm_duration_s: float,
    smooth_penalty: float,
    dry_run: bool,
) -> dict[str, dict[str, list[float]]]:
    qoe_path = directory / "qoe.csv"
    logs = load_log_details(directory / "run_logs")
    factor = duration_s / norm_duration_s

    with qoe_path.open(newline="", encoding="utf-8") as source:
        reader = csv.DictReader(source)
        if not reader.fieldnames:
            raise ValueError(f"{qoe_path}: missing CSV header")
        fieldnames = list(reader.fieldnames)
        rows = list(reader)

    required = {"test_name", "group", "avg_qoe", "switch_pen", "details"}
    missing = required.difference(fieldnames)
    if missing:
        raise ValueError(f"{qoe_path}: missing columns {sorted(missing)}")

    summary: dict[str, dict[str, list[float]]] = defaultdict(
        lambda: defaultdict(list)
    )
    seen: set[tuple[str, int]] = set()
    for row in rows:
        key = (row["test_name"], int(row["group"]))
        details = logs.get(key)
        if details is None:
            raise ValueError(f"{qoe_path}: missing run log for {key}")
        seen.add(key)

        updated, old_qoe, old_switch, new_qoe, new_switch = normalize_details(
            details, factor, smooth_penalty
        )
        if not (
            close_to_csv(row["avg_qoe"], old_qoe)
            or close_to_csv(row["avg_qoe"], new_qoe)
        ):
            raise ValueError(
                f"{qoe_path}: row {key} does not match archived log "
                f"(csv={row['avg_qoe']}, log={old_qoe:.6f})"
            )

        row["avg_qoe"] = f"{new_qoe:.3f}"
        row["switch_pen"] = f"{new_switch:.3f}"
        row["details"] = json.dumps(
            updated, ensure_ascii=False, separators=(",", ":")
        )

        values = summary[key[0]]
        values["old_qoe"].append(old_qoe)
        values["new_qoe"].append(new_qoe)
        values["old_switch"].append(old_switch)
        values["new_switch"].append(new_switch)

    extra_logs = set(logs).difference(seen)
    if extra_logs:
        raise ValueError(f"{directory}: {len(extra_logs)} run logs lack CSV rows")

    if not dry_run:
        backup_path = directory / BACKUP_NAME
        if not backup_path.exists():
            shutil.copy2(qoe_path, backup_path)
        write_rows(qoe_path, fieldnames, rows)
    return summary


def format_ci(values: list[float]) -> str:
    mean, ci = mean_ci95(values)
    return f"{mean:.3f} \u00b1 {ci:.3f}"


def print_summary(
    summaries: list[tuple[float, dict[str, dict[str, list[float]]]]]
) -> None:
    headers = ["Chunk", "Test name", "n", "QoE before", "QoE after",
               "Switch before", "Switch after"]
    rows: list[list[str]] = []
    for duration_s, summary in summaries:
        for test_name in sorted(summary):
            values = summary[test_name]
            rows.append([
                f"{duration_s:g}s",
                test_name,
                str(len(values["new_qoe"])),
                format_ci(values["old_qoe"]),
                format_ci(values["new_qoe"]),
                format_ci(values["old_switch"]),
                format_ci(values["new_switch"]),
            ])

    widths = [
        max(len(row[index]) for row in [headers, *rows])
        for index in range(len(headers))
    ]
    for row_index, row in enumerate([headers, *rows]):
        cells = [row[0].ljust(widths[0]), row[1].ljust(widths[1])]
        cells.extend(row[index].rjust(widths[index]) for index in range(2, len(row)))
        print("  ".join(cells))
        if row_index == 0:
            print("  ".join("-" * width for width in widths))


def main() -> None:
    args = parse_args()
    if not math.isfinite(args.norm_duration) or args.norm_duration <= 0.0:
        raise ValueError("--norm-duration must be positive")
    if not math.isfinite(args.smooth_penalty) or args.smooth_penalty < 0.0:
        raise ValueError("--smooth-penalty must be non-negative")

    summaries = []
    for duration_s, directory in duration_dirs(args.result_dir):
        summary = recompute_directory(
            directory,
            duration_s,
            args.norm_duration,
            args.smooth_penalty,
            args.dry_run,
        )
        summaries.append((duration_s, summary))
    print_summary(summaries)


if __name__ == "__main__":
    main()
