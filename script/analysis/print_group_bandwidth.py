#!/usr/bin/env python3
"""Summarize transport.csv bandwidth values for selected experiment groups."""

from __future__ import annotations

import argparse
import csv
import math
import statistics
from pathlib import Path
from typing import Dict, Iterable, List, Sequence, Set, Tuple

try:
    from scipy import stats
except ImportError:
    stats = None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Print bandwidth mean and 95% CI grouped by a selected column "
            "from a qoe_test.py transport.csv."
        )
    )
    parser.add_argument(
        "inputs",
        nargs="+",
        metavar="STATS",
        help=(
            "one or more stats_* directories or transport.csv files; the "
            "legacy final positional group selection is also accepted"
        ),
    )
    parser.add_argument(
        "--groups",
        default=None,
        help="group selection such as 33, 1,3,7-9; default: all",
    )
    parser.add_argument(
        "--test-name",
        action="append",
        default=[],
        help="only print this test_name; may be repeated",
    )
    parser.add_argument(
        "--by",
        default="test_name",
        metavar="COLUMN",
        help="transport.csv column used for grouping; default: test_name",
    )
    return parser.parse_args()


def parse_groups(raw: str) -> Set[int] | None:
    if raw.strip().lower() == "all":
        return None

    groups: Set[int] = set()
    for part in raw.split(","):
        token = part.strip()
        if not token:
            continue
        if "-" in token:
            left, right = token.split("-", 1)
            start, end = int(left), int(right)
            if start > end:
                raise ValueError(f"invalid descending group range: {token}")
            groups.update(range(start, end + 1))
        else:
            groups.add(int(token))

    if not groups:
        raise ValueError("no groups selected")
    if min(groups) <= 0:
        raise ValueError("group numbers must be positive")
    return groups


def resolve_transport_csv(path: Path) -> Path:
    transport_csv = path / "transport.csv" if path.is_dir() else path
    if not transport_csv.is_file():
        raise FileNotFoundError(f"transport.csv not found: {transport_csv}")
    return transport_csv


def split_inputs_and_groups(
    inputs: Sequence[str],
    explicit_groups: str | None,
) -> Tuple[List[Path], str]:
    """Separate multiple inputs from the legacy positional group selector."""
    if explicit_groups is not None:
        return [Path(value) for value in inputs], explicit_groups

    if len(inputs) > 1 and not Path(inputs[-1]).exists():
        try:
            parse_groups(inputs[-1])
        except ValueError:
            pass
        else:
            return [Path(value) for value in inputs[:-1]], inputs[-1]

    return [Path(value) for value in inputs], "all"


def group_number(row: Dict[str, str]) -> int | None:
    try:
        value = float(row.get("group", ""))
    except (TypeError, ValueError):
        return None
    if not value.is_integer():
        return None
    return int(value)


def load_rows(
    path: Path,
    selected_groups: Set[int] | None,
    test_names: Iterable[str],
    group_by: str,
) -> List[Dict[str, str]]:
    selected_names = {name.strip() for name in test_names if name.strip()}
    rows: List[Dict[str, str]] = []
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        columns = set(reader.fieldnames or [])
        required = {"test_name", "group", "bandwidth", group_by}
        missing = sorted(required - columns)
        if missing:
            raise KeyError(
                f"{path} missing columns: {', '.join(missing)}"
            )

        for position, row in enumerate(reader):
            group = group_number(row)
            if group is None:
                continue
            if selected_groups is not None and group not in selected_groups:
                continue
            if selected_names and row.get("test_name", "").strip() not in selected_names:
                continue
            row["group"] = str(group)
            row["_position"] = str(position)
            rows.append(row)

    rows.sort(key=lambda row: (int(row["group"]), int(row["_position"])))
    return rows


def mean_ci95(values: Sequence[float]) -> Tuple[float, float]:
    mean = statistics.fmean(values)
    if len(values) == 1:
        return mean, 0.0
    critical = float(stats.t.ppf(0.975, len(values) - 1)) if stats else 1.96
    ci = critical * statistics.stdev(values) / math.sqrt(len(values))
    return mean, ci


def aggregate_rows(
    rows: Sequence[Dict[str, str]],
    group_by: str,
) -> List[List[str]]:
    values_by_group: Dict[str, List[float]] = {}
    for row in rows:
        try:
            bandwidth = float(row.get("bandwidth", ""))
        except (TypeError, ValueError):
            continue
        if not math.isfinite(bandwidth):
            continue
        group_value = row.get(group_by, "").strip() or "-"
        values_by_group.setdefault(group_value, []).append(bandwidth)

    summary: List[List[str]] = []
    for group_value, bandwidths in values_by_group.items():
        mean, ci = mean_ci95(bandwidths)
        summary.append([
            group_value,
            str(len(bandwidths)),
            f"{mean:.3f} ± {ci:.3f}",
        ])
    return summary


def print_table(rows: Sequence[Sequence[str]], group_by: str) -> None:
    columns = [group_by, "n", "bandwidth (mean ± 95%CI)"]
    widths = [
        max(len(columns[index]), *(len(row[index]) for row in rows))
        for index in range(len(columns))
    ]

    def format_row(row: Sequence[str]) -> str:
        cells = [row[0].ljust(widths[0])]
        cells.extend(
            row[index].rjust(widths[index])
            for index in range(1, len(row))
        )
        return "  ".join(cells)

    print(format_row(columns))
    print(format_row(["-" * width for width in widths]))
    for row in rows:
        print(format_row(row))


def main() -> None:
    args = parse_args()
    input_paths, groups_raw = split_inputs_and_groups(
        args.inputs, args.groups
    )
    transport_csvs = [resolve_transport_csv(path) for path in input_paths]
    selected_groups = parse_groups(groups_raw)
    rows: List[Dict[str, str]] = []
    for source_index, transport_csv in enumerate(transport_csvs):
        source_rows = load_rows(
            transport_csv, selected_groups, args.test_name, args.by
        )
        for row in source_rows:
            row["_input_source"] = str(transport_csv.resolve())
            row["_source_index"] = str(source_index)
        rows.extend(source_rows)
    if not rows:
        raise SystemExit(
            "no matching rows in "
            f"{', '.join(map(str, transport_csvs))} for groups={groups_raw}"
        )
    summary = aggregate_rows(rows, args.by)
    if not summary:
        raise SystemExit(
            "no valid bandwidth values in "
            f"{', '.join(map(str, transport_csvs))}"
        )
    print_table(summary, args.by)


if __name__ == "__main__":
    main()
