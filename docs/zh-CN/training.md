# Gamora 基线

[English](../training.md) · [文档目录](README.md)

`script/rl/` 包含 `-Q gamora` 预加载基线的离线训练脚本，以及通过 Unix 套接字通信的在线策略服务。模型保存在 `script/rl/models/gamora/`，其中 `policy.pt` 是默认检查点，`policy_v2.pt` 保留早期版本。

训练和实验命令均从 `script/` 目录执行，回归测试从仓库根目录执行。

## 准备数据并开始训练

使用本地训练集训练模型。

```bash
python3 rl/train_gamora.py \
  --dataset video_resources/bbb/training \
  --output rl/models/gamora/policy.pt
```

训练和测试共用 `../third_party/short-video_streaming_trace_set/trace_set` 中固定的 89 组轨迹，不另设训练专用版本或缩小的子集。`qoe_test.py` 默认读取 `rl/models/gamora/policy.pt`，可用 `--gamora-policy` 指定其他模型。

默认命令为 1、2、3、4、5 秒分片训练一个共享模型。训练器在训练目录的同级目录下查找 `chunks/1s` 至 `chunks/5s`，也兼容原有的 `bbb_train` 和 `bbb_chunk_<N>s` 布局。训练器从每个 MPD/SIDX 读取实际字节范围和分片时长，包括可能较短的最后一个分片，并尽量让每批采样均匀覆盖五种标称时长。固定验证集使用同样的均衡分布，按五种分片时长的综合回报选择最优检查点。策略全局状态的第二个特征为 `duration_s / 10`，离线训练与在线 XPlayer 使用同一编码。

下面两条命令分别演示如何显式指定数据集，以及如何仅使用原始 MPD 的分片时长。

```bash
python3 rl/train_gamora.py \
  --dataset video_resources/bbb/training \
  --chunk-datasets video_resources/bbb/chunks/{1,2,3,4,5}s

python3 rl/train_gamora.py \
  --dataset video_resources/bbb/training \
  --chunk-durations native
```

训练默认在采集完 `--episodes` 个回合后结束。每个回合包含连续观看 10 个视频的完整会话。只有显式指定 `--horizon N` 且 `N > 0` 时，每回合才会限制为最多 N 次决策。CPU 默认通过 `--workers 16` 并行采样，`--workers 1` 改为串行。安装 `tqdm` 后显示进度条，也可用 `--no-progress` 改为普通日志。

每批的详细诊断信息默认写入 `<output>.metrics.csv`，可用 `--metrics-csv` 更改路径。周期日志记录回合回报、各项 QoE 指标、卡顿、首帧时延（TTFF）、浪费量以及动作选择了当前视频还是后续视频。若实际播放频繁卡顿，可据此判断策略是否过早将带宽分配给后续视频。

## 指标与奖励

训练日志的 `qoe`、`avg_bitrate`、`rebuffer`、`ttff` 和 `smooth` 先按视频计算，再对 `XPLAYER_PLAY_VIDEO_COUNT` 个视频取平均。`waste_rate` 沿用 XPlayer 的最终汇总方式，使用前 10 个视频实际消费和接收的数据量。

```text
waste_rate = 1 - sum(consume_bits) / sum(recv_bits)
```

Gamora 论文的公式（8）将 QoE 与绝对浪费量线性组合，但没有给出可直接复用的单位换算方式。直接从 QoE 减去整个会话的浪费量，会让奖励随视频长度和分片数变化。在当前数据集上，浪费项会主导奖励。训练器保留公式（8）的 QoE 结构，改用下列无量纲目标。

```text
raw_qoe =
    sum(q(Q_i))
    - reward_rebuf_weight * sum(rebuffer_i)
    - reward_startup_weight * sum(startup_i)

normalized_qoe = raw_qoe / (10 * max_mpd_bitrate_mbps)

closed_waste_rate =
    max(sum_closed(recv_bits_i) - sum_closed(consume_bits_i), 0)
    / sum_closed(recv_bits_i)

objective = normalized_qoe - reward_waste_weight * closed_waste_rate
step_reward = objective_after - objective_before
```

权重沿用当前环境的配置。卡顿和启动时延的默认权重为 MPD 中的最高码率，单位为 Mbps，当前 BBB 约为 `4.3`。浪费率的默认权重为 `1.0`，可用 `--reward-waste-weight` 修改。

`sum(q(Q_i))` 按各分片实际播放的比例累加码率效用。用户离开视频时才结算浪费。取消下载前已收到但未播放的数据计入浪费，仍有机会播放的缓冲数据暂不计入。完整播放 10 个视频后，`closed_waste_rate` 等于前述 XPlayer 汇总浪费率。公式（8）没有码率切换项，因此 `smooth` 计入 XPlayer 报告的 `qoe`，不计入训练目标。

