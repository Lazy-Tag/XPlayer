import csv
import json
import math
import os
import re
from typing import Dict, List, Optional

from .resource_usage import MEMORY_METRIC_FIELDS
from .parsers import (
    ABR_EST_BW_RE,
    ABR_SAMPLE_BW_RE,
    ERR_RE,
    TRANSPORT_TASK_TIME_RE,
    extract_reorder_blocked_bytes,
    extract_abr_errors,
    extract_abr_summary,
    extract_smdp_avg_cost_ms,
)


def csv_write_and_fsync(writer: csv.writer, fh, row: List):
    writer.writerow(row)
    fh.flush()
    os.fsync(fh.fileno())


TABLE_NAMES = ("qoe", "waste_rate", "transport", "others")


def _record_amphi_min_play_prob(args) -> bool:
    return bool(
        args.amphi_prob_sweep
        or getattr(args, "record_amphi_min_play_prob", False)
    )


def _record_repeat(args) -> bool:
    return int(getattr(args, "repeat", 1)) > 1


def _record_cca(args) -> bool:
    return bool(getattr(args, "cca_sweep", False))


def _record_resource(args) -> bool:
    return bool(
        getattr(args, "resource", None) is not None
        or getattr(args, "chunk_durations", None) is not None
    )


def _param_header(args) -> List[str]:
    header: List[str] = []
    if _record_resource(args): header += ["resource"]
    if args.h_sweep:
        header += ["horizon", "avg_smdp_cost_ms"]
    if args.loss:         header += ["loss_rate"]
    if args.link_buf:     header += ["link_buf"]
    if args.recv_win:     header += ["recv_win"]
    if args.k_sweep:      header += ["lambda"]
    if args.smdp_k_sweep: header += ["smdp_k"]
    if getattr(args, "smdp_run_intervals_ms", None) is not None:
        header += ["smdp_run_interval_ms"]
    if _record_amphi_min_play_prob(args): header += ["amphi_min_play_prob"]
    if args.cold_start:   header += ["cold_start"]
    if getattr(args, "user_ops", False): header += ["user_ops"]
    if _record_cca(args): header += ["cca"]
    if _record_repeat(args): header += ["repeat"]
    return header


def build_table_headers(args) -> Dict[str, List[str]]:
    common = ["test_name", "group", "scene"]
    suffix = _param_header(args)
    return {
        "qoe": common + [
            # Legacy column name retained for plotting compatibility;
            # avg_qoe now stores total QoE for the run, not a video mean.
            # rebuffering_time, switch_pen and ttff are also run totals.
            "avg_qoe", "avg_bitrate", "avg_vmaf", "rebuffering_time",
            "switch_pen", "ttff", "details",
        ] + suffix,
        "waste_rate": common + [
            "avg_waste_rate", "consume_data_mb", "recv_video_data_mb",
            "consume_time_ms", "recv_video_time_ms", "details",
        ] + suffix,
        "transport": common + [
            "bandwidth", "avg_assembling_delay", "avg_ack_owd",
            "avg_allocation_ack_delay", "lost_count", "reinject",
            "avg_task_time", "task_times", "assembling_delay", "ack_owd",
            "allocation_ack_delay", "ack_on_same_path", "reorder_blocked_bytes",
        ] + suffix,
        "others": common + [
            "avg_err", "err_count", "avg_bw_sample",
            "avg_harmonic_est_bandwidth", "idle_time", "errors",
            "buffer_levels",
        ] + ([
            "user_ops_plan_signature", "user_ops_scheduled",
            "user_ops_executed",
        ] if getattr(args, "user_ops", False) else []) + ([
            "cpu_wall_time_s", "cpu_measurement_time_s",
            "client_cpu_time_s", "server_cpu_time_s", "policy_cpu_time_s",
            "client_cpu_usage_pct", "server_cpu_usage_pct",
            "policy_cpu_usage_pct", "total_cpu_usage_pct",
        ] + list(MEMORY_METRIC_FIELDS) + ["resource_jobs", "resource_cpu_affinity"]
        if getattr(args, "resource_usage", False) else []) + suffix,
    }


ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
ALLOC_TIME_RE = re.compile(r"\[([0-9]+):([0-9]{2}):([0-9]{3,6})\s+")
ALLOC_TIMESTAMP_US_RE = re.compile(r"\btimestamp_us=(\d+)(?:lu)?\b")
ALLOC_UPDATE_RE = re.compile(
    r"\b(CLIENT|SERVER) QoE Allocation\]\s+version=(\d+)(?:lu)?\b"
)
USER_OP_PLAN_RE = re.compile(
    r"UserOps Plan\].*?signature=([0-9a-fA-F]+).*?scheduled=(\d+)"
)
USER_OP_SUMMARY_RE = re.compile(
    r"UserOps Summary\].*?signature=([0-9a-fA-F]+).*?"
    r"scheduled=(\d+)\s+executed=(\d+)"
)


