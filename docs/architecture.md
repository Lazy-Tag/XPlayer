# XPlayer architecture

[简体中文](zh-CN/architecture.md) · [Project home](../README.md)

XPlayer downloads video chunks over HTTP/3 while a playback clock advances
through the feed. As the viewer swipes, the player updates the download
queue and redistributes bandwidth across active streams.

## From playback to packet delivery

| Step | What happens | Source |
| --- | --- | --- |
| Track playback | Update each video's buffer and estimate how long the viewer will keep watching. | [Playback](../src/xplayer/) · [Video state](../src/video/) |
| Select chunks | Choose which chunks to request and select a bitrate for each one. | [Preloading](../src/preload/) · [ABR](../src/abr/) |
| Allocate bandwidth | Amphi's Multi-Stream Scheduler assigns a bandwidth share to each active stream. | [Allocation](../src/allocation/) |
| Deliver data | The client requests chunks and sends the shares in ACKs. The server schedules packets across paths. | [Downloader](../src/network/) · [XQUIC](../third_party/xquic/) |

## Experiment workflow

[run_test.py](../script/run_test.py) starts the player and server.
[mpshell](../third_party/mpshell/) replays the network
[traces](../third_party/short-video_streaming_trace_set/). The
[experiment scripts](../script/experiments/) write playback and transport
metrics to `result/`. The [plotting scripts](../script/plot/) read either
these results or the [paper archive](../data/nsdi27/).

## Build outputs

The [build](development.md#validation) links the player against XQUIC.
The player binaries are `build/player/player` and `build/player/player_debug`.
The server is `build/demo/demo_server`.
