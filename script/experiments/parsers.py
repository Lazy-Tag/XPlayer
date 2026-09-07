import json
import re
from typing import List, Optional


NUM = r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?'

CONSUMER_RE = re.compile(
    r"\[(?:\d{2}:\d{2}:\d{3,6}\s+)?INFO\s+Consumer\].*?"
    r"Timestamp=([0-9]{1,2}(?::[0-9]{2})?:[0-9]{2}\.[0-9]{3})\|"
    r"Buffered=([0-9]{1,2}(?::[0-9]{2})?:[0-9]{2}\.[0-9]{3})\|",
    re.IGNORECASE
)

QOE_RE = re.compile(
    rf"""
    (?:\[\s*QoE\s*\]\s*)?
    qoe=\s*(?P<qoe>{NUM})\s*,\s*
    avg_bitrate=\s*(?P<avg_bitrate>{NUM})\s*Mbps\s*,\s*
    (?:avg_vmaf=\s*(?P<avg_vmaf>{NUM})\s*,\s*)?
    switch=\s*(?P<switch>{NUM})\s*,\s*
    rebuffering_time=\s*(?P<rebuffering>{NUM})\s*s,\s*
    (?:
        ttff=\s*(?P<ttff>{NUM})\s*s
        |
        start_time=\s*(?P<start_time>{NUM})\s*s
        (?:\s*,\s*ttff=\s*(?P<legacy_ttff>{NUM})\s*s)?
    )
    (?:\s*,\s*bitrates=\{{\s*(?P<bitrates>[^}}]*)\s*\}})?
    (?:\s*,\s*video_consume_time_ms=\{{\s*(?P<video_consume_time_ms>[^}}]*)\s*\}})?
    (?:\s*,\s*video_consume_mb=\{{\s*(?P<video_consume_mb>[^}}]*)\s*\}})?
    (?:\s*,\s*recv_data=\s*(?P<recv_data>[0-9]+(?:\.[0-9]+)?(?:[KMG]?B)))?
    (?:\s*,\s*played_time=\s*(?P<played_time>{NUM})\s*s?)?
    (?:\s*,\s*waste_rate=\s*(?P<waste_rate>{NUM})\s*)?
    (?:\s*,\s*consume_time_ms=\s*(?P<consume_time_ms>{NUM})\s*)?
    (?:\s*,\s*recv_video_time_ms=\s*(?P<recv_video_time_ms>{NUM})\s*)?
    (?:\s*,\s*consume_data_mb=\s*(?P<consume_data_mb>{NUM})\s*)?
    (?:\s*,\s*recv_video_data_mb=\s*(?P<recv_video_data_mb>{NUM})\s*)?
    (?:\s*,\s*idle_time=\s*(?P<idle_time>{NUM})\s*s?)?
    (?:\s*,\s*avg_task_time=\s*(?P<avg_task_time>{NUM})\s*s?)?
    """,
    re.IGNORECASE | re.VERBOSE
)

ERR_RE = re.compile(rf'ABR Update[^\n]*\bErr=\s*({NUM})', re.IGNORECASE)
ABR_SAMPLE_BW_RE = re.compile(
    rf'ABR Update[^\n]*\bMeasured=\s*({NUM})\s*Mbps',
    re.IGNORECASE,
)
ABR_EST_BW_RE = re.compile(
    rf'ABR Update[^\n]*\bEstimate=\s*({NUM})\s*Mbps',
    re.IGNORECASE,
)
TRANSPORT_TASK_TIME_RE = re.compile(
    rf'\bTransport\][^\n]*\bCost=\s*({NUM})\s*s\b',
    re.IGNORECASE,
)
SMDP_COST_RE = re.compile(
    r"\bSMDP\b[^\n]*?\bcost=\s*([0-9]+(?:\.[0-9]+)?)\s*ms\b",
    re.IGNORECASE
)
SMDP_AVG_COST_RE = re.compile(
    rf"\bavg_smdp_cost_ms=\s*(?P<avg>{NUM})\s*,\s*"
    rf"smdp_run_count=\s*(?P<count>\d+)\b",
    re.IGNORECASE,
)
ABR_SUMMARY_RE = re.compile(
    rf"\babr_avg_err=\s*(?P<avg_err>{NUM})\s*,\s*"
    rf"abr_err_count=\s*(?P<err_count>\d+)\s*,\s*"
    rf"abr_avg_bw_sample=\s*(?P<avg_sample>{NUM})\s*,\s*"
    rf"abr_sample_count=\s*(?P<sample_count>\d+)\s*,\s*"
    rf"abr_avg_est_bandwidth=\s*(?P<avg_est>{NUM})\s*,\s*"
    rf"abr_est_count=\s*(?P<est_count>\d+)\b",
    re.IGNORECASE,
)
ABR_ERRORS_RE = re.compile(r"\babr_errors=\s*\[([^\]]*)\]", re.IGNORECASE)


