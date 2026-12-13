#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
# -*- coding: utf-8 -*-
"""Run the overall Amphi experiment suite through run_test.py.

The script is an orchestrator only: every experiment is launched by
script/run_test.py, with each case written directly into a stable subdirectory
under one result root.
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiments.config import (
    DEFAULT_BBB_DATASET_ROOT, LOSS_RATES, MODE_GROUPS, PROJECT_ROOT, SCRIPT_DIR,
)


RUN_TEST = SCRIPT_DIR / "run_test.py"

GROUP_AMPHI_ONLY = 0
GROUP_OVERALL = 1
GROUP_ABLATION = 2
GROUP_SINGLE_PATH = 3
GROUP_XLINK_SENSITIVITY = 4
GROUP_RESOURCE_SENSITIVITY = GROUP_XLINK_SENSITIVITY
GROUP_USER_OPS = GROUP_XLINK_SENSITIVITY
GROUP_LOSS_SENSITIVITY = GROUP_XLINK_SENSITIVITY


SECTIONS = (
    "overall",
    "ablation",
    "chunk_size",
    "loss_rate",
    "owd_measurement",
    "cold_start",
    "single_path",
    "transport",
    "resource_usage",
    "fast_swipe",
    "user_ops",
    "params",
)


CC_NAMES = {
    "b": "bbr",
    "B": "bbr2",
    "c": "cubic",
    "r": "reno",
    "P": "copa",
}
CC_SWEEP = tuple(CC_NAMES)


def mode_group_arg(group_id: int, purpose: str) -> List[str]:
    if group_id not in MODE_GROUPS:
        raise SystemExit(
            f"MODE_GROUPS missing group {group_id} for {purpose}; "
            f"available={sorted(MODE_GROUPS)}"
        )
    return ["-m", str(group_id)]


def slug_name(value: str) -> str:
    value = value.strip()
    value = re.sub(r"\s+", "_", value)
    value = re.sub(r"[^A-Za-z0-9_.=-]+", "_", value)
    value = re.sub(r"_+", "_", value).strip("._")
    return value or "unnamed"


def slug_rel_path(value: str) -> str:
    return "/".join(slug_name(part) for part in Path(value).parts if part not in ("", "."))


def parse_kv_path(value: str) -> Tuple[str, str]:
    if "=" not in value:
        raise argparse.ArgumentTypeError(
            f"expected LABEL=PATH, got {value!r}"
        )
    label, path = value.split("=", 1)
    label = label.strip()
    path = path.strip()
    if not label or not path:
        raise argparse.ArgumentTypeError(
            f"expected non-empty LABEL=PATH, got {value!r}"
        )
    return label, path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        "Run overall, ablation, and sensitivity experiments via run_test.py"
    )
    parser.add_argument(
        "dataset",
        nargs="?",
        default=DEFAULT_BBB_DATASET_ROOT,
        help=("Dataset root passed to run_test.py. Default: "
              "video_resources/bbb/default"),
    )
    parser.add_argument(
        "--out-root",
        default=None,
        help="Result root. Default: result/overall_tests_<dataset-name>, so reruns resume.",
    )
    parser.add_argument(
        "--sections",
        default="all",
        help=(
            "Comma-separated sections to run, or all. Choices: "
            + ",".join(SECTIONS)
        ),
    )
    parser.add_argument(
        "--only-group",
        default=None,
        help="Forwarded to run_test.py, e.g. 1-10 or 1,3,7.",
    )
    parser.add_argument(
        "--first-group",
        action="store_true",
        help="Smoke-test shortcut: run only group 1. Mutually exclusive with --only-group.",
    )
    parser.add_argument(
        "--resource",
        nargs="*",
        metavar="SOURCE",
        default=None,
        help=("Forward a video-resource sweep to run_test.py. With no SOURCE, "
              "run BBB, Daily, Charge, and Coffee."),
    )
    parser.add_argument(
        "--repeat",
        type=int,
        default=1,
        help="Forward --repeat to run_test.py.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=123456,
        help="Forward --seed to run_test.py.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print commands and create the directory skeleton, but do not run.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace existing named subdirectories under --out-root.",
    )
    parser.add_argument(
        "--rerun-incomplete",
        action="store_true",
        help="Rerun an existing sub-experiment if its split CSVs are missing or empty.",
    )
    parser.add_argument(
        "--archive-transport-logs",
        action="store_true",
        help="Forward --archive-transport-logs to run_test.py.",
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=1,
        help="Number of cases run_test.py may run in parallel within each "
             "network-trace group; groups remain sequential. Default: 1.",
    )
    parser.add_argument(
        "--port-base",
        type=int,
        default=8443,
        help="First server port used by run_test.py parallel workers. Default: 8443.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=180.0,
        help="Per-run timeout used only when --jobs is greater than 1. Default: 180.",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=1,
        help="Per-run retry count used only when --jobs is greater than 1. Default: 1.",
    )
    parser.add_argument(
        "--chunk-size-dataset",
        action="append",
        type=parse_kv_path,
        default=[],
        metavar="LABEL=PATH",
        help=(
            "Dataset variant for chunk-size sensitivity. May be repeated, "
            "for example --chunk-size-dataset "
            "1s=video_resources/bbb/chunks/1s."
        ),
    )
    parser.add_argument(
        "--cc",
        action="append",
        choices=sorted(CC_NAMES),
        default=[],
        help=(
            "Congestion-control sensitivity value. May be repeated. "
            "Defaults to b,c when transport section is enabled, giving "
            "2 CC values x 5 link-buffer values = 10 runs."
        ),
    )
    parser.add_argument(
        "--all-ccas",
        action="store_true",
        help="run transport sensitivity with BBR, BBRv2, CUBIC, Reno, and Copa",
    )
    parser.add_argument(
        "--fast-swipe-sec",
        type=float,
        default=4.0,
        help="Use run_test.py --fast-swipe with this value. Default: 4.",
    )
    args = parser.parse_args()
    if args.first_group:
        if args.only_group:
            parser.error("--first-group cannot be used together with --only-group")
        args.only_group = "1"
    if args.all_ccas and args.cc:
        parser.error("--all-ccas cannot be used together with --cc")
    if args.jobs < 1:
        parser.error("--jobs must be >= 1")
    return args


def selected_sections(raw: str) -> List[str]:
    if raw.strip().lower() == "all":
        return list(SECTIONS)
    out = []
    valid = set(SECTIONS)
    for item in raw.split(","):
        sec = item.strip()
        if sec == "cpu_usage":
            sec = "resource_usage"
        if not sec:
            continue
        if sec not in valid:
            raise SystemExit(f"unknown section {sec!r}; choices: {','.join(SECTIONS)}")
        out.append(sec)
    if not out:
        raise SystemExit("no sections selected")
    return out


def qoe_base_cmd(
    args: argparse.Namespace,
    dataset: str,
    force_serial: bool = False,
) -> List[str]:
    cmd = [str(RUN_TEST), dataset]
    if args.resource is not None:
        cmd.append("--resource")
        cmd.extend(args.resource)
    if args.only_group:
        cmd += ["--only-group", args.only_group]
    if args.repeat != 1:
        cmd += ["--repeat", str(args.repeat)]
    if args.seed is not None:
        cmd += ["--seed", str(args.seed)]
    if args.archive_transport_logs:
        cmd.append("--archive-transport-logs")
    if args.jobs > 1 and not force_serial:
        cmd += [
            "--jobs", str(args.jobs),
            "--port-base", str(args.port_base),
            "--timeout", f"{args.timeout:g}",
            "--retries", str(args.retries),
        ]
    return cmd


def quote_cmd(cmd: Sequence[str]) -> str:
    return " ".join(shlex_quote(x) for x in cmd)


def shlex_quote(value: str) -> str:
    if value == "":
        return "''"
    safe = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_@%+=:,./-"
    if all(c in safe for c in value):
        return value
    return "'" + value.replace("'", "'\"'\"'") + "'"


def run_cmd(cmd: Sequence[str],
            log_path: Path,
            dry_run: bool) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    line = quote_cmd(cmd)
    print(f"[CMD] {line}")
    with log_path.open("a", encoding="utf-8") as log:
        log.write(f"$ {line}\n")
        log.flush()
        if dry_run:
            return
        proc = subprocess.run(
            list(cmd),
            cwd=str(PROJECT_ROOT),
            stdout=log,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"command failed with status {proc.returncode}: {line}; "
                f"log={log_path}"
            )


def stats_dir_complete(
    path: Path,
    required_other_columns: Sequence[str] = (),
) -> bool:
    if not path.is_dir():
        return False
    for name in ("qoe.csv", "waste_rate.csv", "transport.csv", "others.csv"):
        csv_path = path / name
        if not csv_path.is_file():
            return False
        try:
            with csv_path.open("r", encoding="utf-8", errors="ignore") as fh:
                reader = csv.reader(fh)
                header = next(reader, None)
                if header is None or next(reader, None) is None:
                    return False
                if name == "others.csv" and not set(
                    required_other_columns
                ).issubset(header):
                    return False
        except OSError:
            return False
    return True


def preserve_failed_stats(out_root: Path,
                          rel_dir: str,
                          after_ts: float) -> None:
    candidates = [
        p for p in PROJECT_ROOT.glob("stats_*")
        if p.is_dir() and p.stat().st_mtime >= after_ts - 1.0
    ]
    if not candidates:
        return

    fail_root = out_root / "failed_stats" / rel_dir
    fail_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    for src in sorted(candidates, key=lambda p: p.stat().st_mtime):
        dst = fail_root / f"{src.name}_{stamp}"
        if dst.exists():
            shutil.rmtree(dst)
        shutil.move(str(src), str(dst))
        print(f"[FAIL] preserved partial stats: {dst}")


def preserve_failed_output_dir(out_root: Path,
                               rel_dir: str,
                               dst: Path) -> None:
    if not dst.exists():
        return
    fail_root = out_root / "failed_stats" / rel_dir
    fail_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    failed_dst = fail_root / f"partial_{stamp}"
    if failed_dst.exists():
        shutil.rmtree(failed_dst)
    shutil.move(str(dst), str(failed_dst))
    print(f"[FAIL] preserved partial output: {failed_dst}")


def run_qoe_case(args: argparse.Namespace,
                 out_root: Path,
                 rel_dir: str,
                 qoe_args: Sequence[str],
                 dataset: Optional[str] = None,
                 force_serial: bool = False,
                 required_other_columns: Sequence[str] = (),
                 ) -> Optional[Path]:
    dataset = dataset or args.dataset
    rel_dir = slug_rel_path(rel_dir)
    dst = out_root / rel_dir
    cmd = qoe_base_cmd(args, dataset, force_serial=force_serial)
    cmd += list(qoe_args) + ["--out-dir", str(dst)]
    log_name = rel_dir.replace("/", "__") + ".log"
    log_path = out_root / "logs" / log_name
    if dst.exists() and not args.overwrite:
        if stats_dir_complete(dst, required_other_columns):
            print(f"[SKIP] complete: {dst}")
            return dst
        if not args.rerun_incomplete:
            raise RuntimeError(
                f"incomplete destination exists: {dst}; "
                "use --rerun-incomplete or --overwrite"
            )
        failed_dst = out_root / "failed_stats" / rel_dir
        failed_dst.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        moved = failed_dst / f"incomplete_{stamp}"
        shutil.move(str(dst), str(moved))
        print(f"[RERUN] moved incomplete result to {moved}")
    elif dst.exists() and args.overwrite:
        if dst.is_dir():
            shutil.rmtree(dst)
        else:
            dst.unlink()

    if args.dry_run:
        run_cmd(cmd, log_path, True)
        return None

    start = time.time()
    try:
        run_cmd(cmd, log_path, False)
        if not stats_dir_complete(dst, required_other_columns):
            raise RuntimeError(f"run_test.py finished but output is incomplete: {dst}")
    except Exception:
        preserve_failed_output_dir(out_root, rel_dir, dst)
        preserve_failed_stats(out_root, rel_dir, start)
        raise
    print(f"[OUT] {dst}")
    return dst


def write_note(path: Path, title: str, lines: Iterable[str]) -> None:
    path.mkdir(parents=True, exist_ok=True)
    with (path / "README.txt").open("w", encoding="utf-8") as fh:
        fh.write(title.rstrip() + "\n")
        fh.write("=" * len(title.rstrip()) + "\n\n")
        for line in lines:
            fh.write(line.rstrip() + "\n")


def default_chunk_size_datasets(dataset: str) -> List[Tuple[str, str]]:
    base = Path(dataset)
    if not base.is_absolute():
        base = (PROJECT_ROOT / base).resolve()

    canonical_chunks = base.parent / "chunks"
    prefix = base.parent / f"{base.name}_chunk"
    out: List[Tuple[str, str]] = []
    for seconds in (2, 3, 4, 5, 6):
        canonical = canonical_chunks / f"{seconds}s"
        legacy = prefix.parent / f"{prefix.name}_{seconds}s"
        candidate = canonical if canonical.is_dir() else legacy
        if (candidate / "video_set" / "manifest.mpd").exists():
            out.append((f"{seconds}s", os.path.relpath(candidate, PROJECT_ROOT)))
    return out


def main() -> None:
    args = parse_args()
    sections = selected_sections(args.sections)
    default_root_name = f"overall_tests_{slug_name(Path(args.dataset).name)}"
    out_root = Path(args.out_root) if args.out_root else PROJECT_ROOT / "result" / default_root_name
    if not out_root.is_absolute():
        out_root = PROJECT_ROOT / out_root
    out_root.mkdir(parents=True, exist_ok=True)

    manifest_lines = [
        f"dataset={args.dataset}",
        f"sections={','.join(sections)}",
        f"only_group={args.only_group or ''}",
        "cell_uplink_ratio=0.2",
        f"repeat={args.repeat}",
        f"seed={args.seed}",
        f"jobs={args.jobs}",
        f"port_base={args.port_base}",
        f"timeout={args.timeout:g}",
        f"retries={args.retries}",
        f"dry_run={int(args.dry_run)}",
        f"group_overall={GROUP_OVERALL}:{','.join(MODE_GROUPS[GROUP_OVERALL])}",
        f"group_ablation={GROUP_ABLATION}:{','.join(MODE_GROUPS[GROUP_ABLATION])}",
        f"group_single_path={GROUP_SINGLE_PATH}:{','.join(MODE_GROUPS[GROUP_SINGLE_PATH])}",
        f"group_xlink_sensitivity={GROUP_XLINK_SENSITIVITY}:{','.join(MODE_GROUPS[GROUP_XLINK_SENSITIVITY])}",
        f"group_resource_sensitivity={GROUP_RESOURCE_SENSITIVITY}:{','.join(MODE_GROUPS[GROUP_RESOURCE_SENSITIVITY])}",
        f"group_user_ops={GROUP_USER_OPS}:{','.join(MODE_GROUPS[GROUP_USER_OPS])}",
        f"group_loss_sensitivity={GROUP_LOSS_SENSITIVITY}:{','.join(MODE_GROUPS[GROUP_LOSS_SENSITIVITY])}",
        f"group_amphi_only={GROUP_AMPHI_ONLY}:{','.join(MODE_GROUPS[GROUP_AMPHI_ONLY])}",
    ]
    write_note(out_root, "overall run", manifest_lines)

    if "overall" in sections:
        run_qoe_case(
            args,
            out_root,
            "overall_performance",
            mode_group_arg(GROUP_OVERALL, "overall performance"),
        )

    if "ablation" in sections:
        run_qoe_case(
            args,
            out_root,
            "ablation/ds_as",
            mode_group_arg(GROUP_ABLATION, "DS/AS ablation"),
        )

    if "chunk_size" in sections:
        base = out_root / "sensitivity" / "chunk_size"
        chunk_size_datasets = (
            list(args.chunk_size_dataset)
            or default_chunk_size_datasets(args.dataset)
        )
        if not chunk_size_datasets:
            write_note(
                base,
                "chunk size sensitivity",
                [
                    "No chunk-size dataset variants were provided.",
                    "Use --chunk-size-dataset LABEL=PATH for each prepared video/trace dataset.",
                    f"Modes: {', '.join(MODE_GROUPS[GROUP_XLINK_SENSITIVITY])}.",
                ],
            )
        for label, dataset in chunk_size_datasets:
            run_qoe_case(
                args,
                out_root,
                f"sensitivity/chunk_size/{label}",
                mode_group_arg(GROUP_XLINK_SENSITIVITY, "chunk-size sensitivity"),
                dataset=dataset,
            )

    if "loss_rate" in sections:
        loss_dir = run_qoe_case(
            args,
            out_root,
            "sensitivity/loss_rate",
            mode_group_arg(
                GROUP_LOSS_SENSITIVITY, "packet-loss sensitivity")
            + ["--loss"],
        )
        if loss_dir is not None:
            write_note(
                loss_dir,
                "Packet-loss sensitivity",
                [
                    f"Modes: {', '.join(MODE_GROUPS[GROUP_LOSS_SENSITIVITY])}.",
                    "Loss rates: "
                    + ", ".join(f"{rate * 100:g}%" for rate in LOSS_RATES)
                    + ".",
                    "The Wi-Fi/Cell path with lower p50 downlink bandwidth is impaired in each network group.",
                    "The selected path is held fixed across methods, loss rates, and repeats in that group.",
                ],
            )

    if "owd_measurement" in sections:
        owd_dir = run_qoe_case(
            args,
            out_root,
            "sensitivity/owd_measurement",
            mode_group_arg(GROUP_AMPHI_ONLY, "OWD measurement")
            + ["--owd-measurement"],
        )
        if owd_dir is not None:
            write_note(
                owd_dir,
                "OWD measurement validation",
                [
                    "Mode: Amphi.",
                    "Data OWD uses the server data scheduler estimate and client_receive_timestamp - server_send_timestamp for matched QUIC STREAM packets.",
                    "ACK OWD uses the client ACK scheduler estimate and server_receive_timestamp - client_send_timestamp for matched ACK_MP packets.",
                    "SRTT is snapshotted at server data send and compared with server_ack_receive_timestamp - server_send_timestamp for the same sampled STREAM packet.",
                    "Both endpoints use the host clock, so the value includes mpshell queueing and does not use trace RTT.",
                    "STREAM and ACK_MP packets are deterministically sampled by packet number at 1/50 to limit diagnostic perturbation.",
                    "All five measurement records are emitted through xqc_log and copied from slog.log/clog.log into each archived run log.",
                ],
            )

    if "cold_start" in sections:
        run_qoe_case(
            args,
            out_root,
            "sensitivity/cold_start/global_swipe_distribution",
            mode_group_arg(GROUP_XLINK_SENSITIVITY, "cold-start sensitivity") + ["--cold-start"],
        )

    if "single_path" in sections:
        run_qoe_case(
            args,
            out_root,
            "sensitivity/single_path",
            mode_group_arg(GROUP_SINGLE_PATH, "single-path sensitivity"),
        )

    if "transport" in sections:
        cc_values = list(CC_SWEEP) if args.all_ccas else (args.cc or ["b", "c"])
        for cc in cc_values:
            run_qoe_case(
                args,
                out_root,
                f"sensitivity/transport/cc_{CC_NAMES[cc]}_link_buffer",
                mode_group_arg(GROUP_XLINK_SENSITIVITY, "transport sensitivity") + [
                    "--link-buf", "--cc", cc],
            )

    if "resource_usage" in sections:
        if args.jobs > 1:
            print(
                "[Resources] forcing serial execution to avoid cross-run CPU "
                "contention"
            )
        resource_dir = run_qoe_case(
            args,
            out_root,
            "sensitivity/resource_usage",
            mode_group_arg(
                GROUP_RESOURCE_SENSITIVITY, "Resource-usage sensitivity")
            + ["--resource-usage"],
            force_serial=True,
            required_other_columns=("total_cpu_usage_pct",),
        )
        if resource_dir is not None:
            write_note(
                resource_dir,
                "Resource usage sensitivity (CPU and memory)",
                [
                    f"Modes: {', '.join(MODE_GROUPS[GROUP_RESOURCE_SENSITIVITY])}.",
                    "total_cpu_usage_pct includes player, server, and the "
                    "Gamora policy process when present.",
                    "CPU usage is aggregate single-core-equivalent usage and "
                    "may exceed 100% for multithreaded execution.",
                    "Memory columns record per-run peak RSS in MiB.",
                    "Resource measurements are intentionally run serially.",
                ],
            )

    if "fast_swipe" in sections:
        run_qoe_case(
            args,
            out_root,
            "sensitivity/behavior/fast_swipe_0_4s",
            mode_group_arg(GROUP_XLINK_SENSITIVITY, "fast-swipe sensitivity")
            + ["--fast-swipe", f"{float(args.fast_swipe_sec):g}"],
        )

    if "user_ops" in sections:
        user_ops_dir = run_qoe_case(
            args,
            out_root,
            "sensitivity/behavior/user_ops",
            mode_group_arg(GROUP_USER_OPS, "user-interaction sensitivity")
            + ["--user-ops"],
            required_other_columns=(
                "user_ops_plan_signature",
                "user_ops_scheduled",
                "user_ops_executed",
            ),
        )
        if user_ops_dir is not None:
            write_note(
                user_ops_dir,
                "User interaction sensitivity",
                [
                    "Each played video independently schedules one operation with probability 0.1.",
                    "The operation is uniformly selected from pause, swipe-back, seek-forward, and speed-up; video 0 excludes swipe-back.",
                    "Every operation uses 2 seconds; speed-up runs at 2x and advances 4 seconds of media.",
                    "All modes in one network group share the same -E seed and therefore the same plan signature.",
                ],
            )

    if "params" in sections:
        run_qoe_case(
            args,
            out_root,
            "sensitivity/parameters/K_parallel_streams",
            mode_group_arg(GROUP_AMPHI_ONLY, "K parameter sensitivity") + ["--smdp-k"],
        )

        run_qoe_case(
            args,
            out_root,
            "sensitivity/parameters/H_smdp_horizon",
            mode_group_arg(GROUP_AMPHI_ONLY, "H parameter sensitivity") + ["--horizon"],
        )

    print(f"[DONE] result root: {out_root}")


if __name__ == "__main__":
    main()
