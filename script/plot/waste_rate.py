#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Plot per-video waste rate from current qoe_test.py results.

The current result table stores one row per run and keeps per-video metrics in
the `details` JSON column.  This script expands those per-video entries and
then follows plot/assembling_delay.py's shape:
  * CDF over all per-video waste-rate samples grouped by test_name
  * mean bar chart with 95% CI

Inputs can be waste_rate.csv files, stats_* result directories, parent
directories containing stats_* subdirectories, or glob patterns.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from collections import defaultdict
from typing import Any, Dict, Iterable, List, Set, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib as mpl
from matplotlib import font_manager, ticker
from matplotlib.patches import Patch
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import stats


mpl.rcParams["font.size"] = 18
mpl.rcParams["axes.linewidth"] = 1.2
mpl.rcParams["hatch.linewidth"] = 2.0
mpl.rcParams["font.family"] = "serif"
mpl.rcParams["font.serif"] = ["Times New Roman", "Times", "serif"]

font_path = (__file__.rsplit("/", 1)[0] + "/Times New Roman.ttf")
try:
    font_manager.fontManager.addfont(font_path)
    mpl.rcParams["font.family"] = font_manager.FontProperties(fname=font_path).get_name()
except Exception:
    pass

BASE_COLORS = [
    "#FF6B6B", "#FFD93D", "#6BCF7F", "#4ECDC4",
    "#45B7D1", "#96CEB4", "#FFEAA7", "#DDA0DD",
]
BASE_HATCHES = ["", "///", "...", "xxx", "\\\\\\", "+++", "ooo", "|||"]

LABEL_ORDER = [
    "Amphi",
    "DA-S", "DE-S", "OR-S",
    "Dashlet-MinRTT", "DeLoad-MinRTT", "Gamora-MinRTT", "OR-M",
    "Dashlet-XLINK", "DeLoad-XLINK", "Gamora-XLINK", "OR-X",
    "Dashlet-Chorus", "DeLoad-Chorus", "Gamora-Chorus", "OR-C",
    "SS-SP", "SS-MinRTT", "SS-XLINK",
    "RR-SP", "RR-MinRTT", "RR-XLINK",
    "PO-SP", "PO-MinRTT", "PO-XLINK",
]

LABEL_ALIASES = {
    "AMPHI": "Amphi",
    "amphi": "Amphi",
    "DA-M": "Dashlet-MinRTT",
    "DA-X": "Dashlet-XLINK",
    "DA-C": "Dashlet-Chorus",
    "DE-M": "DeLoad-MinRTT",
    "DE-X": "DeLoad-XLINK",
    "DE-C": "DeLoad-Chorus",
    "GA-M": "Gamora-MinRTT",
    "GA-X": "Gamora-XLINK",
    "GA-C": "Gamora-Chorus",
}
LABEL_ALIASES_CASEFOLD = {
    alias.casefold(): canonical for alias, canonical in LABEL_ALIASES.items()
}

