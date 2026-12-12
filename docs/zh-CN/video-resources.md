# 视频资源

[English](../video-resources.md) · [文档目录](README.md)

仓库仅保存[来源与校验值](../../video_resources/source_catalog.json)。`./install.sh` 从 Akamai 的 Envivio DASH 原站获取 Big Buck Bunny（BBB），校验 MPD，使用 FFmpeg 直接封装六档视频，核对每档压缩数据的 SHA-256。生成的视频仅保存在本地 `video_resources/`。

第一条命令单独准备或校验 BBB，第二条按需从清单中的原站下载另外三部视频，校验源文件并用 libx264 编码为固定六档。脚本在全部档位完成后才发布目录，并自动清除临时分片。已有目录校验失败时，先移开该目录再重试。

```bash
.venv/bin/python -B script/experiments/prepare_media.py
.venv/bin/python -B script/experiments/prepare_media.py --video daily-dweebs charge coffee-run
```

## 固定码率阶梯

所有运行时视频都使用与 Big Buck Bunny（BBB）相同的六档码率。

| 档位 | 分辨率 | 码率（kbps） |
| ---: | ---: | ---: |
| 0 | 320×180 | 300 |
| 1 | 640×360 | 750 |
| 2 | 768×432 | 1200 |
| 3 | 1024×576 | 1850 |
| 4 | 1280×720 | 2850 |
| 5 | 1280×720 | 4300 |

播放器和实验脚本都会校验 MPD 的六个 `Representation@bandwidth` 值。换算为 kbps 后，必须与 `[300, 750, 1200, 1850, 2850, 4300]` 完全一致。编码文件也要匹配对应档位，单独修改 MPD 标签无法改变实际码率。

## 目录布局

```text
video_resources/
  source_catalog.json        # 公开来源、大小、SHA256 哈希和剪辑偏移
  bbb/default/video_set/     # 默认 BBB，原生六档码率
  fixed-bbb/<video-id>/      # 按相同码率阶梯重新编码的其他视频
    manifest.mpd
    v*.mp4
  1080p/<video-id>/          # 制作视频资源的原始输入，实验不直接读取
```

每次实验通过 `-U` 传入一个 `manifest.mpd`。原有播放器的十个逻辑视频位置共用这份 MPD，因此每种视频资源只需请求并初始化一次六档表示，无需播放列表，也无需逐个位置初始化媒体格式。

## 实验入口

在仓库根目录运行以下命令。

| 命令 | 视频选择 |
| --- | --- |
| `./script/run_test.py` | 十个位置均使用 BBB |
| `./script/run_test.py --video charge` | 十个位置均使用 Charge |
| `./script/run_test.py --resource` | 依次使用 BBB、Daily、Charge 和 Coffee |
| `./script/run_test.py --resource daily-dweebs coffee-run` | 只遍历指定的两个视频源 |

所有视频源共用 `models/gamora/policy.pt`。ABR、SMDP 和 Gamora 的动作索引都直接对应同一套 BBB 六档码率。
