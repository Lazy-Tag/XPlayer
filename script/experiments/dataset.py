import os
import tempfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Sequence, Tuple

from .config import (
    DEFAULT_VIDEO_SET_DIR,
    FIXED_BBB_LADDER_BPS,
    PACKAGED_DATASET_DIR,
    SCRIPT_DIR,
    VIDEO_SERVER_ORIGIN,
)


def _has_trace_dataset(path: str) -> bool:
    has_old_network_layout = os.path.isdir(os.path.join(path, "network_trace"))
    has_switch_trace = os.path.isdir(os.path.join(path, "switch_trace"))
    has_bbb_network_layout = (
        os.path.isdir(os.path.join(path, "wifi"))
        and os.path.isdir(os.path.join(path, "cellular"))
    )
    return (has_old_network_layout and has_switch_trace) or has_bbb_network_layout


def packaged_trace_set_dir() -> str:
    path = os.path.join(PACKAGED_DATASET_DIR, "trace_set")
    if not _has_trace_dataset(path):
        raise RuntimeError(
            f"packaged trace set is incomplete: {path}; "
            "see README.md for anonymous dependency download instructions")
    switch_dir = os.path.join(path, "switch_trace")
    if not os.path.isdir(switch_dir):
        raise RuntimeError(f"packaged trace set has no switch_trace: {path}")
    return path


def packaged_network_trace_dir() -> str:
    return packaged_trace_set_dir()


def resolve_network_trace_dir(override: str = "") -> str:
    """Resolve the actual Wi-Fi/cellular trace directory.

    The repository contains one fixed 89-case trace set. An explicit directory
    remains available for one-off trace qualification.
    """
    if override:
        path = os.path.abspath(override)
        if not (_has_trace_dataset(path)
                and os.path.isdir(os.path.join(path, "switch_trace"))):
            raise RuntimeError(
                "trace-set directory must contain wifi/, cellular/, and "
                f"switch_trace/: {path}"
            )
        return path
    return packaged_trace_set_dir()


def packaged_video_distribution_dir() -> str:
    path = os.path.join(packaged_trace_set_dir(), "switch_trace")
    files = [
        name for name in os.listdir(path)
        if name.startswith("video_") and name.endswith(".txt")
    ] if os.path.isdir(path) else []
    if not files:
        raise RuntimeError(f"packaged video distribution is empty: {path}")
    return path


def resolve_video_distribution_dir(
        trace_override: str = "",
        override: str = "") -> str:
    if override:
        path = os.path.abspath(override)
    elif trace_override:
        path = os.path.join(os.path.abspath(trace_override), "switch_trace")
    else:
        return packaged_video_distribution_dir()
    if not os.path.isdir(path):
        raise RuntimeError(f"video distribution directory not found: {path}")
    return path


def _is_segment_base_mpd(path: str) -> bool:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return "<SegmentBase" in f.read()
    except OSError:
        return False


def _require_segment_base_mpd(path: str) -> str:
    if not os.path.isfile(path):
        raise RuntimeError(f"video MPD is missing: {path}")
    if not _is_segment_base_mpd(path):
        raise RuntimeError(f"unsupported MPD format: {path}; expected SegmentBase")
    return path


def find_video_mpd(dataset_root: str) -> str:
    root = os.path.abspath(dataset_root)
    video_dir = os.path.join(root, DEFAULT_VIDEO_SET_DIR)

    preferred = os.path.join(video_dir, "jellyfin.mpd")
    if os.path.isfile(preferred):
        return _require_segment_base_mpd(preferred)

    candidates = sorted(
        os.path.join(video_dir, fn)
        for fn in os.listdir(video_dir)
        if fn.endswith(".mpd")
    ) if os.path.isdir(video_dir) else []

    if len(candidates) == 1:
        return _require_segment_base_mpd(candidates[0])

    segment_base_candidates = []
    for path in candidates:
        if _is_segment_base_mpd(path):
            segment_base_candidates.append(path)

    if len(segment_base_candidates) == 1:
        return segment_base_candidates[0]
    for path in segment_base_candidates:
        if os.path.basename(path).endswith("_compat.mpd"):
            return path

    if not candidates:
        raise RuntimeError(f"video dataset not found: {video_dir}/*.mpd")
    raise RuntimeError(
        f"multiple mpd files found in {video_dir}; keep only one, add jellyfin.mpd, "
        "or keep exactly one SegmentBase-compatible MPD"
    )


def list_video_units(video_root: str) -> List[str]:
    root = os.path.abspath(video_root)
    if not os.path.isdir(root):
        return []
    return sorted(
        name for name in os.listdir(root)
        if os.path.isdir(os.path.join(root, name))
        and _is_segment_base_mpd(os.path.join(root, name, "manifest.mpd"))
    )


