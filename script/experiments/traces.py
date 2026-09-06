import math
import os
import random
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

TracePairTuple = Tuple[str, str, str, str, str]


def write_strided_packet_trace(source_path: str,
                               output_path: str,
                               stride: int) -> None:
    """Write one packet timestamp per ``stride`` source packets."""
    if stride < 1:
        raise ValueError("packet-trace stride must be >= 1")

    source_path = os.path.abspath(source_path)
    output_path = os.path.abspath(output_path)
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    temporary_path = f"{output_path}.tmp.{os.getpid()}"
    packet_count = 0
    selected_count = 0

    try:
        with open(source_path, "r", encoding="utf-8") as source, open(
            temporary_path, "w", encoding="utf-8"
        ) as output:
            for line_number, raw_line in enumerate(source, start=1):
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    float(line.split()[0])
                except (IndexError, ValueError) as exc:
                    raise RuntimeError(
                        f"invalid packet timestamp in {source_path}:"
                        f"{line_number}: {line!r}"
                    ) from exc
                if packet_count % stride == 0:
                    output.write(line + "\n")
                    selected_count += 1
                packet_count += 1

        if packet_count == 0 or selected_count == 0:
            raise RuntimeError(f"packet trace is empty: {source_path}")
        os.replace(temporary_path, output_path)
    finally:
        try:
            os.unlink(temporary_path)
        except FileNotFoundError:
            pass


def read_rtt_file(path: str) -> List[int]:
    if not os.path.isfile(path):
        raise RuntimeError(f"RTT file not found: {path}")
    vals: List[int] = []
    with open(path) as f:
        for line in f:
            s = line.strip()
            if not s or s.upper() in ("NULL", "NAN"):
                continue
            parts = s.split()
            key = parts[0].lower()
            if key in ("rtt-trace-v1", "loop_ms"):
                continue
            token = parts[1] if len(parts) >= 2 else parts[0]
            try:
                v = int(round(float(token)))
            except ValueError:
                continue
            if v > 0:
                vals.append(v)
    if not vals:
        raise RuntimeError(f"No valid RTT in {path}")
    return sorted(vals)


def median_rtt_ms(path: str) -> int:
    vals = read_rtt_file(path)
    n = len(vals)
    mid = n // 2
    if n % 2:
        return vals[mid]
    return int(round((vals[mid - 1] + vals[mid]) / 2.0))


def rtt_trace_for_data_trace(path: str) -> Optional[str]:
    base, _ext = os.path.splitext(path)
    rtt_path = base + ".rtt"
    return rtt_path if os.path.isfile(rtt_path) else None


def calc_p50_bps(trace_path: str, mtu_bytes: int = 1500) -> int:
    try:
        with open(trace_path, "r") as f:
            secs = {}
            for line in f:
                s = line.strip()
                if not s:
                    continue
                try:
                    ts_ms = int(float(s.split()[0]))
                except ValueError:
                    continue
                sec = ts_ms // 1000
                secs[sec] = secs.get(sec, 0) + 1
        if not secs:
            return 0
        bps_list = sorted(count * mtu_bytes * 8 for count in secs.values())
        idx = max(0, int(math.ceil(0.5 * len(bps_list))) - 1)
        return int(bps_list[idx])
    except Exception:
        return 0


def calc_avg_bps(trace_path: str, mtu_bytes: int = 1500) -> int:
    try:
        with open(trace_path, "r") as f:
            secs = {}
            for line in f:
                s = line.strip()
                if not s:
                    continue
                try:
                    ts_ms = int(float(s.split()[0]))
                except ValueError:
                    continue
                sec = ts_ms // 1000
                secs[sec] = secs.get(sec, 0) + 1
        if not secs:
            return 0
        return int(round(sum(secs.values()) * mtu_bytes * 8 / len(secs)))
    except Exception:
        return 0


def calc_bucket_median_bps(trace_path: str,
                           bucket_s: int = 5,
                           mtu_bytes: int = 1500) -> int:
    if bucket_s <= 0:
        bucket_s = 5

    try:
        bucket_ms = bucket_s * 1000
        counts: Dict[int, int] = {}
        with open(trace_path, "r") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                try:
                    ts_ms = int(float(s.split()[0]))
                except ValueError:
                    continue
                bucket = ts_ms // bucket_ms
                counts[bucket] = counts.get(bucket, 0) + 1

        if not counts:
            return 0

        first = min(counts)
        last = max(counts)
        bucket_bps = [
            counts.get(bucket, 0) * mtu_bytes * 8 / float(bucket_s)
            for bucket in range(first, last + 1)
        ]
        bucket_bps.sort()
        n = len(bucket_bps)
        mid = n // 2
        if n % 2:
            return int(round(bucket_bps[mid]))
        return int(round((bucket_bps[mid - 1] + bucket_bps[mid]) / 2.0))
    except Exception:
        return 0


