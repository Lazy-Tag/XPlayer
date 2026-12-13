# Evaluating Amphi

[简体中文](zh-CN/review.md) · [XPlayer](../README.md) · [NSDI ’27 paper](assets/amphi.pdf)

We suggest starting with **Figure 13**. When a viewer swipes to the next video, some of the data already downloaded goes unused. Can Amphi reduce that fraction while improving playback quality? Start by comparing it with Gamora-XLINK for QoE and Gamora-Chorus for waste. Each leads the other baselines on its respective metric.

After setup, you can redraw the figures and try one playback session in a few minutes. The full comparison takes about **13 hours 20 minutes** on one machine. If you have time for one more experiment, we recommend the ablation study in Figure 15.

- **Available.** The [player](../src/), [traces](../third_party/short-video_streaming_trace_set), [measurements](../archive/) and [plotting scripts](../script/plot/) are public.
- **Functional.** Steps 1–3 cover installation, plotting and end-to-end playback.
- **Results Reproduced.** Steps 4–5 collect new measurements for the main comparison and the individual schedulers.

## 1. Set up XPlayer

We used a single Ubuntu 22.04 host with 2 vCPUs and 4 GB of RAM. We recommend 10 GB of free disk space for the build and the main experiment. The network emulator needs Linux network namespaces, `/dev/net/tun` and passwordless sudo.

```bash
git clone https://github.com/litonglab/XPlayer.git
cd XPlayer
./install.sh
```

The installer builds the player and server, runs the architecture tests and downloads Big Buck Bunny. Run the remaining commands from the repository root. See [Docker setup](docker.md) if you prefer a container.

## 2. Redraw the paper figures

```bash
./script/plot/render_all_figures.py --result-root archive
```

This took about a minute on our host. Open `result/fig_evaluation/overall_performance/overall_performance.pdf`. Each point represents one method. Higher means better QoE, and farther left means less waste. Amphi sits above and to the left of all nine baselines.

Figure 14 (`performance_breakdown.pdf` in the same directory) helps explain why. Amphi delivers higher bitrates and shorter stalls than the three XLINK baselines, at the cost of a higher bitrate-switching penalty. The [figure guide](figures.md) lists the inputs and outputs for every panel.

## 3. Try one playback session

```bash
./script/run_test.py -m 0 --only-group 1
```

This runs Amphi on a pair of Wi-Fi and cellular traces and takes about a minute. Open the `result/stats_<timestamp>/` directory printed at startup. Look for one Amphi row for group 1 in `qoe.csv`, with a positive `avg_bitrate`. In `waste_rate.csv`, compare the amount of video downloaded with the amount played. The [column definitions](experiments.md#read-the-results) explain how to read the four tables.

## 4. Compare Amphi with all nine baselines

**Figures 13–14 · about 13 h 20 min.** Each method takes roughly 80 minutes to run all 89 trace groups in sequence. Mode 1 runs Amphi and all nine combinations of three preloading policies and three path schedulers.

```bash
run="result/ae_$(date +%Y%m%d_%H%M%S)"
./script/run_test.py -m 1 --out-dir "$run/overall_performance"
```

Keep `$run` for step 5. Once the experiment finishes, count the distinct trace groups for each method. You should see ten lines, each starting with 89.

```bash
tail -n +2 "$run/overall_performance/qoe.csv" | cut -d, -f1,2 | sort -u | cut -d, -f1 | uniq -c
```

Draw Figure 13 from your measurements and print the comparison with each baseline.

```bash
./script/plot/overall_performance.py "$run/overall_performance" --out "$run/figure13"
```

Look for positive values in both columns, `QoEImp` and `WasteRed`. In the paper experiments, Amphi improved mean QoE by **36.5% to 195.7%** and reduced the mean waste rate by **4.5% to 8.6%** relative to the nine baselines.

| Method | Mean QoE | Mean waste rate |
| --- | ---: | ---: |
| Amphi | 33.19 | 43.79% |
| Gamora-XLINK | 24.31 | 46.24% |
| Gamora-Chorus | 19.59 | 45.84% |

For example, against Gamora-XLINK, the waste rate fell by 2.45 percentage points, a **5.31% relative reduction**. Compare the size and direction of your gains with these averages. If a baseline does better in your run, use Figure 14 to see where the difference comes from. You can also match rows by `group` in `qoe.csv` to inspect bitrate, rebuffering and time to first frame on the same paths.

```bash
./script/plot/render_all_figures.py --result-root "$run" --only overall_breakdown
```

## 5. Reproduce additional results (optional)

**What does each scheduler contribute?** Figure 15 takes about **5 h 20 min**. Panel a also reads the baseline results from step 4.

```bash
./script/run_test.py -m 2 --out-dir "$run/ablation_study"
./script/plot/render_all_figures.py --result-root "$run" --only ablation,assembling_delay,ack_owd
```

| Figure | Compare | What we observed |
| --- | --- | --- |
| 15a | RU → MS | Planning bandwidth allocation across streams raised mean QoE from 29.71 to 32.20. |
| 15b | MS → MS+DS | The Data Scheduler reduced mean assembling delay from 73.84 to 58.31 ms. |
| 15c | MS+DS → MS+DS+AS | The ACK Scheduler reduced mean ACK one-way delay from 30.40 to 27.36 ms. |

**How well does Amphi work under other conditions?** These experiments can take a day or more. Pick a question of interest and use the [commands for that figure](reproduction.md). The times below assume serial execution and exclude media preparation.

| Figure | Finding to check | Estimated time |
| --- | --- | ---: |
| 16a | On a single path, Amphi-S achieved a mean QoE of 6.53 versus 2.76 for Gamora. | 5 h 20 min |
| 16b | With one viewing-time distribution for all videos, Amphi still led in QoE. | 10 h 40 min |
| 17 | Amphi led in QoE for all five [chunk durations](video-resources.md). | 26 h 40 min |
| 18 | Amphi led with all five congestion controllers, including BBR and CUBIC. | 26 h 40 min |
| 19 | At 5% loss, mean QoE was 26.96 for Amphi and 20.39 for Gamora-XLINK. | 32 h |
| 20 | The one-way delay estimates had larger relative errors than the RTT estimates. | 1 h 20 min |
| 21 | Amphi used less client CPU and peak memory than Gamora. | 5 h 20 min |
| 29a–d | QoE peaked at three streams and a lookahead of three transitions in their respective sweeps. | 34 h 40 min total |
| 30 | With a common throughput-based bitrate policy, mean QoE was 27.61 for Amphi and 22.67 for DeLoad-XLINK. | 10 h 40 min |
| 31 | Amphi retained its QoE advantage with pauses, seeks and swipes back. | 5 h 20 min |

## 6. Try the Android app (optional)

Figure 22 uses [400 playback sessions on live networks](../archive/real_world/result.csv). In panels b and c, compare mean QoE and the lower tail of the QoE distribution.

To try Amphi yourself, [install the demo APK](https://github.com/Lazy-Tag/XPlayer_Android/raw/refs/heads/main/apk/XPlayer-Demo.apk) on an Android 6.0+ phone. Enable Wi-Fi and cellular data, tap **Start test** and swipe between videos. The [Android guide](https://github.com/Lazy-Tag/XPlayer_Android/blob/main/docs/en/app-user-guide.md) explains how to follow preloading and bandwidth allocation as you swipe.
