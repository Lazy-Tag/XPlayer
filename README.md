<p align="center">
  <a href="docs/assets/Amphi-Crest-Vector.pdf"><img src="docs/assets/amphi-crest.png" width="200" alt="Amphi crest"></a>
</p>

<h1 align="center">XPlayer</h1>

<p align="center"><strong>Turning concurrency into resilience.</strong></p>

<p align="center">
  <a href="#how-amphi-works">How Amphi works</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#experiments">Experiments</a> ·
  <a href="#development">Development</a> ·
  <a href="docs/README.md">Docs</a> ·
  <a href="README.zh-CN.md">简体中文</a>
</p>

**XPlayer** is a multi-stream short-video player and Linux research testbed.
Use it to compare preloading, adaptive bitrate (ABR), and transport policies
under the same network conditions and viewer swipes.

XPlayer implements **Amphi**, a streaming system that coordinates concurrent
video downloads across Wi-Fi and cellular paths. When a viewer swipes,
Amphi can shift bandwidth to the next video without waiting for the
previous chunk to finish.

- **Real transfers.** The player downloads DASH segments over HTTP/3 using
  a customized build of XQUIC with multipath QUIC support.
- **Repeatable playback.** Multipath Mahimahi replays bandwidth and delay
  traces. A playback clock simulates viewing, buffering, stalls, and swipes
  sampled from per-video viewing-time distributions.
- **End-to-end measurements.** Compare playback quality and wasted bytes
  alongside packet loss, reordering delay, and ACK timing.

## How Amphi works

[![Amphi architecture. The client sends stream allocations in ACKs, and the server schedules video data over Wi-Fi and cellular paths.](docs/assets/amphi-architecture.png)](docs/assets/amphi-architecture.pdf)

- **Allocate bandwidth on the client.** The [Multi-Stream Scheduler](src/allocation/)
  uses a semi-Markov decision process to weigh expected playback quality
  against the cost of downloading unwatched video. The default experiments
  consider the current video and the next two, looking ahead three state
  transitions.
- **Send feedback.** The ACK Scheduler carries the new shares in QUIC
  acknowledgments. It balances low feedback delay with the need to return
  ACKs on the paths that delivered the data.
- **Schedule packets on the server.** The Multi-Path Data Scheduler splits each
  stream across paths to meet its allocation while minimizing the expected
  number of packets waiting for earlier packets to arrive.

For the full design, see *Amphi: Resilient Short-Video Streaming Against
Swipes and Network Uncertainty*, especially Sections 5–7.

## Quick start

To explore the command line before installing the testbed, run this from
the repository root with Python 3.

```bash
./script/run_test.py --help
```

### Set up the Linux testbed

Use Ubuntu 22.04 with network namespaces and TUN enabled. Run as a regular
user with non-interactive sudo access.

```bash
git clone https://github.com/Lazy-Tag/XPlayer.git
cd XPlayer
./install.sh --smoke-test
```

The installer initializes pinned submodules, installs system packages and
[Python dependencies](requirements.txt), builds the player, server and
emulator, runs architecture tests and [fetches video from the source](docs/video-resources.md).
The optional `--smoke-test` runs one Amphi case and checks all four result
tables. In an existing checkout, run the last command from the project root.