| CSV 字段 | 含义 |
| --- | --- |
| `reward_qoe` | 公式（8）中未归一化的 QoE |
| `reward_normalized_qoe`、`reward_waste_rate`、`waste_penalty` | 训练目标的组成项 |
| `waste` | 已结算的绝对浪费量，单位为 Mbit |
| `reward_score`、`episode_return` | 训练奖励与回合回报 |
| `qoe`、`waste_rate`、`consume_mbit`、`recv_mbit` | 与 XPlayer 实验结果对照的指标 |

## 验证与检查点

每次 PPO 更新后，训练器在固定场景上验证更新后的策略。`--output` 保留平均验证 `episode_return` 最高的模型。训练时随机采样的回报不参与最优模型选择。验证使用固定的单路径轨迹、轨迹偏移和滑动时刻，像在线策略一样确定性地取 argmax，不混入专家策略。

正常结束、提前停止或按 `Ctrl+C` 都会保留当前最优模型。元数据还会记录总训练进度、`selected_batch`、训练回报和验证回报。只有在第一次验证完成前退出时，才保存当前模型作为备用。

### 默认参数

适用的参数沿用 Gamora 论文表 1 的设置。

| 参数 | 默认值 |
| --- | --- |
| Actor 学习率 | `1e-4` |
| Critic 学习率 | `1e-3` |
| PPO 裁剪系数 | `0.2` |
| PPO 更新轮数 | `20` |
| PPO 目标 KL | `0.03` |
| 梯度范数上限 | `0.5` |
| GAE 系数 | `0.95` |
| AIL 模仿权重 | `0.5` |
| 折扣因子 | `0.99` |
| 并行采样进程数 | `16` |
| 固定验证回合数 | `32` |
| 固定验证种子 | `1000000007` |
| 专家策略比例 beta | `0.5` |
| 专家策略 | Dashlet |
| 奖励目标 | 归一化的 Gamora 公式（8）QoE 减去加权的总体字节浪费率 |
| 浪费率权重 | `1.0`，无量纲 |
| 可下载视频数 | `12` |

卡顿和首帧时延的惩罚系数默认为训练 MPD 的最高码率，当前 BBB 约为 `4.3` Mbps。计算 XPlayer 诊断用 QoE 时，码率切换惩罚与 `SMOOTH_PEN` 一致，保持为 `1.0`。Gamora 公式（8）的奖励不含这一项。

## 动作、状态与播放仿真

训练器联合选择 `(video, chunk, bitrate)`，没有空闲动作。默认有 12 个可下载视频，与 `qoe_test.py` 传给播放器的 `-B 12` 一致。训练只请求 `V0` 至 `V11`，范围不随当前视频前移。播放、QoE、浪费率和训练奖励只统计 `V0` 至 `V9`。即使 12 个视频全部下载完成，仿真器也会继续计算前 10 个视频的播放过程，直到回合结束。

策略的可观测输入包括预测带宽、RTT、丢包、当前和总缓冲量、候选队列大小、信息年龄（AoI）与优先级、分片时长、分片字节数、预计下载时间、播放概率和上一分片的质量。在线环境暂时没有丢包估计，因此训练和在线请求都将该特征设为 `0.0`。

仿真器从 MPD/SIDX 解析分片大小，按网络轨迹中的带宽与 RTT 确定数据到达事件。分片收齐后一次性进入播放缓冲区，仿真器据此计算卡顿与 TTFF。用户离开视频时取消未完成的请求。部分下载的分片不进入缓冲区，但已经收到的数据仍计入 `recv_bits` 和浪费量。

### 模型兼容性

新检查点使用 `joint_cnn_fc_v3` 架构。网络为每个候选分片与码率表示的组合 `(candidate, representation)` 单独构造特征，包括 MPD 指示的实际字节范围大小和预计下载时间，并输出 `N * R` 个联合 logits。Critic 继续使用全局状态。

加载 `joint_cnn_fc_v2` 时保留联合动作权重，忽略空闲动作头。仍可加载 `cnn_fc_v1` 和没有 `arch` 字段的旧版 MLP 检查点。重新训练可得到完整采用新版训练逻辑的 `joint_cnn_fc_v3` 检查点。

### 在线决策调整

PPO 或专家先给出 `(video, chunk, bitrate)` 原始动作。Gamora 再根据当前视频剩余缓冲量、候选视频缓冲量、播放概率、预计开始播放时间和预计下载时间调整最终请求。离线训练仿真器执行相同调整，使训练与在线 XPlayer 保持一致。

当前和后续视频都受最低播放概率与缓冲预算约束。若没有候选满足条件，保留策略原请求，不引入空闲动作。与 XPlayer 一致，首次请求 `V0C0` 固定采用最低码率。

`adjust_decision` 是多对一映射，单凭最终动作的对数概率无法还原正确的行为策略概率。经过投影的样本仍参与 Critic 损失和模仿损失计算，但不进入 PPO 重要性采样比率。未投影的 PPO 动作使用实际执行动作的联合对数概率。

## Dashlet 专家策略

