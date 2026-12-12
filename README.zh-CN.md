<p align="center">
  <a href="docs/assets/Amphi-Crest-Vector.pdf"><img src="docs/assets/amphi-crest.png" width="200" alt="Amphi 徽标"></a>
</p>

<h1 align="center">XPlayer</h1>

<p align="center"><strong>Turning concurrency into resilience.</strong></p>

<p align="center">
  <a href="#amphi-工作原理">Amphi 工作原理</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#实验">实验</a> ·
  <a href="#开发">开发</a> ·
  <a href="docs/zh-CN/README.md">文档</a> ·
  <a href="README.md">English</a>
</p>

**XPlayer** 是一款多流短视频播放器，也是一个运行在 Linux 上的实验平台。你可以在相同的网络条件和用户滑动序列下，对比不同的预加载、自适应码率（ABR）和传输策略。

XPlayer 实现了短视频传输系统 **Amphi**。它通过 Wi-Fi 和蜂窝网络并发下载多个视频。用户划到下一条时，Amphi 就能把更多带宽分给新视频，无需等上一条视频的分片下载完毕。

- **真实传输**。播放器基于支持多路径 QUIC 的定制版 XQUIC，通过 HTTP/3 下载 DASH 视频分片。
- **可重复的播放过程**。多路径 Mahimahi 回放带宽和时延轨迹。播放器从各视频的观看时长分布中采样滑动时刻，再用播放时钟模拟观看、缓冲、卡顿和视频切换。
- **端到端测量**。结合丢包、乱序等待时延和 ACK 反馈时延，分析播放质量和下载浪费。

## Amphi 工作原理

[![Amphi 架构图。客户端分配视频流带宽，通过 ACK 反馈给服务端，服务端在 Wi-Fi 与蜂窝路径间调度视频数据。](docs/assets/amphi-architecture.png)](docs/assets/amphi-architecture.pdf)

- **客户端分配带宽**。[多流调度器](src/allocation/) 用半马尔可夫决策过程权衡预期播放质量和下载后未观看的流量开销。默认实验考虑当前视频和接下来的两个视频，向前推演三次状态转移。
- **客户端反馈分配结果**。ACK 调度器将各流的新份额写入 QUIC 确认帧。选择回程路径时，既要缩短反馈时延，也要让传输数据的原路径及时收到确认。
- **服务端调度数据包**。多路径数据调度器决定每条流在不同路径上的发送比例，在满足带宽分配目标的同时，尽量减少因前序包尚未到达而等待的包数。

完整设计见论文 *Amphi: Resilient Short-Video Streaming Against Swipes and Network Uncertainty* 第 5 至 7 节。

## 快速开始

在仓库根目录用 Python 3 查看实验选项，这一步无需搭建实验环境。

```bash
./script/run_test.py --help
```

### 搭建 Linux 实验环境

在支持网络命名空间和 TUN 的 Ubuntu 22.04 上，以可执行 `sudo -n` 的普通用户运行以下命令。

```bash
git clone https://github.com/Lazy-Tag/XPlayer.git
cd XPlayer
./install.sh --smoke-test
```

安装脚本拉取锁定版本的子模块，安装系统依赖和 [Python 依赖](requirements.txt)，构建播放器、服务端和仿真器，并运行架构测试。脚本从[原站下载视频](docs/zh-CN/video-resources.md)。`--smoke-test` 会额外运行一组 Amphi 并检查四张结果表。已有仓库可直接在根目录运行安装命令。

