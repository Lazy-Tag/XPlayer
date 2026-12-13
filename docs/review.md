# Evaluating Amphi

[简体中文](zh-CN/review.md) · [XPlayer](../README.md) · [NSDI ’27 paper](assets/amphi.pdf)

After setup, it takes a few minutes to redraw the figures and try one playback session. For the main evaluation, we recommend the comparison with nine baselines in Figures 13 and 14. Allow about **13 hours 20 minutes** on one machine.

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

This took about a minute on our host. The [figure guide](figures.md) maps each panel to its input files and its PDF in `result/fig_evaluation/`. For Figures 13 and 14, open `overall_performance.pdf` and `performance_breakdown.pdf` in the `overall_performance/` subdirectory.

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

**Reading Figure 13.** In our experiments, Amphi appeared above and to the left of the baselines. It achieved higher mean QoE while a smaller share of the downloaded video went unwatched. The script reports the change in mean QoE (`QoEImp`) and the relative reduction in waste rate (`WasteRed`) for each comparison.

Figure 14 helps explain the trade-off. Compared with the three XLINK baselines, Amphi delivered higher bitrates and shorter stalls, with a higher bitrate-switching penalty. To see how this varies across network conditions, compare rows with the same `group` in `qoe.csv`.

```bash
./script/plot/render_all_figures.py --result-root "$run" --only overall_breakdown
```

## 5. Reproduce additional results (optional)

**What does each scheduler contribute?** Figure 15 takes about **5 h 20 min**. Panel a also reads the baseline results from step 4.

```bash
./script/run_test.py -m 2 --out-dir "$run/ablation_study"
./script/plot/render_all_figures.py --result-root "$run" --only ablation,assembling_delay,ack_owd
```

Figure 15a compares playback across the four variants. For the Data Scheduler, compare assembling delay for MS and MS+DS in Figure 15b. For the ACK Scheduler, compare ACK one-way delay for MS+DS and MS+DS+AS in Figure 15c.

Some of the remaining experiments take more than a day. Choose the [commands by figure](reproduction.md) that fit your schedule. The estimates below assume serial execution and exclude media preparation.

| Figure | Experiment | Estimated time |
| --- | --- | ---: |
| 16a | Single-path playback | 5 h 20 min |
| 16b | Global and per-video viewing-time distributions | 10 h 40 min |
| 17 | [Video chunk duration](video-resources.md) | 26 h 40 min |
| 18 | Congestion control | 26 h 40 min |
| 19 | Packet loss | 32 h |
| 20 | One-way delay and RTT estimation | 1 h 20 min |
| 21 | CPU usage and peak memory | 5 h 20 min |
| 29a–d | Scheduler parameters | 34 h 40 min total |
| 30 | Bitrate selection policies | 10 h 40 min |
| 31 | User interactions | 5 h 20 min |

## 6. Try the Android app (optional)

Figure 22 uses [400 playback sessions on live networks](../archive/real_world/result.csv). In panels b and c, compare mean QoE and the lower tail of the QoE distribution.

To try Amphi yourself, [install the demo APK](https://github.com/Lazy-Tag/XPlayer_Android/raw/refs/heads/main/apk/XPlayer-Demo.apk) on an Android 6.0+ phone. Enable Wi-Fi and cellular data, tap **Start test** and swipe between videos. The [Android guide](https://github.com/Lazy-Tag/XPlayer_Android/blob/main/docs/en/app-user-guide.md) explains how to follow preloading and bandwidth allocation as you swipe.
