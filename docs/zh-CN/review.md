# Amphi 评审指南

[English](../review.md) · [XPlayer](../../README.zh-CN.md) · [NSDI ’27 论文](../assets/amphi.pdf)

建议先看**图 13**。用户随时可能划走，播放器能否在改善播放体验的同时，降低流量浪费率？九种基线中，Gamora-XLINK 的播放体验最好，Gamora-Chorus 浪费的流量最少。可以先看 Amphi 和这两种方法的差距。

安装完成后，只需几分钟就能重绘实验图表并跑完一次播放实验。完整对比十种方法约需 **13 小时 20 分钟**。如果还有时间做一项实验，推荐图 15 的消融实验，可以看出三个调度器分别起了什么作用。

- **Available**　[播放器源码](../../src/)、[轨迹集](../../third_party/short-video_streaming_trace_set)、[实验数据](../../archive/)和[绘图脚本](../../script/plot/)均已公开。
- **Functional**　第 1–3 步完成安装、绘图和端到端播放。
- **Results Reproduced**　第 4–5 步重新测量主要结果，验证各调度器的贡献。

## 1. 安装 XPlayer

我们使用一台配有 2 个 vCPU 和 4 GB 内存的 Ubuntu 22.04 主机，建议为编译和主要实验预留 10 GB 磁盘空间。网络仿真需要 Linux 网络命名空间、`/dev/net/tun` 和免密 sudo 权限。

```bash
git clone https://github.com/litonglab/XPlayer.git
cd XPlayer
./install.sh
```

安装脚本会编译播放器和服务器，运行架构测试，并下载 Big Buck Bunny 视频。后续命令都在仓库根目录执行。也可以用 [Docker](docker.md) 安装。

## 2. 用归档数据重绘论文图表

```bash
./script/plot/render_all_figures.py --result-root archive
```

在我们的主机上，绘图约需 1 分钟。先打开 `result/fig_evaluation/overall_performance/overall_performance.pdf`。图中每个点代表一种方法，越靠上表示播放体验越好，越靠左表示流量浪费越少。Amphi 位于九种基线的左上方。

同一目录下的 `performance_breakdown.pdf` 对应图 14。与三种使用 XLINK 的基线相比，Amphi 的平均码率更高、卡顿时间更短，代价是码率切换惩罚更大。其他图的输入和输出文件见[逐图复现指南](figures.md)。

## 3. 跑一次端到端播放

```bash
./script/run_test.py -m 0 --only-group 1
```

