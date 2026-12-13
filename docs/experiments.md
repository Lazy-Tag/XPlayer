# Run experiments

[简体中文](zh-CN/experiments.md) · [Project home](../README.md)

After [setup](development.md#experiment-setup), run `./script/run_test.py`
from the repository root. The launcher uses all trace groups and runs
cases sequentially by default. Press Ctrl+C to stop and keep completed cases.

## Choose a comparison

| Command | Comparison |
| --- | --- |
| `./script/run_test.py -m 0` | Amphi alone |
| `./script/run_test.py -m 1` | Amphi and all nine baselines |
| `./script/run_test.py -m 2` | Amphi ablation study (RU, MS, MS+DS, MS+DS+AS) |
| `./script/run_test.py -m 3` | Single-path playback |
| `./script/run_test.py -m 4` | Amphi and the three XLINK baselines |

Add `--ccas` to compare BBR, BBRv2, CUBIC, Reno and Copa. This example
runs the comparison for Amphi and the three XLINK baselines.

```bash
./script/run_test.py -m 4 --ccas
```

See [commands by paper figure](reproduction.md) or run `./script/run_test.py --help`
for all options.

## Read the results

Each run writes four tables and client logs to `result/stats_<timestamp>/`.
Use `--out-dir` to choose a directory. Compare `test_name` values within
the same trace group (`group`) and experimental settings.

| File | Metrics | Key columns |
| --- | --- | --- |
| `qoe.csv` | Playback quality | `avg_qoe`, `avg_bitrate`, `rebuffering_time`, `ttff` |
| `waste_rate.csv` | Wasted traffic | `avg_waste_rate`, `consume_data_mb`, `recv_video_data_mb` |
| `transport.csv` | Delay and loss | `avg_assembling_delay`, `avg_ack_owd`, `lost_count` |
| `others.csv` | Bandwidth estimates and buffer levels | `avg_bw_sample`, `avg_harmonic_est_bandwidth`, `buffer_levels` |

For packet-level analysis, use the client logs in `run_logs/`.
The [figure guide](figures.md) lists the inputs for each plot.
