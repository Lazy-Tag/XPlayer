#!/usr/bin/env python3

import os
import tempfile
import unittest

from experiments.config import (
    BBB_CHUNK_DATASET_DIR,
    DEFAULT_BBB_DATASET_ROOT,
    FIXED_BBB_LADDER_BPS,
    JELLYFIN_ARCHIVE_ROOT,
    SCRIPT_DIR,
    TRAINING_BBB_DATASET_ROOT,
    VIDEO_FIXED_BBB_DIR,
    VIDEO_RESOURCE_DIR,
    VIDEO_SOURCE_1080P_DIR,
)
from experiments.dataset import (
    find_video_unit_mpd,
    list_video_units,
    mpd_min_video_bitrate_bps,
    mpd_video_bitrates_bps,
    packaged_network_trace_dir,
    packaged_video_distribution_dir,
    require_fixed_video_ladder,
)
from experiments.traces import scan_paired_trace_dir


class DatasetCatalogTest(unittest.TestCase):
    @staticmethod
    def fixed_ladder_mpd() -> str:
        representations = "".join(
            f'<Representation id="v{index}" bandwidth="{bitrate}" '
            f'width="1280" height="720"><SegmentBase/></Representation>'
            for index, bitrate in enumerate(FIXED_BBB_LADDER_BPS)
        )
        return (
            '<MPD><Period><AdaptationSet mimeType="video/mp4">'
            f'{representations}</AdaptationSet></Period></MPD>'
        )

    def test_media_paths_share_one_canonical_root(self):
        self.assertEqual(VIDEO_RESOURCE_DIR,
                         os.path.join(SCRIPT_DIR, "video_resources"))
        for path in (
            DEFAULT_BBB_DATASET_ROOT,
            TRAINING_BBB_DATASET_ROOT,
            BBB_CHUNK_DATASET_DIR,
            VIDEO_SOURCE_1080P_DIR,
            VIDEO_FIXED_BBB_DIR,
            JELLYFIN_ARCHIVE_ROOT,
        ):
            self.assertEqual(
                os.path.commonpath((VIDEO_RESOURCE_DIR, path)),
                VIDEO_RESOURCE_DIR,
            )
        self.assertTrue(VIDEO_SOURCE_1080P_DIR.endswith("1080p"))
        self.assertTrue(VIDEO_FIXED_BBB_DIR.endswith("fixed-bbb"))

    def test_video_units_are_directories_with_one_manifest(self):
        with tempfile.TemporaryDirectory() as root:
            valid = os.path.join(root, "coffee-run")
            invalid = os.path.join(root, "broken")
            os.makedirs(valid)
            os.makedirs(invalid)
            with open(os.path.join(valid, "manifest.mpd"), "w",
                      encoding="utf-8") as manifest:
                manifest.write("<MPD><SegmentBase/></MPD>")
            with open(os.path.join(invalid, "manifest.mpd"), "w",
                      encoding="utf-8") as manifest:
                manifest.write("<MPD/>")

            self.assertEqual(list_video_units(root), ["coffee-run"])
            self.assertEqual(
                find_video_unit_mpd(root, "coffee-run"),
                os.path.join(valid, "manifest.mpd"),
            )
            with self.assertRaisesRegex(RuntimeError, "invalid video id"):
                find_video_unit_mpd(root, "../coffee-run")
            with self.assertRaisesRegex(RuntimeError, "available: coffee-run"):
                find_video_unit_mpd(root, "missing")

    def test_min_video_bitrate_excludes_audio_ladder(self):
        with tempfile.TemporaryDirectory() as root:
            manifest = os.path.join(root, "manifest.mpd")
            with open(manifest, "w", encoding="utf-8") as output:
                output.write("""<MPD><Period>
                    <AdaptationSet mimeType="video/mp4">
                      <Representation bandwidth="600000" width="640" height="360"/>
                      <Representation bandwidth="3000000" width="1280" height="720"/>
                    </AdaptationSet>
                    <AdaptationSet mimeType="audio/mp4">
                      <Representation bandwidth="128000"/>
                    </AdaptationSet>
                </Period></MPD>""")
            self.assertEqual(mpd_min_video_bitrate_bps(manifest), 600000)

    def test_fixed_ladder_validation_requires_exact_bbb_rates(self):
        with tempfile.TemporaryDirectory() as root:
            manifest = os.path.join(root, "manifest.mpd")
            with open(manifest, "w", encoding="utf-8") as output:
                output.write(self.fixed_ladder_mpd())
            self.assertEqual(
                mpd_video_bitrates_bps(manifest), FIXED_BBB_LADDER_BPS)
            self.assertEqual(
                require_fixed_video_ladder(manifest), FIXED_BBB_LADDER_BPS)

            with open(manifest, "w", encoding="utf-8") as output:
                output.write(self.fixed_ladder_mpd().replace(
                    'bandwidth="4300000"', 'bandwidth="5500000"'))
            with self.assertRaisesRegex(RuntimeError, "ladder mismatch"):
                require_fixed_video_ladder(manifest)

    def test_fixed_trace_set_bundles_network_and_switch_inputs(self):
        trace_set = packaged_network_trace_dir()
        switch_trace = packaged_video_distribution_dir()
        self.assertTrue(trace_set.endswith("/third_party/short-video_streaming_trace_set/trace_set"))
        self.assertEqual(os.path.dirname(switch_trace), trace_set)

    def test_fixed_trace_set_contains_89_runtime_inputs(self):
        root = packaged_network_trace_dir()
        for network in ("wifi", "cellular"):
            stems = {}
            for name in os.listdir(os.path.join(root, network)):
                stem, ext = os.path.splitext(name)
                self.assertIn(ext, (".up", ".down", ".rtt"))
                stems.setdefault(stem, set()).add(ext)
            self.assertTrue(stems)
            self.assertTrue(all(
                extensions == {".up", ".down", ".rtt"}
                for extensions in stems.values()
            ))
        down_count = sum(
            name.endswith(".down")
            for network in ("wifi", "cellular")
            for name in os.listdir(os.path.join(root, network))
        )
        self.assertEqual(down_count, 89)

    def test_pairing_is_seeded_and_contains_all_89_primary_traces(self):
        root = packaged_network_trace_dir()
        first = scan_paired_trace_dir(root, 123456)
        second = scan_paired_trace_dir(root, 123456)
        self.assertEqual(first, second)
        self.assertEqual(len(first), 89)

    def test_video_distribution_is_the_raw_hundred_file_corpus(self):
        root = packaged_video_distribution_dir()
        files = sorted(
            name for name in os.listdir(root)
            if name.startswith("video_") and name.endswith(".txt")
        )
        self.assertEqual(len(files), 100)
        self.assertFalse(any("global" in name for name in files))


if __name__ == "__main__":
    unittest.main()
