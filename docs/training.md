# Gamora Baseline

`script/rl/` 包含 `-Q gamora` 预加载 baseline 使用的离线训练脚本，以及在线
Unix socket policy server。模型统一存放在 `script/rl/models/gamora/`，
其中 `policy.pt` 是默认 checkpoint，`policy_v2.pt` 保留原有版本。

以下训练和实验命令在 `script/` 下执行；回归测试命令在仓库根目录执行。

在本地训练数据集上训练：

```bash
python3 rl/train_gamora.py \
  --dataset video_resources/bbb/training \
  --output rl/models/gamora/policy.pt
```

训练和测试统一使用仓库中的固定 89 组 `../third_party/short-video_streaming_trace_set/trace_set`，不再区分
trace 版本或 mini 子集。`qoe_test.py` 默认使用
`rl/models/gamora/policy.pt`；显式传入 `--gamora-policy` 时仍以指定模型为准。

默认命令训练一个同时覆盖 `1s, 2s, 3s, 4s, 5s` chunk 的共享模型。训练器从
`bbb_train` 的同级目录自动发现 `bbb_chunk_1s` 到 `bbb_chunk_5s`，从各自
MPD/SIDX 读取真实 byte range 和逐 chunk duration（包括最后的短尾段），并在
每批 episode 中尽量均匀地覆盖五种 nominal duration。
固定 validation 也使用相同的均衡 duration 集，因此 best checkpoint 由五种
chunk size 的总体 return 决定。`duration_s / 10` 是 global policy state 的第
二项，训练和线上 xplayer 使用同一个特征编码。

可以显式指定数据集，或恢复只使用原始 MPD 的旧训练方式：

```bash
python3 rl/train_gamora.py \
  --dataset bbb_train \
  --chunk-datasets bbb_chunk_1s bbb_chunk_2s bbb_chunk_3s \
                   bbb_chunk_4s bbb_chunk_5s

python3 rl/train_gamora.py \
  --dataset bbb_train \
  --chunk-durations native
```

训练默认在完成 `--episodes` 个 rollout episode 后停止。每个 episode 默认
运行完整的 10 个视频 session；只有显式设置 `--horizon N` 且 `N > 0` 时，
才会按最多 N 次决策截断。CPU rollout 默认并行运行，`--workers` 默认是 `16`；
如果需要串行采样，可以设置
`--workers 1`。如果环境中有 `tqdm`，默认会显示进度条；如果希望只输出
普通日志，可以加 `--no-progress`。

每个 batch 默认会把详细训练诊断写到 `<output>.metrics.csv`，也可以通过
`--metrics-csv` 指定输出路径。周期性日志会打印 episode return、QoE
组成项、卡顿、TTFF、浪费，以及动作是在选择当前视频还是未来视频。这些项
可以用来判断运行时卡顿高是不是因为 policy 过早把资源放到了未来视频。

训练日志中的 `qoe`、`avg_bitrate`、`rebuffer`、`ttff` 和 `smooth` 先按每个
视频单独统计，再对 `XPLAYER_PLAY_VIDEO_COUNT` 个视频取平均。`waste_rate` 与
xplayer 最终汇总口径一致，按前 10 个视频实际消费和实际接收的字节计算：

```text
waste_rate = 1 - sum(consume_bits) / sum(recv_bits)
```

论文 Eq. (8) 将 QoE 与绝对 wastage 线性组合，但没有给出可直接复用的单位换算。
直接把整局浪费量减到 QoE 上会使 reward 随视频长度和 chunk 数增长，并在当前数据
集上压倒 QoE。训练器保留 Eq. (8) 的 QoE 结构，同时使用下面的无量纲目标：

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

权重仍使用当前环境的参数，不强制改成论文中的实验取值：rebuffer 和 startup
默认使用 MPD 最高码率（BBB 约为 `4.3`）；浪费率权重默认是 `1.0`，也可以通过
`--reward-waste-weight` 覆盖。`sum(q(Q_i))` 按实际播放的 chunk 比例累计 bitrate
utility。浪费率只在视频切走时结算，因此取消请求前已经收到但没有播放的数据会
计为浪费，当前 buffer 中以后仍可能播放的数据不会被提前误判。完整 10 个视频
session 结束时，`closed_waste_rate` 严格等于上面的 xplayer 总浪费率。论文
Eq. (8) 不含码率切换项，所以 `smooth` 仍在 xplayer `qoe` 中显示，但不参与
训练目标。

CSV 中的 `reward_qoe` 是未归一化的 Eq. (8) QoE，`reward_normalized_qoe`、
`reward_waste_rate` 和 `waste_penalty` 是实际训练目标分项，`waste` 是已经结算
的绝对浪费量（Mbit）。`reward_score` 和 `episode_return` 是训练 reward；
`qoe`、`waste_rate`、`consume_mbit` 和 `recv_mbit` 保留用于与 xplayer 结果
对照。