def _alloc_log_time_ms(line: str):
    monotonic_match = ALLOC_TIMESTAMP_US_RE.search(line)
    if monotonic_match:
        return int(monotonic_match.group(1)) / 1000.0

    m = ALLOC_TIME_RE.search(line)
    if not m:
        return None
    frac = m.group(3)
    return (int(m.group(1)) * 60 + int(m.group(2))) * 1000.0 + int(frac) * 1000.0 / (10 ** len(frac))


def extract_allocation_ack_delays(cli_text: str, delta_out: str) -> List[float]:
    client_times: Dict[int, float] = {}
    for raw in cli_text.splitlines():
        line = ANSI_RE.sub("", raw)
        m = ALLOC_UPDATE_RE.search(line)
        if not m or m.group(1) != "CLIENT":
            continue
        ts = _alloc_log_time_ms(line)
        if ts is not None:
            client_times[int(m.group(2))] = ts

    delays: List[float] = []
    for raw in delta_out.splitlines():
        line = ANSI_RE.sub("", raw)
        m = ALLOC_UPDATE_RE.search(line)
        if not m or m.group(1) != "SERVER":
            continue
        version = int(m.group(2))
        client_ts = client_times.get(version)
        server_ts = _alloc_log_time_ms(line)
        if client_ts is None or server_ts is None:
            continue
        delta = server_ts - client_ts
        if delta >= 0:
            delays.append(round(float(delta), 3))

    return delays


def _extract_ack_path_ratio(
    delta_out: str,
    path_label: str,
    count_label: str,
) -> float:
    """Return a sample-weighted ACK path ratio.

    New logs expose the exact matching and total sample counts.  For legacy
    logs, pair each per-stream ratio with its preceding ACK OWD sample list;
    this skips empty stream windows instead of treating them as zero-valued
    observations.
    """
    count_re = re.compile(
        rf"\[ACK on {re.escape(path_label)} Path\]:\s*[0-9.]+"
        rf"\|{re.escape(count_label)}:(\d+)\|total:(\d+)"
    )
    count_matches = count_re.findall(delta_out)
    if count_matches:
        matching = sum(int(value) for value, _ in count_matches)
        total = sum(int(value) for _, value in count_matches)
        return matching / total if total > 0 else math.nan

    ratio_re = re.compile(
        rf"\[ACK on {re.escape(path_label)} Path\]:\s*([0-9.]+)"
    )
    pending_sample_count = None
    weighted_matching = 0.0
    total_samples = 0
    for raw in delta_out.splitlines():
        ack_owd_match = re.search(r"\[ACK OWD\]([^|]*)\|", raw)
        if ack_owd_match:
            pending_sample_count = len(re.findall(r"\d+", ack_owd_match.group(1)))

        ratio_match = ratio_re.search(raw)
        if ratio_match and pending_sample_count is not None:
            if pending_sample_count > 0:
                weighted_matching += (
                    float(ratio_match.group(1)) * pending_sample_count
                )
                total_samples += pending_sample_count
            pending_sample_count = None

    return (
        weighted_matching / total_samples
        if total_samples > 0
        else math.nan
    )


