#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
qos_assembling_delay.py
───────────────────────────────────────────────────────────────────────────────
从 result_*.csv 中提取 assembling_delay 字段（空格分隔的整数，单位 µs），
统一 /1000 转为 ms，按 test_name 聚合后：
  • 绘制 CDF（横轴对数坐标，标注给定百分位值）
  • 绘制均值柱状图（带 95% CI）

默认输入与曲线：
  • result_nsdi27/ablation_study/transport.csv
  • MS 与 MS+DS

输入支持：
  • legacy/result CSV 文件或 glob
  • 当前 qoe_test.py 结果目录 stats_*/，自动读取其中 transport.csv
  • 包含多个 stats_* 子目录的父目录，自动读取一层子目录里的 transport.csv

新增：
  • 终端打印每个 test_name 的 p25 / p50 / p75（ms）
  • 可选用 delay 列（每行一个数，单位 µs）替代 assembling_delay
  • --repeat N 只统计指定 repeat；不传时统计全部 repeat

输出：
  • delay.png
  • delay.pdf
"""

from __future__ import annotations
import argparse, glob, os, sys
import re
from collections import defaultdict
from pathlib import Path
from typing import List, Dict, Any

import matplotlib as mpl
mpl.use("Agg")
from matplotlib import ticker
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import stats
from matplotlib.patches import Patch

try:
    from plot_config import (
        ANNOTATION_FONTSIZE,
        AXIS_LABEL_FONTSIZE,
        BASE_FONT_SIZE,
        CDF_LEGEND_FONTSIZE,
        CDF_LEGEND_HANDLE_LENGTH,
        FIGURE_SIZES,
        apply_fixed_layout,
        LEGEND_FONTSIZE,
        PNG_DPI,
        XTICK_FONTSIZE,
        add_named_better_arrow as add_shared_better_arrow,
        apply_plot_style,
        bar_style,
        enable_quiet_mode,
    )
except ImportError:
    from .plot_config import (
        ANNOTATION_FONTSIZE,
        AXIS_LABEL_FONTSIZE,
        BASE_FONT_SIZE,
        CDF_LEGEND_FONTSIZE,
        CDF_LEGEND_HANDLE_LENGTH,
        FIGURE_SIZES,
        apply_fixed_layout,
        LEGEND_FONTSIZE,
        PNG_DPI,
        XTICK_FONTSIZE,
        add_named_better_arrow as add_shared_better_arrow,
        apply_plot_style,
        bar_style,
        enable_quiet_mode,
    )

# ──────────────────────────── 全局美化 ────────────────────────────
apply_plot_style()

DEFAULT_TEST_NAMES = ("MS", "MS+DS")
SUMMARY_TEST_NAMES = ("MS", "MS+DS", "MS+AS", "MS+DS+AS")
DEFAULT_INPUT = os.path.abspath(os.path.join(
    os.path.dirname(__file__), "..", "result_nsdi27", "ablation_study"
))

ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
TRANSPORT_RE = re.compile(
    r"\[(?P<ts>\d+:\d{2}:\d{3})\s+INFO Transport\].*?"
    r"Stream=(?P<stream>\d+)\s+\|\s+Video=(?P<video>-?\d+)\s+\|\s+"
    r"Chunk=(?P<chunk>-?\d+)\s+\|\s+Cost=(?P<cost>[\d.]+)s\s+\|\s+"
    r"Throughput=(?P<throughput>[\d.]+)Mbps/s\s+\|\s+"
    r"(?:Out of order=(?P<ooo>\d+)|"
    r"Bandwidth estimate=(?P<bw_est>[\d.]+)Mbps)\s+\|\s+"
    r"Delay=\[(?P<delay>[^\]]*)\]"
)
LOG_NAME_RE = re.compile(r"(?P<group>\d+)-(?P<test_name>.+)\.log$")


# ─────────────── CLI ───────────────
def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description="Plot assembling_delay CDF (log-x, annotate percentile) and mean±95%CI bar chart"
    )
    ap.add_argument(
        "inputs", nargs="*", default=[DEFAULT_INPUT],
        help=("CSV/glob，或 qoe_test.py 输出目录 stats_*；默认读取 "
              "result_nsdi27/ablation_study")
    )

    ap.add_argument("-p", "--percentile", type=float, default=90.0,
                    help="CDF 图上标注与打印的百分位（默认 90）")
    ap.add_argument(
        "--cdf-out", default="delay.png",
        help="CDF 输出路径或文件名前缀；始终同时生成 .png 和 .pdf"
    )
    ap.add_argument(
        "--bar-out", default=None,
        help="可选的均值柱状图输出文件名；默认不生成"
    )

    # ✅ 新增：选择用哪个列
    ap.add_argument("--use-delay-col", action="store_true",
                    help="用 delay 列（每行一个数，单位 µs）替代 assembling_delay（空格分隔多个数，单位 µs）")
    ap.add_argument("--delay-col-name", default="delay",
                    help="delay 列名（默认 delay），仅在 --use-delay-col 时生效")
    ap.add_argument("--assembling-col-name", default="assembling_delay",
                    help="assembling_delay 列名（默认 assembling_delay），默认模式下生效")
    ap.add_argument(
        "--test-names", default=",".join(DEFAULT_TEST_NAMES),
        help="逗号分隔的 test_name 及绘图顺序；空字符串表示全部"
    )
    ap.add_argument("--group", default=None,
                    help="只包含指定 group 的行")
    ap.add_argument("--max-group", type=int, default=None,
                    help="只包含 group <= MAX_GROUP 的行")
    ap.add_argument("--repeat", type=int, default=None,
                    help="只统计指定 repeat 的延迟及 tail 日志；默认统计全部 repeat")
    ap.add_argument("--tail-threshold-ms", type=float, default=0.0,
                    help="打印日志中 assembling delay 大于该阈值的 Transport 行；<=0 关闭")
    ap.add_argument("--log-dir", default=None,
                    help="xplayer_log 目录；默认使用 script/xplayer_log")
    ap.add_argument("--tail-limit", type=int, default=80,
                    help="tail report 最多打印多少条样本")
    ap.add_argument("--tail-context", type=int, default=8,
                    help="每个 tail 样本向前扫描多少行上下文")
    ap.add_argument("--quiet", action="store_true", help="只生成图片，不打印输出")

    args = ap.parse_args()
    if args.repeat is not None and args.repeat < 1:
        ap.error("--repeat must be a positive integer")
    return args


def resolve_input_paths(inputs: List[str]) -> List[str]:
    paths = set()

    for pat in inputs:
        matches = glob.glob(pat)
        if not matches and os.path.exists(pat):
            matches = [pat]

        for p in matches:
            if os.path.isdir(p):
                direct = os.path.join(p, "transport.csv")
                if os.path.isfile(direct):
                    paths.add(direct)
                    continue

                for child in glob.glob(os.path.join(p, "*", "transport.csv")):
                    if os.path.isfile(child):
                        paths.add(child)
            elif os.path.isfile(p):
                paths.add(p)

    return sorted(paths)


# ─────────────── 数据载入 ───────────────
def filter_group_rows(df: pd.DataFrame,
                      group: str | None,
                      max_group: int | None,
                      path: str,
                      repeat: int | None = None) -> pd.DataFrame:
    if group is None and max_group is None and repeat is None:
        return df
    if (group is not None or max_group is not None) and "group" not in df.columns:
        raise KeyError(f"{path} missing required column: group")

    keep = pd.Series(True, index=df.index)
    if group is not None:
        group_values = pd.to_numeric(df["group"], errors="coerce")
        try:
            target_group = float(group)
            keep &= group_values == target_group
        except ValueError:
            keep &= df["group"].astype(str) == str(group)

    if max_group is not None:
        group_values = pd.to_numeric(df["group"], errors="coerce")
        keep &= group_values <= max_group

    if repeat is not None:
        if repeat < 1:
            raise ValueError("--repeat must be a positive integer")
        if "repeat" not in df.columns:
            raise KeyError(f"{path} missing required column: repeat")
        keep &= pd.to_numeric(df["repeat"], errors="coerce") == repeat

    return df[keep].copy()


def load_delays(files: List[str],
                use_delay_col: bool,
                delay_col_name: str,
                assembling_col_name: str,
                group: str | None,
                max_group: int | None,
                repeat: int | None = None) -> Dict[str, List[float]]:
    agg: Dict[str, List[float]] = defaultdict(list)

    for f in files:
        try:
            df = pd.read_csv(f)
        except Exception as e:
            print(f"[WARN] 读取失败 {f}: {e}", file=sys.stderr)
            continue

        df = filter_group_rows(df, group, max_group, f, repeat)
        if df.empty:
            continue

        # 必备列
        if "test_name" not in df.columns:
            print(f"[WARN] {os.path.basename(f)} 缺少字段 ['test_name']，已跳过", file=sys.stderr)
            continue

        if use_delay_col:
            if delay_col_name not in df.columns:
                print(f"[WARN] {os.path.basename(f)} 缺少字段 ['{delay_col_name}']，已跳过", file=sys.stderr)
                continue

            # delay：每行一个数（可能是 str/float/int），单位 µs -> ms
            series = df[delay_col_name]
            for tn, v in zip(df["test_name"], series):
                if pd.isna(v):
                    continue
                try:
                    x = float(v)
                    if not np.isfinite(x):
                        continue
                    agg[tn].append(x / 1000.0)
                except Exception:
                    # 某些情况下可能是 "1234 " 这种字符串
                    try:
                        s = str(v).strip()
                        if s == "":
                            continue
                        x = float(s)
                        if np.isfinite(x):
                            agg[tn].append(x / 1000.0)
                    except Exception:
                        continue
        else:
            if assembling_col_name not in df.columns:
                print(f"[WARN] {os.path.basename(f)} 缺少字段 ['{assembling_col_name}']，已跳过", file=sys.stderr)
                continue

            # assembling_delay：每行空格分隔多个整数 µs
            for tn, delays_str in zip(df["test_name"], df[assembling_col_name].fillna("")):
                if isinstance(delays_str, str):
                    for x in delays_str.split():
                        # 你原逻辑：只收集纯数字
                        if x.isdigit():
                            agg[tn].append(int(x) / 1000.0)  # µs -> ms

    return agg


def select_test_names(agg_ms: Dict[str, List[float]],
                      value: str) -> Dict[str, List[float]]:
    names = [name.strip() for name in value.split(",") if name.strip()]
    if not names:
        return dict(agg_ms)

    selected: Dict[str, List[float]] = {}
    for name in names:
        if name in agg_ms:
            selected[name] = agg_ms[name]
        else:
            print(f"[WARN] test_name not found: {name}", file=sys.stderr)
    return selected


def select_summary_test_names(
    agg_ms: Dict[str, List[float]],
) -> Dict[str, List[float]]:
    return {
        name: agg_ms[name]
        for name in SUMMARY_TEST_NAMES
        if name in agg_ms
    }


def percentile_values(
    agg_ms: Dict[str, List[float]],
    percentile: float,
) -> Dict[str, float]:
    return {
        label: float(np.percentile(np.asarray(values, dtype=float), percentile))
        for label, values in agg_ms.items()
        if values
    }


def png_pdf_paths(output: str) -> tuple[Path, Path]:
    path = Path(output)
    if path.suffix.lower() in {".png", ".pdf"}:
        path = path.with_suffix("")
    return path.with_suffix(".png"), path.with_suffix(".pdf")


def add_better_arrow(ax: Any) -> None:
    add_shared_better_arrow(ax, "assembling_delay")


# ─────────────── CDF 绘图（带百分位标注） ───────────────
def plot_cdf(agg_ms: Dict[str, List[float]],
             perc_to_print: float,
             output: str) -> tuple[Dict[str, float], Path, Path]:
    fig, ax = plt.subplots(figsize=FIGURE_SIZES["cdf"])

    perc_vals = {}
    y_p = np.clip(perc_to_print / 100.0, 0.0, 1.0)

    for i, (lb, vals) in enumerate(agg_ms.items()):
        vs = np.sort(np.asarray(vals, dtype=float))
        if vs.size == 0:
            continue
        y = np.arange(1, len(vs) + 1) / len(vs)

        color = bar_style(lb)[0]
        linestyle = "--" if i == 0 else "-"
        marker = "o" if i == 0 else "s"
        ax.step(
            vs, y, where="post", linewidth=7, label=lb,
            linestyle=linestyle, color=color,
        )

        x_p = float(np.percentile(vs, perc_to_print))
        perc_vals[lb] = x_p
        ax.plot(
            x_p, y_p, marker=marker, markersize=15,
            color=color, zorder=5,
        )

        if i == 0:
            ax.annotate(
                f"{x_p:.0f}",
                xy=(x_p, y_p),
                xytext=(8, -18),
                textcoords="offset points",
                ha="left",
                va="top",
                fontsize=ANNOTATION_FONTSIZE,
                color=color,
                zorder=6,
                bbox={"facecolor": "white", "edgecolor": "none", "pad": 0.05},
            )
        else:
            ax.annotate(
                f"{x_p:.0f}",
                xy=(x_p, y_p),
                xycoords="data",
                xytext=(-8, -42),
                textcoords="offset points",
                ha="right",
                va="top",
                fontsize=ANNOTATION_FONTSIZE,
                color=color,
                zorder=6,
                bbox={"facecolor": "white", "edgecolor": "none", "pad": 0.05},
            )

    ax.set_xscale("log")
    ticks = [1e-2, 1e0, 1e2, 1e4]
    ax.xaxis.set_major_locator(ticker.FixedLocator(ticks))
    ax.xaxis.set_major_formatter(ticker.LogFormatterMathtext(base=10))
    ax.xaxis.set_minor_locator(ticker.NullLocator())
    ax.tick_params(axis="both", which="major", labelsize=XTICK_FONTSIZE)
    ax.grid(
        True, which="major", axis="both", linestyle="-",
        linewidth=1.0, color="#DDDDDD", alpha=1.0,
    )
    ax.set_ylim(0.0, 1.0)
    ax.yaxis.set_major_locator(
        ticker.FixedLocator([0.0, 0.2, 0.4, 0.6, 0.8, 1.0])
    )
    ax.yaxis.set_major_formatter(ticker.FormatStrFormatter("%.1f"))

    add_better_arrow(ax)

    ax.axhline(y_p, linestyle="--", linewidth=3.4, color="#696969")
    ax.text(
        0.02,
        0.68,
        f"{perc_to_print:g}%",
        transform=ax.transAxes,
        va="top",
        ha="left",
        fontsize=ANNOTATION_FONTSIZE,
        color="#000000",
        zorder=6,
        bbox={"facecolor": "white", "edgecolor": "none", "pad": 0.05},
    )

    legend = ax.legend(
        loc="upper left",
        fontsize=CDF_LEGEND_FONTSIZE,
        handlelength=CDF_LEGEND_HANDLE_LENGTH,
        frameon=True,
        framealpha=1.0,
        facecolor="white",
        borderaxespad=0.25,
    )
    legend.set_zorder(10)
    ax.set_ylabel("CDF", fontsize=AXIS_LABEL_FONTSIZE)

    apply_fixed_layout(fig, "cdf")
    png_path, pdf_path = png_pdf_paths(output)
    fig.savefig(png_path, dpi=PNG_DPI)
    fig.savefig(pdf_path)
    plt.close(fig)
    return perc_vals, png_path, pdf_path


# ─────────────── 均值柱状图 ───────────────
def calc_stats(agg_ms: Dict[str, List[float]]) -> pd.DataFrame:
    recs = []
    for lb, vals in agg_ms.items():
        vs = np.asarray(vals, dtype=float)
        if vs.size == 0:
            continue
        n = vs.size
        mean = float(vs.mean())
        if n > 1:
            sd   = float(vs.std(ddof=1))
            sem  = sd / np.sqrt(n)
            t95  = stats.t.ppf(0.975, n - 1)
            half = t95 * sem
        else:
            half = 0.0
        p25, p50, p75, p90, p95 = np.percentile(vs, [25, 50, 75, 90, 95])
        recs.append((lb, n, mean, half, mean - half, mean + half,
                     p25, p50, p75, p90, p95))
    df = pd.DataFrame(
        recs,
        columns=[
            "label", "n", "mean", "ci95", "ci_lo", "ci_hi",
            "p25", "p50", "p75", "p90", "p95",
        ]
    )
    df.set_index("label", inplace=True)
    return df.sort_index()


def draw_bar(ax, xpos: float, height: float, width: float,
             color: str, hatch: str) -> None:
    border_lw, hatch_lw = 1.5, 2.0
    if hatch == '':
        ax.bar(xpos, height, width,
               facecolor=color, edgecolor='black', linewidth=border_lw)
    else:
        ax.bar(xpos, height, width, facecolor='white', edgecolor='none')
        ax.bar(xpos, height, width, facecolor='none', edgecolor=color,
               hatch=hatch, linewidth=hatch_lw)
        ax.bar(xpos, height, width, facecolor='none', edgecolor='black',
               linewidth=border_lw)


def plot_bar(stats_df: pd.DataFrame, out_png: str) -> None:
    labels = list(stats_df.index)
    m = len(labels)
    if m == 0:
        print("[WARN] No data for bar chart.")
        return

    styles = [bar_style(label) for label in labels]
    color_list = [color for color, _hatch in styles]
    hatch_list = [hatch for _color, hatch in styles]

    fig, ax = plt.subplots(figsize=(4 + m*1.2, 6))
    g_w, bar_w = 0.8, 0.8 / m
    center = 0.0

    for i, lb in enumerate(labels):
        mean, lo, hi = stats_df.loc[lb, ["mean", "ci_lo", "ci_hi"]]
        x = center - g_w/2 + i*bar_w + bar_w/2
        draw_bar(ax, x, mean, bar_w, color_list[i], hatch_list[i])
        ax.errorbar(x, mean, yerr=[[mean - lo], [hi - mean]],
                    fmt='none', ecolor='black', capsize=5, linewidth=1.8)
        ax.text(x, (hi if hi > 0 else mean) * 1.02 + 1e-9,
                f"{mean:.3f}", ha='center', va='bottom',
                fontsize=BASE_FONT_SIZE)

    ax.set_xlim(-0.6, 0.6)
    ax.set_xticks([center])
    ax.set_xticklabels([''])
    ax.set_ylabel(
        "Assembling Delay Mean (ms)", fontsize=AXIS_LABEL_FONTSIZE
    )
    ymax = float(stats_df["ci_hi"].max()) if not stats_df.empty else 1.0
    ax.set_ylim(0, ymax * 1.15 if ymax > 0 else 1.0)
    ax.grid(axis='y', linestyle='--', linewidth=1.2, alpha=0.6)

    proxies = []
    for c, h, lbl in zip(color_list, hatch_list, labels):
        if h == '':
            proxies.append(Patch(facecolor=c, edgecolor='black', label=lbl))
        else:
            proxies.append(Patch(facecolor='white', edgecolor=c, hatch=h, label=lbl))
    ax.legend(handles=proxies, ncol=4, loc='lower center',
              bbox_to_anchor=(0, 1.02, 1, 0.18), mode='expand',
              fontsize=LEGEND_FONTSIZE, frameon=False)

    fig.tight_layout()
    fig.savefig(out_png, dpi=PNG_DPI)
    plt.close(fig)


def print_table(headers: List[str], rows: List[List[str]]) -> None:
    widths = [
        max(len(str(row[i])) for row in [headers] + rows)
        for i in range(len(headers))
    ]

    def fmt_row(row: List[str]) -> str:
        cells = [str(row[0]).ljust(widths[0])]
        cells.extend(str(row[i]).rjust(widths[i]) for i in range(1, len(row)))
        return "  ".join(cells)

    print(fmt_row(headers))
    print(fmt_row(["-" * width for width in widths]))
    for row in rows:
        print(fmt_row(row))


def clean_log_line(line: str) -> str:
    return ANSI_ESCAPE_RE.sub("", line).rstrip("\n")


def default_log_dir() -> str:
    return os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "xplayer_log")
    )


def parse_log_name(path: str) -> tuple[str, str]:
    name = os.path.basename(path)
    m = LOG_NAME_RE.match(name)
    if not m:
        return "", name[:-4] if name.endswith(".log") else name
    return m.group("group"), m.group("test_name")


def context_summary(lines: List[str], idx: int, context: int) -> str:
    start = max(0, idx - context)
    interesting = []
    for line in lines[start:idx]:
        if ("CLIENT QoE Allocation" in line
            or "SERVER QoE Allocation" in line
            or "INFO SMDP" in line
            or "SERVER QoE Sched" in line):
            interesting.append(line.strip())
    if not interesting:
        return ""
    return " || ".join(interesting[-3:])


def collect_tail_events(log_dir: str,
                        threshold_ms: float,
                        context: int,
                        repeat: int | None = None) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    if not os.path.isdir(log_dir):
        print(f"[WARN] log dir not found: {log_dir}", file=sys.stderr)
        return events

    for path in sorted(glob.glob(os.path.join(log_dir, "*.log"))):
        if repeat is not None:
            match = re.search(r"-r(\d+)\.log$", os.path.basename(path))
            # qoe_test omits the -rN suffix for a single-repeat run.
            log_repeat = int(match.group(1)) if match else 1
            if log_repeat != repeat:
                continue
        group, test_name = parse_log_name(path)
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                lines = [clean_log_line(line) for line in f]
        except Exception as e:
            print(f"[WARN] read log failed {path}: {e}", file=sys.stderr)
            continue

        for idx, line in enumerate(lines):
            m = TRANSPORT_RE.search(line)
            if not m:
                continue
            delays_us = [int(x) for x in re.findall(r"\d+", m.group("delay"))]
            delays_ms = [v / 1000.0 for v in delays_us]
            over = [v for v in delays_ms if v > threshold_ms]
            if not over:
                continue
            events.append({
                "test_name": test_name,
                "group": group,
                "line": idx + 1,
                "ts": m.group("ts"),
                "stream": int(m.group("stream")),
                "video": int(m.group("video")),
                "chunk": int(m.group("chunk")),
                "cost": float(m.group("cost")),
                "throughput": float(m.group("throughput")),
                "ooo": int(m.group("ooo")) if m.group("ooo") else None,
                "bw_est": (float(m.group("bw_est"))
                           if m.group("bw_est") else None),
                "max_delay": max(delays_ms) if delays_ms else 0.0,
                "over_count": len(over),
                "delays": " ".join(f"{v:.3f}" for v in delays_ms),
                "context": context_summary(lines, idx, context),
            })

    events.sort(key=lambda e: e["max_delay"], reverse=True)
    return events


def print_tail_report(log_dir: str,
                      threshold_ms: float,
                      limit: int,
                      context: int,
                      repeat: int | None = None) -> None:
    if threshold_ms <= 0.0:
        return

    events = collect_tail_events(log_dir, threshold_ms, context, repeat)
    print(f"\nAssembling delay tail report (> {threshold_ms:.3f} ms):")
    if not events:
        print("No tail events found.")
        return

    by_test: Dict[str, List[float]] = defaultdict(list)
    for e in events:
        by_test[str(e["test_name"])].append(float(e["max_delay"]))

    summary_rows = []
    for test_name, vals in sorted(by_test.items()):
        vs = np.asarray(vals, dtype=float)
        summary_rows.append([
            test_name,
            str(vs.size),
            f"{vs.mean():.3f}",
            f"{np.percentile(vs, 50):.3f}",
            f"{np.percentile(vs, 90):.3f}",
            f"{vs.max():.3f}",
        ])
    print_table(["test_name", "events", "mean", "p50", "p90", "max"],
                summary_rows)

    rows = []
    for e in events[:max(0, limit)]:
        rows.append([
            e["test_name"],
            e["group"],
            str(e["line"]),
            e["ts"],
            str(e["stream"]),
            f"v{e['video']}c{e['chunk']}",
            f"{e['max_delay']:.3f}",
            str(e["over_count"]),
            str(e["ooo"]) if e["ooo"] is not None else "-",
            (f"{e['bw_est']:.3f}"
             if e["bw_est"] is not None else "-"),
            f"{e['cost']:.3f}",
            f"{e['throughput']:.3f}",
            e["delays"],
        ])
    print("\nTail events:")
    print_table([
        "test_name", "group", "line", "time", "stream", "chunk",
        "max_ms", "over", "ooo", "bw_est", "cost_s", "Mbps",
        "all_delay_ms",
    ], rows)

    print("\nTail context:")
    for e in events[:max(0, min(limit, 20))]:
        if not e["context"]:
            continue
        print(
            f"- {e['test_name']} group={e['group']} line={e['line']} "
            f"stream={e['stream']} v{e['video']}c{e['chunk']} "
            f"max={e['max_delay']:.3f}ms"
        )
        print(f"  {e['context']}")


def print_summary(stats_df: pd.DataFrame,
                  perc_vals: Dict[str, float],
                  percentile: float) -> None:
    if stats_df.empty:
        return

    p_label = f"p{percentile:g}"
    headers = [
        "test_name", "n", "mean ± 95%CI", "p25", "p50", "p75",
        "p90", "p95",
    ]
    include_requested_percentile = p_label not in {
        "p25", "p50", "p75", "p90", "p95",
    }
    if include_requested_percentile:
        headers.append(p_label)

    rows: List[List[str]] = []
    for lb, row in stats_df.iterrows():
        p_val = perc_vals.get(lb, np.nan)
        values = [
            str(lb),
            str(int(row["n"])),
            f"{row['mean']:.3f} ± {row['ci95']:.3f}",
            f"{row['p25']:.3f}",
            f"{row['p50']:.3f}",
            f"{row['p75']:.3f}",
            f"{row['p90']:.3f}",
            f"{row['p95']:.3f}",
        ]
        if include_requested_percentile:
            values.append(
                f"{p_val:.3f}" if np.isfinite(p_val) else "nan"
            )
        rows.append(values)

    print("\nAssembling delay summary (ms):")
    print_table(headers, rows)


def print_reductions(stats_df: pd.DataFrame) -> None:
    baseline = "MS"
    improved = "MS+DS"
    if baseline not in stats_df.index or improved not in stats_df.index:
        return

    rows: List[List[str]] = []
    for label, column in (("Mean", "mean"), ("P90", "p90")):
        baseline_value = float(stats_df.at[baseline, column])
        improved_value = float(stats_df.at[improved, column])
        if abs(baseline_value) < 1e-12:
            reduction = np.nan
        else:
            reduction = (
                (baseline_value - improved_value) / baseline_value * 100.0
            )
        rows.append([
            label,
            f"{baseline_value:.3f}",
            f"{improved_value:.3f}",
            f"{reduction:.2f}%" if np.isfinite(reduction) else "nan",
        ])

    print("\nMS+DS reduction versus MS:")
    print_table(
        ["metric", "MS (ms)", "MS+DS (ms)", "reduction"],
        rows,
    )


# ─────────────── 主程序 ───────────────
def main() -> None:
    args = parse_args()
    enable_quiet_mode(args.quiet)
    csv_paths = resolve_input_paths(args.inputs)
    if not csv_paths:
        print("No input CSV files matched.", file=sys.stderr)
        sys.exit(1)

    all_agg_ms = load_delays(
        csv_paths,
        use_delay_col=args.use_delay_col,
        delay_col_name=args.delay_col_name,
        assembling_col_name=args.assembling_col_name,
        group=args.group,
        max_group=args.max_group,
        repeat=args.repeat,
    )
    plot_agg_ms = select_test_names(all_agg_ms, args.test_names)
    if not plot_agg_ms:
        print("No valid delay data found.", file=sys.stderr)
        sys.exit(1)

    _, cdf_png, cdf_pdf = plot_cdf(
        plot_agg_ms,
        perc_to_print=args.percentile,
        output=args.cdf_out
    )

    plot_stats_df = calc_stats(plot_agg_ms)
    summary_agg_ms = select_summary_test_names(all_agg_ms)
    summary_stats_df = calc_stats(summary_agg_ms).reindex(
        list(summary_agg_ms)
    )
    summary_perc_vals = percentile_values(
        summary_agg_ms,
        args.percentile,
    )
    print_summary(summary_stats_df, summary_perc_vals, args.percentile)
    print_reductions(summary_stats_df)

    print_tail_report(
        log_dir=os.path.abspath(args.log_dir or default_log_dir()),
        threshold_ms=args.tail_threshold_ms,
        limit=args.tail_limit,
        context=args.tail_context,
        repeat=args.repeat,
    )

    if args.bar_out:
        plot_bar(plot_stats_df, args.bar_out)

    print(f"\nSaved CDF PNG: {cdf_png}")
    print(f"Saved CDF PDF: {cdf_pdf}")
    if args.bar_out:
        print(f"Saved Bar: {args.bar_out}")


if __name__ == "__main__":
    main()
