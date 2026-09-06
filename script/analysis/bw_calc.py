#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
avg_bw_from_timestamps.py
---------------------------------
计算“时间戳式 trace”文件的平均带宽。
  • trace 中每一行 = 一个整数时间戳（单位默认毫秒）
  • 每行代表在该时刻可发送 1 个 MTU
  • 同一时间戳可出现多行 → 代表同 1 ms 内可发多个包

用法示例
  python3 avg_bw_from_timestamps.py trace.txt
  python3 avg_bw_from_timestamps.py trace.txt --mtu 1400
  python3 avg_bw_from_timestamps.py trace.txt --time-unit us   # 时间戳是微秒
"""
import argparse
from pathlib import Path
from statistics import mean

UNIT_SCALE = {"ms": 1e-3, "us": 1e-6, "s": 1.0}   # 转秒

def parse_args():
    p = argparse.ArgumentParser(description="Compute average bandwidth from timestamp trace")
    p.add_argument("trace", type=Path, help="trace 文件路径")
    p.add_argument("--mtu", type=int, default=1500, help="MTU 大小（字节），默认 1500")
    p.add_argument("--time-unit", choices=UNIT_SCALE, default="ms",
                   help="时间戳单位：ms/us/s，默认 ms")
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
        print("❌  文件为空！")
        return

    total_pkts = len(timestamps)
    first_ts   = min(timestamps)
    last_ts    = max(timestamps)

    # 总持续时长（加 1“时间粒度”，保证最后一个时刻被计入）
    time_span_sec = ((last_ts - first_ts) + 1) * UNIT_SCALE[args.time_unit]

    bits_total = total_pkts * args.mtu * 8
    avg_bps    = bits_total / time_span_sec
    avg_mbps   = avg_bps / 1_000_000

    print(f"Trace 行数 (发包数) : {total_pkts}")
    print(f"时间范围           : {first_ts} – {last_ts} {args.time_unit}")
    print(f"持续时长           : {time_span_sec:.6f} s")
    print(f"平均带宽           : {avg_bps:,.0f} bit/s  ({avg_mbps:.3f} Mbit/s)")

if __name__ == "__main__":
    main()