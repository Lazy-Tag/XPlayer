<p align="center">
  <a href="docs/assets/Amphi-Crest-Vector.pdf"><img src="docs/assets/amphi-crest.png" width="200" alt="Amphi crest"></a>
</p>

<h1 align="center">XPlayer — Turning concurrency into resilience.</h1>

<p align="center">
  <a href="docs/reproduction.md"><img src="https://img.shields.io/badge/NSDI%20%2727-Artifact-0f766e" alt="NSDI ’27 artifact"></a>
  <a href="https://github.com/Lazy-Tag/XPlayer/actions/workflows/build.yml"><img src="https://github.com/Lazy-Tag/XPlayer/actions/workflows/build.yml/badge.svg?branch=main" alt="Build status on main"></a>
  <a href="https://github.com/Lazy-Tag/XPlayer/actions/workflows/codeql.yml"><img src="https://github.com/Lazy-Tag/XPlayer/actions/workflows/codeql.yml/badge.svg?branch=main" alt="CodeQL status on main"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/Lazy-Tag/XPlayer" alt="Apache 2.0 license"></a>
  <a href="#setup"><img src="https://img.shields.io/badge/platform-Linux-blue" alt="Platform Linux"></a>
</p>

<p align="center">
  <a href="#how-amphi-works">How Amphi works</a> ·
  <a href="#setup">Setup</a> ·
  <a href="#experiments">Experiments</a> ·
  <a href="#reproduction">Reproduction</a> ·
  <a href="#development">Development</a> ·
  <a href="README.zh-CN.md">简体中文</a>
</p>

**XPlayer** is the multi-stream video player we used to implement and evaluate
**Amphi**, a resilient short-video streaming system against user-swipe and network-induced Uncertainty

## How Amphi works

[![Amphi architecture. The client sends stream allocations in ACKs, and the server schedules video data over Wi-Fi and cellular paths.](docs/assets/amphi-architecture.png)](docs/assets/amphi-architecture.pdf)

Amphi coordinates multi-stream scheduling at the application layer with
multi-path scheduling at the transport layer. The Multi-Path Scheduler
consists of the Data Scheduler on the server and the ACK Scheduler on the client.

- **Multi-Stream Scheduler.** The client uses a semi-Markov decision process to
  allocate bandwidth across video streams, balancing expected QoE and bandwidth waste.
- **Data Scheduler.** To reduce out-of-order delivery, the server splits traffic
  across paths to minimize the total expected reordering backlog (ERB) while
  respecting each stream’s bandwidth allocation.
- **ACK Scheduler.** The client selects ACK return paths based on network
  conditions to provide timely and reliable feedback on bandwidth allocations.

For the full design, see [Amphi: Resilient Short-Video Streaming Against Swipes and Network Uncertainty](docs/assets/amphi.pdf).

## Setup

```bash
# Clone XPlayer
git clone https://github.com/Lazy-Tag/XPlayer.git
cd XPlayer

# Install dependencies, build XPlayer, and download the default video
./install.sh
```

The installer initializes the submodules below. See the [setup guide](docs/development.md#experiment-setup)
for system requirements and installation options.

| Repository | What it provides | Local path |
| --- | --- | --- |
| [XQUIC](https://github.com/Lazy-Tag/xquic) | Transport stack and experiment server | `third_party/xquic/` |
| [mpshell](https://github.com/Lazy-Tag/mpshell) | Multipath Mahimahi emulator | `third_party/mpshell/` |
| [Trace set](https://github.com/litonglab/short-video_streaming_trace_set) | Wi-Fi, cellular, and swipe traces | `third_party/short-video_streaming_trace_set/` |

You can also [use Docker](docs/docker.md) to redraw the figures or run experiments.

## Experiments

Compare Amphi with all nine baselines. Each pairs a preloading policy
(Dashlet, DeLoad or Gamora) with a multipath scheduler (MinRTT, XLINK or Chorus).

```bash
./script/run_test.py -m 1
```

The launcher runs all trace groups sequentially by default and writes results
to `result/stats_<timestamp>/`.

[Choose an experiment and read the results](docs/experiments.md) · [Run experiments by paper figure](docs/reproduction.md)

## Reproduction

Generate the paper figures from the [archived results](archive/).

```bash
./script/plot/render_all_figures.py --result-root archive
```

The plots are saved in `result/fig_evaluation/`. To draw a specific figure,
look up its number in the [figure guide](docs/figures.md).

## Development

| To work on | Start here |
| --- | --- |
| Chunk selection and bitrate adaptation | [Preloading](src/preload/) · [ABR](src/abr/) |
| Bandwidth allocation and HTTP/3 downloads | [Allocation](src/allocation/) · [Downloader](src/network/) |
| Experiment design and analysis | [Runners](script/experiments/) · [Plots](script/plot/) · [Tests](script/tests/) |

[Architecture](docs/architecture.md) · [Development guide](docs/development.md) · [Contributing](CONTRIBUTING.md) · [Apache 2.0 license](LICENSE)
