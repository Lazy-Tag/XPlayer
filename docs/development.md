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

The submodules use public GitHub HTTPS URLs. For an existing checkout,
synchronize the configured URLs and fetch the revisions pinned by XPlayer.

```bash
git submodule sync --recursive
git submodule update --init --recursive
git submodule status --recursive
```

## Experiment setup

Run `./install.sh` from the repository root on Debian or Ubuntu. Tested on
Ubuntu 22.04 with Python 3.10. The installer creates `.venv/` from
[requirements.txt](../requirements.txt), using CPU PyTorch on Linux x86-64.
It builds BoringSSL, mpshell, the player and the server under `build/`,
creates local test certificates and runs the architecture tests.

- Select Python 3.10 through 3.12 with e.g. `PYTHON=python3.11 ./install.sh`.
  Install its matching venv package first.
- `XPLAYER_BUILD_JOBS` controls compilation parallelism and defaults to 2.
  Experiments default to a single job.
- Use `--skip-apt` with preinstalled system packages or `--skip-media` to
  build and render archived results without downloading video.
- `./install.sh --smoke-test` runs one Amphi case and checks the four tables
  under `result/stats_*/`. Run as a regular user with working `sudo -n`,
  network namespaces and `/dev/net/tun` for playback.

See [media preparation](video-resources.md) and [figure reproduction](experiments.md).
