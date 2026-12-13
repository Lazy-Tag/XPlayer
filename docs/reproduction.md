# Run the paper experiments

[简体中文](zh-CN/reproduction.md) · [Experiment options](experiments.md) · [Figure guide](figures.md) · [Project home](../README.md)

After [setup](development.md#experiment-setup), set the output paths from
the repository root. Run the commands for your figures in the same terminal.

```bash
run="result/nsdi27_$(date +%Y%m%d_%H%M%S)"
s="$run/sensitivity_analyze"
```

## Overall performance and ablation (Figures 13–15)

Figures 13 and 14 share the main comparison. Figure 15a also uses it as the baseline.

```bash
./script/run_test.py -m 1 --out-dir "$run/overall_performance"  # 13, 14, 15a
./script/run_test.py -m 2 --out-dir "$run/ablation_study"  # 15a–c
```

## Playback and network conditions (Figures 16–21)

Figure 17 requires [five versions of BBB](video-resources.md) with different chunk durations.

```bash
./script/run_test.py -m 3 --out-dir "$s/single_path"  # 16a
./script/run_test.py -m 4 --cold-start --out-dir "$s/cold_start"  # 16b
./script/run_test.py -m 4 --chunk-duration --out-dir "$s/chunk_duration"  # 17
./script/run_test.py -m 4 --ccas --out-dir "$s/ccas"  # 18
./script/run_test.py -m 4 --loss --out-dir "$s/loss_rate"  # 19
./script/run_test.py -m 0 --owd-measurement --out-dir "$s/owd_measurement"  # 20
./script/run_test.py -m 4 --resource-usage --out-dir "$s/resource_usage"  # 21
```

## Scheduler parameters (Figure 29)

```bash
./script/run_test.py -m 0 --smdp-k --out-dir "$s/smdp_k"  # 29a
./script/run_test.py -m 0 --horizon --out-dir "$s/smdp_horizon"  # 29b
./script/run_test.py -m 0 --lambda --out-dir "$s/lambda"  # 29c
./script/run_test.py -m 0 --resource-usage --smdp-run-interval --out-dir "$s/interval"  # 29d
```

## ABR and user interactions (Figures 30–31)

Figure 30 compares the default and throughput-based ABR policies.
Figure 31 uses the main comparison as its reference for playback without interactions.

```bash
./script/run_test.py -m 4 --out-dir "$s/same_abr/default"  # 30
./script/run_test.py -m 4 --abr --out-dir "$s/same_abr/throughput"  # 30
./script/run_test.py -m 4 --user-ops --out-dir "$s/user_interaction"  # 31
```

## Additional measurements

The first command collects playback data for the motivation study. The next two compare [video sources](video-resources.md).

```bash
./script/run_test.py -m 4 --out-dir "$run/motivation/data"
./script/experiments/prepare_media.py --video daily-dweebs charge coffee-run
./script/run_test.py -m 4 --resource --out-dir "$s/video_source"
```

## Plot a new result

After the congestion control experiment, run this command to draw Figure 18.

```bash
./script/plot/render_all_figures.py --result-root "$run" --only cca_performance
```

For other plots, use the task names in the [figure guide](figures.md).
Figures 6 and 22 use the archived replay and field measurements in `archive/`.

## Android testbed (optional)

[Try Amphi on a phone](review.md#6-try-the-android-app-optional) to see how playback responds to your swipes. To plot Figure 22, use the [archived measurements](../archive/real_world/result.csv) and [figure commands](figures.md#figure-22a--bandwidth-distribution).
