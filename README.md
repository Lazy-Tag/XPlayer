# XPlayer

XPlayer is a short-video player and experiment framework built on a customized
XQUIC transport. The primary implementation is in `src/`; experiment
runners, training, plotting and tools are in `script/`.

## Dependencies and checkout

```bash
git clone --recurse-submodules https://github.com/Lazy-Tag/XPlayer.git
cd XPlayer
# For an existing clone:
git submodule update --init --recursive
```

The private `third_party/xquic` repository contains the customized protocol
branch and owns its pinned `third_party/boringssl` submodule. The independent
`third_party/short-video_streaming_trace_set` repository supplies the network
and swipe traces. Git credentials must permit access to the private
repositories. Submodule commits are pinned; ordinary setup must not update
them to the latest branch head.

| Dependency | Repository | Original upstream |
| --- | --- | --- |
| XQUIC | [Lazy-Tag/xquic](https://github.com/Lazy-Tag/xquic) | [alibaba/xquic](https://github.com/alibaba/xquic) |
| mpshell | [Lazy-Tag/mpshell](https://github.com/Lazy-Tag/mpshell) | [yangfurong/mahimahi_mpshell](https://github.com/yangfurong/mahimahi_mpshell) |
| Trace corpus | [short-video_streaming_trace_set](https://github.com/Lazy-Tag/short-video_streaming_trace_set) | Same repository |

BoringSSL is pinned by XQUIC from
[google/boringssl](https://github.com/google/boringssl). The mpshell repository
retains all existing upstream and reproduction branches; XPlayer pins its
`perf/xplayer-integration` branch at `third_party/mpshell`.

On Debian/Ubuntu, install a C/C++ toolchain, CMake, libevent, libxml2, CUnit,
OpenSSL, Python and the Python environment tools:

```bash
sudo apt-get install build-essential cmake libevent-dev libxml2-dev \
    libcunit1-dev openssl python3 python3-venv
cmake -S third_party/xquic/third_party/boringssl \
    -B third_party/xquic/third_party/boringssl/build \
    -DBUILD_SHARED_LIBS=0 -DCMAKE_C_FLAGS=-fPIC -DCMAKE_CXX_FLAGS=-fPIC
cmake --build third_party/xquic/third_party/boringssl/build \
    --target ssl crypto --parallel 4
python3 -m venv script/.venv
script/.venv/bin/pip install -r script/requirements-xplayer.txt
```

## Build and test

```bash
./script/validate.sh build
./script/validate.sh test
# Separate protocol regression suite:
./script/validate.sh protocol
```

Executables are `build/player/player`, `build/player/player_debug` and
`build/demo/demo_server`. `XPLAYER_BUILD_DIR` selects another build directory
for both validation and experiment scripts. Set `XPLAYER_XQUIC_TESTS=OFF` to
build the player and server without XQUIC's own test/example build group.
See [development guidance](docs/development.md) for the configuration knobs
and [known baseline validation limits](docs/architecture.md#baseline-validation-limits).

## Experiments

Experiments require the patched `mpshell` from `third_party/mpshell`, network
namespace/TUN support and the existing sudo permissions needed by its runner.
Video media is local deployment data. Prepare it using the
[video resource layout](docs/video-resources.md).

```bash
cd script
./qoe_test.py -m 0 --jobs 4
./test_overall.py --help
```

The default run selects Amphi. Baseline comparisons use XLINK variants of
Dashlet, DeLoad and Gamora; Amphi's configuration is unchanged. Models remain
under `script/rl/models/`; media stays under `script/video_resources/`.
Trace selection is pinned to the same 367 files used before the repository
split. Runtime output and private TLS keys are ignored by Git.
See the [experiment guide](docs/experiments.md) for experiment, analysis,
plotting, training and utility commands.

## Project ownership

The [documentation index](docs/README.md) covers architecture, development,
experiments, training and video resources.
Read [AGENTS.md](AGENTS.md), [architecture](docs/architecture.md) and
[CONTRIBUTING.md](CONTRIBUTING.md) for XPlayer development. XQUIC's separate
rules apply only to changes in its dependency branch. Its API and protocol
documentation live in `third_party/xquic/docs/`.

XPlayer and its XQUIC-derived code retain the [Apache 2.0 license](LICENSE).
Each dependency retains its own license and attribution.
