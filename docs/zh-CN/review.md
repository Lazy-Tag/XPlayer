# 论文评审指南

[English](../review.md) · [项目首页](../../README.zh-CN.md)

## 1. 了解系统

阅读 [Amphi 论文](../assets/amphi.pdf)和[系统简介](../../README.zh-CN.md#amphi-工作原理)。[逐图复现指南](figures.md)列出了每张图的输入数据与绘图命令。

## 2. 安装 XPlayer

按[安装说明](../../README.zh-CN.md#安装)配置环境，后续命令均在仓库根目录执行。容器环境见 [Docker 指南](docker.md)。

## 3. 用归档数据绘图

```bash
./script/plot/render_all_figures.py --result-root archive
```

将 `result/fig_evaluation/` 下的图表与论文对照。图 13 展示播放体验与流量浪费的关系，图 22 使用[现网测量数据](../../archive/real_world/result.csv)。

## 4. 在一组轨迹上运行 Amphi

```bash
./script/run_test.py -m 0 --only-group 1
```

在新生成的 `result/stats_<timestamp>/` 目录中，查看 `qoe.csv` 中的播放体验指标，对比 `waste_rate.csv` 中的接收量和播放消耗量。各字段含义见[实验指南](experiments.md)。

## 5. 运行更多实验（可选）

完整对比和参数扫描耗时较长，可按需选择[对应图表的实验](reproduction.md)。要在全部轨迹上对比 Amphi 和九种基线，运行以下命令。

```bash
./script/run_test.py -m 1
```

## 6. 在 Android 上体验 Amphi（可选）

用 Android 6.0 及以上手机[下载并安装 XPlayer Demo](https://github.com/Lazy-Tag/XPlayer_Android/raw/refs/heads/main/apk/XPlayer-Demo.apk)。体验版已预置视频服务地址。连接 Wi-Fi，打开应用，保留 **Interactive video** 和 **Amphi**，点击 **Start test**。观看几秒后上滑，观察下一条视频开始播放时的带宽分配和缓存变化。点击 **Stop** 结束。

体验双路径时，在开始前同时开启 Wi-Fi 和移动数据。应用通过现网下载视频，可能消耗蜂窝流量。体验版不上传实验报告。各项指标见 [Android 使用指南](https://github.com/Lazy-Tag/XPlayer_Android/blob/main/docs/zh-CN/app-user-guide.md)。
