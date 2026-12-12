# Video Resources

[简体中文](zh-CN/video-resources.md)

`video_resources/` stores the local media used by XPlayer experiments.
Large MP4 files are not committed to Git. The repository records
[`source_catalog.json`](../video_resources/source_catalog.json),
manifest conventions, and the directory layout. When using existing media,
keep the directory layout, MPD, and encoded content consistent.

## Fixed Bitrate Ladder

All runtime videos use the same six-level bitrate ladder as Big Buck Bunny:

| Level | Resolution | Bitrate (kbps) |
| ---: | ---: | ---: |
| 0 | 320x180 | 300 |
| 1 | 640x360 | 750 |
| 2 | 768x432 | 1200 |
| 3 | 1024x576 | 1850 |
| 4 | 1280x720 | 2850 |
| 5 | 1280x720 | 4300 |

The fixed ladder is `[300, 750, 1200, 1850, 2850, 4300] kbps`. Both the player
and experiment scripts verify that the six MPD `Representation@bandwidth`
values exactly match this array. The encoded media must also match the ladder;
changing only the MPD labels does not change the media bitrate.

## Directory Layout

```text
video_resources/
  source_catalog.json        # Public sources, sizes, SHA256 hashes, clip offsets
  bbb/default/video_set/     # Default BBB with the native fixed six-level ladder
  fixed-bbb/<video-id>/      # Other content re-encoded to the fixed ladder
    manifest.mpd
    v*.mp4
  1080p/<video-id>/          # Media preparation inputs, not used directly in runs
```

Each experiment passes one `manifest.mpd` directly through `-U`. The legacy
player shares that MPD across ten logical video positions. Each resource case
therefore requests and initializes the six representations only once, without
a playlist or separate media-format initialization for every position.

## Experiment Entry Points

Run these commands from the repository root.

- `./script/run_test.py`: use BBB for all ten positions.
- `./script/run_test.py --video charge`: use Charge for all ten positions.
- `./script/run_test.py --resource`: iterate over `BBB`, `Daily`, `Charge`, and `Coffee`.
- `./script/run_test.py --resource daily-dweebs coffee-run`: iterate only over the selected sources.

All sources share `models/gamora/policy.pt`. Action indices used by ABR,
SMDP, and Gamora map directly to the same six-level BBB bitrate ladder.
