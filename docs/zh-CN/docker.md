# 使用 Docker 复现 XPlayer

[English](../docker.md) · [项目首页](../../README.zh-CN.md)

在安装了 Docker Engine 的 Linux x86-64 主机上，可以直接使用预构建镜像，也可以[从源码构建](#从源码构建)。

## 下载镜像

从 [Google Drive](https://drive.google.com/drive/folders/1R6p3kll1UwERTkvdD5GvShl3N-a5a7ZL) 选择所需的镜像包，将它和 [SHA256SUMS](https://drive.google.com/file/d/1xaGx2XBqoBTpsqY4qVyR_Pab1d0acmhK/view) 保存到同一目录。

| 用途 | 下载 | 镜像名 |
| --- | --- | --- |
| 用归档数据复现论文图表 | [绘图镜像，383 MiB](https://drive.google.com/file/d/11AzBeNzNEF-wvylQoE8fTXm9ZDdkfAML/view) | `xplayer:figures` |
| 运行播放实验，采集新数据 | [实验镜像，902 MiB](https://drive.google.com/file/d/1BpsGgx1g0ax1UXGitP-PRzRVWRp5LwYd/view) | `xplayer:nsdi27` |

在下载目录中校验文件。看到 `OK` 后，执行对应的导入命令。

```bash
sha256sum --check --ignore-missing SHA256SUMS
```

```bash
# 绘图镜像
docker load -i xplayer-figures-linux-amd64.tar.gz

# 实验镜像
docker load -i xplayer-nsdi27-linux-amd64.tar.gz
```

## 复现图表

绘图镜像包含[归档数据](../../archive/)和绘图脚本，可离线运行。

```bash
mkdir -p result
docker run --rm --network none --user "$(id -u):$(id -g)" \
  -v "$PWD/result:/XPlayer/result" xplayer:figures
```

脚本会替换 `result/fig_evaluation/` 下的图表。绘制单张图时，可按[逐图复现指南](figures.md)在命令末尾加上任务名，例如 `--only ablation`。

## 运行实验

实验镜像包含播放器、服务器和轨迹集。首次运行前，用 `prepare` 从原站下载 Big Buck Bunny，后续实验复用 `xplayer-bbb` 数据卷。

```bash
docker run --rm -v xplayer-bbb:/XPlayer/video_resources/bbb xplayer:nsdi27 prepare
```

如果已通过 `./install.sh` 准备好视频，可跳过 `prepare`。在仓库根目录运行下一条命令，将其中的 `xplayer-bbb:` 换成 `$PWD/video_resources/bbb:`。

预构建实验镜像使用 UID 1000。如果该用户无法写入 `result/`，可在[构建实验镜像](#从源码构建)时加上 `--build-arg XPLAYER_UID="$(id -u)"`。

请使用已启用 `/dev/net/tun` 的专用 Linux 实验机。网络模拟器需要 `NET_ADMIN` 配置链路，使用 `SYS_ADMIN` 创建命名空间和挂载临时文件系统。启用 AppArmor 的主机默认会拦截挂载操作，以下命令仅对当前容器关闭该限制。

```bash
mkdir -p result
docker run --rm --init --network none --device /dev/net/tun \
  --cap-add NET_ADMIN --cap-add SYS_ADMIN --security-opt apparmor=unconfined \
  -v "xplayer-bbb:/XPlayer/video_resources/bbb:ro" \
  -v "$PWD/result:/XPlayer/result" xplayer:nsdi27 -m 1
```

默认串行对比 Amphi 和全部 9 个基线，结果写入 `result/stats_<timestamp>/`。其他使用默认视频的实验可按[实验指南](experiments.md)替换 `-m 1`。运行 `docker run --rm xplayer:nsdi27 --help` 查看全部参数。

## 从源码构建

在 XPlayer 仓库根目录执行所需的构建命令，然后按上面的说明运行镜像。

```bash
# 绘图镜像
docker build --target figures -t xplayer:figures .

# 实验镜像
git submodule update --init --recursive
docker build --target experiments -t xplayer:nsdi27 .
```
