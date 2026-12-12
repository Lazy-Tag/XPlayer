# Gamora Baseline

[简体中文](zh-CN/training.md)

`script/rl/` contains the offline training script for the `-Q gamora` preloading
baseline and the online Unix socket policy server. Models are stored in
`script/rl/models/gamora/`: `policy.pt` is the default checkpoint, and
`policy_v2.pt` retains the earlier version.

Run the training and experiment commands below from `script/`. Run regression
tests from the repository root.

Train on the local training dataset:

```bash
python3 rl/train_gamora.py \
  --dataset video_resources/bbb/training \
  --output rl/models/gamora/policy.pt
```

Training and testing use the fixed 89-case trace set in
`../third_party/short-video_streaming_trace_set/trace_set`, without separate
trace versions or mini subsets. `qoe_test.py` uses
`rl/models/gamora/policy.pt` by default; an explicit `--gamora-policy` argument
selects the specified model.

The default command trains one shared model for `1s, 2s, 3s, 4s, 5s` chunks.
The trainer looks for `chunks/1s` through `chunks/5s` alongside the training
directory. It also supports the older `bbb_train` and `bbb_chunk_<N>s` layout.
It reads actual byte ranges and per-chunk durations from each MPD/SIDX, including a shorter final chunk, and covers the five
nominal durations as evenly as possible in each episode batch. Fixed
validation uses the same balanced duration set, so the best checkpoint is
selected by the aggregate return across all five chunk sizes.
`duration_s / 10` is the second global policy-state feature; training and
online XPlayer use the same encoding.

Specify the datasets explicitly, or use only the original MPD as in the
earlier training setup:

```bash
python3 rl/train_gamora.py \
  --dataset video_resources/bbb/training \
  --chunk-datasets video_resources/bbb/chunks/{1,2,3,4,5}s

python3 rl/train_gamora.py \
  --dataset video_resources/bbb/training \
  --chunk-durations native
```

Training stops after `--episodes` rollout episodes by default. Each episode
covers a complete session of 10 videos. Only an explicit `--horizon N` with
`N > 0` limits an episode to at most N decisions. CPU rollouts run in parallel
by default, with `--workers` set to `16`; use `--workers 1` for serial
sampling. A progress bar is displayed when `tqdm` is available. Add
`--no-progress` to use plain log output.

Each batch writes detailed training diagnostics to `<output>.metrics.csv`
by default; `--metrics-csv` selects another path. Periodic logs report episode
return, QoE components, rebuffering, TTFF, waste, and whether actions select
the current video or a future video. These measurements help determine
whether high runtime rebuffering results from a policy allocating resources
to future videos too early.

The training log metrics `qoe`, `avg_bitrate`, `rebuffer`, `ttff`, and `smooth`
are computed per video and then averaged over `XPLAYER_PLAY_VIDEO_COUNT`
videos. `waste_rate` follows XPlayer's final aggregation, using the bytes
actually consumed and received for the first 10 videos:

```text
waste_rate = 1 - sum(consume_bits) / sum(recv_bits)
```

Equation (8) in the paper combines QoE and absolute wastage linearly, but
does not specify a directly reusable conversion between their units.
Subtracting the entire session's waste from QoE would make the reward scale
with video length and chunk count, overwhelming QoE on the current dataset.
The trainer retains the QoE structure of Eq. (8) and uses the following
dimensionless objective:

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

Weights retain the current environment's settings rather than being forced
to the paper's experimental values. Rebuffering and startup weights default
to the highest MPD bitrate, approximately `4.3` for BBB. The waste-rate weight
defaults to `1.0` and can be overridden with `--reward-waste-weight`.
`sum(q(Q_i))` accumulates bitrate utility in proportion to the fraction of each
chunk actually played. Waste is finalized only when the user leaves a video.
Data received but not played before cancellation counts as waste; buffered
data that may still be played is not classified as waste prematurely.
At the end of a complete 10-video session, `closed_waste_rate` equals the
aggregate XPlayer waste rate above. Equation (8) has no bitrate-switch term,
so `smooth` remains part of XPlayer's reported `qoe` but is excluded from the
training objective.

