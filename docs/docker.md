# Reproduce XPlayer with Docker

[简体中文](zh-CN/docker.md) · [Project home](../README.md)

On Linux x86-64 with Docker Engine, use a prebuilt image or [build from source](#build-from-source).

## Download a prebuilt image

Choose an archive from [Google Drive](https://drive.google.com/drive/folders/1R6p3kll1UwERTkvdD5GvShl3N-a5a7ZL) and save it alongside [SHA256SUMS](https://drive.google.com/file/d/1xaGx2XBqoBTpsqY4qVyR_Pab1d0acmhK/view).

| Task | Download | Image |
| --- | --- | --- |
| Redraw the paper figures from archived data | [Figures, 383 MiB](https://drive.google.com/file/d/11AzBeNzNEF-wvylQoE8fTXm9ZDdkfAML/view) | `xplayer:figures` |
| Run playback experiments and collect new measurements | [Experiments, 902 MiB](https://drive.google.com/file/d/1BpsGgx1g0ax1UXGitP-PRzRVWRp5LwYd/view) | `xplayer:nsdi27` |

Verify the files in the download directory. Once the check prints `OK`, run the load command for the image you need.

```bash
sha256sum --check --ignore-missing SHA256SUMS
```

```bash
# Figures
docker load -i xplayer-figures-linux-amd64.tar.gz

# Experiments
docker load -i xplayer-nsdi27-linux-amd64.tar.gz
```

## Redraw the figures

The figures image includes the [archived measurements](../archive/) and plotting scripts. It runs offline.

```bash
mkdir -p result
docker run --rm --network none --user "$(id -u):$(id -g)" \
  -v "$PWD/result:/XPlayer/result" xplayer:figures
```

The renderer replaces the plots in `result/fig_evaluation/`. To redraw just
one figure, append a task such as `--only ablation` from the [figure guide](figures.md).

## Run experiments

The experiment image includes the player, server and traces. Before the first run,
use `prepare` to download Big Buck Bunny from its original source. Docker keeps
the video in the `xplayer-bbb` volume for subsequent runs.

```bash
docker run --rm -v xplayer-bbb:/XPlayer/video_resources/bbb xplayer:nsdi27 prepare
```

If `./install.sh` already prepared the video on the host, skip `prepare`.
Run the next command from the repository root and replace `xplayer-bbb:` in the run command with `$PWD/video_resources/bbb:`.

The prebuilt image runs as UID 1000. If that user cannot write to `result/`,
[build the experiment image](#build-from-source) with `--build-arg XPLAYER_UID="$(id -u)"`.

Use a dedicated Linux testbed with `/dev/net/tun`. The emulator needs
`NET_ADMIN` to configure links and `SYS_ADMIN` to create namespaces and
mount a private filesystem. On hosts with AppArmor, the command below
disables its profile for this container to allow these mounts.

```bash
mkdir -p result
docker run --rm --init --network none --device /dev/net/tun \
  --cap-add NET_ADMIN --cap-add SYS_ADMIN --security-opt apparmor=unconfined \
  -v "xplayer-bbb:/XPlayer/video_resources/bbb:ro" \
  -v "$PWD/result:/XPlayer/result" xplayer:nsdi27 -m 1
```

This compares Amphi with all nine baselines. Results appear in
`result/stats_<timestamp>/`. Replace `-m 1` with any [experiment options](experiments.md)
that use the default video. Run `docker run --rm xplayer:nsdi27 --help` to list them.

## Build from source

From the XPlayer repository root, build the image you need and follow the run instructions above.

```bash
# Figures
docker build --target figures -t xplayer:figures .

# Experiments
git submodule update --init --recursive
docker build --target experiments -t xplayer:nsdi27 .
```
