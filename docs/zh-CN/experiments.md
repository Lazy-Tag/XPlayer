# 实验脚本

[English](../experiments.md) · [文档目录](README.md)

完成[环境搭建](development.md#实验环境)后，在 XPlayer 根目录执行以下命令。启动器使用 `.venv/bin/python` 和 `build/mpshell/mpshell`。

## 运行对比实验

```bash
./script/run_test.py --only-group 1
./script/run_test.py -m 5 --only-group 1
```

第一条命令只在第一组轨迹上运行 Amphi。第二条命令加入 Dashlet-XLINK、DeLoad-XLINK 和 Gamora-XLINK。默认串行运行，添加 `--jobs 2` 可同时执行两个用例。按 Ctrl+C 停止实验，已完成的记录会留在结果表中。

## 结果与临时文件

- 每次实验默认创建 `result/stats_<时间戳>/`。使用 `--out-dir` 指定其他目录时，相对路径以执行命令的目录为准。
- 结果目录包含 `qoe.csv`、`waste_rate.csv`、`transport.csv`、`others.csv`。已完成用例的客户端日志位于 `run_logs/`。
- 客户端和服务端将传输日志、TLS 会话状态和仿真器临时文件写入独立的 `build/qoe-*/` 工作目录。并行用例分别使用不同的子目录。正常退出或处理完 Ctrl+C 后清理临时目录。失败用例的诊断信息可能保留在结果目录中。
- 如需保存每个已完成用例的 `clog.log`、`slog.log` 和 `skeys.log`，请添加 `--archive-transport-logs`。这些文件会归档至 `transport_logs/`。`skeys.log` 可能含有 TLS 会话密钥，请勿公开。

## 绘图与批量实验

使用 `data/nsdi27/` 中的 70 张 CSV 和 `sensitivity_analyze/owd_measurement/run_logs/` 中的 89 份原始日志运行 22 项绘图任务。日志中的个人路径前缀已替换为相对路径，逐包时间戳保留原值。CPU 和内存图直接读取 `resource_usage/others.csv`。用户交互图使用标记为 `user_ops=1` 的实验。

```bash
.venv/bin/python -B script/plot/render_all_figures.py --list
.venv/bin/python -B script/plot/render_all_figures.py --result-root data/nsdi27
.venv/bin/python -B script/experiments/overall.py --help
```

批量绘图脚本会替换 `result/fig_evaluation/` 中已有的图。使用 `--only` 可以限定任务。批量实验默认写入 `result/overall_tests_<数据集名>/`，也可以用 `--out-root` 指定目录。

## 目录分工

| 路径 | 用途 |
| --- | --- |
| `script/experiments/` | 路径配置、轨迹选择、进程管理和结果写入 |
| `script/tests/` | 网络仿真启动脚本、构建验证和架构检查 |
| `script/plot/` | 绘图任务与共享绘图代码 |
| `script/gamora_training/` | [Gamora 训练](training.md)和在线推理 |
| `data/nsdi27/` | NSDI 2027 实验归档，包含 CSV 和 OWD 日志 |
| `video_resources/` | [本地视频资源](video-resources.md) |
| `models/gamora/` | 策略模型 |
