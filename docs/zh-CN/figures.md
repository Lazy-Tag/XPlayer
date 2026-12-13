# 逐图复现指南

[English](../figures.md) · [运行实验](reproduction.md) · [项目首页](../../README.zh-CN.md)

在仓库根目录执行以下命令。只需绘图时，可用 `./install.sh --skip-media` 安装环境。

## 绘制全部图表

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27
```

这条命令会替换 `result/fig_evaluation/` 下的旧图。每张图都保存为 PNG 和 PDF 两种格式。

## 按图号绘制

按[论文](../assets/amphi.pdf)图号找到对应命令。`--only` 只更新选中的图表。要一次绘制图 15 的所有子图，可用 `--only ablation,assembling_delay,ack_owd`。

下文的输入路径相对于 `data/nsdi27/`，输出路径相对于 `result/fig_evaluation/`。

### 图 6 · 预加载决策与实际滑动行为的偏差

- 输入 `motivation/preload_switch_replay.csv`
- 输出 `motivation/preload_switch_mismatch`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only preload_switch_mismatch
```

### 图 13 · 十种方法的 QoE 与浪费率

- 输入 `overall_performance/`
- 输出 `overall_performance/overall_performance`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only overall_performance
```

### 图 14 · Amphi 与三个 XLINK 基线的指标分解

- 输入 `overall_performance/`
- 输出 `overall_performance/performance_breakdown`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only overall_breakdown
```

### 图 15a · 消融实验

- 输入 `ablation_study/` + `overall_performance/`
- 输出 `ablation_study/ablation`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only ablation
```

### 图 15b · MS 与 MS+DS 的组装时延

- 输入 `ablation_study/transport.csv`
- 输出 `ablation_study/delay`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only assembling_delay
```

### 图 15c · ACK 反馈时延

- 输入 `ablation_study/transport.csv`
- 输出 `ablation_study/ack_owd`, `ablation_study/ack_owd_cdf`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only ack_owd
```

### 图 16a · 单路径下的播放表现

- 输入 `sensitivity_analyze/single_path/`
- 输出 `sensitiviti_analyze/single_path_performance`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only single_path_performance
```

### 图 16b · 全局先验与单视频先验

- 输入 `sensitivity_analyze/cold_start/`
- 输出 `sensitiviti_analyze/cold_start_performance`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only cold_start_performance
```

### 图 17a–b · 分片时长对 QoE 和浪费率的影响

- 输入 `sensitivity_analyze/chunk_duration/`
- 输出 `sensitiviti_analyze/chunk_duration_performance_qoe`, `sensitiviti_analyze/chunk_duration_performance_waste`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only chunk_duration_performance
```

### 图 18a–b · 拥塞控制对 QoE 和浪费率的影响

- 输入 `sensitivity_analyze/ccas/`
- 输出 `sensitiviti_analyze/cca_performance_qoe`, `sensitiviti_analyze/cca_performance_waste`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only cca_performance
```

### 图 19a–b · 丢包对 QoE 和浪费率的影响

- 输入 `sensitivity_analyze/loss_rate/`
- 输出 `sensitiviti_analyze/loss_rate_performance_qoe`, `sensitiviti_analyze/loss_rate_performance_waste`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only loss_rate_performance
```

### 图 20 · 数据包与 ACK 的单向时延及 RTT 估计误差

- 输入 `sensitivity_analyze/owd_measurement/run_logs/*.log`
- 输出 `sensitiviti_analyze/owd_measurement_cdf`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only owd_measurement
```

### 图 21a–b · CPU 占用率与峰值内存

- 输入 `sensitivity_analyze/resource_usage/others.csv`
- 输出 `sensitiviti_analyze/cpu_usage`, `sensitiviti_analyze/memory_usage`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only resource_usage
```

### 图 22a · 带宽分布

- 输入 `real_world/result.csv`
- 输出 `real_world/bandwidth_distribution`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only real_world_bandwidth_distribution
```

### 图 22b–c · 指标分解与 QoE 累积分布

- 输入 `real_world/result.csv`
- 输出 `real_world/performance_breakdown`, `real_world/qoe_cdf`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only real_world_breakdown
```

### 图 22d–e · 正常网络与弱网下的码率和卡顿

- 输入 `real_world/result.csv`
- 输出 `real_world/bitrate_rebuffer_normal`, `real_world/bitrate_rebuffer_weak`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only real_world_scatter
```

### 图 29a · 并发流数 K

- 输入 `sensitivity_analyze/smdp_k/`
- 输出 `supplementary_experiments/result_smdp_k`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only smdp_k
```

### 图 29b · 规划步长 h

- 输入 `sensitivity_analyze/smdp_horizon/`
- 输出 `supplementary_experiments/result_horizon`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only horizon
```

### 图 29c · ACK 调度权重 λ

- 输入 `sensitivity_analyze/lambda/`
- 输出 `supplementary_experiments/result_lambda`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only lambda
```

### 图 29d · 更新间隔下的 CPU 占用率与 QoE

- 输入 `sensitivity_analyze/interval/qoe.csv` + `sensitivity_analyze/interval/others.csv`
- 输出 `supplementary_experiments/result_interval`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only interval
```

### 图 30a–b · ABR 对比，QoE 与浪费率、码率与卡顿

- 输入 `sensitivity_analyze/same_abr/`
- 输出 `supplementary_experiments/same_abr_qoe_waste`, `supplementary_experiments/same_abr_bitrate_rebuffer`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only same_abr
```

### 图 31 · 有无用户交互的对比

- 输入 `overall_performance/` + `sensitivity_analyze/user_interaction/`
- 输出 `supplementary_experiments/user_interaction_performance`

```bash
./script/plot/render_all_figures.py --result-root data/nsdi27 --only user_interaction
```
