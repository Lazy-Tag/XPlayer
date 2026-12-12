# XPlayer Agent Guide

[简体中文](AGENTS.zh-CN.md)

XPlayer owns this repository. Read README.md, CONTRIBUTING.md and
[development guidance](docs/development.md) before changing its code or build.
Read [architecture](docs/architecture.md) before moving module boundaries.

## Ownership

- `src/`: playback, ABR, preloading, allocation and downloads.
- `script/`: experiments, analysis, training and project validation.
- Root CMake, documentation and CI belong to XPlayer.
- `third_party/xquic`, `third_party/mpshell` and the trace corpus are pinned
  Git submodules. BoringSSL is a nested submodule owned by XQUIC.

XPlayer work follows this file. It does not require reading or executing
XQUIC's AGENTS.md, harness, issue checks, branch gates or PR workflow.
Only changes to the XQUIC dependency or its branch follow
[its instructions](third_party/xquic/AGENTS.md). Make dependency source changes
in that repository, publish its branch, then update the parent gitlink.
Do not change dependency visibility or update a pin implicitly.

## Change Rules

- Preserve playback and experiment defaults unless the task changes them.
- Use XLINK variants of Dashlet, DeLoad and Gamora for baseline analyses;
  keep Amphi unchanged unless the user requests otherwise.
- Preserve local media, models, experiment results and unrelated changes.
- Do not write runtime output into submodules.
- Keep C code in the existing 4-space style and avoid `//` comments.
- Add normal and error-path tests when changing behavior or dependency paths.
- Keep architecture, experiment, training and development documentation in
  `docs/`. Record requirements and acceptance criteria there before long
  refactors. OpenSpec files are optional local notes; never track `openspec/`.

## Validation and Publication

Use `./script/tests/validate.sh build` and `./script/tests/validate.sh test`.
Use `./script/tests/validate.sh protocol` for separate XQUIC unit-test evidence.
Report actual results and distinguish existing failures from new regressions.
Keep raw evidence under ignored `build/`. Synchronize affected docs and CI.
Do not fix unrelated baseline failures as part of a mechanical refactor.

Use a scoped working branch. Leave completed edits uncommitted unless the
user explicitly requests a commit for the current work. Commit, push, open a
PR or merge only when requested; earlier publication requests do not authorize
automatic commits for later work. XPlayer has no automatic requirement to
publish or run XQUIC PR reviews.
Keep each commit subject a short phrase naming one concrete change. Put
necessary detail in the body; avoid long sentences in the subject.
