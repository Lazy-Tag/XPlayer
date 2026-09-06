# XPlayer development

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

Run `./script/validate.sh build` to configure and compile, then
`./script/validate.sh test` for the four player unit binaries and all Python
tests under script/tests/, including training. `./script/validate.sh protocol`
separately runs the pinned
protocol's CUnit suite. Logs are written to `<build>/artifacts/`.

Set `XPLAYER_BUILD_DIR`, `XPLAYER_BUILD_JOBS`, `XPLAYER_BUILD_TYPE` and
`XPLAYER_PYTHON` to select local build and Python environments. Set
`XPLAYER_XQUIC_TESTS=OFF` to prove the player and demo server build without
XQUIC's testing configuration. `XQC_SSL_TYPE` and `XQC_SSL_PATH` select an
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

Private dependency clones require Git credentials with read access to XPlayer,
XQUIC and mpshell. CI must use a checkout token authorized for the private
submodule, because the parent repository's default token is scoped to that
repository. Never embed credentials in .gitmodules or scripts.
