# Video resources

[简体中文](zh-CN/video-resources.md) · [Project home](../README.md)

`./install.sh` downloads Big Buck Bunny (BBB), the default video.
The [source catalog](../video_resources/source_catalog.json) lists the download
URLs and checksums. The videos stay in `video_resources/` on your machine.

## Choose a video

To compare BBB with The Daily Dweebs, Charge and Coffee Run, prepare the
three additional videos and run the source comparison.

```bash
./script/experiments/prepare_media.py --video daily-dweebs charge coffee-run
./script/run_test.py -m 4 --resource
```

To use just Charge, run `./script/run_test.py -m 4 --video charge`.
If you skipped media during installation, run `./script/experiments/prepare_media.py`
to download BBB.

## Chunk duration (Figure 17)

The chunk duration experiment requires five versions of BBB segmented at
1, 2, 3, 4 and 5 seconds. Prepare these separately from the default download.
For example, put the two-second version in `video_resources/bbb/chunks/2s/video_set/`.

Each directory needs a DASH `manifest.mpd` using `SegmentBase` and six
matching MP4 files. All versions use the same bitrate ladder.

| Resolution | Bitrate (kbps) |
| --- | ---: |
| 320×180 | 300 |
| 640×360 | 750 |
| 768×432 | 1200 |
| 1024×576 | 1850 |
| 1280×720 | 2850 |
| 1280×720 | 4300 |

[Run the video experiments](reproduction.md) · [Plot the archived results](figures.md)
