<p align="center">
  <a href="docs/assets/Amphi-Crest-Vector.pdf"><img src="docs/assets/amphi-crest.png" width="200" alt="Amphi 徽标"></a>
</p>

<h1 align="center">XPlayer — Turning concurrency into resilience.</h1>

<p align="center">
  <a href="docs/zh-CN/review.md"><img src="https://img.shields.io/badge/NSDI%20%2727-Artifact-0f766e" alt="NSDI ’27 实验复现"></a>
  <a href="docs/assets/amphi.pdf"><img src="https://img.shields.io/badge/Paper-PDF-B31B1B" alt="论文 PDF"></a>
  <a href="https://github.com/litonglab/short-video_streaming_trace_set/blob/main/README.zh-CN.md"><img src="https://img.shields.io/badge/Dataset-Traces-2E8B57" alt="短视频轨迹集"></a>
  <a href="https://github.com/Lazy-Tag/XPlayer_Android/blob/main/README.zh-CN.md"><img src="https://img.shields.io/badge/Android-Demo-3DDC84?logo=android&amp;logoColor=white" alt="Android 体验版"></a>
  <br>
  <a href="https://github.com/litonglab/XPlayer/actions/workflows/build.yml"><img src="https://github.com/litonglab/XPlayer/actions/workflows/build.yml/badge.svg?branch=main" alt="主分支构建状态"></a>
  <a href="https://github.com/litonglab/XPlayer/actions/workflows/codeql.yml"><img src="https://github.com/litonglab/XPlayer/actions/workflows/codeql.yml/badge.svg?branch=main" alt="主分支 CodeQL 扫描状态"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/litonglab/XPlayer" alt="Apache 2.0 许可证"></a>
  <a href="#安装"><img src="https://img.shields.io/badge/platform-Linux-blue" alt="运行平台 Linux"></a>
  <a href="docs/zh-CN/docker.md"><img src="https://img.shields.io/badge/Docker-Supported-2496ED?logo=docker&amp;logoColor=white" alt="Docker 使用指南"></a>
</p>

<p align="center">
  <a href="#ae-评审指南">AE 评审指南</a> ·
  <a href="#amphi-工作原理">Amphi 工作原理</a> ·
  <a href="#安装">安装</a> ·
  <a href="#实验">实验</a> ·
  <a href="#复现">复现</a> ·
  <a href="#开发">开发</a> ·
  <a href="README.md">English</a>
</p>

**XPlayer** 是我们用于实现和评估 **Amphi** 的多流视频播放器。Amphi 面向短视频场景，旨在应对用户滑动切换和网络波动带来的不确定性。

这里是 Amphi 论文（NSDI ’27）的主仓库。我们还开发了 [XPlayer Android 版](https://github.com/Lazy-Tag/XPlayer_Android/blob/main/README.zh-CN.md)，用于在真实 Wi-Fi 和蜂窝网络下研究播放体验。

## AE 评审指南

建议从[评审指南](docs/zh-CN/review.md)开始。指南介绍了如何用归档数据重绘论文图表、验证端到端播放，以及重新运行主要对比实验。消融实验和敏感性分析可按图号选做，指南中列出了各项实验的预计耗时。

## Amphi 工作原理

[![Amphi 架构图。客户端分配视频流带宽，通过 ACK 反馈给服务端，服务端在 Wi-Fi 与蜂窝路径间调度视频数据。](docs/assets/amphi-architecture.png)](docs/assets/amphi-architecture.pdf)

Amphi 将应用层的多流调度与传输层的多路径调度结合起来。多路径调度器由服务端的数据调度器和客户端的 ACK 调度器组成。

- **多流调度器**。客户端利用半马尔可夫决策过程在并发视频流之间分配带宽，权衡预期播放体验（QoE）与带宽浪费。
- **数据调度器**。服务端根据各流的带宽份额选择分流比例，通过最小化各流的期望乱序积压量（ERB）之和，减少路径时延差异造成的乱序交付。
- **ACK 调度器**。客户端根据路径状况选择 ACK 返回路径，及时、可靠地向服务端反馈带宽分配结果。

完整设计见论文 [Amphi: Resilient Short-Video Streaming Against Swipes and Network Uncertainty](docs/assets/amphi.pdf)。

## 安装

```bash
# 克隆 XPlayer
git clone https://github.com/litonglab/XPlayer.git
cd XPlayer

# 安装依赖、编译 XPlayer 并下载默认视频
./install.sh
```

安装脚本自动初始化下列子模块。系统要求和安装选项见[实验环境](docs/zh-CN/development.md#实验环境)。

| 仓库 | 用途 | 本地路径 |
| --- | --- | --- |
| [XQUIC](https://github.com/Lazy-Tag/xquic) | 传输协议栈和实验服务端 | `third_party/xquic/` |
| [mpshell](https://github.com/Lazy-Tag/mpshell) | 多路径 Mahimahi 仿真器 | `third_party/mpshell/` |
| [轨迹集](https://github.com/litonglab/short-video_streaming_trace_set) | Wi-Fi、蜂窝网络和用户滑动轨迹 | `third_party/short-video_streaming_trace_set/` |

也可以从 [Google Drive](https://drive.google.com/drive/folders/1R6p3kll1UwERTkvdD5GvShl3N-a5a7ZL) 下载预构建的 Docker 镜像，按照 [Docker 指南](docs/zh-CN/docker.md)复现图表或运行实验。

## 实验

对比 Amphi 和全部 9 个基线。每个基线由一种预加载策略（Dashlet、DeLoad 或 Gamora）和一种多路径调度算法（MinRTT、XLINK 或 Chorus）组合而成。

```bash
./script/run_test.py -m 1
```

默认串行遍历全部轨迹组，结果写入 `result/stats_<timestamp>/`。

[选择实验与解读结果](docs/zh-CN/experiments.md) · [按论文图号运行实验](docs/zh-CN/reproduction.md)

## 复现

用[归档数据](archive/)绘制论文图表。

```bash
./script/plot/render_all_figures.py --result-root archive
```

图表保存在 `result/fig_evaluation/`。单独绘制某张图时，请按图号查阅[逐图复现指南](docs/zh-CN/figures.md)。

[在 Android 上体验 Amphi（可选）](docs/zh-CN/review.md#6-在-android-上体验-amphi可选)

## 开发

| 开发方向 | 代码和文档 |
| --- | --- |
| 分片选择与码率自适应 | [预加载](src/preload/) · [ABR](src/abr/) |
| 带宽分配与 HTTP/3 下载 | [带宽分配](src/allocation/) · [下载器](src/network/) |
| 实验设计与分析 | [实验脚本](script/experiments/) · [绘图](script/plot/) · [测试](script/tests/) |

[架构](docs/zh-CN/architecture.md) · [开发指南](docs/zh-CN/development.md) · [贡献指南](CONTRIBUTING.zh-CN.md) · [Apache License 2.0](LICENSE)
