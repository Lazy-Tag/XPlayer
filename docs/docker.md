# Reproduce XPlayer with Docker

[简体中文](zh-CN/docker.md) · [Project home](../README.md)

Run the commands from the repository root on Linux x86-64 with Docker Engine.
Choose the image for the task you want to run.

## Redraw the figures

The `figures` image includes the [archived measurements](../archive/) and
plotting scripts. Once built, it runs offline.

```bash
docker build --target figures -t xplayer:figures .
mkdir -p result
docker run --rm --network none --user "$(id -u):$(id -g)" \
  -v "$PWD/result:/XPlayer/result" xplayer:figures
```

The renderer replaces the plots in `result/fig_evaluation/`. To redraw just
one figure, append a task such as `--only ablation` from the [figure guide](figures.md).

## Run experiments

Initialize the dependencies, build the player and download the default
Big Buck Bunny video from its original source. Docker keeps the video in
the `xplayer-bbb` volume for subsequent runs.

```bash
git submodule update --init --recursive
docker build --target experiments -t xplayer:nsdi27 .
docker run --rm -v xplayer-bbb:/XPlayer/video_resources/bbb xplayer:nsdi27 prepare
```

If `./install.sh` already prepared the video on the host, skip `prepare`
and replace `xplayer-bbb:` in the run command with `$PWD/video_resources/bbb:`.

The experiment user has UID 1000. If your Linux user has a different UID,
add `--build-arg XPLAYER_UID="$(id -u)"` to the experiment build so the
container can write to your result directory.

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

## Load a saved image

If you have an exported image, load it in place of the corresponding
build step. Mount the video separately when running experiments.

```bash
docker load -i build/docker/xplayer-figures-linux-amd64.tar.gz
docker load -i build/docker/xplayer-nsdi27-linux-amd64.tar.gz
```
