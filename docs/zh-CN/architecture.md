# XPlayer 架构

[English](../architecture.md) · [文档目录](README.md)

根目录的 CMake 工程构建播放器和实验服务端。播放器链接定制版 XQUIC。XQUIC 自身不包含或构建播放器源码。

| 位置 | 职责 |
| --- | --- |
| `src/` | 播放、ABR、预加载、带宽分配、视频解析和下载 |
| `script/` | 实验、绘图、训练、工具和验证 |
| `script/experiments/config.py` | 相对于当前仓库的构建、媒体和数据集路径 |
| `third_party/xquic/` | 固定版本的定制 QUIC/HTTP/3 库、服务端及测试 |
| `third_party/short-video_streaming_trace_set/` | 固定版本的轨迹仓库 |
| `third_party/xquic/third_party/boringssl/` | 由 XQUIC 管理并锁定版本的 BoringSSL 子模块 |
| `third_party/mpshell/` | 固定版本的 XPlayer 网络仿真器，保留上游历史 |
| `docs/` | XPlayer 文档 |

`script/run_test.py` 是实验入口。`experiments/` 负责编排与结果写入，`tests/` 包含网络仿真启动脚本、构建验证及架构检查，`gamora_training/` 负责训练和在线推理，`plot/` 负责绘图。

仓库根目录下的 `video_resources/` 存放媒体，`models/gamora/` 存放模型，`result/` 存放实验结果。每次实验使用独立的临时工作目录，详见[实验指南](experiments.md)。

## 构建边界

XQUIC 提供 `xquic-static` 和 `xquic-static-debug` 库。顶层构建把 XQUIC 的编译设置传递给播放器，使功能和数据结构保持兼容，同时保留播放器各自的发布和调试选项。

下载器使用部分 HTTP/3 私有头文件，主程序使用 XQUIC 的平台适配层。构建时显式指定 XQUIC 源码的头文件搜索路径。目录调整不涉及将这些接口替换为新 API。

顶层 CMake 通过 `add_subdirectory(src player)` 将源文件布局与可执行文件路径解耦。播放器仍位于 `build/player/player` 和 `build/player/player_debug`，实验服务端位于 `build/demo/demo_server`。关闭 XQUIC 自带的测试选项后仍可构建这些目标。

## 实验输入

数据集子模块固定在提交 `05eb80d2fcf4a0600c3a21bafd025f2f0bcd0c11`。其 `trace_set` 目录的 Git 树对象为 `8b73f9abf5c70718a58b43afab1d7e69e4302672`，与原来随项目提供的 367 个文件完全一致。后续提交改动了 33 条蜂窝上行轨迹，项目不会自动切换到这些版本。

模型和本地视频资源的内容保持不变。实验输出、视频、TLS 密钥、运行环境和构建产物不纳入 Git。

## 初始版本的验证结果

XQUIC 协议测试需要单独启用。初始版本的协议层 CUnit 测试套件在 `xqc_test_conn_early_data_reject` 处崩溃。
