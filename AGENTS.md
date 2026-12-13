# XPlayer agent guide

Before editing code or build files, read the [README](README.md),
[contribution guide](CONTRIBUTING.md) and [development guide](docs/development.md).
Read the [architecture guide](docs/architecture.md) before moving module boundaries.

## Scope

- XPlayer owns `src/`, `script/`, the root build, documentation and CI.
- XQUIC, mpshell and the trace set are pinned submodules. XQUIC pins BoringSSL.
  Preserve dependency visibility and pins unless the user requests a change.
- Follow [XQUIC's instructions](third_party/xquic/AGENTS.md) and review process
  only for work on XQUIC itself. Publish authorized dependency changes in their
  own repository before updating the parent gitlink.

## Changes

- Make routine changes on `main`. For substantial implementation changes,
  create a branch in the existing working directory. Do not add worktrees.
- Preserve unrelated edits, local media, models and results. Keep runtime
  files out of submodules.
- Preserve playback and experiment defaults unless the task changes them.
  For baseline analyses use Dashlet, DeLoad and Gamora with XLINK.
  Keep Amphi unchanged unless requested.
- Use four spaces in C and avoid `//` comments.
- Keep project guides in `docs/`. Record requirements and acceptance criteria
  there before long refactors. Keep `openspec/` local.
- Update affected docs and CI. Test normal and error paths for behavior
  and dependency changes.

## Validation and publication

Use `./script/tests/validate.sh build` and `./script/tests/validate.sh test`.
Use `./script/tests/validate.sh protocol` for separate XQUIC test results.
Keep raw logs under `build/`. Report what ran and distinguish regressions
from existing failures. Leave unrelated failures outside mechanical refactors.

Leave edits uncommitted by default. Commit, push, open a pull request or merge
only when the user explicitly requests that action for the current work.
Use a short subject naming one concrete change and put details in the body.
