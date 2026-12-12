# Experiment scripts

[简体中文](zh-CN/experiments.md)

Run commands below from script/ unless a command explicitly starts at the
repository root. qoe_test.py and test_overall.py are compatible launchers;
their implementations live in experiments/. They also preserve existing
Python imports of qoe_test and test_overall.

## Ownership

| Directory | Responsibility |
| --- | --- |
| experiments/ | QoE and overall orchestration, configuration, inputs, processes and result writing |
| network/ | mpshell namespace and player launchers |
| analysis/ | Log and CSV analysis, decision replay, cleanup, transfer, monitoring and trace utilities |
| plot/ | Generate and validate figures, with shared styles and fonts |
| rl/ | Train Gamora, serve the policy and own checkpoints in rl/models/ |
| tests/ | Experiment, plotting and training regression tests |
| video_resources/ | Local media inputs |

paths.py owns checkout-relative dependency and build paths. Outputs remain in
the existing log/, tmp/, stats_* and caller-selected result directories. The
refactor preserves existing results, media and Python environments. Model
files move into rl/models/ with their bytes unchanged. Default training,
serving and replay paths use the same checkpoint. Old models/ input paths
and archived log paths remain resolvable.

## Commands

```bash
# Existing experiment commands remain valid.
./qoe_test.py -m 0 --jobs 4
./test_overall.py --help

# Canonical package entry points.
python3 -m experiments.qoe --help
python3 -m experiments.overall --help

# Analysis, plotting and training.
python3 analysis/print_group_bandwidth.py --help
python3 plot/render_all_figures.py --help
python3 rl/train_gamora.py --help

# All regression tests, including training, from the repository root.
# ./script/validate.sh test
```

Use the Python environment prepared in the [root README](../README.md).
See [Gamora training](training.md) for model details and
[video resources](video-resources.md) for media layout. Direct execution of
experiments/qoe.py and experiments/overall.py also works from another working
directory. Relative user-supplied paths retain their existing interpretation.
Use XPLAYER_BUILD_DIR to select binaries from another build directory.

The emulator source belongs in third_party/mpshell. Obtain the anonymous
snapshot using the dependency links in the root README. Experiments
continue to invoke the installed mpshell from PATH, with the existing
namespace, TUN and sudo setup. Downloading sources does not install or replace
the privileged executable.

## Path migration

| Former path | Current owner |
| --- | --- |
| test/{config,dataset,runner,parsers,report,traces,cpu_usage}.py | experiments/ |
| test/*.sh | network/ |
| test/test_*.py and rl/test_gamora_training.py | tests/ |
| tools/generate_cellular_uplinks.py | analysis/ |
| Log-analysis tools/*.py | analysis/ |
| log_picture.py | plot/log_picture.py |
| kill.sh and nload.sh | analysis/ |
| models/ | rl/models/ |

The two root experiment launchers remain stable. Use the current paths in new
automation. Maintenance commands run only when explicitly invoked;
generate_cellular_uplinks.py intentionally changes trace data when run.