In the CSV, `reward_qoe` is the unnormalized QoE from Eq. (8).
`reward_normalized_qoe`, `reward_waste_rate`, and `waste_penalty` are the
components of the actual training objective, while `waste` is finalized
absolute waste in Mbit. `reward_score` and `episode_return` report the
training reward. `qoe`, `waste_rate`, `consume_mbit`, and `recv_mbit` remain
available for comparison with XPlayer results.

After every PPO update, the trainer evaluates the updated policy on fixed
validation scenarios. `--output` retains the model with the highest mean
validation `episode_return`; random training rollouts do not determine the
best checkpoint. Validation uses fixed single-path traces, trace offsets,
and swipe times. Like the online policy, it uses deterministic argmax without
mixing in the expert policy. Normal completion, early stopping, and `Ctrl+C`
all preserve the best model obtained so far. Metadata also records total
training progress, `selected_batch`, training return, and validation return.
The current model is saved as a fallback only when training exits before the
first validation completes.

Default training parameters follow Gamora Table 1 where applicable:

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

Rebuffering and TTFF/startup-delay penalties default to the highest bitrate
in the training MPD, expressed in Mbps; the current BBB training set uses
approximately `4.3`. The bitrate-switch penalty remains `1.0` when computing
XPlayer's diagnostic QoE, consistent with `SMOOTH_PEN`, but is excluded from
the Gamora Eq. (8) reward.

The trainer uses a joint `(video, chunk, bitrate)` action space with no idle
action. The default absolute number of downloadable videos is 12, matching
`qoe_test.py` with `-B 12`. Training requests only `V0` through `V11`; this
range does not move as the current video advances. Playback, QoE, waste rate,
and training reward cover only `V0` through `V9`. When all chunks from the
12 videos have been downloaded, the simulator continues accounting for
playback of the first 10 videos instead of ending the episode early.
Policy inputs cover the main observable state categories in the paper:
predicted bandwidth, RTT latency, packet loss, current and total buffer,
candidate-queue size, AoI/priority, chunk duration, chunk byte size, estimated
download time, play probability, and previous chunk quality. Online packet
loss estimation is currently unavailable, so training and online requests
set this feature to `0.0`.

The simulator parses chunk sizes from MPD/SIDX. Network-trace bandwidth and
RTT determine data arrival events. A chunk enters the playback buffer all
at once after every requested bit has arrived; rebuffering and TTFF are
computed from these buffer updates. Leaving the current video cancels its
unfinished requests. Partially received chunks do not enter the playback
buffer, but every bit already received counts toward `recv_bits` and waste.

New checkpoints use the `joint_cnn_fc_v3` architecture. The network builds
separate features for every `(candidate, representation)` pair, including
the representation's actual MPD byte-range size and estimated download time,
and outputs `N * R` joint logits. The critic continues to use global state.
`joint_cnn_fc_v2` loads joint weights for compatibility while ignoring its
idle head. Loading remains supported for `cnn_fc_v1` and older MLP
checkpoints without an `arch` field. Rerun training to produce a
`joint_cnn_fc_v3` checkpoint with the complete new training semantics.

Online decisions pass through a Gamora-style adjustment based on buffer
state. PPO or the expert first produces a raw `(video, chunk, bitrate)`
action. The final request is then adjusted using the current video's
remaining buffer, candidate-video buffer, play probability, expected playback
start, and estimated download time. The training simulator applies the same
adjustment to keep offline training consistent with online XPlayer execution.
Current and future videos both obey minimum play-probability and buffer-budget
constraints. If no candidate meets these constraints, the original policy
request is retained; no idle action is introduced. As in XPlayer, the first
`V0C0` request always uses the lowest bitrate.

`adjust_decision` is a many-to-one projection, so the log probability of the
final action alone cannot recover its correct behavior probability.
Projected samples still contribute to critic and imitation losses but do
not enter the PPO importance ratio. Unprojected PPO actions continue to use
the joint log probability of the executed action.

The training expert uses Dashlet rather than selecting the highest safe
bitrate directly from bandwidth. Following `src/preload/xqc_video_dashlet.c`
and the Dashlet paper's expected-rebuffering definition, the simulator
constructs candidate playback-start distributions over a lookahead of five
chunk durations. It filters chunks using a threshold equivalent to `1/mu`.
At each greedy slot, it selects the candidate with the largest increase in
expected rebuffering if delayed by one slot. Playback-start distributions
are computed by empirical integration over the training swipe samples.
Candidate construction preserves reachability closure within each video.

