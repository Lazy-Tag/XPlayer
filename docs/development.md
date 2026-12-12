# XPlayer development

[简体中文](zh-CN/development.md)

Read the root [AGENTS.md](../AGENTS.md) and [architecture](architecture.md)
for project ownership. Player, experiment, root build and documentation
changes follow XPlayer's own rules.
They do not require the XQUIC development harness, issue checks, protocol
case-ID allocation, or PR pre-review process.

Create a scoped branch, preserve unrelated work, and keep changes tied to the
requested behavior. A layout refactor must preserve protocol and model bytes,
selected trace bytes, playback options and scheduler settings. Keep durable
architecture, experiment and development guidance in docs/. Record the
requirements, design and acceptance criteria there before long refactors.
OpenSpec may be used for local planning, but openspec/ is ignored and must
not be committed.

Completed edits stay uncommitted unless the user explicitly requests a commit
for that work. Previous requests to commit, push or rewrite history do not
authorize publication of subsequent changes. Keep commit subjects short and
name the concrete change; put any necessary detail in the body.

## Validation

Run `./script/tests/validate.sh build` to compile both players and the server.
`./script/tests/validate.sh test` also checks that the binaries are executable
and that CMake reports missing XQUIC or BoringSSL sources.
`./script/tests/validate.sh protocol` runs XQUIC's CUnit suite separately.
Logs are written to `<build>/artifacts/`.

Set `XPLAYER_BUILD_DIR`, `XPLAYER_BUILD_JOBS`, `XPLAYER_BUILD_TYPE` and
`XPLAYER_PYTHON` to select local build and Python environments. Set
`XPLAYER_XQUIC_TESTS=ON` to build XQUIC tests alongside the player.
`XQC_SSL_TYPE` and `XQC_SSL_PATH` select an
existing TLS backend. Dependency installation is described in the
[root README](../README.md).

Add happy-path and error-path tests for changed behavior. For dependency
routing, test both a complete checkout and an uninitialized dependency.
Compare existing test failures with the baseline; do not repair unrelated
runtime behavior during a mechanical refactor.

## Dependency changes

XQUIC changes follow `third_party/xquic/AGENTS.md` within its repository.
Publish the dependency branch before updating the parent gitlink, so a
recursive checkout can fetch the pinned commit. Dataset updates likewise
require an explicit pin change and comparison of experiment input bytes.
Do not run `git submodule update --remote` as routine setup.

The anonymous URLs in `.gitmodules` identify browsable snapshots rather than
Git remotes. Download them through the links in the root README and extract
their contents into the corresponding `third_party/` directories. The gitlink
revisions are retained as version records; a downloaded snapshot has no Git
history with which to verify those revisions. Recursive Git checkout,
including the existing CI checkout step, requires Git-capable dependency
URLs and cannot use these anonymous browsing URLs directly.

## Experiment setup

Run experiments on Linux with network namespaces, TUN support, and the sudo
permissions needed by the launchers. From the repository root, install the
player and Python dependencies on Debian/Ubuntu:

```bash
sudo apt-get install build-essential cmake pkg-config libevent-dev \
    libxml2-dev libcunit1-dev openssl python3 python3-venv \
    iproute2 util-linux procps time
python3 -m venv .venv
source .venv/bin/activate
python -m pip install numpy torch tqdm pandas matplotlib scipy
```

Prepare the three anonymous dependency snapshots listed in the root README.
Prepare XQUIC's nested BoringSSL source at
`third_party/xquic/third_party/boringssl/` using XQUIC's build instructions.
Build the patched emulator from `third_party/mpshell/` and place its executable
at `build/mpshell/mpshell`. The launcher requires non-interactive `sudo -n`.

```bash
cmake -S third_party/xquic/third_party/boringssl -B build/boringssl \
    -DBUILD_SHARED_LIBS=0 -DCMAKE_C_FLAGS=-fPIC -DCMAKE_CXX_FLAGS=-fPIC
cmake --build build/boringssl --target ssl crypto --parallel 4
export XQC_SSL_LIBS="$PWD/build/boringssl/libssl.a;$PWD/build/boringssl/libcrypto.a"
./script/tests/validate.sh build
./script/tests/validate.sh test
```

Keep `XQC_SSL_LIBS` set for subsequent validation with this BoringSSL build.
The build prepares the player, experiment server, and local TLS files.
Prepare the media separately under `video_resources/bbb/default/video_set/`
following the [video resource instructions](video-resources.md). The default
media uses 2-second chunks and the fixed six-level bitrate ladder.

Keep the Python environment active for the [README experiments](../README.md#experiments).
Run the experiment and plotting commands from the repository root. The default result
directory is `result/stats_<timestamp>/`.
