#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
avg_bw_from_timestamps.py
---------------------------------
Compute average bandwidth from a packet timestamp trace.
  • Each trace line contains an integer timestamp, in milliseconds by default
  • Each line allows one MTU-sized packet to be sent at that time
  • Repeated timestamps allow multiple packets within the same millisecond

Usage examples
  python3 avg_bw_from_timestamps.py trace.txt
  python3 avg_bw_from_timestamps.py trace.txt --mtu 1400
  python3 avg_bw_from_timestamps.py trace.txt --time-unit us   # Timestamps are in microseconds
"""
import argparse
from pathlib import Path
from statistics import mean

UNIT_SCALE = {"ms": 1e-3, "us": 1e-6, "s": 1.0}   # Convert to seconds

def parse_args():
    p = argparse.ArgumentParser(description="Compute average bandwidth from timestamp trace")
    p.add_argument("trace", type=Path, help="Path to the trace file")
    p.add_argument("--mtu", type=int, default=1500, help="MTU size in bytes; default 1500")
    p.add_argument("--time-unit", choices=UNIT_SCALE, default="ms",
                   help="Timestamp unit: ms/us/s; default ms")
    return p.parse_args()

def main():
    args = parse_args()
    timestamps = []

    with args.trace.open() as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            timestamps.append(int(line))

    if not timestamps:
        print("❌  The file is empty!")
        return

    total_pkts = len(timestamps)
    first_ts   = min(timestamps)
    last_ts    = max(timestamps)

    # Total duration; add one timestamp unit to include the final timestamp
    time_span_sec = ((last_ts - first_ts) + 1) * UNIT_SCALE[args.time_unit]

    bits_total = total_pkts * args.mtu * 8
    avg_bps    = bits_total / time_span_sec
    avg_mbps   = avg_bps / 1_000_000

    print(f"Trace lines (packets) : {total_pkts}")
    print(f"Time range            : {first_ts} – {last_ts} {args.time_unit}")
    print(f"Duration              : {time_span_sec:.6f} s")
    print(f"Average bandwidth     : {avg_bps:,.0f} bit/s  ({avg_mbps:.3f} Mbit/s)")

if __name__ == "__main__":
    main()
