# 运行实验

[English](../experiments.md) · [项目首页](../../README.zh-CN.md)

[安装](development.md#实验环境)后，从仓库根目录运行 `./script/run_test.py`。默认串行遍历全部轨迹组。按 Ctrl+C 停止时，已完成的实验结果会保留。

## 选择对比方法

| 命令 | 实验内容 |
| --- | --- |
| `./script/run_test.py -m 0` | 只运行 Amphi |
| `./script/run_test.py -m 1` | 对比 Amphi 和全部 9 个基线 |
| `./script/run_test.py -m 2` | Amphi 消融实验（RU、MS、MS+DS、MS+DS+AS） |
| `./script/run_test.py -m 3` | 单路径播放对比 |
| `./script/run_test.py -m 4` | 对比 Amphi 和 3 个使用 XLINK 的基线 |

加上 `--ccas` 可对比 BBR、BBRv2、CUBIC、Reno 和 Copa。下面以 Amphi 和 3 个 XLINK 基线为例。

```bash
./script/run_test.py -m 4 --ccas
```

按论文图号查找[实验命令](reproduction.md)，或运行 `./script/run_test.py --help` 查看全部选项。

## 解读结果

每次实验将四张表和客户端日志写入 `result/stats_<timestamp>/`。可用 `--out-dir` 指定目录。比较不同方法（`test_name`）时，选取轨迹组（`group`）和实验参数相同的记录。

| 文件 | 指标 | 主要字段 |
| --- | --- | --- |
| `qoe.csv` | 播放体验 | `avg_qoe`、`avg_bitrate`、`rebuffering_time`、`ttff` |
| `waste_rate.csv` | 浪费的流量 | `avg_waste_rate`、`consume_data_mb`、`recv_video_data_mb` |
| `transport.csv` | 时延与丢包 | `avg_assembling_delay`、`avg_ack_owd`、`lost_count` |
| `others.csv` | 带宽估计与缓冲区状态 | `avg_bw_sample`、`avg_harmonic_est_bandwidth`、`buffer_levels` |

逐包分析使用 `run_logs/` 中的客户端日志。每张图所需的数据见[逐图复现指南](figures.md)。