CUSTOM_STYLE = {
    "Amphi":     {"color": (238/255, 22/255, 22/255),   "hatch": "",     "white_bg": False},
    "DA-S":      {"color": (127/255, 127/255, 127/255), "hatch": "///",  "white_bg": True},
    "DE-S":      {"color": (8/255, 126/255, 210/255),   "hatch": "...",  "white_bg": True},
    "OR-S":      {"color": (132/255, 19/255, 238/255),  "hatch": "xx",   "white_bg": True},
    "Dashlet-MinRTT": {"color": (254/255, 122/255, 6/255), "hatch": "\\\\\\\\", "white_bg": True},
    "DeLoad-MinRTT":  {"color": (11/255, 174/255, 11/255), "hatch": "++",   "white_bg": True},
    "Gamora-MinRTT":  {"color": "#264653",                "hatch": "--",   "white_bg": True},
    "OR-M":      {"color": (8/255, 193/255, 213/255),   "hatch": "oo",   "white_bg": True},
    "Dashlet-XLINK":  {"color": (127/255, 72/255, 61/255), "hatch": "",     "white_bg": False},
    "DeLoad-XLINK":   {"color": (213/255, 213/255, 7/255), "hatch": "*",    "white_bg": True},
    "Gamora-XLINK":   {"color": "#e76f51",                "hatch": "..",   "white_bg": True},
    "OR-X":      {"color": (232/255, 82/255, 187/255),  "hatch": "|||",  "white_bg": True},
    "Dashlet-Chorus": {"color": "#1f77b4", "hatch": "//", "white_bg": True},
    "DeLoad-Chorus":  {"color": "#111111", "hatch": "xx", "white_bg": True},
    "Gamora-Chorus":  {"color": "#2a9d8f", "hatch": "++", "white_bg": True},
    "OR-C":            {"color": "#9467bd", "hatch": "OO", "white_bg": True},
    "SS-SP":     {"color": (127/255, 127/255, 127/255), "hatch": "///",  "white_bg": True},
    "SS-MinRTT": {"color": (8/255, 126/255, 210/255),   "hatch": "...",  "white_bg": True},
    "SS-XLINK":  {"color": (127/255, 72/255, 61/255),   "hatch": "xx",   "white_bg": True},
    "RR-SP":     {"color": (254/255, 122/255, 6/255),   "hatch": "\\\\\\\\", "white_bg": True},
    "RR-MinRTT": {"color": (132/255, 19/255, 238/255),  "hatch": "++",   "white_bg": True},
    "RR-XLINK":  {"color": (11/255, 174/255, 11/255),   "hatch": "oo",   "white_bg": True},
    "PO-SP":     {"color": (232/255, 82/255, 187/255),  "hatch": "",     "white_bg": False},
    "PO-MinRTT": {"color": (8/255, 193/255, 213/255),   "hatch": "*",    "white_bg": True},
    "PO-XLINK":  {"color": (213/255, 213/255, 7/255),   "hatch": "|||",  "white_bg": True},
}


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description="Plot CDF and mean±95%CI bar chart for per-video waste rate."
    )
    ap.add_argument(
        "inputs", nargs="+",
        help="waste_rate.csv files, stats_* directories, parent directories, or glob patterns",
    )
    ap.add_argument("-p", "--percentile", type=float, default=99.0,
                    help="percentile to annotate on the CDF, default 99")
    ap.add_argument("--cdf-out", default="result_waste_rate_cdf.png",
                    help="CDF output file")
    ap.add_argument("--bar-out", default="result_waste_rate_bar.png",
                    help="bar chart output file")
    ap.add_argument("--style", choices=["amphi", "plain"], default="amphi",
                    help="plot style, default amphi")
    ap.add_argument("--details-col-name", default="details",
                    help="JSON details column name, default details; falls back to waste_details")
    ap.add_argument("--avg-col-name", default="avg_waste_rate",
                    help="fallback row-level waste-rate column, default avg_waste_rate")
    ap.add_argument("--row-level", action="store_true",
                    help="use row-level avg_waste_rate instead of expanding per-video details")
    return ap.parse_args()


def clamp01(v: float) -> float:
    return max(0.0, min(1.0, v))


def expand_inputs(inputs: List[str]) -> List[str]:
    paths: Set[str] = set()
    for item in inputs:
        matched = glob.glob(item)
        if not matched:
            matched = [item]

        for path in matched:
            if os.path.isdir(path):
                cand = os.path.join(path, "waste_rate.csv")
                if os.path.isfile(cand):
                    paths.add(cand)
                else:
                    for f in glob.glob(os.path.join(path, "**", "waste_rate.csv"),
                                       recursive=True):
                        paths.add(f)
            elif os.path.isfile(path):
                paths.add(path)
            else:
                print(f"[WARN] input not found: {path}", file=sys.stderr)

    return sorted(paths)


