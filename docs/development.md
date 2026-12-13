# XPlayer development

[简体中文](zh-CN/development.md) · [Project home](../README.md)

## Experiment setup

Run `./install.sh` from the repository root on Ubuntu or Debian.
XPlayer supports Python 3.10–3.12. We tested Ubuntu 22.04 with Python 3.10.

The installer fetches submodules, installs [Python dependencies](../requirements.txt)
in `.venv/`, builds the player and server in `build/`, runs the architecture
tests and downloads [Big Buck Bunny](video-resources.md).

| Task | Command |
| --- | --- |
| Set up the full testbed | `./install.sh` |
| Plot archived data without downloading media | `./install.sh --skip-media` |
| Use system packages already installed on the host | `./install.sh --skip-apt` |

For [playback experiments](experiments.md), use a regular account with
non-interactive sudo access (`sudo -n`). The network emulator requires
Linux network namespaces and `/dev/net/tun`. The installer includes `tini`
to reap child processes in each experiment’s PID namespace.

## Validation

After editing the code, run the check that covers your change.

| Command | What it does |
| --- | --- |
| `./script/tests/validate.sh build` | Builds both player binaries and the server |
| `./script/tests/validate.sh test` | Builds the project and checks the executables and dependency diagnostics |
| `./script/tests/validate.sh protocol` | Builds and runs the XQUIC CUnit suite |

Find logs in `build/artifacts/`.

## Update submodules

After switching revisions, sync the submodules with the versions recorded by XPlayer.

```bash
git submodule sync --recursive
git submodule update --init --recursive
```

For a dependency update, publish the dependency commit before changing the
XPlayer reference. For trace updates, compare the new traces with those used
by the [paper experiments](reproduction.md).