每次 PPO update 后，训练器都用固定 validation 场景评估更新后的策略。
`--output` 保留 mean validation `episode_return` 最高的模型，而不是用随机训练
rollout 选择 best。validation 使用固定的单路径 trace、trace 起点和滑动时间，
并与线上 policy 一样执行确定性 argmax，不混入 expert。正常完成、
early-stop 和按 `Ctrl+C` 中断都会保留已有最佳模型；metadata 同时记录总训练
进度、`selected_batch`、training return 和 validation return。只有在首轮
validation 完成前退出时，才回退保存当前模型。

默认训练参数在适用处对齐 Gamora Table 1：

- actor learning rate: `1e-4`
- critic learning rate: `1e-3`
- PPO clip: `0.2`
- PPO update steps: `20`
- PPO target KL: `0.03`
- gradient norm limit: `0.5`
- GAE: `0.95`
- AIL/imitation weight: `0.5`
- discount: `0.99`
- workers: `16`
- fixed validation episodes: `32`
- fixed validation seed: `1000000007`
- expert policy proportion beta: `0.5`
- expert policy: Dashlet
- reward objective: normalized Gamora Eq. (8) QoE minus aggregate byte waste rate
- reward waste weight: `1.0` (dimensionless)
- downloadable videos: `12`

卡顿和 TTFF/startup delay 惩罚默认使用训练 MPD 中的最大码率，单位是 Mbps。
例如当前 BBB 训练集约为 `4.3`。码率切换惩罚仍以 `1.0` 计算 xplayer 诊断
QoE，与 `SMOOTH_PEN` 保持一致，但不进入 Gamora Eq. (8) reward。

训练器使用联合动作空间 `(video, chunk, bitrate)`，不包含 idle 动作。
默认绝对下载视频数为 12，与 `qoe_test.py` 的 `-B 12` 一致：训练期间只会请求
`V0` 到 `V11`，不会随着当前视频位置向后滑动；播放、QoE、浪费率和训练 reward
仍只统计 `V0` 到 `V9`。当 12 个视频均无剩余可下载 chunk 时，模拟器继续完成前
10 个视频的播放统计，不会提前截断 episode。policy 输入包含
paper 中的主要可观测状态类别：预测带宽、RTT latency、packet loss、当前/总
buffer、候选队列大小、AoI/priority、chunk duration、chunk byte size、估计
下载时间、播放概率以及
上一个 chunk quality。当前线上没有 packet loss 估计，训练和在线请求都会把该
字段置为 `0.0`。模拟器从 MPD/sidx 解析 chunk 大小，下载仍按网络 trace 带宽
和 RTT 产生到达事件；只有请求的全部 bits 到达后，整个 chunk 才一次性加入播放
器缓存，并据此统计 rebuffer/TTFF。用户切走当前视频时会取消尚未完成的请求；
部分内容不进入播放缓存，但所有已经到达的 bits 都会计入 `recv_bits` 和浪费率。

新训练出的 checkpoint 使用 `joint_cnn_fc_v3` 网络结构。网络为每个
`(candidate, representation)` 构造独立特征，其中包含该 representation 的真实
MPD byte-range 大小和预计下载时间，再输出 `N * R` 个联合 logits。critic 仍使用
全局状态。`joint_cnn_fc_v2` 会兼容读取 joint 权重但忽略其 idle head；`cnn_fc_v1`
和没有 `arch` 字段的旧 MLP checkpoint 也保留加载路径。要使用完整的新训练语义，
应重新运行训练脚本生成 `joint_cnn_fc_v3` checkpoint。

在线决策会经过一个 Gamora-style buffer-aware adjustment：PPO/expert 先给出
原始 `(video, chunk, bitrate)`，然后根据当前视频剩余 buffer、候选视频 buffer、
播放概率、预计开始播放时间和估计下载时间修正最终请求。训练 simulator 也使用
同一套 adjustment，避免离线训练和 xplayer 在线执行语义不一致。当前和未来视频
统一受最小播放概率和 buffer budget 限制；如果所有候选都不满足限制，仍保留策略
原始请求，不额外建模 idle。首个 `V0C0` 与 xplayer 一样固定使用最低码率。
`adjust_decision` 是多对一投影，无法从最终动作的单点 logprob 得到正确行为概率；
因此被投影的样本仍参与 critic 和 imitation loss，但不参与 PPO importance ratio。
未投影的 PPO 动作继续使用执行动作的联合 logprob。

训练 expert 使用 Dashlet，而不是按带宽直接选择最高安全码率。训练 simulator
按照 `src/preload/xqc_video_dashlet.c` 和 Dashlet 论文中的 expected-rebuffer
定义，在 5 个 chunk 时长的 lookahead 内构造候选播放起点分布，筛选超过
`1/mu` 等价阈值的 chunk，并在每个 greedy slot 选择延后一个 slot 时 expected
rebuffer 增量最大的候选。播放起点分布由训练 swipe samples 做经验积分；候选
构造保留同一视频的 reachability closure。