def label_of(test_name: object) -> str:
    label = str(test_name).strip()
    label = LABEL_ALIASES_CASEFOLD.get(label.casefold(), label)
    if label.casefold().startswith("deload"):
        label = f"DeLoad{label[6:]}"
    if label in CUSTOM_STYLE or label in LABEL_ORDER:
        return label

    # Legacy result files sometimes prefix the real mode with a run/config name.
    suffix = label.rsplit("_", 1)[-1]
    suffix = LABEL_ALIASES_CASEFOLD.get(suffix.casefold(), suffix)
    if suffix.casefold().startswith("deload"):
        suffix = f"DeLoad{suffix[6:]}"
    if suffix in CUSTOM_STYLE or suffix in LABEL_ORDER:
        return suffix
    return label


def ordered_labels(labels: Iterable[str]) -> List[str]:
    present = set(labels)
    ordered = [label for label in LABEL_ORDER if label in present]
    ordered += sorted(label for label in present if label not in set(LABEL_ORDER))
    return ordered


def ordered_agg(agg: Dict[str, List[float]]) -> Dict[str, List[float]]:
    return {label: agg[label] for label in ordered_labels(agg.keys())}


def get_style(label: str, idx: int, style: str) -> Tuple[Any, str, bool]:
    if style == "amphi" and label in CUSTOM_STYLE:
        s = CUSTOM_STYLE[label]
        return s["color"], str(s["hatch"]), bool(s.get("white_bg", False))

    color = BASE_COLORS[idx % len(BASE_COLORS)]
    hatch = BASE_HATCHES[idx % len(BASE_HATCHES)]
    return color, hatch, False


def parse_details_cell(cell: object) -> Iterable[float]:
    if cell is None:
        return []
    if isinstance(cell, float) and pd.isna(cell):
        return []

    try:
        items = json.loads(str(cell))
    except Exception:
        return []

    if not isinstance(items, list):
        return []

    vals: List[float] = []
    for item in items:
        if not isinstance(item, dict) or "waste_rate" not in item:
            continue
        try:
            v = float(item["waste_rate"])
        except Exception:
            continue
        if np.isfinite(v):
            vals.append(clamp01(v))
    return vals


def load_waste_rates(files: List[str],
                     details_col_name: str,
                     avg_col_name: str,
                     row_level: bool) -> Dict[str, List[float]]:
    agg: Dict[str, List[float]] = defaultdict(list)

    for path in files:
        try:
            df = pd.read_csv(path)
        except Exception as e:
            print(f"[WARN] read failed {path}: {e}", file=sys.stderr)
            continue

        if "test_name" not in df.columns:
            print(f"[WARN] {os.path.basename(path)} missing ['test_name'], skipped",
                  file=sys.stderr)
            continue

        if row_level:
            col = avg_col_name
            if col not in df.columns and "waste_rate" in df.columns:
                col = "waste_rate"
            if col not in df.columns:
                print(f"[WARN] {os.path.basename(path)} missing ['{avg_col_name}'], skipped",
                      file=sys.stderr)
                continue
            for tn, raw in zip(df["test_name"], df[col]):
                try:
                    v = float(raw)
                except Exception:
                    continue
                if np.isfinite(v):
                    agg[label_of(tn)].append(clamp01(v))
            continue

        col = details_col_name
        if col not in df.columns and "waste_details" in df.columns:
            col = "waste_details"
        if col not in df.columns:
            print(f"[WARN] {os.path.basename(path)} missing ['{details_col_name}'], skipped",
                  file=sys.stderr)
            continue

        for tn, cell in zip(df["test_name"], df[col]):
            agg[label_of(tn)].extend(parse_details_cell(cell))

    return agg


