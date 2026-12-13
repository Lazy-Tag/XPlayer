#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
"""Plot real-world QoE results with the qoe_breakdown visual format.

The real-world result table uses presentation-oriented column names and stores
waste rate as a percentage. This adapter converts those columns to the schema
used by qoe_breakdown.py, then reuses its statistics and plotting functions so
the palette, hatches, normalization, confidence intervals, and layout remain
identical.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import List, Sequence, Tuple

import numpy as np
import pandas as pd

import qoe_breakdown as breakdown
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker

try:
    from plot_config import (
        CDF_LEGEND_FONTSIZE,
        CDF_LEGEND_HANDLE_LENGTH,
        DENSE_XTICK_FONTSIZE,
        FIGURE_SIZES,
        apply_fixed_layout,
        LEGEND_FONTSIZE,
        PNG_DPI,
        XTICK_FONTSIZE,
        add_named_better_arrow,
        apply_plot_style,
        enable_quiet_mode,
    )
except ImportError:
    from .plot_config import (
        CDF_LEGEND_FONTSIZE,
        CDF_LEGEND_HANDLE_LENGTH,
        DENSE_XTICK_FONTSIZE,
        FIGURE_SIZES,
        apply_fixed_layout,
        LEGEND_FONTSIZE,
        PNG_DPI,
        XTICK_FONTSIZE,
        add_named_better_arrow,
        apply_plot_style,
        enable_quiet_mode,
    )


DEFAULT_INPUT = (
    (Path(__file__).resolve().parents[2] / "result")
    / "real_world"
    / "result.csv"
)
DEFAULT_OUTPUT = (Path(__file__).resolve().parents[2] / "result") / "real_world_qoe_breakdown"
DEFAULT_QOE_CDF_OUTPUT = (
    (Path(__file__).resolve().parents[2] / "result") / "real_world_qoe_cdf"
)

ALGORITHM_LABELS = {
    "dashlet": "Dashlet",
    "deload": "DeLoad",
    "gamora": "Gamora",
    "amphi": "Amphi",
}
DEFAULT_ALGORITHMS = ["Dashlet", "DeLoad", "Gamora", "Amphi"]

REQUIRED_COLUMNS = {
    "Algorithm",
    "Media_Source_Profile",
    "QoE",
    "Waste_Rate_Percent",
    "Bitrate_Mbps",
    "Switch_Penalty",
    "Rebuffer_Seconds",
    "TTFF_Milliseconds",
}

COLUMN_MAP = {
    "QoE": "qoe",
    "Bitrate_Mbps": "avg_bitrate",
    "Switch_Penalty": "switch_pen",
    "Rebuffer_Seconds": "rebuffering_time",
    "TTFF_Milliseconds": "ttff",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Plot result_nsdi27 real-world results using the same format as "
            "qoe_breakdown.py."
        )
    )
    parser.add_argument(
        "inputs",
        nargs="*",
        default=[str(DEFAULT_INPUT)],
        help=(
            "Real-world result CSV files. Defaults to "
            "result/real_world/result.csv."
        ),
    )
    parser.add_argument(
        "-o",
        "--out",
        default=str(DEFAULT_OUTPUT),
        help="Output prefix or .png/.pdf path. Both PNG and PDF are written.",
    )
    parser.add_argument(
        "--qoe-cdf-out",
        default=str(DEFAULT_QOE_CDF_OUTPUT),
        help="QoE CDF output prefix. PNG and PDF are written.",
    )
    parser.add_argument(
        "--profile",
        default=None,
        help=(
            "Comma-separated Media_Source_Profile values, such as standard or "
            "4k. All profiles are included by default."
        ),
    )
    parser.add_argument(
        "--no-4k",
        action="store_true",
        help="Exclude rows whose Media_Source_Profile is 4k.",
    )
    parser.add_argument(
        "--algorithms",
        default=",".join(DEFAULT_ALGORITHMS),
        help="Comma-separated algorithm order used for bars and the legend.",
    )
    parser.add_argument("--title", default=None, help="Optional plot title.")
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Do not print per-algorithm mean and 95%%CI summaries.",
    )
    return parser.parse_args()


def comma_separated_values(raw: str | None) -> List[str]:
    if raw is None:
        return []
    return [value.strip() for value in raw.split(",") if value.strip()]


def canonical_algorithm(value: object) -> str:
    name = str(value).strip()
    return ALGORITHM_LABELS.get(name.lower(), name)


def load_results(paths: Sequence[str], profiles: Sequence[str]) -> pd.DataFrame:
    frames: List[pd.DataFrame] = []
    for raw_path in paths:
        path = Path(raw_path)
        if not path.is_file():
            raise FileNotFoundError(f"missing real-world result CSV: {path}")

        frame = pd.read_csv(path)
        missing = sorted(REQUIRED_COLUMNS - set(frame.columns))
        if missing:
            raise KeyError(f"{path} is missing columns: {', '.join(missing)}")
        frame["source_file"] = str(path)
        frames.append(frame)

    if not frames:
        raise ValueError("no real-world result CSV was provided")

    result = pd.concat(frames, ignore_index=True, sort=False)
    result["test_name"] = result["Algorithm"].map(canonical_algorithm)
    result["media_source_profile"] = (
        result["Media_Source_Profile"].astype(str).str.strip()
    )

    for source, target in COLUMN_MAP.items():
        result[target] = pd.to_numeric(result[source], errors="coerce")
    result["waste_rate"] = (
        pd.to_numeric(result["Waste_Rate_Percent"], errors="coerce") / 100.0
    ).clip(lower=0.0, upper=1.0)
    requested_profiles = {value.lower() for value in profiles}
    if requested_profiles:
        profile_keys = result["media_source_profile"].str.lower()
        result = result[profile_keys.isin(requested_profiles)].copy()
        if result.empty:
            available = sorted(
                pd.concat(frames, ignore_index=True)["Media_Source_Profile"]
                .dropna()
                .astype(str)
                .unique()
            )
            raise ValueError(
                "no rows match --profile; available profiles: "
                + ", ".join(available)
            )

    return result


def select_algorithms(df: pd.DataFrame, raw_algorithms: str) -> List[str]:
    requested = [
        canonical_algorithm(value)
        for value in comma_separated_values(raw_algorithms)
    ]
    available = set(df["test_name"].dropna().astype(str))
    groups = [group for group in requested if group in available]
    if groups:
        return groups

    raise ValueError(
        "none of the requested algorithms were found; available algorithms: "
        + ", ".join(sorted(available))
    )


def configure_breakdown_styles() -> None:
    breakdown.GROUP_STYLES.update(
        {
            "Dashlet": breakdown.GROUP_STYLES["Dashlet-XLINK"],
            "DeLoad": breakdown.GROUP_STYLES["DeLoad-XLINK"],
            "Gamora": breakdown.GROUP_STYLES["Gamora-XLINK"],
        }
    )
    breakdown.SINGLE_PATH_BASELINE_GROUPS = ("Dashlet", "DeLoad", "Gamora")


def profile_summary(df: pd.DataFrame) -> str:
    counts = df.groupby("media_source_profile", sort=True).size()
    return ", ".join(f"{profile}={count}" for profile, count in counts.items())


def collect_qoe_values(
    df: pd.DataFrame,
    groups: Sequence[str],
) -> Tuple[List[str], List[np.ndarray]]:
    qoe_groups: List[str] = []
    qoe_values: List[np.ndarray] = []
    for group in groups:
        values = pd.to_numeric(
            df.loc[df["test_name"] == group, "qoe"],
            errors="coerce",
        ).to_numpy(dtype=float)
        values = values[np.isfinite(values)]
        if len(values) == 0:
            continue
        qoe_groups.append(group)
        qoe_values.append(values)

    if not qoe_groups:
        raise ValueError("no finite QoE values were found")
    return qoe_groups, qoe_values


def plot_qoe_cdf(
    groups: Sequence[str],
    values: Sequence[np.ndarray],
    output: str,
) -> Tuple[Path, Path]:
    apply_plot_style()
    line_styles = {
        "Dashlet": "--",
        "DeLoad": ":",
        "Gamora": "-.",
        "Amphi": "-",
    }
    fig, ax = plt.subplots(figsize=FIGURE_SIZES["cdf"])
    for index, (group, samples) in enumerate(zip(groups, values)):
        sorted_values = np.sort(samples)
        probabilities = (
            np.arange(1, len(sorted_values) + 1, dtype=float)
            / float(len(sorted_values))
        )
        color, _hatch = breakdown.group_style(group, index)
        ax.step(
            sorted_values,
            probabilities,
            where="post",
            label=group,
            color=color,
            linestyle=line_styles.get(group, "-"),
            linewidth=7.0,
        )

    all_values = np.concatenate(values)
    x_min = float(np.min(all_values))
    x_max = float(np.max(all_values))
    x_span = max(x_max - x_min, max(abs(x_min), abs(x_max), 1.0) * 0.05)
    ax.set_xlim(x_min - 0.03 * x_span, x_max + 0.03 * x_span)
    ax.set_ylim(0.0, 1.0)
    ax.xaxis.set_major_locator(mticker.MaxNLocator(6))
    ax.set_yticks(np.arange(0.0, 1.01, 0.2))
    ax.set_xlabel(
        "QoE",
        fontsize=breakdown.AXIS_LABEL_FONTSIZE,
    )
    ax.set_ylabel("CDF", fontsize=breakdown.AXIS_LABEL_FONTSIZE)
    ax.tick_params(axis="both", which="major", labelsize=breakdown.YTICK_FONTSIZE)
    ax.grid(
        axis="both",
        linestyle="-",
        linewidth=1.0,
        color="#DDDDDD",
    )
    ax.set_axisbelow(True)
    legend = ax.legend(
        loc="upper left",
        ncol=1,
        frameon=True,
        framealpha=0.7,
        facecolor="white",
        fontsize=CDF_LEGEND_FONTSIZE,
        borderaxespad=0.25,
        handlelength=CDF_LEGEND_HANDLE_LENGTH,
    )
    legend.set_zorder(10)
    add_named_better_arrow(ax, "qoe_cdf")

    apply_fixed_layout(fig, "cdf")
    png_path, pdf_path = breakdown.output_paths(output)
    fig.savefig(
        png_path,
        dpi=PNG_DPI,
        facecolor="white",
        edgecolor="none",
    )
    fig.savefig(
        pdf_path,
        facecolor="white",
        edgecolor="none",
    )
    plt.close(fig)
    return png_path, pdf_path


def print_qoe_summary(
    groups: Sequence[str],
    values: Sequence[np.ndarray],
) -> None:
    headers = ["Algorithm", "n", "QoE (mean ± 95%CI)", "Median"]
    rows: List[List[str]] = []
    for group, samples in zip(groups, values):
        mean, lo, hi = breakdown.ci95(samples)
        ci = max(0.0, (hi - lo) / 2.0)
        rows.append(
            [
                group,
                str(len(samples)),
                f"{mean:.3f} ± {ci:.3f}",
                f"{np.median(samples):.3f}",
            ]
        )

    widths = [
        max(len(str(row[index])) for row in [headers] + rows)
        for index in range(len(headers))
    ]

    def format_row(row: Sequence[str]) -> str:
        return "  ".join(
            [str(row[0]).ljust(widths[0])]
            + [str(row[index]).rjust(widths[index]) for index in range(1, len(row))]
        )

    print("[real_world_qoe_breakdown] QoE CDF summary")
    print(format_row(headers))
    print(format_row(["-" * width for width in widths]))
    for row in rows:
        print(format_row(row))


def main() -> None:
    args = parse_args()
    enable_quiet_mode(args.quiet)
    profiles = comma_separated_values(args.profile)
    df = load_results(args.inputs, profiles)
    if args.no_4k:
        df = df[df["media_source_profile"].str.lower() != "4k"].copy()
        if df.empty:
            raise ValueError("--no-4k removed all input rows")
    groups = select_algorithms(df, args.algorithms)
    df = df[df["test_name"].isin(groups)].copy()

    configure_breakdown_styles()
    stats, norm_factors = breakdown.collect_stats(df, groups)
    png_path, pdf_path = breakdown.plot_breakdown(
        stats,
        groups,
        args.out,
        title=args.title,
        y_headroom=0.20,
        figure_width=FIGURE_SIZES["rw_wide_bar"][0],
        xtick_fontsize=DENSE_XTICK_FONTSIZE,
        bar_width_scale=0.76,
        metric_order=[
            "qoe",
            "avg_bitrate",
            "avg_vmaf",
            "switch_pen",
            "ttff",
            "rebuffering_time",
            "waste_rate",
        ],
    )
    qoe_groups, qoe_values = collect_qoe_values(df, groups)
    qoe_cdf_png_path, qoe_cdf_pdf_path = plot_qoe_cdf(
        qoe_groups,
        qoe_values,
        args.qoe_cdf_out,
    )

    if not args.quiet:
        print(f"[real_world_qoe_breakdown] profiles: {profile_summary(df)}")
        breakdown.print_summary(df, groups, stats, norm_factors)
        print_qoe_summary(qoe_groups, qoe_values)
    print(f"[real_world_qoe_breakdown] wrote {png_path}")
    print(f"[real_world_qoe_breakdown] wrote {pdf_path}")
    print(f"[real_world_qoe_breakdown] wrote {qoe_cdf_png_path}")
    print(f"[real_world_qoe_breakdown] wrote {qoe_cdf_pdf_path}")


if __name__ == "__main__":
    main()