码率部分与当前 xplayer 的 `xqc_abr_dashlet_mpc.c` 一致：按上述 buffer sequence
取最多 5 个请求，使用非 robust 调和平均带宽，枚举 representation 序列，并最大化
`sum_bitrate - max_bitrate * (stall + startup_stall) - smoothness`。完整 chunk
下载结束后才增加可播放 buffer，chunk 0 的 TTFF 使用 first-frame bits；MPC 中
chunk 大小按 `bitrate * duration` 估计。Gamora 在线动作空间只暴露每个视频的
下一个 pending chunk，因此训练 expert 将 Dashlet 队首投影到可执行候选，但
码率 MPC 仍使用完整 Dashlet buffer sequence 作为 lookahead，不改变 Gamora
动作空间。若候选集为空，当前 xplayer Dashlet selector 会返回
无请求；Gamora 没有 idle 请求动作，因此 expert 选择 horizon 内最紧急候选，
并继续使用 MPC 选择码率，以保持训练动作合法且不注入固定最低码率标签。

带宽样本从 Mahimahi 风格的 packet timestamp trace 中计算：训练器将
Wi-Fi/cellular 下行 trace 按 1s 时间桶转换成 Mbps 序列。每个 episode 从全部
Wi-Fi 和 cellular trace 中随机抽取一条，并随机选择 trace 起点；可用带宽只取
该路径当前带宽，不再叠加另一条路径。对应 `.rtt` 文件按相同时间桶读取，policy
状态中的 latency 直接使用所选路径 RTT。传输数据在该路径 RTT 后交给播放器。
初始估计为 `0.01 Mbps`；每个 request 结束后，simulator 根据实际到达 bits 和
完整请求时间产生样本，并维护最近 5 个样本的调和平均值。

训练 rollout 每个 batch 都重新随机抽取单路径 trace、trace 起点和滑动时间，
以维持场景覆盖。best 选择使用独立的固定 validation 集：默认每次评估
`--validation-episodes 32` 个 episode，场景由 `--validation-seed 1000000007`
固定。validation 使用 PPO 更新后的模型、确定性 argmax 和 `adjust_decision`，
不使用 Dashlet expert。

不同带宽 trace 完成的动作数可能不同。训练器给每条动作设置
`episode_weight = 1 / episode_action_count`，优势归一化、actor、critic 和 imitation
loss 都使用该权重，避免高速 trace 因样本更多而主导梯度。discount 按 transition
实际耗时相对 chunk duration 缩放。每个优化器参数组使用 `0.5` 的梯度范数上限；
每轮 PPO update 最多执行 20 个 epoch，如果未投影 PPO 样本上的近似 KL 超过
`0.03`，则提前结束当前 update，避免单个 batch 把 policy 推得过远。两项都可用
`--max-grad-norm` 和 `--target-kl` 调整，设为 `0` 可关闭。

从仓库根目录运行局部回归测试：

```bash
python3 -m unittest discover -s script/tests -t script -p test_gamora_training.py
```

为了提升 CPU 训练吞吐，可以同时增加 `--batch-episodes` 和 `--workers`。如果
batch 太小，worker 会吃不满。`--torch-threads` 控制主进程 PPO update 的
PyTorch CPU 线程数，rollout worker 仍保持单线程，避免 worker 阶段过度抢核。
例如：

```bash
python3 rl/train_gamora.py \
  --dataset bbb_train \
  --output rl/models/gamora/policy.pt \
  --episodes 50000 \
  --workers 24 \
  --batch-episodes 96 \
  --torch-threads 8 \
  --update-minibatch 256
```

训练日志中的 `rollout=...s`、`update=...s` 和 `validation=...s` 分别表示训练
采样、PPO 更新和固定 validation 的耗时。

收敛判断不使用原始 PPO loss。PPO loss 可能很大且不单调，因此更合理的停止
依据是固定 validation 的 mean episode return 是否继续提升。可以加
`--early-stop` 启用自动停止：

```bash
python3 rl/train_gamora.py \
  --dataset bbb_train \
  --output rl/models/gamora/policy.pt \
  --episodes 50000 \
  --workers 24 \
  --batch-episodes 96 \
  --update-minibatch 256 \
  --early-stop
```

默认 early-stop 规则是：至少训练 `--early-stop-min-batches 60` 个 batch 后，
比较最近 `--early-stop-window 20` 个 batch 和再之前 20 个 batch 的 mean
validation return。如果连续 `--early-stop-patience 3` 个窗口的提升都同时低于
`--early-stop-min-delta 0.01` 和 `--early-stop-rel-delta 0.001`，则认为训练
已经收敛并停止。

通过正常 QoE 测试脚本运行实验：

```bash
./qoe_test.py bbb -m 6 --preload gamora
```

当选择 `GA-*` mode 时，`qoe_test.py` 会自动启动
`rl/gamora_policy_server.py`。如果 `rl/models/gamora/policy.pt` 不存在，server 会
使用内置 expert policy，使流程仍然可运行；正式训练结果应使用保存好的 PPO
checkpoint。