训练专家使用 Dashlet。仿真器参考 `src/preload/xqc_video_dashlet.c` 和 Dashlet 论文中期望卡顿的定义，在五个分片时长的前瞻窗口内构造候选分片的播放开始时间分布，按等价于 `1/mu` 的阈值筛选分片。每个贪心调度时隙都选择延迟一个时隙后期望卡顿增幅最大的候选。播放开始时间分布通过对训练滑动样本做经验积分得到，构造候选集时保持同一视频内分片的可达性闭包。

码率选择遵循 `xqc_abr_dashlet_mpc.c`。从缓冲序列中取最多五个请求，用未做额外鲁棒性修正的带宽调和平均值，枚举码率序列并最大化 `sum_bitrate - max_bitrate * (stall + startup_stall) - smoothness`。完整分片下载完成后才增加可播放缓冲。分片 0 的 TTFF 按首帧比特数计算，MPC 用 `bitrate * duration` 估计分片大小。

Gamora 在线动作空间对每个视频只开放下一个待下载分片。训练专家将 Dashlet 队首映射到可执行候选，码率 MPC 仍使用完整的 Dashlet 缓冲序列做前瞻。这样可以保持 Gamora 动作空间不变。没有可选分片时，XPlayer 的 Dashlet 选择器会返回空请求。Gamora 没有空闲动作，因此专家选取窗口内最紧急的候选，继续由 MPC 选择码率，使训练动作有效且无需强行标为最低码率。

## 轨迹采样和 PPO 更新

训练器以 1 秒为窗口，将 Mahimahi 格式的 Wi-Fi 和蜂窝下行数据包时间戳转成 Mbps 序列。每回合随机选一条 Wi-Fi 或蜂窝轨迹及其偏移量，只使用这条路径的带宽。对应的 `.rtt` 文件按相同窗口读取，时延特征直接采用该路径的 RTT。数据经过该路径的 RTT 后送达播放器。

初始带宽估计为 `0.01 Mbps`。每次请求完成后，用实际接收的比特数和整个请求耗时产生带宽样本，保留最近五次样本的调和平均值。

每个训练批次重新采样单路径轨迹、偏移和滑动时刻。独立验证集通过 `--validation-episodes 32` 和 `--validation-seed 1000000007` 固定场景。验证使用 PPO 更新后的模型、确定性 argmax 和 `adjust_decision`，不调用 Dashlet 专家。

不同带宽轨迹下完成的动作数不同。训练器对每个动作赋予 `episode_weight = 1 / episode_action_count` 的权重。优势归一化以及 Actor、Critic 和模仿损失都使用该权重，避免高速轨迹仅因样本更多而主导梯度。折扣因子按实际状态转移耗时与分片时长的比值缩放。

每个优化器参数组的梯度范数上限为 `0.5`。每批 PPO 最多更新 20 轮，未投影样本的近似 KL 超过 `0.03` 时提前结束该批更新，以限制单批策略变化。可通过 `--max-grad-norm` 和 `--target-kl` 调整这两项限制，任一参数设为 `0` 即关闭对应限制。

## 回归测试与训练性能

在仓库根目录运行专项回归测试。

```bash
python3 -m unittest discover -s script/tests -t script -p test_gamora_training.py
```

在 `script/` 目录下，可以同时增加 `--batch-episodes` 和 `--workers` 提高 CPU 训练吞吐量。批次过小可能无法充分利用并行进程。`--torch-threads` 控制主进程执行 PPO 更新时使用的 PyTorch CPU 线程数，各采样进程保持单线程，以免线程总数过多。

```bash
python3 rl/train_gamora.py \
  --dataset video_resources/bbb/training \
  --output rl/models/gamora/policy.pt \
  --episodes 50000 \
  --workers 24 \
  --batch-episodes 96 \
  --torch-threads 8 \
  --update-minibatch 256
```

日志中的 `rollout=...s`、`update=...s` 和 `validation=...s` 分别表示采样、PPO 更新和固定验证的耗时。

## 提前停止

原始 PPO 损失可能很大且不单调。提前停止根据固定验证集的平均回合回报是否持续改善来判断收敛。用 `--early-stop` 启用。

```bash
python3 rl/train_gamora.py \
  --dataset video_resources/bbb/training \
  --output rl/models/gamora/policy.pt \
  --episodes 50000 \
  --workers 24 \
  --batch-episodes 96 \
  --update-minibatch 256 \
  --early-stop
```

默认至少运行 `--early-stop-min-batches 60` 批后开始检查。比较最近 `--early-stop-window 20` 批与此前 20 批的平均验证回报。若连续 `--early-stop-patience 3` 个窗口中，绝对改善和相对改善都低于各自阈值 `--early-stop-min-delta 0.01` 和 `--early-stop-rel-delta 0.001`，则停止训练。

## 在线实验

通过常规 QoE 脚本运行实验。

```bash
./qoe_test.py -m 6 --preload gamora
```

选择 Gamora 模式时，`qoe_test.py` 自动启动 `rl/gamora_policy_server.py`。若 `rl/models/gamora/policy.pt` 缺失，服务会回退到内置专家策略。报告已训练策略的实验结果时，请使用保存的 PPO 检查点。
