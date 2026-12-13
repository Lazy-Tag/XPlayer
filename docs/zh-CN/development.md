# XPlayer 开发指南

[English](../development.md) · [项目首页](../../README.zh-CN.md)

## 实验环境

在 Ubuntu 或 Debian 上，从仓库根目录运行 `./install.sh`。XPlayer 支持 Python 3.10 至 3.12。我们在 Ubuntu 22.04 和 Python 3.10 上测试了安装流程。

安装脚本拉取子模块，将 [Python 依赖](../../requirements.txt)安装到 `.venv/`，在 `build/` 下编译播放器和服务端，运行架构测试，并下载[默认视频 Big Buck Bunny](video-resources.md)。

| 用途 | 命令 |
| --- | --- |
| 搭建完整实验环境 | `./install.sh` |
| 只用归档数据绘图，跳过视频下载 | `./install.sh --skip-media` |
| 使用系统中已安装的依赖 | `./install.sh --skip-apt` |

运行[播放实验](experiments.md)时，请以普通用户身份运行，并确保 `sudo -n` 可以免密执行。网络仿真器需要 Linux 网络命名空间和 `/dev/net/tun`。安装脚本会安装 `tini`，用于回收实验 PID 命名空间中退出的子进程。

## 验证

修改代码后，按改动范围选择验证命令。

| 命令 | 用途 |
| --- | --- |
| `./script/tests/validate.sh build` | 编译两个版本的播放器和服务端 |
| `./script/tests/validate.sh test` | 编译项目，检查程序能否执行以及缺少依赖时的报错信息 |
| `./script/tests/validate.sh protocol` | 编译并运行 XQUIC 的 CUnit 测试 |

日志位于 `build/artifacts/`。

## 更新子模块

切换版本后，执行以下命令让子模块与 XPlayer 记录的版本一致。

```bash
git submodule sync --recursive
git submodule update --init --recursive
```

更新依赖时，先在依赖仓库发布对应提交，再更新 XPlayer 中的引用。更新轨迹集时，先与[论文实验](reproduction.md)使用的轨迹对比。
