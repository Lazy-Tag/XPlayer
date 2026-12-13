# XPlayer 架构

[English](../architecture.md) · [项目首页](../../README.zh-CN.md)

XPlayer 通过 HTTP/3 下载视频分片，同时用播放时钟模拟用户观看视频的过程。用户滑动切换视频时，播放器更新下载队列，并为正在下载的视频流重新分配带宽。

## 从播放到传输

| 环节 | 处理过程 | 源码 |
| --- | --- | --- |
| 跟踪播放状态 | 更新每个视频的缓冲区，估计用户还会观看多久。 | [播放控制](../../src/xplayer/) · [视频状态](../../src/video/) |
| 选择分片 | 决定接下来请求哪些分片，并为每个分片选择码率。 | [预加载](../../src/preload/) · [码率自适应](../../src/abr/) |
| 分配带宽 | Amphi 的多流调度器为每条活跃视频流分配带宽。 | [带宽分配](../../src/allocation/) |
| 传输数据 | 客户端请求分片，通过 ACK 反馈带宽份额。服务端在多条路径上调度数据包。 | [下载器](../../src/network/) · [XQUIC](../../third_party/xquic/) |

## 实验流程

[run_test.py](../../script/run_test.py) 启动播放器和服务端，[mpshell](../../third_party/mpshell/) 回放[网络轨迹](../../third_party/short-video_streaming_trace_set/)。[实验脚本](../../script/experiments/)将播放和传输指标写入 `result/`。[绘图脚本](../../script/plot/)可以读取新结果或[论文归档数据](../../data/nsdi27/)。

## 编译输出

播放器链接 XQUIC 库。[编译完成](development.md#验证)后，两个版本的播放器位于 `build/player/player` 和 `build/player/player_debug`，服务端位于 `build/demo/demo_server`。