def extract_json_value(text: str, key: str):
    marker = f"{key}="
    pos = text.find(marker)
    if pos < 0:
        return None

    start = text.find("[", pos + len(marker))
    if start < 0:
        return None

    depth = 0
    for i in range(start, len(text)):
        ch = text[i]
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start:i + 1])
                except json.JSONDecodeError:
                    return None

    return None

def time_to_seconds(s: str) -> float:
    parts = s.split(":")
    if len(parts) == 2:
        m, rest = parts
        return int(m) * 60 + float(rest)
    if len(parts) == 3:
        h, m, rest = parts
        return int(h) * 3600 + int(m) * 60 + float(rest)
    raise ValueError(f"invalid time string: {s!r}")


def size_to_bits(s: str, *, binary: bool = True) -> int:
    m = re.fullmatch(
        r"\s*(\d+(?:\.\d+)?)\s*([KMGTP]?B)\s*",
        s.strip(),
        re.IGNORECASE,
    )
    if not m:
        raise ValueError(f"invalid size string: {s!r}")
    num = float(m.group(1))
    unit = m.group(2).upper()
    step = 1024 if binary else 1000
    pow_map = {"B": 0, "KB": 1, "MB": 2, "GB": 3, "TB": 4, "PB": 5}
    if unit not in pow_map:
        raise ValueError(f"unsupported unit: {unit}")
    bytes_ = num * (step ** pow_map[unit])
    return int(round(bytes_ * 8))


def extract_buffer_levels_seconds(text: str) -> List[float]:
    levels: List[float] = []
    for m in CONSUMER_RE.finditer(text):
        ts_s = time_to_seconds(m.group(1))
        buf_s = time_to_seconds(m.group(2))
        lvl = buf_s - ts_s
        if lvl < 0 and lvl > -1e-6:
            lvl = 0.0
        levels.append(lvl)
    return levels


def extract_smdp_avg_cost_ms(*texts: str) -> Optional[float]:
    summary_costs = []
    costs: List[float] = []
    for t in texts:
        if not t:
            continue
        summary_costs.extend(SMDP_AVG_COST_RE.finditer(t))
        for m in SMDP_COST_RE.finditer(t):
            try:
                costs.append(float(m.group(1)))
            except ValueError:
                continue
    if summary_costs:
        summary = summary_costs[-1]
        return (float(summary.group("avg"))
                if int(summary.group("count")) > 0 else None)
    if not costs:
        return None
    return sum(costs) / len(costs)


def extract_abr_summary(*texts: str):
    summaries = []
    for value in texts:
        if value:
            summaries.extend(ABR_SUMMARY_RE.finditer(value))
    if not summaries:
        return None
    match = summaries[-1]
    return {
        "avg_err": float(match.group("avg_err")),
        "err_count": int(match.group("err_count")),
        "avg_sample": float(match.group("avg_sample")),
        "sample_count": int(match.group("sample_count")),
        "avg_est": float(match.group("avg_est")),
        "est_count": int(match.group("est_count")),
    }


def extract_abr_errors(*texts: str) -> Optional[List[float]]:
    matches = []
    for value in texts:
        if value:
            matches.extend(ABR_ERRORS_RE.findall(value))
    if not matches:
        return None
    return [float(value) for value in re.findall(NUM, matches[-1])]


def clamp01(v: float) -> float:
    return max(0.0, min(1.0, v))


