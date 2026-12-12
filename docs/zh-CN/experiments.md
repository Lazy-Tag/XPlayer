# 实验脚本

[English](../experiments.md) · [文档目录](README.md)

除明确要求从仓库根目录执行的命令外，以下命令均在 `script/` 下运行。`qoe_test.py` 和 `test_overall.py` 保留原有启动方式及 Python 导入方式，具体实现位于 `experiments/`。

## 目录分工

| 目录 | 职责 |
| --- | --- |
| `experiments/` | 编排 QoE 和整体实验，处理配置、输入、进程及结果写入 |
| `network/` | 启动 mpshell 网络命名空间和播放器 |
| `analysis/` | 日志与 CSV 分析、决策回放、清理、传输、监控和轨迹处理 |
| `plot/` | 生成并验证图表，共用样式和字体 |
| `rl/` | 训练 Gamora、启动策略服务，在 `rl/models/` 管理检查点 |
| `tests/` | 实验、绘图和训练回归测试 |
| `video_resources/` | 本地媒体输入 |

`paths.py` 统一管理相对于当前仓库的依赖和构建路径。输出仍写入 `log/`、`tmp/`、`stats_*` 或调用方指定的目录。目录重构保留原有结果、媒体和 Python 环境。模型文件原样迁入 `rl/models/`，训练、服务和回放默认使用同一检查点。旧的 `models/` 输入路径和归档日志路径仍可解析。

## 常用命令

```bash
# 原有实验入口
./qoe_test.py -m 0 --jobs 4
./test_overall.py --help

# 实验包入口
python3 -m experiments.qoe --help
python3 -m experiments.overall --help

# 分析、绘图和训练
python3 analysis/print_group_bandwidth.py --help
python3 plot/render_all_figures.py --help
python3 rl/train_gamora.py --help

# 在仓库根目录运行全部回归测试，包括训练测试
# ./script/validate.sh test
```

使用[项目首页](../../README.zh-CN.md#快速开始)所述的 Python 环境。模型细节见 [Gamora 训练](training.md)，媒体布局见[视频资源](video-resources.md)。也可以从其他工作目录直接运行 `experiments/qoe.py` 和 `experiments/overall.py`，用户传入的相对路径仍按原有规则解析。用 `XPLAYER_BUILD_DIR` 指定其他构建目录中的可执行文件。

仿真器源码放在 `third_party/mpshell`，匿名快照可从项目首页下载。实验通过 `PATH` 调用已安装的 `mpshell`，沿用网络命名空间、TUN 和 sudo 配置。下载后需单独构建并安装可执行文件。

## 路径迁移

| 原路径 | 现位置 |
| --- | --- |
| `test/{config,dataset,runner,parsers,report,traces,cpu_usage}.py` | `experiments/` |
| `test/*.sh` | `network/` |
| `test/test_*.py` 和 `rl/test_gamora_training.py` | `tests/` |
| `tools/generate_cellular_uplinks.py` | `analysis/` |
| `Log-analysis tools/*.py` | `analysis/` |
| `log_picture.py` | `plot/log_picture.py` |
| `kill.sh` 和 `nload.sh` | `analysis/` |
| `models/` | `rl/models/` |

两个顶层实验入口保持不变。新的自动化流程使用现路径。维护命令只在显式调用时运行，其中 `generate_cellular_uplinks.py` 会修改轨迹数据。
