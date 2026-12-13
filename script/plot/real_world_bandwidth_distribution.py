#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
"""Render the real-world bandwidth distribution as a compact table."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import List, Sequence, Tuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

import qoe_breakdown as breakdown
from plot_config import (
    FIGURE_SIZES,
    FONT_SANS_SERIF,
    PNG_DPI,
    TABLE_FONTSIZE,
    apply_plot_style,
)


DEFAULT_INPUT = (
    (Path(__file__).resolve().parents[2] / "result")
    / "real_world"
    / "result.csv"
)
DEFAULT_OUTPUT = (
    (Path(__file__).resolve().parents[2] / "result")
    / "real_world_bandwidth_distribution"
)

ALGORITHM_LABELS = {
    "dashlet": "Dashlet",
    "deload": "DeLoad",
    "gamora": "Gamora",
    "amphi": "Amphi",
}
DEFAULT_ALGORITHMS = ["Dashlet", "DeLoad", "Gamora", "Amphi"]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Render the real-world bandwidth distribution table."
    )
    parser.add_argument(
        "inputs",
        nargs="*",
        default=[str(DEFAULT_INPUT)],
        help="Real-world result CSV files.",
    )
    parser.add_argument(
        "-o",
        "--out",
        default=str(DEFAULT_OUTPUT),
        help="Output prefix or .png/.pdf path. Both formats are written.",
    )
    parser.add_argument(
        "--profile",
        default=None,
        help="Comma-separated Media_Source_Profile values; all are used by default.",
    )
    parser.add_argument(
        "--no-4k",
        action="store_true",
        help="Exclude rows whose Media_Source_Profile is 4k.",
    )
    parser.add_argument(
        "--algorithms",
        default=",".join(DEFAULT_ALGORITHMS),
        help="Comma-separated algorithm order.",
    )
    parser.add_argument("--quiet", action="store_true", help="Suppress summary output.")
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
    required = {"Algorithm", "Media_Source_Profile", "Bandwidth_Mbps"}
    for raw_path in paths:
        path = Path(raw_path)
        if not path.is_file():
            raise FileNotFoundError(f"missing real-world result CSV: {path}")
        frame = pd.read_csv(path)
        missing = sorted(required - set(frame.columns))
        if missing:
            raise KeyError(f"{path} is missing columns: {', '.join(missing)}")
        frames.append(frame)

    if not frames:
        raise ValueError("no real-world result CSV was provided")

    result = pd.concat(frames, ignore_index=True, sort=False)
    result["test_name"] = result["Algorithm"].map(canonical_algorithm)
    result["profile"] = result["Media_Source_Profile"].astype(str).str.strip()
    result["bandwidth_mbps"] = pd.to_numeric(
        result["Bandwidth_Mbps"], errors="coerce"
    )

    requested_profiles = {profile.lower() for profile in profiles}
    if requested_profiles:
        result = result[result["profile"].str.lower().isin(requested_profiles)].copy()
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

    result = result.dropna(subset=["bandwidth_mbps"])
    if result.empty:
        raise ValueError("no finite Bandwidth_Mbps values were found")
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


def group_values(df: pd.DataFrame, groups: Sequence[str]) -> List[np.ndarray]:
    values: List[np.ndarray] = []
    for group in groups:
        group_data = pd.to_numeric(
            df.loc[df["test_name"] == group, "bandwidth_mbps"],
            errors="coerce",
        ).to_numpy(dtype=float)
        group_data = group_data[np.isfinite(group_data)]
        if len(group_data) == 0:
            raise ValueError(f"no bandwidth samples were found for {group}")
        values.append(group_data)
    return values


@dataclass(frozen=True)
class BandwidthSummary:
    algorithm: str
    n: int
    mean: float
    ci95: float
    p25: float
    p50: float
    p75: float


def summarize_bandwidth(
    groups: Sequence[str],
    values: Sequence[np.ndarray],
) -> List[BandwidthSummary]:
    summaries: List[BandwidthSummary] = []
    for group, samples in zip(groups, values):
        mean, lo, hi = breakdown.ci95(samples)
        p25, p50, p75 = np.percentile(samples, [25, 50, 75])
        summaries.append(BandwidthSummary(
            algorithm=group,
            n=len(samples),
            mean=mean,
            ci95=max(0.0, (hi - lo) / 2.0),
            p25=float(p25),
            p50=float(p50),
            p75=float(p75),
        ))
    return summaries


def average_summary(summaries: Sequence[BandwidthSummary]) -> BandwidthSummary:
    if not summaries:
        raise ValueError("cannot average an empty bandwidth summary")
    return BandwidthSummary(
        algorithm="Average",
        n=sum(summary.n for summary in summaries),
        mean=float(np.mean([summary.mean for summary in summaries])),
        ci95=float(
            np.linalg.norm([summary.ci95 for summary in summaries])
            / len(summaries)
        ),
        p25=float(np.mean([summary.p25 for summary in summaries])),
        p50=float(np.mean([summary.p50 for summary in summaries])),
        p75=float(np.mean([summary.p75 for summary in summaries])),
    )


def plot_distribution_table(
    summaries: Sequence[BandwidthSummary],
    output: str,
) -> Tuple[Path, Path]:
    apply_plot_style()
    rows = [
        [
            summary.algorithm,
            f"{summary.mean:.1f}",
            f"{summary.p25:.1f}",
            f"{summary.p50:.1f}",
            f"{summary.p75:.1f}",
        ]
        for summary in [*summaries, average_summary(summaries)]
    ]

    fig, ax = plt.subplots(figsize=FIGURE_SIZES["table"])
    fig.subplots_adjust(left=0.0, right=1.0, bottom=0.0, top=1.0)
    ax.set_axis_off()
    table = ax.table(
        cellText=rows,
        colLabels=["Algorithm", "Mean", "P25", "P50", "P75"],
        colWidths=[0.40, 0.15, 0.15, 0.15, 0.15],
        cellLoc="right",
        colLoc="right",
        bbox=[0.025, 0.03, 0.95, 0.94],
    )
    table.auto_set_font_size(False)
    table.set_fontsize(TABLE_FONTSIZE)

    last_row = len(rows)
    for (row, column), cell in table.get_celld().items():
        cell.set_facecolor("white")
        cell.set_edgecolor("black")
        cell.set_linewidth(0.0)
        cell.PAD = 0.04
        cell.get_text().set_fontfamily(FONT_SANS_SERIF[0])
        cell.get_text().set_ha("left" if column == 0 else "right")
        if row == 0:
            cell.get_text().set_weight("semibold")
            cell.visible_edges = "BT"
            cell.set_linewidth(0.9)
        elif row == last_row:
            cell.visible_edges = "BT"
            cell.set_linewidth(0.9)
        else:
            cell.visible_edges = ""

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


def print_summary(
    df: pd.DataFrame,
    summaries: Sequence[BandwidthSummary],
) -> None:
    profile_counts = df.groupby("profile", sort=True).size()
    profiles = ", ".join(
        f"{profile}={count}" for profile, count in profile_counts.items()
    )
    print(f"[real_world_bandwidth_distribution] profiles: {profiles}")

    headers = [
        "Algorithm",
        "n",
        "Mean ± 95%CI (Mbps)",
        "P25 (Mbps)",
        "P50 (Mbps)",
        "P75 (Mbps)",
    ]
    rows: List[List[str]] = []
    for summary in summaries:
        rows.append(
            [
                summary.algorithm,
                str(summary.n),
                f"{summary.mean:.3f} ± {summary.ci95:.3f}",
                f"{summary.p25:.3f}",
                f"{summary.p50:.3f}",
                f"{summary.p75:.3f}",
            ]
        )

    average = average_summary(summaries)
    rows.append(
        [
            average.algorithm,
            "-",
            f"{average.mean:.3f} ± {average.ci95:.3f}",
            f"{average.p25:.3f}",
            f"{average.p50:.3f}",
            f"{average.p75:.3f}",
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

    print("[real_world_bandwidth_distribution] bandwidth summary")
    print(format_row(headers))
    print(format_row(["-" * width for width in widths]))
    for row in rows:
        print(format_row(row))


def main() -> None:
    args = parse_args()
    df = load_results(args.inputs, comma_separated_values(args.profile))
    if args.no_4k:
        df = df[df["profile"].str.lower() != "4k"].copy()
        if df.empty:
            raise ValueError("--no-4k removed all input rows")
    groups = select_algorithms(df, args.algorithms)
    df = df[df["test_name"].isin(groups)].copy()
    values = group_values(df, groups)
    summaries = summarize_bandwidth(groups, values)
    png_path, pdf_path = plot_distribution_table(summaries, args.out)

    if not args.quiet:
        print_summary(df, summaries)
    print(f"[real_world_bandwidth_distribution] wrote {png_path}")
    print(f"[real_world_bandwidth_distribution] wrote {pdf_path}")


if __name__ == "__main__":
    main()
