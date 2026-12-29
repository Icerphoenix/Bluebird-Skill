# 可选的本地检查工具

**先辨版本**　若同级上层缺少 `scripts/`，用的是文字轻量版。按主说明和逐帧表手工诊断即可，下面的命令仅适用于含工具的完整包。

先读脚本，按任务授权使用。只处理可信本地媒体，核对工具来源，保留原片。这里的命令是示例，包内没有测试视频、解释器或第三方依赖。只需建议时直接逐帧看图和听声即可。

## 准备

- 仅定帧比对需 Python 3.10 或更新版本、FFmpeg、ffprobe。运动、搜索、音频扫描、拼接和报告工具还要同一 Python 环境里的 NumPy 与 OpenCV。拼接建议 NumPy 1.24+、OpenCV 4.8+，FFmpeg 需支持 FFV1、libx264 和 AAC。用现有可信环境，没有依赖时回到手动检查。
- 在一个空的本地工作目录准备授权副本。以下例子假定该目录下有一个 `video-seam-review` 文件夹，里面保留完整的 `scripts`。命令中的文件名、像素坐标和源帧号按实际媒体替换。指定的输出必须是新文件。Windows 也可用 `py -3` 代替 `python`。
- 先核对画幅、旋转、时间戳、帧率和音轨。区域坐标按编码像素，左上角为原点。全片扫描耗时和内存随片长增加，先在短副本确认范围。

## 只比两个指定帧

```text
python -B video-seam-review/scripts/check_frames.py A.mp4 B.mp4 --a 47 --b 0
```

输出到终端。核对解码结果的摘要，差异可能来自压缩或颜色处理。即使画面相同，也要看前后运动和听对白。

## 从两段找到候选，再查导出成片

```text
python -B video-seam-review/scripts/find_overlap.py A.mp4 B.mp4 --seconds 1.5 --top 5 --output pairs.json
python -B video-seam-review/scripts/analyze_motion.py edit.mp4 --frame 48 --radius 0.5 --output motion.json
python -B video-seam-review/scripts/scan_anomalies.py edit.mp4 --cut 48 --output scan.json
python -B video-seam-review/scripts/build_report.py scan.json --video edit.mp4 --frame 48 --radius 8 --output review.html
```

`pairs.json` 是 A 尾和 B 头的候选。第 48 帧只是假设的成片接点，须自行换成实际值。运动分析半径按秒，报告半径按帧。报告使用生成这份扫描的同一导出文件。插镜可重复传入 `--cut`。扫描中的音频核对针对第一音轨，多轨片需逐轨补听。

## 三种特殊情况

| 任务 | 对应文件 | 证据限制 |
| --- | --- | --- |
| 回查同场旧版的过渡段 | `scripts/find_bridge.py` | 只给匹配候选，仍需核对前后动作、时序和原声 |
| 怀疑源帧回跳 | `scripts/trace_source.py` | 需要指明源帧和成片帧的局部搜索中心 |
| 检查光流或局部拉伸 | `scripts/check_warp.py` | 指明帧范围和区域，低纹理或遮挡时优先人工看轮廓 |

保留 `media.py`、`anomalies.py`、`audio_qc.py` 和 `report.html` 等配套文件。以上诊断工具读入媒体并生成检查结果。JSON 可能记录本机路径，报告会嵌入画面。检查输出保存在本地，分享前须另行核对授权与隐私。

## 可选实修 · 共享一帧的短片试拼

**使用条件**　只在明确要求实修且允许另存时考虑。A 尾和 B 首要拍到同一时刻，短镜头同机位、漂移轻微、同分辨率、同恒定帧率、方像素、偶数宽高、8 位 SDR，旋转已处理。确认色彩、帧数、时长和声音要求。跨角度、遮挡剧烈、变帧率、HDR、多音轨、要求原声流不变或严格保留总帧数时，改用剪辑软件另排时间线。

**先检查**　下面每个 `--out` 都用新的本地目录名。先看相近帧、接缝图和误差，确认 A 末帧与 B 首帧是真正的共同动作。`--reference` 可额外给同尺寸的 8 位 RGB PNG 帮助定位。它本身不会指定替换帧。

```text
python -B video-seam-review/scripts/seam.py A.mp4 B.mp4 --out scan-a
```

**确认后再试拼**　示例窗口为 20 帧，B 必须更长。只适合校正窗口内仍是同一镜头的情况。若已知存在明显误配，停在诊断。

```text
python -B video-seam-review/scripts/seam.py A.mp4 B.mp4 --window 20 --render --out join-a
python -B video-seam-review/scripts/review.py join-a/joined.mkv --out review-a
```

- 默认保留 A 尾，B 从第 1 帧继续，逐步撤掉位移与色偏校正。总帧数为保留的 A 帧数加 B 帧数减一。成品包括 FFV1 的 `joined.mkv`、`preview.mp4` 和对照图。先留足磁盘空间。
- 有声音时音频按 48 kHz 双声道重建并交叠一帧。核对两端的起音、气口、尾字、声场与总时长。保留源片，母版和试听版分别检查。
- `review.py` 可导出逐帧变化表与拼图。另有 `try_seam.py`，使用几何测试图和测试音，在新目录中创建一组练习片。需要练习时可运行 `python -B video-seam-review/scripts/try_seam.py mock-a`。几何练习只验证一类可控拼接，真实素材仍需人工验收。
