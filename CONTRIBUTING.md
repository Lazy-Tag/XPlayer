# Contributing to XPlayer

[简体中文](CONTRIBUTING.zh-CN.md)

Read AGENTS.md and [development guidance](docs/development.md). Keep changes
focused and use a descriptive working branch. Preserve the existing C style:
4-space indentation, no tabs or `//` comments, and an 80-column target.

Build with `./script/tests/validate.sh build` and test with
`./script/tests/validate.sh test`. Record actual results, including existing
failures. Update documentation when paths, commands or contracts change.
Use short commit subjects naming one concrete change, such as
`Refactor script layout`. Put necessary detail in the body and avoid long
sentences in the subject. Leave edits uncommitted unless the user explicitly
requests a commit for the current work. Commit, publish or merge only when
requested; a previous publication request does not apply to later work.

XQUIC source changes belong in its own repository and follow its own
CONTRIBUTING.md and AGENTS.md. Normal XPlayer changes do not inherit them.
