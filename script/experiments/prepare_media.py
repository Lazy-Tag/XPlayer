#!/usr/bin/env -S sh -c 'exec "$(dirname -- "$0")/../../.venv/bin/python" -B "$0" "$@"'
"""Prepare local DASH resources from the public sources in source_catalog.json."""

import argparse
import hashlib
import json
from fractions import Fraction
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2] / "video_resources"
CATALOG = json.loads((ROOT / "source_catalog.json").read_text())
BBB = CATALOG["bbbDefault"]


def download(url, path):
    subprocess.run([
        "curl", "-q", "--fail", "--silent", "--show-error", "--location",
        "--proto", "=https", "--retry", "3", "--retry-all-errors", "--connect-timeout", "15",
        "--speed-limit", "1024", "--speed-time", "60", "--output", path, url,
    ], check=True)


def fetch_bbb(rep, directory):
    name = rep["id"]
    raw = directory.parent / (name + ".mp4")
    part = raw.with_suffix(".m4s")
    first = BBB["startNumber"]
    names = [BBB["initialization"]] + [
        BBB["media"].replace("$Number$", str(i))
        for i in range(first, first + BBB["segmentCount"])
    ]
    print(f"Downloading {name} from {BBB['baseUrl']}", flush=True)
    with raw.open("wb") as stream:
        for template in names:
            download(BBB["baseUrl"] + "/" + template.replace("$RepresentationID$", name), part)
            stream.write(part.read_bytes())
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-i", raw, "-map", "0:v:0",
        "-c:v", "copy", "-t", str(CATALOG["clipDurationSec"]),
        "-movflags", "+dash+global_sidx", directory / (name + ".mp4"),
    ], check=True)


def inspect_mp4(path, rep, expected_segments):
    # FFmpeg versions can change box offsets. Check encoded data independently.
    data = path.read_bytes()
    payload = hashlib.sha256()
    index = None
    offset = segments = 0
    while offset < len(data):
        size, kind = struct.unpack_from(">I4s", data, offset)
        end = offset + size
        if size < 8 or end > len(data):
            raise ValueError(f"Invalid box in {path}")
        if kind == b"sidx":
            scale = struct.unpack_from(">I", data, offset + 16)[0]
            index = (offset, end - 1, scale)
        elif kind == b"mdat":
            payload.update(data[offset + 8:end])
            segments += 1
        offset = end
    if not index or segments != expected_segments:
        raise ValueError(f"Invalid segment layout in {path}")
    if "mdatSha256" in rep and payload.hexdigest() != rep["mdatSha256"]:
        raise ValueError(f"Unexpected media or segment index in {path}")
    return index


def manifest(directory, *, bbb=True):
    seconds = CATALOG["clipDurationSec"]
    segments = BBB["segmentCount"] if bbb else seconds // CATALOG["segmentDurationSec"]
    duration = BBB["mediaPresentationDuration"] if bbb else f"PT{seconds}S"
    root = ET.Element("MPD", xmlns="urn:mpeg:dash:schema:mpd:2011",
                      profiles="urn:mpeg:dash:profile:isoff-on-demand:2011",
                      type="static", minBufferTime="PT5.000S", maxSegmentDuration="PT2.005S",
                      mediaPresentationDuration=duration)
    period = ET.SubElement(root, "Period", id="period0")
    video = ET.SubElement(period, "AdaptationSet", mimeType="video/mp4",
                          segmentAlignment="true", startWithSAP="1", maxWidth="1920",
                          maxHeight="1080", maxFrameRate="30000/1001", par="1:1")
    for rep in (BBB["representations"] if bbb else CATALOG["fixedLadder"]):
        filename = rep["id"] + ".mp4"
        start, end, scale = inspect_mp4(directory / filename, rep, segments)
        track = ET.SubElement(video, "Representation", id=rep["id"],
                              bandwidth=str(rep["bandwidth"]), codecs="avc1.4D401E" if bbb else "avc1.4D401F",
                              mimeType="video/mp4", width=str(rep["width"]),
                              height=str(rep["height"]),
                              frameRate="25000/1001" if bbb else CATALOG["frameRate"],
                              sar="1:1", scanType="progressive")
        ET.SubElement(track, "BaseURL").text = filename
        base = ET.SubElement(track, "SegmentBase", indexRange=f"{start}-{end}",
                             timescale=str(scale))
        ET.SubElement(base, "Initialization", range=f"0-{start - 1}")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def prepare_bbb():
    target = ROOT / "bbb/default/video_set"
    if target.exists():
        if manifest(target) != (target / "manifest.mpd").read_bytes():
            raise ValueError(f"Unexpected manifest in {target}")
        print(f"Verified existing video in {target}")
        return

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as work:
        source = Path(work) / "manifest.mpd"
        download(BBB["manifestUrl"], source)
        if hashlib.sha256(source.read_bytes()).hexdigest() != BBB["manifestSha256"]:
            raise ValueError("Upstream BBB manifest changed. Review source_catalog.json.")
        stage = Path(work) / "video_set"
        stage.mkdir()
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda rep: fetch_bbb(rep, stage), BBB["representations"]))
        (stage / "manifest.mpd").write_bytes(manifest(stage))
        stage.rename(target)
    print(f"Prepared video in {target}")


def prepare_video(video):
    target = ROOT / "fixed-bbb" / video["id"]
    if target.exists():
        if manifest(target, bbb=False) != (target / "manifest.mpd").read_bytes():
            raise ValueError(f"Unexpected manifest in {target}")
        print(f"Verified existing video in {target}")
        return

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as work:
        raw = Path(work) / "source"
        print(f"Downloading {video['title']} from {video['sourceUrl']}", flush=True)
        download(video["sourceUrl"], raw)
        digest = hashlib.sha256()
        with raw.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        if raw.stat().st_size != video["sourceSizeBytes"] or digest.hexdigest() != video["sourceSha256"]:
            raise ValueError(f"Source changed for {video['id']}")
        stage = Path(work) / "video_set"
        stage.mkdir()
        fps = CATALOG["frameRate"]
        gop = round(Fraction(fps) * CATALOG["segmentDurationSec"])
        for rep in CATALOG["fixedLadder"]:
            w, h, rate = rep["width"], rep["height"], rep["bandwidth"]
            filters = (f"fps={fps},scale={w}:{h}:force_original_aspect_ratio=decrease,"
                       f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1")
            subprocess.run([
                "ffmpeg", "-nostdin", "-v", "error", "-ss", str(video["clipStartSec"]),
                "-i", raw, "-map", "0:v:0", "-t", str(CATALOG["clipDurationSec"]),
                "-vf", filters, "-c:v", "libx264", "-preset", "veryfast",
                "-profile:v", "main", "-level:v", "3.1", "-pix_fmt", "yuv420p",
                "-b:v", str(rate), "-maxrate", str(rate), "-bufsize", str(2 * rate),
                "-g", str(gop), "-sc_threshold", "0", "-movflags", "+dash+global_sidx",
                stage / (rep["id"] + ".mp4"),
            ], check=True)
        (stage / "manifest.mpd").write_bytes(manifest(stage, bbb=False))
        stage.rename(target)
    print(f"Prepared video in {target}")


if __name__ == "__main__":
    videos = {video["id"]: video for video in CATALOG["videos"]}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--video", nargs="+", choices=["bbb", *videos], default=["bbb"])
    try:
        for name in parser.parse_args().video:
            if name == "bbb":
                prepare_bbb()
            else:
                prepare_video(videos[name])
    except (OSError, ValueError, struct.error, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Media preparation failed: {error}") from error