| Repository | What it provides | Local path |
| --- | --- | --- |
| [XQUIC](https://github.com/Lazy-Tag/xquic) | Transport stack and experiment server | `third_party/xquic/` |
| [mpshell](https://github.com/Lazy-Tag/mpshell) | Multipath Mahimahi emulator | `third_party/mpshell/` |
| [Trace set](https://github.com/Lazy-Tag/short-video_streaming_trace_set) | Wi-Fi, cellular, and swipe traces | `third_party/short-video_streaming_trace_set/` |

### Reproduce figures from the archived experiments

For figure reproduction alone, install with `./install.sh --skip-media`.

```bash
.venv/bin/python -B script/plot/render_all_figures.py --result-root result_nsdi27_0901
```

The [renderer](docs/experiments.md) reads the archived tables and 89 OWD
logs and writes 30 PNG/PDF pairs under `result/fig_evaluation/`.

### Run one trace group

After [installation](docs/development.md#experiment-setup), run Amphi on
the first trace group from the project root. The launcher uses `.venv` automatically.

```bash
./script/run_test.py -m 0 --only-group 1
```

The default is one job. Use `--jobs 2` to run two cases concurrently.
A successful run writes its results to `result/stats_<timestamp>/`.
Open `qoe.csv` and look for an `Amphi` row with `group` set to `1`.
Use the [results guide](#read-the-results) below to interpret the other files.

## Experiments

### Compare Amphi with the XLINK baselines

Run the following from the repository root. Mode `5` compares **Amphi** with
**Dashlet-XLINK**, **DeLoad-XLINK**, and **Gamora-XLINK**. Each method in a
group uses the same media, network traces, and sampled swipe sequence.
Gamora uses the [included checkpoint](models/gamora/policy.pt).

```bash
run="result/stats_$(date +%Y%m%d_%H%M%S)"
./script/run_test.py -m 5 --seed 123456 --out-dir "$run" &&
  .venv/bin/python -B script/plot/overall_performance.py "$run" \
    --performance-breakdown --out "$run/performance_breakdown.png"
```

The plotter saves `performance_breakdown.png` and `performance_breakdown.pdf`
beside the CSV files in the new timestamped directory.

### Read the results

Start with the same `group` and `scene` across methods. Check whether a
higher quality of experience (QoE) came from fewer stalls, a faster first
frame, or a higher bitrate. Then check how much downloaded video went
unwatched.

The plot scales each quality and timing metric by the 95th percentile
of its absolute values across the input. Waste rate stays on a 0–1 scale.
Use the CSVs for raw values and compare bars within the same metric.

| File | Question | Selected columns |
| --- | --- | --- |
| `qoe.csv` | What did the viewer experience? | `avg_qoe`, `avg_bitrate`, `rebuffering_time`, `ttff` |
| `waste_rate.csv` | How much video went unwatched? | `avg_waste_rate`, `consume_data_mb`, `recv_video_data_mb` |
| `transport.csv` | Where did delivery slow down? | `avg_assembling_delay`, `avg_ack_owd`, `lost_count` |
| `others.csv` | What did the player estimate and buffer? | `avg_bw_sample`, `avg_harmonic_est_bandwidth`, `buffer_levels` |

### Choose another experiment

Pass these options to `./script/run_test.py` from the repository root. Use `--only-group 1`
to try a single trace group before running a full sweep.

| Goal | Options |
| --- | --- |
| Compare MinRTT, XLINK, and Chorus across all three baselines | `-m 1` |
| Isolate the effects of data and ACK scheduling | `-m 2` |
| Compare single-path policies | `-m 3` |
| Vary the number of concurrent streams | `-m 0 --smdp-k` |
| Test pause, back navigation, seeking, and speed changes | `-m 5 --user-ops` |

See the [experiment guide](docs/experiments.md) for additional runners
and the [mode definitions](script/experiments/config.py) for exact settings.

## Development

| To work on | Start here |
| --- | --- |
| Chunk selection and bitrate adaptation | [Preloading](src/preload/) · [ABR](src/abr/) |
| Bandwidth allocation and HTTP/3 downloads | [Allocation](src/allocation/) · [Downloader](src/network/) |
| Experiment design and analysis | [Runners](script/experiments/) · [Plots](script/plot/) · [Tests](script/tests/) |
| Training or serving the learned baseline | [Gamora guide](docs/training.md) |

After [setup](docs/development.md#experiment-setup), keep `XQC_SSL_LIBS`
set and run the following from the repository root.

```bash
./script/tests/validate.sh build
./script/tests/validate.sh test
```

Run `./script/tests/validate.sh protocol` for the XQUIC CUnit suite.

[Architecture](docs/architecture.md) · [Contributing](CONTRIBUTING.md) · [Apache 2.0 license](LICENSE)