这条命令用一组 Wi-Fi 和蜂窝网络轨迹运行 Amphi，约需 1 分钟。打开启动时打印的 `result/stats_<timestamp>/` 目录。`qoe.csv` 中应有一条第 1 组的 Amphi 记录，且 `avg_bitrate` 大于 0。再看 `waste_rate.csv`，对比播放器收到了多少数据、实际播放消耗了多少。四张表的字段含义见[实验指南](experiments.md#解读结果)。

## 4. 对比 Amphi 和九种基线

**图 13–14，约 13 小时 20 分钟。** 一个方法串行跑完 89 组轨迹约需 80 分钟。模式 1 会运行 Amphi 和九种基线，后者由三种预加载策略和三种路径调度器两两组合而成。

```bash
run="result/ae_$(date +%Y%m%d_%H%M%S)"
./script/run_test.py -m 1 --out-dir "$run/overall_performance"
```

第 5 步还会用到这个 `$run`。实验结束后，先统计各方法跑了多少组轨迹。输出应有十行，每行开头都是 89。

```bash
tail -n +2 "$run/overall_performance/qoe.csv" | cut -d, -f1,2 | sort -u | cut -d, -f1 | uniq -c
```

接下来用新数据绘制图 13。脚本会在终端里列出 Amphi 与每种基线的对比结果。

```bash
./script/plot/overall_performance.py "$run/overall_performance" --out "$run/figure13"
```

看 `QoEImp` 和 `WasteRed` 两列。两项都为正，说明 QoE 提高了，浪费率也降低了。论文实验中，相比九种基线，Amphi 的平均 QoE 提高了 **36.5%–195.7%**，平均浪费率相对下降了 **4.5%–8.6%**。

| 方法 | 平均 QoE | 平均浪费率 |
| --- | ---: | ---: |
| Amphi | 33.19 | 43.79% |
| Gamora-XLINK | 24.31 | 46.24% |
| Gamora-Chorus | 19.59 | 45.84% |

以 Gamora-XLINK 为例，浪费率从 46.24% 降到 43.79%，下降了 2.45 个百分点，相对降幅为 **5.31%**。可以用同样的方式对照新实验的结果。如果某种基线表现更好，可以用下面的命令绘制图 14，再按 `group` 查看 `qoe.csv` 中同一组轨迹上的码率、卡顿时间和首帧时延。

```bash
./script/plot/render_all_figures.py --result-root "$run" --only overall_breakdown
```

## 5. 复现更多结果（可选）

**三个调度器分别带来了哪些改善？** 图 15 的实验约需 **5 小时 20 分钟**。绘制图 15a 时还会用到第 4 步的基线结果。

```bash
./script/run_test.py -m 2 --out-dir "$run/ablation_study"
./script/plot/render_all_figures.py --result-root "$run" --only ablation,assembling_delay,ack_owd
```

| 图号 | 对比 | 归档结果 |
| --- | --- | --- |
| 15a | RU → MS | 跨视频流规划带宽后，平均 QoE 从 29.71 提高到 32.20。 |
| 15b | MS → MS+DS | 加入数据调度器后，平均组装时延从 73.84 ms 降至 58.31 ms。 |
| 15c | MS+DS → MS+DS+AS | 加入 ACK 调度器后，平均 ACK 单向时延从 30.40 ms 降至 27.36 ms。 |

**换一种网络或播放条件，结论还成立吗？** 其他实验耗时较长，建议按兴趣选取[对应图号的命令](reproduction.md)。下表按串行运行估算，不含视频准备时间。

| 图号 | 归档结果 | 预计耗时 |
| --- | --- | ---: |
| 16a | 只用一条路径时，Amphi-S 和 Gamora 的平均 QoE 分别为 6.53 和 2.76。 | 5 小时 20 分钟 |
| 16b | 所有视频共用一个观看时长分布时，Amphi 的 QoE 仍然最高。 | 10 小时 40 分钟 |
| 17 | 在五种[视频分块时长](video-resources.md)下，Amphi 的 QoE 均最高。 | 26 小时 40 分钟 |
| 18 | 分别使用 BBR、BBRv2、CUBIC、Reno 和 Copa 时，Amphi 的 QoE 均最高。 | 26 小时 40 分钟 |
| 19 | 丢包率为 5% 时，Amphi 和 Gamora-XLINK 的平均 QoE 分别为 26.96 和 20.39。 | 32 小时 |
| 20 | 单向时延的相对估计误差大于 RTT 的相对估计误差。 | 1 小时 20 分钟 |
| 21 | Amphi 客户端的 CPU 占用和峰值内存均低于 Gamora。 | 5 小时 20 分钟 |
| 29a–d | 分别调整并发流数和前瞻步数时，两项实验的 QoE 都在参数取 3 时达到最高。 | 共 34 小时 40 分钟 |
| 30 | 统一使用基于吞吐量的码率策略后，Amphi 和 DeLoad-XLINK 的平均 QoE 分别为 27.61 和 22.67。 | 10 小时 40 分钟 |
| 31 | 加入暂停、跳转和回看等操作后，Amphi 仍有 QoE 优势。 | 5 小时 20 分钟 |

## 6. 在 Android 上体验 Amphi（可选）

图 22 来自 [400 次现网播放记录](../../archive/real_world/result.csv)。图 22b 展示平均 QoE，图 22c 可以看出各方法在播放体验较差时的差距。

在 Android 6.0 及以上手机上[安装体验版 APK](https://github.com/Lazy-Tag/XPlayer_Android/raw/refs/heads/main/apk/XPlayer-Demo.apk)，同时开启 Wi-Fi 和移动数据。点击 **Start test** 后上滑切换视频，按照 [Android 使用指南](https://github.com/Lazy-Tag/XPlayer_Android/blob/main/docs/zh-CN/app-user-guide.md)观察预加载和带宽分配的变化。