def extract_server_metrics(delta_out: str) -> Dict[str, object]:
    ack_nums: List[int] = []
    for m in re.finditer(r"\[ACK OWD\][^\n]*", delta_out):
        ack_nums.extend(int(x) for x in re.findall(r"\d+", m.group(0)))

    matches = re.findall(r"Avg ACK Delay:\s*([\d.]+)", delta_out)
    avg_ack_owd = matches[-1] if matches else 0

    allocation_matches = re.findall(
        r"avg_allocation_ack_delay:\s*([\d.]+)", delta_out,
        re.IGNORECASE,
    )
    avg_allocation_ack_delay = (
        float(allocation_matches[-1]) if allocation_matches else None
    )

    ack_on_wifi_path = _extract_ack_path_ratio(
        delta_out, "Wi-Fi", "wifi"
    )
    ack_sp_avg = _extract_ack_path_ratio(
        delta_out, "Same", "same"
    )

    return {
        "ack_str": " ".join(map(str, ack_nums)),
        "avg_ack_owd": avg_ack_owd,
        "avg_allocation_ack_delay": avg_allocation_ack_delay,
        "ack_on_wifi_path": (
            f"{ack_on_wifi_path:.3f}" if not math.isnan(ack_on_wifi_path) else ""
        ),
        "ack_sp_str": f"{ack_sp_avg:.3f}" if not math.isnan(ack_sp_avg) else "",
        "lost_cnt": sum(int(x) for x in re.findall(r"Lost:\s*(\d+)", delta_out)),
        "reinj_cnt": sum(int(x) for x in re.findall(r"Reinject:\s*(\d+)", delta_out)),
    }


def _param_values(args,
                  cli_text: str,
                  delta_out: str,
                  lb_val,
                  rw_val,
                  k_val,
                  h_val,
                  loss_val,
                  smdp_k_val,
                  amphi_prob_val,
                  repeat_idx: int = 1,
                  cca_val: str = "",
                  resource_val: str = "",
                  cold_start_mode: str = "all_video",
                  smdp_run_interval_ms: Optional[int] = None) -> List:
    values: List[str] = []
    if _record_resource(args): values += [resource_val]
    if args.h_sweep:
        smdp_avg = extract_smdp_avg_cost_ms(cli_text, delta_out)
        smdp_avg_str = f"{smdp_avg:.3f}" if smdp_avg is not None else ""
        values += [str(int(h_val)), smdp_avg_str]
    if args.loss:         values += [f"{float(loss_val):g}"]
    if args.link_buf:     values += [str(int(lb_val))]
    if args.recv_win:     values += [str(int(rw_val))]
    if args.k_sweep:      values += [str(k_val)]
    if args.smdp_k_sweep: values += [str(int(smdp_k_val))]
    if getattr(args, "smdp_run_intervals_ms", None) is not None:
        values += [str(int(smdp_run_interval_ms))]
    if _record_amphi_min_play_prob(args):
        values += [
            "" if amphi_prob_val is None else f"{float(amphi_prob_val):g}"
        ]
    if args.cold_start:
        if cold_start_mode not in ("all_video", "per_video"):
            raise ValueError(f"invalid cold-start mode: {cold_start_mode!r}")
        values += [cold_start_mode]
    if getattr(args, "user_ops", False): values += ["1"]
    if _record_cca(args): values += [cca_val]
    if _record_repeat(args): values += [str(int(repeat_idx))]
    return values


