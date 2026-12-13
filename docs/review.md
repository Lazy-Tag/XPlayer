# Artifact evaluation

[简体中文](zh-CN/review.md) · [Project home](../README.md)

## 1. Explore the artifact

Read the [Amphi paper](assets/amphi.pdf) and [system overview](../README.md#how-amphi-works). The [figure guide](figures.md) pairs each plot with its inputs and command.

## 2. Set up XPlayer

Follow [Setup](../README.md#setup) and run the commands below from the repository root. The [Docker guide](docker.md) covers the container workflow.

## 3. Reproduce the figures

```bash
./script/plot/render_all_figures.py --result-root archive
```

Compare the plots in `result/fig_evaluation/` with the paper. Figure 13 shows the trade-off between QoE and wasted traffic. Figure 22 draws on the [field measurements](../archive/real_world/result.csv).

## 4. Run Amphi on one trace group

```bash
./script/run_test.py -m 0 --only-group 1
```

Open the new `result/stats_<timestamp>/` directory. Inspect playback quality in `qoe.csv` and downloaded versus consumed bytes in `waste_rate.csv`. See the [results guide](experiments.md#read-the-results) for column definitions.

## 5. Run additional experiments (optional)

The full comparison and parameter sweeps take a long time. Choose the experiments of interest from the [commands by figure](reproduction.md). To compare Amphi with all nine baselines across the trace set, run the following command.

```bash
./script/run_test.py -m 1
```

## 6. Try the Android app (optional)

[Download XPlayer Demo](https://github.com/Lazy-Tag/XPlayer_Android/raw/refs/heads/main/apk/XPlayer-Demo.apk) on an Android 6.0+ phone. The APK includes the video service address. Open the app on Wi-Fi, keep **Interactive video** and **Amphi** selected, and tap **Start test**. Watch a few seconds, then swipe up. Follow the bandwidth shares and cached segments as the next video starts. Tap **Stop** to finish.

For a two-path session, enable mobile data as well as Wi-Fi before starting. This uses live network traffic and may consume cellular data. The demo sends no experiment reports. See the [Android walkthrough](https://github.com/Lazy-Tag/XPlayer_Android/blob/main/docs/en/app-user-guide.md) for the on-screen metrics.
