#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
plot_dual_mm_throughput.py

Features:
  • Read two Mahimahi mm-link downlink logs, such as Wi-Fi and cellular logs.
  • Compute throughput in Mbps over 200 ms bins.
  • Plot both throughput curves in one figure.
  • Write a PNG at 500 dpi; optionally use --sec for an x-axis in seconds.

Usage examples:
  python plot_dual_mm_throughput.py wifi_down.log cell_down.log --out tp.png
  python plot_dual_mm_throughput.py wifi_down.log cell_down.log --sec --out tp_sec.png
"""

import argparse
import math
from pathlib import Path
import matplotlib.pyplot as plt

BIN_MS = 200        # Bin interval in milliseconds
BITS_PER_BYTE = 8
MBPS_DENOM = 1e6    # bits / second → Mbps

def load_log(path: str):
    """
    Parse an mm-link downlink log into (timestamps_ms, sizes_bytes).
    Two common formats are supported:
      A) "76 - 52 0"   -> t=76(ms), size=52(bytes)(the '-' is a separator placeholder)
      B) "76 52"       -> t=76(ms), size=52(bytes)
    Lines starting with '#' are skipped.
    """
    ts, sz = [], []
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            try:
                # Format A: t  -  size  ...
                if len(parts) >= 3 and parts[1] == "-":
                    t_ms = float(parts[0])
                    size_b = int(parts[2])
                # Format B: t  size
                elif len(parts) >= 2:
                    t_ms = float(parts[0])
                    size_b = int(parts[1])
                else:
                    continue
                ts.append(t_ms)
                sz.append(size_b)
            except (ValueError, IndexError):
                # Ignore invalid lines
                continue
    return ts, sz

def calc_throughput(timestamps_ms, sizes_bytes, bin_ms=BIN_MS):
    """Return (bin_starts_ms, throughput_mbps): each bin's start time and throughput."""
    if not timestamps_ms:
        return [], []
    start = min(timestamps_ms)
    end   = max(timestamps_ms)
    # Cover [start, end] inclusively; floor division aligns bins to the start
    n_bins = int(math.floor((end - start) / bin_ms)) + 1
    bins_bits = [0] * n_bins

    for t, b in zip(timestamps_ms, sizes_bytes):
        idx = int((t - start) // bin_ms)
        if 0 <= idx < n_bins:
            bins_bits[idx] += b * BITS_PER_BYTE

    # throughput = bits / bin_duration(s)
    bin_starts_ms = [start + i * bin_ms for i in range(n_bins)]
    bin_duration_s = bin_ms / 1000.0
    tp_mbps = [bits / bin_duration_s / MBPS_DENOM for bits in bins_bits]
    return bin_starts_ms, tp_mbps

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("wifi_log", help="mahimahi mm-link downlink log of Wi-Fi path")
    parser.add_argument("cell_log", help="mahimahi mm-link downlink log of cellular path")
    parser.add_argument("--sec", action="store_true",
                        help="Show x-axis in seconds instead of ms")
    parser.add_argument("--out", default="throughput.png",
                        help="Output PNG filename (default: throughput.png)")
    args = parser.parse_args()

    wifi_t, wifi_s = load_log(args.wifi_log)
    cell_t, cell_s = load_log(args.cell_log)

    wifi_bins, wifi_tp = calc_throughput(wifi_t, wifi_s)
    cell_bins, cell_tp = calc_throughput(cell_t, cell_s)

    if args.sec:
        wifi_bins = [x / 1000.0 for x in wifi_bins]
        cell_bins = [x / 1000.0 for x in cell_bins]
        x_label = "Time (s)"
    else:
        x_label = "Time (ms)"

    # Plot throughput curves with a shared style and a legend above them
    plt.figure(figsize=(10, 4.5))
    plt.plot(wifi_bins, wifi_tp, label="Wi-Fi")
    plt.plot(cell_bins, cell_tp, label="Cellular")

    plt.tick_params(axis='x', labelsize=18)
    plt.tick_params(axis='y', labelsize=18)
    plt.xlabel(x_label, fontsize=20)
    plt.ylabel("Throughput (Mbps)", fontsize=20)
    plt.grid(True, linestyle="--", alpha=0.3)
    plt.ylim(bottom=0)

    plt.legend(
        fontsize=18,
        loc="upper center",
        bbox_to_anchor=(0.5, 1.15),
        ncol=2,
        frameon=False,
        handlelength=2.5,
        labelspacing=0.8
    )

    plt.tight_layout()
    out_path = Path(args.out)
    plt.savefig(out_path, dpi=500)
    print(f"Saved figure to {out_path.resolve()}")

if __name__ == "__main__":
    main()