| 仓库 | 用途 | 本地路径 |
| --- | --- | --- |
| [XQUIC](https://github.com/Lazy-Tag/xquic) | 传输协议栈和实验服务端 | `third_party/xquic/` |
| [mpshell](https://github.com/Lazy-Tag/mpshell) | 多路径 Mahimahi 仿真器 | `third_party/mpshell/` |
| [轨迹集](https://github.com/Lazy-Tag/short-video_streaming_trace_set) | Wi-Fi、蜂窝网络和用户滑动轨迹 | `third_party/short-video_streaming_trace_set/` |

### 从已发布数据复现图表

如果只需要绘图，安装时使用 `./install.sh --skip-media`。在仓库根目录执行以下命令。

```bash
.venv/bin/python -B script/plot/render_all_figures.py --result-root result_nsdi27_0901
```

[绘图脚本](docs/zh-CN/experiments.md)从 0901 的 CSV 和 89 份 OWD 日志读取数据，在 `result/fig_evaluation/` 下生成 30 对 PNG 和 PDF。

### 试跑一组轨迹

[安装完成](docs/zh-CN/development.md#实验环境)后，从仓库根目录执行以下命令，无需激活虚拟环境。

```bash
./script/run_test.py -m 0 --only-group 1
```

实验默认串行，添加 `--jobs 2` 可并行运行两个用例。结果保存在 `result/stats_<timestamp>/`。打开其中的 `qoe.csv`，应能看到 `group` 为 `1` 的 `Amphi` 记录。其他文件的含义见[解读结果](#解读结果)。

## 实验

### 对比 Amphi 和三个 XLINK 基线

在仓库根目录执行以下命令。模式 `5` 对比 **Amphi**、**Dashlet-XLINK**、**DeLoad-XLINK** 和 **Gamora-XLINK**。同组方法使用相同的视频、网络轨迹和采样得到的滑动序列。Gamora 使用[仓库自带的模型](models/gamora/policy.pt)。

```bash
run="result/stats_$(date +%Y%m%d_%H%M%S)"
./script/run_test.py -m 5 --seed 123456 --out-dir "$run" &&
  .venv/bin/python -B script/plot/overall_performance.py "$run" \
    --performance-breakdown --out "$run/performance_breakdown.png"
```

绘图脚本将 `performance_breakdown.png` 和 `performance_breakdown.pdf` 与 CSV 一同保存到本次实验的时间戳目录。

### 解读结果

选择 `group` 和 `scene` 相同的记录，对比各方法的体验质量（QoE）。先看提升来自卡顿减少、首帧更快还是码率提高，再看下载后未观看的数据量。

图中各质量和时间指标分别用该指标在全部输入样本中的绝对值第 95 百分位数归一化。浪费率保留 0 到 1 的原始比例。读图时在同一指标内比较各方法，原始数值见 CSV。

| 文件 | 回答的问题 | 主要字段 |
| --- | --- | --- |
| `qoe.csv` | 用户看到的播放效果如何？ | `avg_qoe`、`avg_bitrate`、`rebuffering_time`、`ttff` |
| `waste_rate.csv` | 下载的视频中有多少没有观看？ | `avg_waste_rate`、`consume_data_mb`、`recv_video_data_mb` |
| `transport.csv` | 传输延迟出现在哪个环节？ | `avg_assembling_delay`、`avg_ack_owd`、`lost_count` |
| `others.csv` | 带宽估计和缓冲区状态如何变化？ | `avg_bw_sample`、`avg_harmonic_est_bandwidth`、`buffer_levels` |

### 选择其他实验

在仓库根目录运行 `./script/run_test.py` 时加上下表中的选项。也可以先加 `--only-group 1` 试跑一组轨迹，再运行完整实验。

| 目标 | 选项 |
| --- | --- |
| 对比三个基线在 MinRTT、XLINK、Chorus 下的表现 | `-m 1` |
| 分析数据调度和 ACK 调度各自的贡献 | `-m 2` |
| 对比单路径策略 | `-m 3` |
| 改变并发视频流数量 | `-m 0 --smdp-k` |
| 测试暂停、回退、跳转和倍速播放 | `-m 5 --user-ops` |

更多入口见[实验指南](docs/zh-CN/experiments.md)，具体参数见[模式定义](script/experiments/config.py)。

## 开发

| 开发方向 | 代码和文档 |
| --- | --- |
| 分片选择与码率自适应 | [预加载](src/preload/) · [ABR](src/abr/) |
| 带宽分配与 HTTP/3 下载 | [带宽分配](src/allocation/) · [下载器](src/network/) |
| 实验设计与分析 | [实验脚本](script/experiments/) · [绘图](script/plot/) · [测试](script/tests/) |
| 训练和部署学习型基线 | [Gamora 指南](docs/zh-CN/training.md) |

完成[环境配置](docs/zh-CN/development.md#实验环境)后，保留 `XQC_SSL_LIBS` 环境变量，在仓库根目录执行构建和测试。

```bash
./script/tests/validate.sh build
./script/tests/validate.sh test
```

单独运行 `./script/tests/validate.sh protocol` 可执行 XQUIC 的 CUnit 测试。

[架构](docs/zh-CN/architecture.md) · [贡献指南](CONTRIBUTING.zh-CN.md) · [Apache 2.0 许可证](docs/zh-CN/license.md)
