# Artifact evaluation

[简体中文](zh-CN/review.md) · [Project home](../README.md)

## 1. Set up the environment

Follow [Setup](../README.md#setup) and run the commands below from the repository root. The [Docker guide](docker.md) covers the container workflow.

See the [system overview](../README.md#how-amphi-works) and the [Amphi paper](assets/amphi.pdf) for the design.

## 2. Reproduce the paper figures

```bash
./script/plot/render_all_figures.py --result-root archive
```

The [figure guide](figures.md) lists the input files and commands for each plot. Compare the plots in `result/fig_evaluation/` with the paper. Figure 13 shows the trade-off between QoE and wasted traffic. Figure 22 draws on the [field measurements](../archive/real_world/result.csv).

## 3. Verify the experimental testbed

Run Amphi on one trace group to check end-to-end video playback.

```bash
./script/run_test.py -m 0 --only-group 1
```

Open the new `result/stats_<timestamp>/` directory. Inspect playback quality in `qoe.csv` and downloaded versus consumed bytes in `waste_rate.csv`. See the [results guide](experiments.md#read-the-results) for column definitions.

## 4. Reproduce the main results

Run the full comparison of Amphi and all nine baselines. The [experiment guide](experiments.md) explains the metrics and output files.

```bash
./script/run_test.py -m 1
```

## 5. Reproduce additional results (optional)

The ablation studies and sensitivity analyses take substantial time. Use the [commands by figure](reproduction.md) to select the experiments of interest.

## 6. Try the Android app (optional)

[Download the prebuilt APK](https://github.com/Lazy-Tag/XPlayer_Android/raw/refs/heads/main/apk/XPlayer-Demo.apk) and follow the [Android user guide](https://github.com/Lazy-Tag/XPlayer_Android/blob/main/docs/en/app-user-guide.md) to try Amphi on an Android 6.0+ phone. Tap **Start test** and swipe between videos to observe how Amphi reallocates bandwidth and preloads upcoming videos. For multipath streaming, enable both Wi-Fi and cellular data before starting.
