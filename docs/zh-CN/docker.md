# 使用 Docker 复现 XPlayer

[English](../docker.md) · [项目首页](../../README.zh-CN.md)

在已安装 Docker Engine 的 Linux x86-64 主机上，进入仓库根目录，按需选择镜像。

## 复现图表

`figures` 镜像包含[归档数据](../../archive/)和绘图脚本，构建后即可离线绘图。

```bash
docker build --target figures -t xplayer:figures .
mkdir -p result
docker run --rm --network none --user "$(id -u):$(id -g)" \
  -v "$PWD/result:/XPlayer/result" xplayer:figures
```

脚本会替换 `result/fig_evaluation/` 下的图表。绘制单张图时，可按[逐图复现指南](figures.md)在命令末尾加上任务名，例如 `--only ablation`。

## 运行实验

初始化子模块并编译播放器。`prepare` 从原站下载默认视频 Big Buck Bunny，后续实验复用 `xplayer-bbb` 数据卷。

```bash
git submodule update --init --recursive
docker build --target experiments -t xplayer:nsdi27 .
docker run --rm -v xplayer-bbb:/XPlayer/video_resources/bbb xplayer:nsdi27 prepare
```

如果宿主机已通过 `./install.sh` 准备好视频，可跳过 `prepare`，将运行命令里的 `xplayer-bbb:` 换成 `$PWD/video_resources/bbb:`。

实验用户的 UID 默认为 1000。如果宿主机用户的 UID 不同，构建实验镜像时加上 `--build-arg XPLAYER_UID="$(id -u)"`，以便容器写入结果目录。

请使用已启用 `/dev/net/tun` 的专用 Linux 实验机。网络模拟器需要 `NET_ADMIN` 配置链路，使用 `SYS_ADMIN` 创建命名空间和挂载临时文件系统。启用 AppArmor 的主机默认会拦截挂载操作，以下命令仅对当前容器关闭该限制。

```bash
mkdir -p result
docker run --rm --init --network none --device /dev/net/tun \
  --cap-add NET_ADMIN --cap-add SYS_ADMIN --security-opt apparmor=unconfined \
  -v "xplayer-bbb:/XPlayer/video_resources/bbb:ro" \
  -v "$PWD/result:/XPlayer/result" xplayer:nsdi27 -m 1
```

默认串行对比 Amphi 和全部 9 个基线，结果写入 `result/stats_<timestamp>/`。其他使用默认视频的实验可按[实验指南](experiments.md)替换 `-m 1`。运行 `docker run --rm xplayer:nsdi27 --help` 查看全部参数。

## 导入镜像

已有镜像包时，执行对应的导入命令即可跳过构建。运行实验时仍需挂载视频。

```bash
docker load -i build/docker/xplayer-figures-linux-amd64.tar.gz
docker load -i build/docker/xplayer-nsdi27-linux-amd64.tar.gz
```
