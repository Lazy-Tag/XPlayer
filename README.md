# XPlayer

## Player overview and features

XPlayer is a multi-stream short-video player and end-to-end experimentation
platform that contains the implementation of **Amphi**. It connects
application-layer preloading, adaptive bitrate selection (ABR), and bandwidth
allocation with a real HTTP/3 and multi-path QUIC transport stack built on
XQUIC. This common pipeline supports controlled comparisons of short-video
algorithms at both the application and transport layers.

The simulation player downloads DASH videos over networks emulated by multipath Mahimahi. It parses MPD manifests and fragmented MP4 segments. A timed playback consumer emulates video playback and tracks playback progress, buffer occupancy, rebuffering events, and video switches.

Its main features include:

- **Multi-video preloading and ABR.** Pluggable policies include Dashlet,
  DeLoad, Gamora, and Amphi. Dashlet and DeLoad use MPC-based bitrate selection;
  Gamora jointly selects a chunk and its representation using a learned
  policy. A throughput-based ABR option is also available.
- **Amphi multi-stream scheduling.** The Multi-Stream Scheduler uses a semi-Markov decision
  process (SMDP) to allocate bandwidth using user-swipe distributions and
  playback/download states. The default experiments use three concurrent
  video slots and a lookahead horizon of three transitions. Amphi combines
  this allocation with multi-stream-aware MPC, server-side data scheduling,
  and client-side ACK scheduling through the customized XQUIC stack.
- **Transport comparisons.** Experiments support single-path and multi-path
  transmission, including MinRTT, XLINK, and Chorus configurations, as well as
  selectable congestion-control algorithms.
- **Trace-driven playback.** The modified `mpshell` replays Wi-Fi and cellular
  bandwidth and RTT traces. The player samples swipe times from empirical
  per-video distributions. Within each comparison group, methods use the same
  media, network conditions, and sampled swipe sequence. Optional experiments
  cover fast swipes, pause, back navigation, seeking, and playback speed changes.
- **Evaluation and measurement.** The runners automate baseline comparisons,
  component ablations, and parameter sweeps, and export QoE, bitrate,
  rebuffering, startup delay, bandwidth waste, and transport measurements.
  CPU and memory measurements and plotting scripts are also available.

## Running experiments

Prepare the Linux environment, player/server binaries, and video resources as
specified in the [setup instructions](docs/development.md#experiment-setup).
Download the anonymous dependency snapshots into the following directories:

| Dependency | Directory |
| --- | --- |
| [XQUIC](https://anonymous.4open.science/r/xquic/README.md) | `third_party/xquic/` |
| [Trace set](https://anonymous.4open.science/r/short-video_streaming_trace_set/README.md) | `third_party/short-video_streaming_trace_set/` |
| [mpshell](https://anonymous.4open.science/r/mpshell/README.md) | `third_party/mpshell/` |

These links provide browsable snapshots, not Git clone endpoints; download and
extract their contents into the listed directories.

From `script/`, run Amphi and the XLINK variants of Dashlet, DeLoad,
and Gamora with four parallel jobs:

```bash
./qoe_test.py -m 5 --jobs 4
```

Results are written to `stats_<timestamp>/`. Generate the performance breakdown
from those results:

```bash
./plot/qoe_breakdown.py stats_*
```

The plotting command writes `performance_breakdown.png` and
`performance_breakdown.pdf`.
