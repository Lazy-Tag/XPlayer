# Reproduce the paper figures

[简体中文](zh-CN/figures.md) · [Run experiments](reproduction.md) · [Project home](../README.md)

Run these commands from the repository root. For plotting alone,
install with `./install.sh --skip-media`.

## All figures

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27
```

This command replaces the plots in `result/fig_evaluation/`.
Each plot is saved as both PNG and PDF.

## By figure number

Find the [paper](assets/amphi.pdf) figure below and run its command.
`--only` updates the selected plots. To draw all of Figure 15 together, use
`--only ablation,assembling_delay,ack_owd`.

Input paths start at `data/nsdi27/`. Output paths start at `result/fig_evaluation/`.

### Figure 6 · Preload decisions and actual swipes

- Input `motivation/preload_switch_replay.csv`
- Output `motivation/preload_switch_mismatch`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only preload_switch_mismatch
```

### Figure 13 · QoE vs. waste rate for all ten methods

- Input `overall_performance/`
- Output `overall_performance/overall_performance`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only overall_performance
```

### Figure 14 · Metric breakdown for Amphi and the three XLINK baselines

- Input `overall_performance/`
- Output `overall_performance/performance_breakdown`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only overall_breakdown
```

### Figure 15a · Ablation study

- Input `ablation_study/` + `overall_performance/`
- Output `ablation_study/ablation`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only ablation
```

### Figure 15b · Assembling delay for MS and MS+DS

- Input `ablation_study/transport.csv`
- Output `ablation_study/delay`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only assembling_delay
```

### Figure 15c · ACK feedback delay

- Input `ablation_study/transport.csv`
- Output `ablation_study/ack_owd`, `ablation_study/ack_owd_cdf`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only ack_owd
```

### Figure 16a · Single-path playback

- Input `sensitivity_analyze/single_path/`
- Output `sensitiviti_analyze/single_path_performance`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only single_path_performance
```

### Figure 16b · Global vs. per-video priors

- Input `sensitivity_analyze/cold_start/`
- Output `sensitiviti_analyze/cold_start_performance`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only cold_start_performance
```

### Figure 17a–b · Chunk duration, QoE and waste rate

- Input `sensitivity_analyze/chunk_duration/`
- Output `sensitiviti_analyze/chunk_duration_performance_qoe`, `sensitiviti_analyze/chunk_duration_performance_waste`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only chunk_duration_performance
```

### Figure 18a–b · Congestion control, QoE and waste rate

- Input `sensitivity_analyze/ccas/`
- Output `sensitiviti_analyze/cca_performance_qoe`, `sensitiviti_analyze/cca_performance_waste`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only cca_performance
```

### Figure 19a–b · Packet loss, QoE and waste rate

- Input `sensitivity_analyze/loss_rate/`
- Output `sensitiviti_analyze/loss_rate_performance_qoe`, `sensitiviti_analyze/loss_rate_performance_waste`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only loss_rate_performance
```

### Figure 20 · Data OWD, ACK OWD and RTT estimation errors

- Input `sensitivity_analyze/owd_measurement/run_logs/*.log`
- Output `sensitiviti_analyze/owd_measurement_cdf`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only owd_measurement
```

### Figure 21a–b · CPU usage and peak memory

- Input `sensitivity_analyze/resource_usage/others.csv`
- Output `sensitiviti_analyze/cpu_usage`, `sensitiviti_analyze/memory_usage`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only resource_usage
```

### Figure 22a · Bandwidth distribution

- Input `real_world/result.csv`
- Output `real_world/bandwidth_distribution`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only real_world_bandwidth_distribution
```

### Figure 22b–c · Performance breakdown and QoE CDF

- Input `real_world/result.csv`
- Output `real_world/performance_breakdown`, `real_world/qoe_cdf`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only real_world_breakdown
```

### Figure 22d–e · Bitrate vs. rebuffering on normal and weak networks

- Input `real_world/result.csv`
- Output `real_world/bitrate_rebuffer_normal`, `real_world/bitrate_rebuffer_weak`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only real_world_scatter
```

### Figure 29a · Concurrent streams K

- Input `sensitivity_analyze/smdp_k/`
- Output `supplementary_experiments/result_smdp_k`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only smdp_k
```

### Figure 29b · Planning horizon h

- Input `sensitivity_analyze/smdp_horizon/`
- Output `supplementary_experiments/result_horizon`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only horizon
```

### Figure 29c · ACK scheduler weight λ

- Input `sensitivity_analyze/lambda/`
- Output `supplementary_experiments/result_lambda`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only lambda
```

### Figure 29d · Update interval, CPU usage and QoE

- Input `sensitivity_analyze/interval/qoe.csv` + `sensitivity_analyze/interval/others.csv`
- Output `supplementary_experiments/result_interval`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only interval
```

### Figure 30a–b · ABR comparison, QoE vs. waste and bitrate vs. rebuffering

- Input `sensitivity_analyze/same_abr/`
- Output `supplementary_experiments/same_abr_qoe_waste`, `supplementary_experiments/same_abr_bitrate_rebuffer`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only same_abr
```

### Figure 31 · With and without user interactions

- Input `overall_performance/` + `sensitivity_analyze/user_interaction/`
- Output `supplementary_experiments/user_interaction_performance`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only user_interaction
```