def find_video_unit_mpd(video_root: str, video_id: str) -> str:
    root = os.path.abspath(video_root)
    if (not video_id or video_id in (".", "..")
            or os.path.basename(video_id) != video_id):
        raise RuntimeError(f"invalid video id: {video_id!r}")

    path = os.path.join(root, video_id, "manifest.mpd")
    if os.path.isfile(path):
        return _require_segment_base_mpd(path)

    available = list_video_units(root)
    suffix = f"; available: {', '.join(available)}" if available else ""
    raise RuntimeError(
        f"video unit not found: {video_id!r} under {root}{suffix}"
    )


def mpd_video_bitrates_bps(mpd_path: str) -> Tuple[int, ...]:
    try:
        tree = ET.parse(mpd_path)
    except ET.ParseError as exc:
        raise RuntimeError(f"failed to parse MPD: {mpd_path}") from exc

    bitrates: List[int] = []
    for adaptation_set in tree.iter():
        if adaptation_set.tag.rsplit("}", 1)[-1] != "AdaptationSet":
            continue
        content_type = adaptation_set.attrib.get("contentType", "").lower()
        mime_type = adaptation_set.attrib.get("mimeType", "").lower()
        representations = [
            elem for elem in adaptation_set
            if elem.tag.rsplit("}", 1)[-1] == "Representation"
        ]
        is_video = content_type == "video" or mime_type.startswith("video/")
        if not is_video:
            is_video = any(
                int(elem.attrib.get("width", "0") or 0) > 0
                and int(elem.attrib.get("height", "0") or 0) > 0
                for elem in representations
            )
        if not is_video:
            continue
        for elem in representations:
            bw = elem.attrib.get("bandwidth")
            if not bw:
                continue
            try:
                val = int(float(bw))
            except ValueError:
                continue
            if val > 0:
                bitrates.append(val)

    if not bitrates:
        raise RuntimeError(f"no valid Representation@bandwidth found in MPD: {mpd_path}")
    return tuple(sorted(bitrates))


def require_fixed_video_ladder(
        mpd_path: str,
        expected: Sequence[int] = FIXED_BBB_LADDER_BPS) -> Tuple[int, ...]:
    bitrates = mpd_video_bitrates_bps(mpd_path)
    expected_ladder = tuple(int(value) for value in expected)
    if bitrates != expected_ladder:
        raise RuntimeError(
            f"video MPD ladder mismatch: {mpd_path}; "
            f"expected {expected_ladder}, got {bitrates}"
        )
    return bitrates


def mpd_min_video_bitrate_bps(mpd_path: str) -> int:
    return min(mpd_video_bitrates_bps(mpd_path))


def mpd_url_from_video_mpd(mpd_path: str) -> str:
    mpd_path = os.path.abspath(mpd_path)
    rel = os.path.relpath(mpd_path, SCRIPT_DIR)
    if rel.startswith("..") or os.path.isabs(rel):
        raise RuntimeError(
            f"video dataset must be served from the exp directory: {mpd_path}"
        )
    return VIDEO_SERVER_ORIGIN + "/" + rel.replace(os.sep, "/")


def _decimal_to_text(v: Decimal) -> str:
    s = format(v, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s if s else "0"


def build_global_switch_trace(switch_model_dir: str) -> str:
    if not os.path.isdir(switch_model_dir):
        raise RuntimeError(f"switch_model directory does not exist; cannot build a global distribution: {switch_model_dir}")

    files = sorted(
        fn for fn in os.listdir(switch_model_dir)
        if fn.startswith("video_") and fn.endswith(".txt")
    )
    if not files:
        raise RuntimeError(f"switch_model directory has no video_*.txt files; cannot build a global distribution: {switch_model_dir}")

    counts: Dict[Decimal, int] = defaultdict(int)
    max_total = Decimal("0")

    for fn in files:
        path = os.path.join(switch_model_dir, fn)
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            first = f.readline().strip()
            try:
                total = Decimal(first)
            except InvalidOperation as exc:
                raise RuntimeError(f"invalid switch trace total length in {path}: {first!r}") from exc
            if total <= 0:
                continue
            if total > max_total:
                max_total = total

            for line in f:
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                parts = s.split()
                try:
                    t = Decimal(parts[0])
                except (InvalidOperation, IndexError):
                    continue
                if t < 0 or t >= total:
                    continue
                cnt = 1
                if len(parts) >= 2:
                    try:
                        cnt = int(parts[1])
                    except ValueError:
                        continue
                if cnt <= 0:
                    continue
                counts[t] += cnt

    if max_total <= 0:
        raise RuntimeError(f"switch_model directory has no valid total length: {switch_model_dir}")

    runtime_dir = os.path.join(SCRIPT_DIR, "tmp")
    os.makedirs(runtime_dir, exist_ok=True)
    out_dir = tempfile.mkdtemp(prefix="switch_trace_global-", dir=runtime_dir)
    out_path = os.path.join(out_dir, "video_global.txt")

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(f"{_decimal_to_text(max_total)}\n")
        for t in sorted(counts):
            f.write(f"{_decimal_to_text(t)} {counts[t]}\n")

    print(f"[ColdStart] global switch trace: {out_path} "
          f"(source_files={len(files)}, bins={len(counts)}, total_len={_decimal_to_text(max_total)})")
    return out_dir