def plot_cdf(agg: Dict[str, List[float]],
             percentile: float,
             out_png: str,
             style: str) -> Dict[str, float]:
    fig, ax = plt.subplots(figsize=(6, 4))
    perc_vals: Dict[str, float] = {}
    y_p = np.clip(percentile / 100.0, 0.0, 1.0)
    offset_step = 0.15

    labels = ordered_labels(agg.keys())
    for i, label in enumerate(labels):
        vals = agg[label]
        vs = np.sort(np.asarray(vals, dtype=float))
        if vs.size == 0:
            continue

        y = np.arange(1, len(vs) + 1) / len(vs)
        color, _hatch, _white_bg = get_style(label, i, style)
        lw = 3.4 if label == "Amphi" else 2.8
        line = ax.step(vs, y, where="post", linewidth=lw,
                       color=color, label=label)[0]

        x_p = float(np.percentile(vs, percentile))
        perc_vals[label] = x_p
        y_annot = max(min(y_p - i * offset_step, 0.95), 0.05)

        color = line.get_color()
        marker = "*" if label == "Amphi" else "o"
        marker_size = 12 if label == "Amphi" else 8
        ax.plot(x_p, y_p, marker=marker, markersize=marker_size,
                color=color, zorder=5)
        ax.annotate(
            f"{x_p:.3f}",
            xy=(x_p, y_annot),
            ha="center", va="top",
            fontsize=18, color=color,
            bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none", alpha=0.6),
        )

    ax.set_xlim(0.0, 1.0)
    ax.set_ylim(0.0, 1.0)
    ax.xaxis.set_major_locator(ticker.MultipleLocator(0.2))
    ax.xaxis.set_major_formatter(ticker.FormatStrFormatter("%.1f"))
    ax.yaxis.set_major_locator(ticker.MultipleLocator(0.2))
    ax.yaxis.set_major_formatter(ticker.FormatStrFormatter("%.1f"))
    ax.grid(True, which="major", axis="both", linestyle="-",
            linewidth=1.0, color="#DDDDDD", alpha=1.0)
    ax.axhline(y_p, linestyle="--", linewidth=1.2, color="#BBBBBB")
    ax.legend(loc="lower right", fontsize=18, frameon=True)
    ax.set_xlabel("Waste Rate", fontsize=28)
    ax.set_ylabel("CDF", fontsize=32)

    fig.tight_layout()
    fig.savefig(out_png, dpi=500)
    plt.close(fig)
    return perc_vals


def calc_stats(agg: Dict[str, List[float]]) -> pd.DataFrame:
    recs = []
    for label, vals in ordered_agg(agg).items():
        vs = np.asarray(vals, dtype=float)
        if vs.size == 0:
            continue
        mean = float(vs.mean())
        if vs.size > 1:
            sd = float(vs.std(ddof=1))
            sem = sd / np.sqrt(vs.size)
            half = float(stats.t.ppf(0.975, vs.size - 1) * sem)
        else:
            half = 0.0
        recs.append((label, mean, mean - half, mean + half, int(vs.size)))

    df = pd.DataFrame(recs, columns=["label", "mean", "ci_lo", "ci_hi", "n"])
    if df.empty:
        return df
    df.set_index("label", inplace=True)
    return df


def draw_bar(ax, xpos: float, height: float, width: float,
             color: Any, hatch: str, white_bg: bool) -> None:
    border_lw, hatch_lw = 1.5, 2.0
    if hatch == "" and not white_bg:
        ax.bar(xpos, height, width, facecolor=color,
               edgecolor="black", linewidth=border_lw, alpha=0.88)
        return

    ax.bar(xpos, height, width, facecolor="white", edgecolor="none")
    ax.bar(xpos, height, width, facecolor="none", edgecolor=color,
           hatch=hatch, linewidth=hatch_lw)
    ax.bar(xpos, height, width, facecolor="none",
           edgecolor="black", linewidth=border_lw)


