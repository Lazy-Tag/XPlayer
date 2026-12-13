# 视频资源

[English](../video-resources.md) · [项目首页](../../README.zh-CN.md)

`./install.sh` 默认下载 Big Buck Bunny（BBB）。[视频清单](../../video_resources/source_catalog.json)列出原站地址和校验值。下载的视频保存在本机的 `video_resources/` 目录中。

## 选择视频

要比较 BBB、The Daily Dweebs、Charge 和 Coffee Run，先准备另外三部视频，再启动视频源对比实验。

```bash
./script/experiments/prepare_media.py --video daily-dweebs charge coffee-run
./script/run_test.py -m 4 --resource
```

只使用 Charge 时，运行 `./script/run_test.py -m 4 --video charge`。如果安装时跳过了视频下载，运行 `./script/experiments/prepare_media.py` 即可下载 BBB。

## 分片时长（图 17）

图 17 需要另行准备五套 BBB 视频，分片时长分别为 1、2、3、4、5 秒。例如，分片时长为 2 秒的版本放在 `video_resources/bbb/chunks/2s/video_set/` 下。

每个目录需要一份采用 `SegmentBase` 的 DASH 清单 `manifest.mpd` 和六个对应的 MP4 文件。所有版本使用相同的六档码率。

| 分辨率 | 码率（kbps） |
| --- | ---: |
| 320×180 | 300 |
| 640×360 | 750 |
| 768×432 | 1200 |
| 1024×576 | 1850 |
| 1280×720 | 2850 |
| 1280×720 | 4300 |

[运行视频实验](reproduction.md) · [使用归档数据绘图](figures.md)
