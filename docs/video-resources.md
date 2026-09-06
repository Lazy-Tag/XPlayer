# Video Resources

`script/video_resources/` 保存 XPlayer 实验使用的本地视频资源。
MP4 文件较大，不提交到 Git；Git 只保存
[`source_catalog.json`](../script/video_resources/source_catalog.json)、
清单格式和目录约定。使用已有视频资源时，
保持下面的目录布局、MPD 和媒体内容一致。

## 固定码率梯度

所有运行时视频都使用与 Big Buck Bunny 相同的六档视频梯度：

| 档位 | 分辨率 | 码率（kbps） |
| ---: | ---: | ---: |
| 0 | 320x180 | 300 |
| 1 | 640x360 | 750 |
| 2 | 768x432 | 1200 |
| 3 | 1024x576 | 1850 |
| 4 | 1280x720 | 2850 |
| 5 | 1280x720 | 4300 |

固定数组为 `[300, 750, 1200, 1850, 2850, 4300] kbps`。播放器和测试脚本
都会校验 MPD 的六个 `Representation@bandwidth` 完全匹配该数组，避免只修改
MPD 标签却继续使用其他实际码率的媒体。

## 目录布局

```text
video_resources/
  source_catalog.json             # 公网来源、大小、SHA256、截取位置
  bbb/default/video_set/       # 默认 BBB，原生固定六档
  fixed-bbb/<video-id>/        # 其他内容，重新编码为固定六档
    manifest.mpd
    v*.mp4
  1080p/<video-id>/            # 资源构造输入，不直接用于实验
```

每次实验直接通过 `-U` 传入一个 `manifest.mpd`。旧版播放器自动让十个逻辑
视频位置共享该 MPD，因此每个 resource case 只请求和初始化一次六档格式，
不需要 playlist，也不会为十个位置分别初始化媒体格式。

## 实验入口

以下命令在 `script/` 下执行：

- `./qoe_test.py`：十个位置均使用 BBB。
- `./qoe_test.py --video charge`：十个位置均使用 Charge。
- `./qoe_test.py --resource`：依次遍历 `BBB`、`Daily`、`Charge`、`Coffee`。
- `./qoe_test.py --resource daily-dweebs coffee-run`：只遍历指定来源。

所有来源共用 `rl/models/gamora/policy.pt`，ABR、SMDP 和 Gamora 看到的动作序号均
直接对应同一套 BBB 六档码率。