def plot_bar(stats_df: pd.DataFrame, out_png: str, style: str) -> None:
    labels = list(stats_df.index)
    m = len(labels)
    if m == 0:
        print("[WARN] No data for bar chart.")
        return

    fig, ax = plt.subplots(figsize=(max(6, 4 + m * 0.9), 5.4))
    g_w, bar_w = 0.8, 0.8 / m
    center = 0.0

    for i, label in enumerate(labels):
        mean, lo, hi = stats_df.loc[label, ["mean", "ci_lo", "ci_hi"]]
        x = center - g_w / 2 + i * bar_w + bar_w / 2
        color, hatch, white_bg = get_style(label, i, style)
        draw_bar(ax, x, mean, bar_w, color, hatch, white_bg)
        ax.errorbar(x, mean, yerr=[[mean - lo], [hi - mean]],
                    fmt="none", ecolor="black", capsize=5, linewidth=1.8)
        ax.text(x, min(hi * 1.02 + 1e-9, 1.03), f"{mean:.3f}",
                ha="center", va="bottom", fontsize=16)

    ax.set_xlim(-0.6, 0.6)
    ax.set_ylim(0.0, 1.05)
    ax.set_xticks([center])
    ax.set_xticklabels([""])
    ax.set_ylabel("Waste Rate Mean", fontsize=24)
    ax.grid(axis="y", linestyle="--", linewidth=1.2, alpha=0.6)

    proxies = []
    for i, label in enumerate(labels):
        color, hatch, white_bg = get_style(label, i, style)
        if hatch == "" and not white_bg:
            proxies.append(Patch(facecolor=color, edgecolor="black", label=label))
        else:
            proxies.append(Patch(facecolor="white", edgecolor=color,
                                 hatch=hatch, label=label))
    ax.legend(handles=proxies, ncol=4, loc="lower center",
              bbox_to_anchor=(0, 1.02, 1, 0.18), mode="expand",
              fontsize=16, frameon=False)

    fig.tight_layout()
    fig.savefig(out_png, dpi=500)
    plt.close(fig)


def print_quartiles(agg: Dict[str, List[float]]) -> None:
    print("\nPer-video waste-rate quartiles:")
    for label in ordered_labels(agg.keys()):
        vs = np.asarray(agg[label], dtype=float)
        if vs.size == 0:
            continue
        p25, p50, p75 = np.percentile(vs, [25, 50, 75])
        print(f"  {label}: n={vs.size}, p25={p25:.3f}, "
              f"p50={p50:.3f}, p75={p75:.3f}")


def main() -> None:
    args = parse_args()
    csv_paths = expand_inputs(args.inputs)
    if not csv_paths:
        print("No waste_rate.csv files matched.", file=sys.stderr)
        sys.exit(1)

    agg = load_waste_rates(
        csv_paths,
        details_col_name=args.details_col_name,
        avg_col_name=args.avg_col_name,
        row_level=args.row_level,
    )
    agg = {label: vals for label, vals in agg.items() if vals}
    agg = ordered_agg(agg)
    if not agg:
        print("No valid waste-rate data found.", file=sys.stderr)
        sys.exit(1)

    print_quartiles(agg)

    perc_vals = plot_cdf(agg, args.percentile, args.cdf_out, args.style)
    if perc_vals:
        print(f"\n{args.percentile}th-percentile per-video waste rate:")
        for label in ordered_labels(perc_vals.keys()):
            print(f"  {label}: {perc_vals[label]:.3f}")
        print(f"\nSaved CDF: {args.cdf_out}")

    stats_df = calc_stats(agg)
    if not stats_df.empty:
        print("\nMean per-video waste rate:")
        for label, row in stats_df.iterrows():
            print(f"  {label}: mean={row['mean']:.3f}, n={int(row['n'])}")

    plot_bar(stats_df, args.bar_out, args.style)
    print(f"Saved Bar: {args.bar_out}")


if __name__ == "__main__":
    main()
