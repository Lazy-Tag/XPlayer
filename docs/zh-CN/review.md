# 论文评审指南

[English](../review.md) · [项目首页](../../README.zh-CN.md)

## 1. 安装 XPlayer

按[安装说明](../../README.zh-CN.md#安装)配置环境，后续命令均在仓库根目录执行。容器环境见 [Docker 指南](docker.md)。

系统设计见[系统简介](../../README.zh-CN.md#amphi-工作原理)和 [Amphi 论文](../assets/amphi.pdf)。

## 2. 用归档数据绘图

```bash
./script/plot/render_all_figures.py --result-root archive
```

[逐图复现指南](figures.md)列出了每张图的输入数据与绘图命令。将 `result/fig_evaluation/` 下的图表与论文对照。图 13 展示播放体验与流量浪费的关系，图 22 使用[现网测量数据](../../archive/real_world/result.csv)。

## 3. 验证实验平台

在一组轨迹上运行 Amphi，验证端到端视频播放。

```bash
./script/run_test.py -m 0 --only-group 1
```

在新生成的 `result/stats_<timestamp>/` 目录中，查看 `qoe.csv` 中的播放体验指标，对比 `waste_rate.csv` 中的接收量和播放消耗量。各字段含义见[实验指南](experiments.md)。

## 4. 复现主要结果

在全部轨迹上对比 Amphi 和九种基线。指标和输出文件见[实验指南](experiments.md)。

```bash
./script/run_test.py -m 1
```

## 5. 复现更多结果（可选）

消融实验和敏感性分析耗时较长，可[按论文图号](reproduction.md)选择感兴趣的实验。

## 6. 在 Android 上体验 Amphi（可选）

在 Android 6.0 及以上手机上[下载并安装 APK](https://github.com/Lazy-Tag/XPlayer_Android/raw/refs/heads/main/apk/XPlayer-Demo.apk)，按照 [Android 使用指南](https://github.com/Lazy-Tag/XPlayer_Android/blob/main/docs/zh-CN/app-user-guide.md)体验 Amphi。点击 **Start test** 后上滑切换视频，观察带宽如何重新分配、后续视频如何预加载。体验多路径传输时，请在开始前同时开启 Wi-Fi 和移动数据。