def build_result_rows(args,
                      mode_name: str,
                      pair_group_idx: int,
                      scene: str,
                      hide_scene: bool,
                      client_metrics: Dict[str, object],
                      delay_str: str,
                      bandwidth_val: float,
                      buffer_levels: List[float],
                      cli_text: str,
                      delta_out: str,
                      lb_val,
                      rw_val,
                      k_val,
                      h_val,
                      loss_val,
                      smdp_k_val,
                      amphi_prob_val,
                      repeat_idx: int = 1,
                      cca_val: str = "",
                      resource_metrics: Optional[Dict[str, object]] = None,
                      resource_val: str = "",
                      client_transport_log: str = "",
                      server_transport_log: str = "",
                      cold_start_mode: str = "all_video",
                      smdp_run_interval_ms: Optional[int] = None,
                      ) -> Dict[str, List]:
    metrics = extract_server_metrics(delta_out)

    abr_summary = extract_abr_summary(cli_text, delta_out)
    abr_summary_errors = extract_abr_errors(cli_text, delta_out)
    err_vals = [float(v) for v in ERR_RE.findall(cli_text)]
    err_vals += [float(v) for v in ERR_RE.findall(delta_out)]
    avg_err_str = (
        f"{abr_summary['avg_err']:.3f}"
        if abr_summary and abr_summary["err_count"] > 0
        else f"{(sum(err_vals) / len(err_vals)):.3f}" if err_vals
        else ""
    )

    sample_bw_vals = [float(v) for v in ABR_SAMPLE_BW_RE.findall(cli_text)]
    sample_bw_vals += [float(v) for v in ABR_SAMPLE_BW_RE.findall(delta_out)]
    avg_sample_bw_str = (
        f"{abr_summary['avg_sample']:.3f}"
        if abr_summary and abr_summary["sample_count"] > 0
        else f"{(sum(sample_bw_vals) / len(sample_bw_vals)):.3f}"
        if sample_bw_vals else ""
    )

    est_bw_vals = [float(v) for v in ABR_EST_BW_RE.findall(cli_text)]
    est_bw_vals += [float(v) for v in ABR_EST_BW_RE.findall(delta_out)]
    avg_est_bw_str = (
        f"{abr_summary['avg_est']:.3f}"
        if abr_summary and abr_summary["est_count"] > 0
        else f"{(sum(est_bw_vals) / len(est_bw_vals)):.3f}"
        if est_bw_vals else ""
    )

    delay_list = [float(x) for x in delay_str.split()] if delay_str.strip() else []
    delay_avg = (sum(delay_list) / len(delay_list)) if delay_list else 0.0
    alloc_ack_delays = extract_allocation_ack_delays(
        client_transport_log, server_transport_log)
    if not alloc_ack_delays:
        alloc_ack_delays = extract_allocation_ack_delays(cli_text, delta_out)
    aggregate_alloc_ack_avg = metrics["avg_allocation_ack_delay"]
    alloc_ack_avg = (
        sum(alloc_ack_delays) / len(alloc_ack_delays)
        if alloc_ack_delays
        else float(aggregate_alloc_ack_avg)
        if aggregate_alloc_ack_avg is not None
        else 0.0
    )
    alloc_ack_str = " ".join(f"{v:.3f}" for v in alloc_ack_delays)

    task_times = [float(v) for v in TRANSPORT_TASK_TIME_RE.findall(cli_text)]
    task_times += [float(v) for v in TRANSPORT_TASK_TIME_RE.findall(delta_out)]
    task_times_json = json.dumps(task_times, separators=(",", ":"))

    scene_out = "" if hide_scene else scene
    common = [mode_name, pair_group_idx, scene_out]
    suffix = _param_values(
        args, cli_text, delta_out, lb_val, rw_val, k_val, h_val,
        loss_val, smdp_k_val, amphi_prob_val, repeat_idx, cca_val,
        resource_val, cold_start_mode, smdp_run_interval_ms,
    )

    qoe_details = json.dumps(
        client_metrics.get("qoe_details", []),
        ensure_ascii=False,
        separators=(",", ":"),
    )
    waste_details = json.dumps(
        client_metrics.get("waste_details", []),
        ensure_ascii=False,
        separators=(",", ":"),
    )
    errors_json = json.dumps(
        abr_summary_errors if abr_summary_errors is not None else err_vals,
        separators=(",", ":"),
    )
    buffer_levels_json = json.dumps(
        [round(float(v), 3) for v in buffer_levels],
        separators=(",", ":"),
    )

    resource_values: List[str] = []
    if getattr(args, "resource_usage", False):
        if resource_metrics is None:
            raise ValueError("Resource metrics are required when --resource-usage is set")
        resource_values = [
            f"{float(resource_metrics[name]):.6f}"
            for name in (
                "cpu_wall_time_s", "cpu_measurement_time_s",
                "client_cpu_time_s", "server_cpu_time_s",
                "policy_cpu_time_s", "client_cpu_usage_pct",
                "server_cpu_usage_pct", "policy_cpu_usage_pct",
                "total_cpu_usage_pct",
            )
        ]
        resource_values += [
            f"{float(resource_metrics[name]):.6f}" if name in resource_metrics else ""
            for name in MEMORY_METRIC_FIELDS
        ]
        resource_values += [str(resource_metrics.get("resource_jobs", 1)),
                            str(resource_metrics.get("resource_cpu_affinity", ""))]

    user_ops_values: List[str] = []
    if getattr(args, "user_ops", False):
        plan_matches = USER_OP_PLAN_RE.findall(cli_text)
        summary_matches = USER_OP_SUMMARY_RE.findall(cli_text)
        if summary_matches:
            signature, scheduled, executed = summary_matches[-1]
        elif plan_matches:
            signature, scheduled = plan_matches[-1]
            executed = ""
        else:
            signature = scheduled = executed = ""
        user_ops_values = [signature.lower(), scheduled, executed]

    return {
        "qoe": common + [
            f"{float(client_metrics.get('qoe', 0.0)):.3f}",
            f"{float(client_metrics.get('avg_bitrate', 0.0)):.3f}",
            f"{float(client_metrics.get('avg_vmaf', 0.0)):.3f}",
            f"{float(client_metrics.get('rebuffering_time', 0.0)):.3f}",
            f"{float(client_metrics.get('switch_pen', 0.0)):.3f}",
            f"{float(client_metrics.get('ttff', 0.0)):.3f}",
            qoe_details,
        ] + suffix,
        "waste_rate": common + [
            f"{float(client_metrics.get('waste_rate', 0.0)):.3f}",
            f"{float(client_metrics.get('consume_data_mb', 0.0)):.6f}",
            f"{float(client_metrics.get('recv_video_data_mb', 0.0)):.6f}",
            f"{float(client_metrics.get('consume_time_ms', 0.0)):.3f}",
            f"{float(client_metrics.get('recv_video_time_ms', 0.0)):.3f}",
            waste_details,
        ] + suffix,
        "transport": common + [
            round(bandwidth_val, 2),
            f"{delay_avg:.3f}" if delay_list else "",
            metrics["avg_ack_owd"],
            f"{alloc_ack_avg:.3f}",
            metrics["lost_cnt"],
            metrics["reinj_cnt"],
            f"{float(client_metrics.get('avg_task_time', 0.0)):.3f}",
            task_times_json,
            delay_str,
            metrics["ack_str"],
            alloc_ack_str,
            metrics["ack_sp_str"],
            " ".join(map(str, extract_reorder_blocked_bytes(cli_text))),
        ] + suffix,
        "others": common + [
            avg_err_str,
            abr_summary["err_count"] if abr_summary else len(err_vals),
            avg_sample_bw_str,
            avg_est_bw_str,
            f"{float(client_metrics.get('idle_time', 0.0)):.3f}",
            errors_json,
            buffer_levels_json,
        ] + user_ops_values + resource_values + suffix,
    }
