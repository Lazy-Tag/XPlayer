# Contributing to XPlayer

[简体中文](CONTRIBUTING.zh-CN.md) · [Project home](README.md)

1. Start a branch for one change. The [architecture guide](docs/architecture.md)
   maps playback, scheduling and transport code to their source directories.
2. Add tests for the expected behavior and relevant failure cases. Update
   the examples when commands, paths or output formats change.
3. Run `./script/tests/validate.sh test`. Describe the change and report the
   [checks](docs/development.md#validation) you ran in the pull request.

Use four spaces for C indentation, block comments and an 80-column target.
Write a short commit subject that names the change, such as `Fix ACK path selection`.

For changes to XQUIC itself, follow its [contribution guide](third_party/xquic/CONTRIBUTING.md).
Coding agents should also read [AGENTS.md](AGENTS.md).