Bitrate selection follows the current XPlayer `xqc_abr_dashlet_mpc.c`
implementation. It takes at most five requests from the buffer sequence,
uses the harmonic-mean bandwidth estimate without a robustness adjustment,
enumerates representation sequences, and maximizes
`sum_bitrate - max_bitrate * (stall + startup_stall) - smoothness`.
Playable buffer increases only when a complete chunk finishes downloading.
Chunk 0 TTFF uses first-frame bits, and MPC estimates chunk size as
`bitrate * duration`.

Gamora's online action space exposes only the next pending chunk of each
video. The training expert therefore projects the head of the Dashlet queue
onto an executable candidate, while bitrate MPC retains the complete Dashlet
buffer sequence as its lookahead. This preserves Gamora's action space.
When no candidates are available, the current XPlayer Dashlet selector
returns no request. Because Gamora has no idle action, its expert selects
the most urgent candidate within the horizon and continues to use MPC for
bitrate selection. This keeps training actions valid without injecting a
fixed lowest-bitrate label.

Bandwidth samples are computed from Mahimahi-style packet timestamp traces.
The trainer converts Wi-Fi and cellular downlink traces into Mbps sequences
using 1-second bins. Each episode randomly selects one Wi-Fi or cellular
trace and a trace offset. Available bandwidth comes only from the selected
path, without adding bandwidth from another path. The corresponding `.rtt`
file is read using the same bins; the latency feature uses that path's RTT
directly. Data is delivered to the player after the path RTT. The initial
bandwidth estimate is `0.01 Mbps`. After each request completes, the simulator
forms a sample from the bits actually received and the full request duration,
then maintains the harmonic mean of the latest five samples.

Each training batch resamples the single-path trace, trace offset, and swipe
times to maintain scenario coverage. Best-checkpoint selection uses an
independent fixed validation set, with `--validation-episodes 32` episodes
per evaluation and scenarios fixed by `--validation-seed 1000000007`.
Validation uses the model after the PPO update, deterministic argmax, and
`adjust_decision`, without the Dashlet expert.

The number of completed actions can vary across bandwidth traces. The trainer
assigns every action `episode_weight = 1 / episode_action_count`. Advantage
normalization and actor, critic, and imitation losses all use this weight,
preventing faster traces from dominating gradients simply by producing more
samples. The discount is scaled by the actual transition duration relative
to chunk duration. Each optimizer parameter group has a gradient-norm limit
of `0.5`. A PPO update runs for at most 20 epochs and stops early if the
approximate KL over unprojected PPO samples exceeds `0.03`, limiting policy
movement within one batch. Set `--max-grad-norm` and `--target-kl` to adjust
these limits, or set either value to `0` to disable that limit.

Run the focused regression tests from the repository root:

```bash
python3 -m unittest discover -s script/tests -t script -p test_gamora_training.py
```

Increase both `--batch-episodes` and `--workers` to improve CPU training
throughput. Small batches may leave workers underutilized. `--torch-threads`
controls PyTorch CPU threads for PPO updates in the main process. Rollout
workers remain single-threaded to avoid CPU oversubscription. For example:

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

The log fields `rollout=...s`, `update=...s`, and `validation=...s` report the
time spent on rollout sampling, PPO updates, and fixed validation.

Convergence is not determined by raw PPO loss, which may be large and
nonmonotonic. Early stopping instead checks whether mean episode return on
the fixed validation set continues to improve. Enable it with `--early-stop`:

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

By default, early stopping begins after at least
`--early-stop-min-batches 60` batches. It compares the mean validation return
of the most recent `--early-stop-window 20` batches with the preceding
20 batches. Training stops when improvement remains below both
`--early-stop-min-delta 0.01` and `--early-stop-rel-delta 0.001` for
`--early-stop-patience 3` consecutive windows.

Run an experiment through the normal QoE runner:

```bash
./qoe_test.py -m 6 --preload gamora
```

When a Gamora mode is selected, `qoe_test.py` automatically starts
`rl/gamora_policy_server.py`. If `rl/models/gamora/policy.pt` is absent, the
server uses its built-in expert policy to keep the pipeline runnable.
Experiments reporting trained-policy results should use a saved PPO
checkpoint.
