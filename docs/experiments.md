# Experiment scripts

[简体中文](zh-CN/experiments.md)

Run these commands from the XPlayer root after [setup](development.md#experiment-setup).
The launcher uses `.venv/bin/python` and `build/mpshell/mpshell`.

## Run a comparison

```bash
./script/run_test.py --only-group 1
./script/run_test.py -m 5 --only-group 1
```

The first command runs Amphi on one trace pair. The second adds Dashlet-XLINK,
DeLoad-XLINK and Gamora-XLINK. Cases run one at a time by default. Add
`--jobs 2` to run two cases concurrently. Use Ctrl+C to stop the run.
Completed cases remain in the result tables.

## Results and temporary files

- Each launch creates `result/stats_<timestamp>/`. Set `--out-dir` to select
  a different directory. Relative output paths start at the caller's directory.
- The result directory contains `qoe.csv`, `waste_rate.csv`, `transport.csv`,
  `others.csv` and the completed client logs under `run_logs/`.
- The client and server use a private `build/qoe-*/` directory for transport
  logs, TLS session state and emulator files. Parallel cases use separate
  subdirectories. Normal completion and handled interrupts remove the working
  directory. Failed cases may retain diagnostic files in the result directory.
- Add `--archive-transport-logs` to keep `clog.log`, `slog.log` and
  `skeys.log` for each completed case in `transport_logs/`. Keep these
  logs private because the key log may contain TLS secrets.

## Figures and batch runs

The 22 rendering tasks use the archive under `data/nsdi27/` with
70 CSV tables and 89 logs under `sensitivity_analyze/owd_measurement/run_logs/`.
The logs use relative paths and retain original packet timestamps. Resource
plots read `resource_usage/others.csv`. The interaction plot uses the runs
marked `user_ops=1`.

```bash
.venv/bin/python -B script/plot/render_all_figures.py --list
.venv/bin/python -B script/plot/render_all_figures.py --result-root data/nsdi27
.venv/bin/python -B script/experiments/overall.py --help
```

The renderer replaces old figures under `result/fig_evaluation/`. Use
`--only` to select tasks. The batch suite writes to
`result/overall_tests_<dataset-name>/` unless `--out-root` is set.

## Directory layout

| Path | Contents |
| --- | --- |
| `script/experiments/` | Runtime configuration, trace selection, process management and reporting |
| `script/tests/` | Network launchers, build validation and architecture checks |
| `script/plot/` | Figure tasks and shared plotting code |
| `script/gamora_training/` | [Gamora training](training.md) and policy serving |
| `data/nsdi27/` | Archived NSDI 2027 experiment tables and OWD logs |
| `video_resources/` | [Local video inputs](video-resources.md) |
| `models/gamora/` | Policy checkpoints |
