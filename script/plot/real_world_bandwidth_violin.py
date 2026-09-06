#!/usr/bin/env python3
"""Plot real-world bandwidth distributions as Amphi-style violin plots."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import List, Sequence, Tuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.patches import PathPatch

import qoe_breakdown as breakdown


DEFAULT_INPUT = (
    Path(__file__).resolve().parents[1]
    / "result_nsdi27"
    / "real_world"
    / "result.csv"
)
DEFAULT_OUTPUT = Path(__file__).resolve().parents[1] / "real_world_bandwidth_violin"

ALGORITHM_LABELS = {
    "dashlet": "Dashlet",
    "deload": "Deload",
    "gamora": "Gamora",
    "amphi": "Amphi",
}
DEFAULT_ALGORITHMS = ["Dashlet", "Deload", "Gamora", "Amphi"]
GROUP_STYLES = {
    "Dashlet": breakdown.GROUP_STYLES["Dashlet-Chorus"],
    "Deload": breakdown.GROUP_STYLES["Deload-Chorus"],
    "Gamora": breakdown.GROUP_STYLES["Gamora-Chorus"],
    "Amphi": breakdown.GROUP_STYLES["Amphi"],
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Plot real-world bandwidth distributions as violin plots."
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
    parser.add_argument("--title", default=None, help="Optional plot title.")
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


def add_black_outline(ax: plt.Axes, body: object) -> None:
    for path in body.get_paths():
        ax.add_patch(
            PathPatch(
                path,
                facecolor="none",
                edgecolor="black",
                linewidth=1.4,
                transform=body.get_transform(),
            )
        )


def plot_violin(
    values: Sequence[np.ndarray],
    groups: Sequence[str],
    output: str,
    title: str | None,
) -> Tuple[Path, Path]:
    positions = np.arange(1, len(groups) + 1, dtype=float)
    fig, ax = plt.subplots(figsize=(5.8, 4.2))
    violins = ax.violinplot(
        values,
        positions=positions,
        widths=0.78,
        showmeans=False,
        showmedians=False,
        showextrema=False,
        points=300,
        bw_method="scott",
    )

    for group, body in zip(groups, violins["bodies"]):
        color, hatch = GROUP_STYLES[group]
        body.set_alpha(1.0)
        body.set_linewidth(1.4)
        if hatch:
            body.set_facecolor("white")
            body.set_edgecolor(color)
            body.set_hatch(hatch)
            add_black_outline(ax, body)
        else:
            body.set_facecolor(color)
            body.set_edgecolor("black")

    for position, samples in zip(positions, values):
        mean, lo, hi = breakdown.ci95(samples)
        ax.errorbar(
            position,
            mean,
            yerr=[[max(0.0, mean - lo)], [max(0.0, hi - mean)]],
            fmt="o",
            markersize=5.5,
            markerfacecolor="white",
            markeredgecolor="black",
            ecolor="black",
            capsize=7,
            linewidth=1.5,
            capthick=1.5,
            zorder=5,
        )

    all_values = np.concatenate(values)
    y_max = float(np.max(all_values))
    ax.set_ylim(0.0, y_max * 1.05 if y_max > 0.0 else 1.0)
    ax.set_xlim(0.45, len(groups) + 0.55)
    ax.set_xticks(positions)
    ax.set_xticklabels(groups, fontsize=18)
    ax.tick_params(axis="y", which="major", labelsize=breakdown.YTICK_FONTSIZE)
    ax.set_ylabel("Bandwidth (Mbps)", fontsize=breakdown.AXIS_LABEL_FONTSIZE)
    if title:
        ax.set_title(title, fontsize=breakdown.AXIS_LABEL_FONTSIZE, pad=12)
    ax.grid(axis="y", linestyle="-", alpha=0.3, linewidth=0.8)
    ax.set_axisbelow(True)

    fig.tight_layout()
    fig.subplots_adjust(top=0.96, bottom=0.18)
    png_path, pdf_path = breakdown.output_paths(output)
    fig.savefig(
        png_path,
        dpi=600,
        bbox_inches="tight",
        facecolor="white",
        edgecolor="none",
    )
    fig.savefig(
        pdf_path,
        bbox_inches="tight",
        facecolor="white",
        edgecolor="none",
    )
    plt.close(fig)
    return png_path, pdf_path


def print_summary(
    df: pd.DataFrame,
    groups: Sequence[str],
    values: Sequence[np.ndarray],
) -> None:
    profile_counts = df.groupby("profile", sort=True).size()
    profiles = ", ".join(
        f"{profile}={count}" for profile, count in profile_counts.items()
    )
    print(f"[real_world_bandwidth_violin] profiles: {profiles}")

    headers = [
        "Algorithm",
        "n",
        "Mean ± 95%CI (Mbps)",
        "P25 (Mbps)",
        "P50 (Mbps)",
        "P75 (Mbps)",
    ]
    rows: List[List[str]] = []
    group_statistics: List[np.ndarray] = []
    group_ci95: List[float] = []
    for group, samples in zip(groups, values):
        mean, lo, hi = breakdown.ci95(samples)
        ci = max(0.0, (hi - lo) / 2.0)
        p25, p50, p75 = np.percentile(samples, [25, 50, 75])
        statistics = np.asarray([mean, p25, p50, p75], dtype=float)
        group_statistics.append(statistics)
        group_ci95.append(ci)
        rows.append(
            [
                group,
                str(len(samples)),
                f"{mean:.3f} ± {ci:.3f}",
                f"{p25:.3f}",
                f"{p50:.3f}",
                f"{p75:.3f}",
            ]
        )

    average_statistics = np.mean(group_statistics, axis=0)
    average_ci95 = float(np.linalg.norm(group_ci95) / len(group_ci95))
    rows.append(
        [
            "Four-Group Avg.",
            "-",
            f"{average_statistics[0]:.3f} ± {average_ci95:.3f}",
            f"{average_statistics[1]:.3f}",
            f"{average_statistics[2]:.3f}",
            f"{average_statistics[3]:.3f}",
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

    print("[real_world_bandwidth_violin] bandwidth summary")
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
    png_path, pdf_path = plot_violin(values, groups, args.out, args.title)

    if not args.quiet:
        print_summary(df, groups, values)
    print(f"[real_world_bandwidth_violin] wrote {png_path}")
    print(f"[real_world_bandwidth_violin] wrote {pdf_path}")


if __name__ == "__main__":
    main()
