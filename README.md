<p align="center">
  <img src="docs/assets/amphi-crest.png" width="180" alt="Amphi crest">
</p>

<h1 align="center">XPlayer</h1>

<p align="center"><strong>Turning concurrency into resilience.</strong></p>

<p align="center">
  <a href="#how-amphi-works">How Amphi works</a> ·
  <a href="#run-a-comparison">Run a comparison</a> ·
  <a href="docs/README.md">Documentation</a>
</p>

**XPlayer** is a multi-stream short-video player and Linux testbed for
**Amphi**, a streaming system that adapts to unpredictable swipes and
fluctuating mobile networks. It downloads DASH video over HTTP/3 using
a customized multipath QUIC stack, XQUIC.

## How Amphi works

When a viewer swipes, the next video may already be downloading. Amphi can
shift bandwidth to that video without waiting for the previous chunk to
finish. The client and server coordinate each update in three steps.

1. **Which video needs bandwidth?** The client's Multi-Stream Scheduler
   uses per-video viewing-time distributions, buffer levels, and download
   progress to revise each stream's share. A semi-Markov decision process
   weighs expected playback quality against bytes the viewer may never watch.
2. **How does the server learn about the change?** The client's ACK Scheduler
   sends the new allocation in acknowledgments. It favors low delay while
   keeping feedback flowing on the paths that delivered the data.
3. **Which path should carry each stream?** The server's Multi-Path Scheduler
   distributes traffic across Wi-Fi and cellular paths to meet the requested
   shares while minimizing the data that must wait for earlier packets.

The default experiments allow three concurrent downloads across the
current video and the next two. The scheduler looks ahead three state
transitions and works with a multi-stream adaptive bitrate (ABR) controller.

## Run a comparison

### 1. Prepare the testbed

Use Linux with network namespaces, TUN support, and sudo access. Download
and extract each anonymous snapshot into the directory shown below. The
snapshot links support browsing and downloads only, so a recursive Git
checkout cannot fetch these dependencies.

| Dependency | Purpose | Destination |
| --- | --- | --- |
| [XQUIC](https://anonymous.4open.science/r/xquic/README.md) | HTTP/3 and multipath QUIC | `third_party/xquic/` |
| [Trace set](https://anonymous.4open.science/r/short-video_streaming_trace_set/README.md) | Network traces and viewing times | `third_party/short-video_streaming_trace_set/` |
| [mpshell](https://anonymous.4open.science/r/mpshell/README.md) | Multipath Mahimahi emulator | `third_party/mpshell/` |

Follow the [Linux setup guide](docs/development.md#experiment-setup) to
install dependencies, build the player and server, and run the tests.
Prepare the [DASH video set](docs/video-resources.md) separately.

### 2. Compare Amphi with three baselines

Mode `5` runs **Amphi**, **Dashlet-XLINK**, **DeLoad-XLINK**, and
**Gamora-XLINK**. Within each group, all four methods see the same videos,
network traces, and sampled swipe sequence.

With the Python environment active, start at the repository root. These
commands run four parallel jobs and plot only the results from this run.

```bash
cd script
run="stats_$(date +%Y%m%d_%H%M%S)"
./qoe_test.py -m 5 --jobs 4 --out-dir "$run" &&
  ./plot/qoe_breakdown.py "$run" -o "$run/performance_breakdown"
```

The run directory contains the result CSVs and two versions of the plot,
`performance_breakdown.png` and `performance_breakdown.pdf`.

### 3. Interpret the results

XPlayer transfers real video segments while `mpshell` replays Wi-Fi and
cellular bandwidth and round-trip time traces. A playback clock simulates
viewing and tracks buffer occupancy, stalls, and video switches. Compare
quality of experience (QoE), bitrate, startup delay, and rebuffering
alongside bandwidth wasted on unwatched video.

## Explore the testbed

- [Architecture](docs/architecture.md) — locate the player, experiment
  server, and transport stack in the source tree.
- [Experiments](docs/experiments.md) — compare single-path and multipath
  delivery with MinRTT, XLINK, or Chorus. Use the runners to vary congestion
  control, swipe speed, and playback behavior.
- [Gamora training](docs/training.md) — train the policy that selects both
  a chunk and its bitrate, or serve an existing checkpoint.
