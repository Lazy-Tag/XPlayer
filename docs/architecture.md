# XPlayer architecture

[简体中文](zh-CN/architecture.md)

The root CMake project builds the player and its experiment server. The
player links the customized XQUIC protocol dependency; XQUIC does not include
or build player sources itself.

| Location | Owner and responsibility |
| --- | --- |
| `src/` | Playback, ABR, preload, allocation, video parsing and downloads |
| `script/` | Experiment runners, plots, training, tools and validation |
| `script/experiments/config.py` | Checkout-relative build, media and dataset paths |
| `third_party/xquic/` | Pinned customized QUIC/HTTP/3 library, server and tests |
| `third_party/short-video_streaming_trace_set/` | Pinned trace repository |
| `third_party/xquic/third_party/boringssl/` | BoringSSL submodule owned and pinned by XQUIC |
| `third_party/mpshell/` | Pinned XPlayer network emulator, retaining upstream history |
| `docs/` | XPlayer documentation |

Start experiments with `script/run_test.py`. Under `script/`, `experiments/`
orchestrates cases and writes results, `tests/` holds the network launchers
and architecture checks, `gamora_training/` trains and serves the policy,
and `plot/` generates figures.

The repository root contains `video_resources/` for media, `models/gamora/`
for checkpoints and `result/` for results. The [experiment guide](experiments.md)
describes each run's private working directory.

## Build boundary

XQUIC provides the xquic-static and xquic-static-debug libraries. The root
build carries its compile settings into the player to preserve feature and
structure compatibility, while retaining the player's release/debug flags.
The downloader currently uses some private HTTP/3 headers, and main uses
XQUIC's platform shim. Those includes resolve through the explicit XQUIC
source include path; replacing them with new APIs is outside a layout change.

The root uses `add_subdirectory(src player)` so source organization is
independent of the existing executable paths. Player executables remain at
`build/player/player` and `build/player/player_debug`. The experiment server is at
`build/demo/demo_server`. XQUIC's own test option may be disabled without
removing these player targets.

## Experiment inputs

The dataset submodule pins commit
`05eb80d2fcf4a0600c3a21bafd025f2f0bcd0c11`. Its `trace_set` tree is
`8b73f9abf5c70718a58b43afab1d7e69e4302672`, identical to the original bundled
367 files. Later dataset commits change 33 cellular uplinks and are not
selected implicitly. Models and local video resources retain their bytes.
Outputs, videos, TLS keys, environments and build products stay outside Git.

## Baseline validation limits

XQUIC testing is opt-in. In the initial snapshot, the protocol CUnit suite crashes in `xqc_test_conn_early_data_reject`.