def parse_client_output(text: str):
    buffer_levels = extract_buffer_levels_seconds(text)

    q = QOE_RE.search(text)
    if not q:
        raise RuntimeError("No QoE line matched in the output (expected server output in the format '[QoE] ... bitrates={...}')")

    qoe = float(q.group("qoe"))
    avg_br = float(q.group("avg_bitrate"))
    avg_vmaf = float(q.group("avg_vmaf")) if q.group("avg_vmaf") else 0.0
    switch_pen = float(q.group("switch"))
    rebuf_s = float(q.group("rebuffering"))
    ttff_s = float(q.group("ttff") or q.group("legacy_ttff")
                   or q.group("start_time"))
    bitrate_seq = q.group("bitrates") or ""
    video_consume_time_ms = q.group("video_consume_time_ms") or ""
    qoe_details = extract_json_value(text, "qoe_details") or []
    waste_details = extract_json_value(text, "waste_details") or []

    recv_data_bits = size_to_bits(q.group("recv_data")) if q.group("recv_data") else 0
    played_s = float(q.group("played_time")) if q.group("played_time") else 0.0

    waste_rate = q.group("waste_rate")
    recv_video_time_ms = (
        float(q.group("recv_video_time_ms"))
        if q.group("recv_video_time_ms")
        else 0.0
    )
    if q.group("consume_time_ms"):
        consume_time_ms = float(q.group("consume_time_ms"))
    elif waste_rate is not None and recv_video_time_ms > 0.0:
        consume_time_ms = recv_video_time_ms * (1.0 - float(waste_rate))
    else:
        consume_time_ms = 0.0
    waste_rate_val = float(waste_rate) if waste_rate is not None else 0.0
    consume_data_mb = (
        float(q.group("consume_data_mb"))
        if q.group("consume_data_mb") else 0.0
    )
    recv_video_data_mb = (
        float(q.group("recv_video_data_mb"))
        if q.group("recv_video_data_mb") else 0.0
    )

    if qoe_details:
        qoe = sum(float(v.get("qoe", 0.0)) for v in qoe_details) / len(qoe_details)
        avg_br = sum(float(v.get("bitrate", 0.0)) for v in qoe_details) / len(qoe_details)
        switch_pen = sum(float(v.get("switch", 0.0)) for v in qoe_details) / len(qoe_details)
        rebuf_s = sum(float(v.get("rebuffering", 0.0)) for v in qoe_details) / len(qoe_details)
        ttff_s = sum(float(v.get("ttff", 0.0)) for v in qoe_details) / len(qoe_details)

    if waste_details:
        consume_time_ms = sum(
            float(v.get("consume_time_ms", 0.0)) for v in waste_details
        )
        recv_video_time_ms = sum(
            float(v.get("recv_video_time_ms", 0.0)) for v in waste_details
        )
        detail_recv_data_mb = sum(
            float(v.get("recv_data_mb", 0.0)) for v in waste_details
        )
        if detail_recv_data_mb > 0.0:
            consume_data_mb = sum(
                float(v.get("consume_data_mb", 0.0)) for v in waste_details
            )
            recv_video_data_mb = detail_recv_data_mb
    if recv_video_data_mb > 0.0:
        waste_rate_val = clamp01(1.0 - consume_data_mb / recv_video_data_mb)
    elif recv_video_time_ms > 0.0:
        waste_rate_val = clamp01(1.0 - consume_time_ms / recv_video_time_ms)

    idle_time_s = float(q.group("idle_time")) if q.group("idle_time") else 0.0
    avg_task_time_s = (
        float(q.group("avg_task_time")) if q.group("avg_task_time") else 0.0
    )
    denom = max(0.0, played_s + rebuf_s - idle_time_s)
    bandwidth_val = (recv_data_bits / 1024 / 1024 / denom) if denom > 1e-9 else 0.0

    delay_nums: List[int] = []
    for m in re.finditer(r"Delay=\[([^\]]*)\]", text):
        delay_nums.extend(int(x) for x in re.findall(r"\d+", m.group(1)))

    metrics = {
        "qoe": qoe,
        "avg_bitrate": avg_br,
        "avg_vmaf": avg_vmaf,
        "switch_pen": switch_pen,
        "rebuffering_time": rebuf_s,
        "ttff": ttff_s,
        "qoe_details": qoe_details,
        "waste_rate": waste_rate_val,
        "consume_time_ms": consume_time_ms,
        "recv_video_time_ms": recv_video_time_ms,
        "consume_data_mb": consume_data_mb,
        "recv_video_data_mb": recv_video_data_mb,
        "waste_details": waste_details,
        "idle_time": idle_time_s,
        "avg_task_time": avg_task_time_s,
        "bitrates": bitrate_seq,
        "video_consume_time_ms": video_consume_time_ms,
    }
    return metrics, " ".join(map(str, delay_nums)), bandwidth_val, buffer_levels