def scan_traces(network_dir: str):
    scenes = defaultdict(lambda: {"wifi": [], "lte_tmp": defaultdict(dict)})
    for dirpath, _dirs, files in os.walk(network_dir):
        for fn in files:
            if not fn.startswith(("wifi_", "lte_")):
                continue
            rel = os.path.relpath(os.path.join(dirpath, fn), network_dir)
            scene = rel.split(os.sep, 1)[0]
            fullpath = os.path.join(dirpath, fn)
            if fn.startswith("wifi_") and fn.endswith(".trace"):
                scenes[scene]["wifi"].append(fullpath)
            elif fn.startswith("lte_") and (fn.endswith(".up") or fn.endswith(".down")):
                base = fn[:-3] if fn.endswith(".up") else fn[:-5]
                d = scenes[scene]["lte_tmp"][base]
                d["up" if fn.endswith(".up") else "down"] = fullpath
    for scene, data in scenes.items():
        for d in data["lte_tmp"].values():
            if "up" in d and "down" in d:
                data.setdefault("lte_pairs", []).append((d["up"], d["down"]))
    return scenes


def scan_paired_trace_dir(source_dir: str,
                          seed: int,
                          min_total_bps: int = 0) -> List[TracePairTuple]:
    """Pair every primary path with a deterministic eligible peer path."""
    source_dir = os.path.abspath(source_dir)

    def paired_traces(path: str) -> List[Tuple[str, str, str]]:
        out: List[Tuple[str, str, str]] = []
        if not os.path.isdir(path):
            return out
        for fn in sorted(os.listdir(path)):
            if not fn.endswith(".down"):
                continue
            base = fn[:-5]
            up = os.path.join(path, base + ".up")
            down = os.path.join(path, fn)
            if os.path.isfile(up):
                out.append((base, up, down))
        return out

    wifi = paired_traces(os.path.join(source_dir, "wifi"))
    cell = paired_traces(os.path.join(source_dir, "cellular"))
    if not wifi or not cell:
        raise RuntimeError(
            f"bbb trace dataset not found: expected wifi/*.up/.down and "
            f"cellular/*.up/.down under {source_dir}"
        )

    rnd = random.Random(seed)
    median_cache: Dict[str, int] = {}

    def median_5s_bps(path: str) -> int:
        if path not in median_cache:
            median_cache[path] = calc_bucket_median_bps(path, bucket_s=5)
        return median_cache[path]

    def choose_peer(primary_down: str,
                    candidates: List[Tuple[str, str, str]]
                    ) -> Optional[Tuple[str, str, str]]:
        if min_total_bps <= 0:
            return rnd.choice(candidates)

        primary_median = median_5s_bps(primary_down)
        eligible = [
            item for item in candidates
            if primary_median + median_5s_bps(item[2]) > min_total_bps
        ]
        if not eligible:
            return None
        return rnd.choice(eligible)

    pairs: List[TracePairTuple] = []
    for base, wifi_up, wifi_down in wifi:
        chosen = choose_peer(wifi_down, cell)
        if chosen is None:
            continue
        _cell_base, cell_up, cell_down = chosen
        pairs.append((f"wifi_{base}", wifi_up, wifi_down, cell_up, cell_down))
    for base, cell_up, cell_down in cell:
        chosen = choose_peer(cell_down, wifi)
        if chosen is None:
            continue
        _wifi_base, wifi_up, wifi_down = chosen
        pairs.append((f"cellular_{base}", wifi_up, wifi_down, cell_up, cell_down))

    return pairs


def filter_trace_pairs_by_min_bitrate(
        pairs: List[TracePairTuple],
        min_total_bps: int) -> Tuple[List[TracePairTuple], int]:
    if min_total_bps <= 0:
        return pairs, 0

    median_cache: Dict[str, int] = {}

    def median_5s_bps(path: str) -> int:
        if path not in median_cache:
            median_cache[path] = calc_bucket_median_bps(path, bucket_s=5)
        return median_cache[path]

    kept: List[TracePairTuple] = []
    dropped = 0
    for scene, wifi_up, wifi_down, cell_up, cell_down in pairs:
        total_median_bps = median_5s_bps(wifi_down) + median_5s_bps(cell_down)
        if total_median_bps > min_total_bps:
            kept.append((scene, wifi_up, wifi_down, cell_up, cell_down))
        else:
            dropped += 1

    return kept, dropped
