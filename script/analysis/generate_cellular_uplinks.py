#!/usr/bin/env python3
"""Store fixed 20%-of-downlink cellular uplink packet traces."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Sequence, Tuple


EXP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EXP_DIR))

from paths import TRACE_SET_DIR
from experiments.traces import write_strided_packet_trace  # noqa: E402


CELLULAR_UPLINK_STRIDE = 5
DEFAULT_TRACE_ROOT = TRACE_SET_DIR


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Regenerate packaged Cell uplinks by keeping one of every five "
            "matching downlink packets."
        )
    )
    parser.add_argument(
        "trace_root",
        nargs="?",
        type=Path,
        default=DEFAULT_TRACE_ROOT,
        help="trace set containing cellular/; default: third_party/short-video_streaming_trace_set/trace_set",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify the fixed relationship without rewriting files",
    )
    return parser.parse_args()


def packet_lines(path: Path) -> List[str]:
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def cellular_pairs(trace_root: Path) -> List[Tuple[Path, Path]]:
    cellular = trace_root / "cellular"
    if not cellular.is_dir():
        raise RuntimeError(f"cellular trace directory not found: {cellular}")
    pairs = [
        (down, down.with_suffix(".up"))
        for down in sorted(cellular.glob("*.down"))
    ]
    if not pairs:
        raise RuntimeError(f"no cellular downlink traces found: {cellular}")
    missing = [up for _down, up in pairs if not up.is_file()]
    if missing:
        raise RuntimeError(f"matching cellular uplink is missing: {missing[0]}")
    return pairs


def render_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    widths = [
        max(len(headers[index]), *(len(row[index]) for row in rows))
        for index in range(len(headers))
    ]
    for row in (headers, ["-" * width for width in widths], *rows):
        print("  ".join(
            str(value).ljust(widths[index]) if index == 0
            else str(value).rjust(widths[index])
            for index, value in enumerate(row)
        ))


def main() -> None:
    args = parse_args()
    trace_root = args.trace_root.expanduser().resolve()
    pairs = cellular_pairs(trace_root)
    down_packets = 0
    up_packets = 0

    for down, up in pairs:
        down_lines = packet_lines(down)
        expected = down_lines[::CELLULAR_UPLINK_STRIDE]
        down_packets += len(down_lines)
        if args.check:
            actual = packet_lines(up)
            if actual != expected:
                raise RuntimeError(f"cellular uplink is not 20% of downlink: {up}")
        else:
            write_strided_packet_trace(
                str(down), str(up), stride=CELLULAR_UPLINK_STRIDE)
        up_packets += len(expected)

    render_table(
        ("trace_set", "cell_paths", "down_packets", "up_packets", "up/down"),
        ((
            str(trace_root),
            str(len(pairs)),
            str(down_packets),
            str(up_packets),
            f"{up_packets / down_packets:.6f}",
        ),),
    )


if __name__ == "__main__":
    main()
