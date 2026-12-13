# 运行论文实验

[English](../reproduction.md) · [实验选项](experiments.md) · [逐图复现](figures.md) · [项目首页](../../README.zh-CN.md)

完成[安装](development.md#实验环境)后，在仓库根目录设置输出路径。然后在同一终端中按图号选择实验。

```bash
run="result/nsdi27_$(date +%Y%m%d_%H%M%S)"
s="$run/sensitivity_analyze"
```

## 总体性能与消融实验（图 13–15）

图 13 和图 14 共用总体对比结果，图 15a 也从中选取基线。

```bash
./script/run_test.py -m 1 --out-dir "$run/overall_performance"  # 13, 14, 15a
./script/run_test.py -m 2 --out-dir "$run/ablation_study"  # 15a–c
```

## 播放与网络条件（图 16–21）

图 17 需要提前准备[五套分片时长不同的 BBB 视频](video-resources.md)。

```bash
./script/run_test.py -m 3 --out-dir "$s/single_path"  # 16a
./script/run_test.py -m 4 --cold-start --out-dir "$s/cold_start"  # 16b
./script/run_test.py -m 4 --chunk-duration --out-dir "$s/chunk_duration"  # 17
./script/run_test.py -m 4 --ccas --out-dir "$s/ccas"  # 18
./script/run_test.py -m 4 --loss --out-dir "$s/loss_rate"  # 19
./script/run_test.py -m 0 --owd-measurement --out-dir "$s/owd_measurement"  # 20
./script/run_test.py -m 4 --resource-usage --out-dir "$s/resource_usage"  # 21
```

## 调度参数（图 29）

```bash
./script/run_test.py -m 0 --smdp-k --out-dir "$s/smdp_k"  # 29a
./script/run_test.py -m 0 --horizon --out-dir "$s/smdp_horizon"  # 29b
./script/run_test.py -m 0 --lambda --out-dir "$s/lambda"  # 29c
./script/run_test.py -m 0 --resource-usage --smdp-run-interval --out-dir "$s/interval"  # 29d
```

## 码率策略与用户交互（图 30–31）

图 30 比较默认策略和基于吞吐量的码率策略。图 31 使用总体对比实验作为无用户交互的对照组。

```bash
./script/run_test.py -m 4 --out-dir "$s/same_abr/default"  # 30
./script/run_test.py -m 4 --abr --out-dir "$s/same_abr/throughput"  # 30
./script/run_test.py -m 4 --user-ops --out-dir "$s/user_interaction"  # 31
```

## 其他测量

第一条命令采集动机实验的播放数据。后两条命令准备并比较[不同视频源](video-resources.md)。

```bash
./script/run_test.py -m 4 --out-dir "$run/motivation/data"
./script/experiments/prepare_media.py --video daily-dweebs charge coffee-run
./script/run_test.py -m 4 --resource --out-dir "$s/video_source"
```

## 绘制新结果

例如，完成拥塞控制实验后，运行以下命令绘制图 18。

```bash
./script/plot/render_all_figures.py --result-root "$run" --only cca_performance
```

其他图的任务名见[逐图复现指南](figures.md)。图 6 和图 22 分别使用 `archive/` 中的回放数据和真实网络测量数据。

## Android 测试平台（可选）

[在手机上体验 Amphi](review.md#6-在-android-上体验-amphi可选)，观察滑动切换时的播放行为。绘制图 22 使用[归档测量数据](../../archive/real_world/result.csv)和[绘图命令](figures.md#图-22a--带宽分布)。
