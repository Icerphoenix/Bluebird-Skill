# 接点检查

## 先确定问题位置

- 两段待接，先在 A 尾、B 头找重叠，确认谁能裁。只有成片就从用户给的时间窗或全片开始。发现疑点后，有对应源片再回查。
- 分清三种情况。内容退回旧帧要修选帧，同向运动突然减速要改节奏，显示时间不匀要查导出。若原片内已跳变，移动原接点未必有效。
- 命令中的帧号从零开始，单位为帧的参数取整数。秒数以各视频第一幅画面为零，按实际显示时间找最近帧。已知精确帧号优先用帧。不要按包顺序、关键帧或时长乘平均帧率猜末帧。例子均需替换路径、坐标和帧号。

## 运行条件

只读本地文件，输出放本次独立工作目录，原有同名文件会被拒绝。使用现成 Python 3.10+、NumPy、OpenCV、FFmpeg 和 ffprobe。先用 `python -B -c "import cv2,numpy"` 确认环境。以下 PowerShell 命令假定工作目录下有相应的技能文件夹。按实际安装位置给 `$r` 赋值。

```powershell
$r = (Resolve-Path -LiteralPath './video-seam-review/scripts').Path
```

依赖缺失时用现有查看工具逐帧对照，配合 `check_frames.py` 定点核对。保留用户环境。下列命令沿用脚本目录变量 `$r`。JSON 省略 `--output` 会完整写到标准输出，全片应指定文件，只读取需要的字段。

## 定点比帧与音轨载荷

```powershell
python -B "$r/check_frames.py" A.mp4 B.mp4 --a 2837 --b 0
python -B "$r/check_frames.py" cut.mp4 cut.mp4 --a 10,11,12 --b 11,12,13
python -B "$r/check_frames.py" before.png after.png --exclude 1731,435,280,403
python -B "$r/check_frames.py" source.mp4 edit.mp4 --a 240,288,312 --audio
```

仅需现有 Python、FFmpeg 与 ffprobe。每组最多 64 个递增序号。排除框按编码方向的左上角 x、y、宽、高填写。`equal_samples` 只比所列帧解码到 RGB24 后的有效区域，不能检查透明度、高位深精度、观感或帧间轨迹。有损转码会造成微小差异。`equal_audio_payload` 只比第一音轨的压缩载荷，不含时间戳，不能证明同步。

## 1 选入点和出点

```powershell
python -B "$r/find_overlap.py" A.mp4 B.mp4 --seconds 1.5 --top 5 --output pairs.json
python -B "$r/find_overlap.py" A.mp4 B.mp4 --reference anchor.png --output anchored.json
```

分别在 A 末尾和 B 开头解码搜索，每侧最多 240 帧。候选按亮度布局、边缘、连续匹配、运动方向与速度排序。参考图只提高接近它的候选优先级。用户指定 A 完整保留时加 `--keep-a-tail`，只接受 A 最后一帧作为锚点。几何位移按输出的分析尺寸，源片时间与帧号仍按原文件。B 的匹配帧之后需有一帧供接续。

- `shared_a/b` 含两端。核实同一段动作后，保留 A 到 `keep_a_through` **含该帧**，B 从 `keep_b_from` **含该帧** 接起。例如 A 第 47 帧对应 B 第 6 帧，A 留到 47，B 从 7 开始。时长受约束时重算对应音轨和出点。
- `overlap` 代表找到较强候选。`review` 先看 `flags`，如多个近似匹配、停留、反向、几何偏移、曝光差、异帧率或参考图不符。`no_match` 时先核实窗口、画幅和方向。大幅裁切、变速、扭曲和无共用帧时，放弃自动去重。只共享一张图的两次生成尤其要查进入和离开它的速度。

### 两段直接接不上时，回查旧版

先从当前项目的剪辑记录和输出目录挑选同一动作的旧版，优先看认可过的段落。只查获准使用的候选文件。

```powershell
python -B "$r/find_bridge.py" A.mp4 B.mp4 v3.mp4 v5.mp4 --max-seconds 4 --output bridges.json
```

默认保留 A 末帧和 B 首帧。也可用 `--left-frame`、`--right-frame` 指定保留的两帧。按可用时长设上限。每版在 `candidates` 中至多列一段。如果旧版依次匹配第 30、44 帧，只取 `[31,44)`，避免重复锚帧。`no_pair` 表示范围内未找到正序双端匹配，`skipped` 表示检查未完成。

先看 `flags` 里的多解、反向和时序风险。逐帧看两处接点，原速看中间整段，核对旧穿帮、动作、总时长和已认可的对白气口。仅一端吻合或中途跳切时，放弃该候选。

### 切点前后手里的东西突然没了

分别看 A 的未裁尾段和 B 的未裁头段，找最后一次持物、遮挡或放手、下一次露手。原片里有完整交接而成片跳过时，先恢复被裁掉的动作，或把切点移到有依据的遮挡里。若 B 的原片在手重新露出后仍缺少道具，记下确定保留的帧段、手的朝向和握点，交给「画面局部修复」。两边都没有证据说明角色还拿着它时，先核对剧情意图。

## 2 看前后运动与来源

```powershell
python -B "$r/analyze_motion.py" edit.mp4 --at 30.125 --radius 1.5 --output motion.json
python -B "$r/analyze_motion.py" edit.mp4 --frame 723 --width 720 --roi hand=400,130,240,240 --output hand.json
python -B "$r/trace_source.py" source.mp4 edit.mp4 --source-frame 132 --frame 35 --radius 12 --padding 12 --output trace.json
```

- 第一、二行的半径为秒，分析窗最好覆盖前后正常运动。`--cut` 和 `--cut-time` 仅标记位置，可重复。每行 `rows` 记录从上一帧到该帧的变化，窗口第一帧没有上一步。横向右、纵向下为正。`dx/dy` 是按原编码尺寸折算的中心位移估计，低置信时退到特征点中位数。`speed` 以像素/秒计。`rotation_deg`、`zoom_pct` 是拟合估计，低置信时跳过解读。运动方向指画面纹理移动，不能直接当作摄影机方向。
- `--roi 名称=x,y,宽,高` 可重复。用编码画幅左上角为原点，缩放后区域短边至少 20 像素。这里的框固定在画面上，分开框主体和稳定背景。要随物体查形变，用下方的 `check_warp.py`。细小手指和画面边缘回到原分辨率复核。遮挡或低纹理导致缺值时不能按静止处理。
- 第三行两处中心分别是源片大致帧与成片疑点帧。半径和额外搜索余量都为帧，合计最多 119。逐帧独立取近似匹配，保留逆序证据。看 `rows` 中的 `source_frame`、`flags` 和 `cues`。模糊匹配、搜索边缘和重复纹理先扩大范围或人工对照。只有确认同一动作、同速播放后，才将倒退、重复或跨步当作剪辑问题。异帧率对照用实际时间。

### 做过光流、补帧或局部变形时，查修复区域

```powershell
python -B "$r/check_warp.py" edit.mp4 --before before.mp4 --frames 90 108 --roi "hand=400,130,220,180" --tracking auto --output warp.json
python -B "$r/check_warp.py" edit.mp4 --between --frames 100 115 --roi "edge=240,140,120,180" --anchor "edge=110,60,370,350" --tracking follow --output middle.json
```

- 优先对照关闭效果的同一动作，尺寸、方向、帧时与内容须对齐。起点不同可用 `--before-start` 指定对应首帧。跟踪时从未修版估计运动，两版用同一套坐标取样。只有成片且首尾同一部位都清楚时，用 `--between` 以首尾为参照检查中间帧。尾帧跟丢时缩短窗口。
- 帧窗含两端，最多 240 帧。按窗内第一帧的原编码坐标设置 `--roi`，可分框。一般用 `--tracking auto`，各框按四角位移独立选择固定或跟随。明确要跟随时用 `follow`，检查画面固定位置用 `fixed`。旧命令省略参数仍用固定框。
- 跟随时用邻近特征估计平移、旋转、缩放和倾斜。`--between` 默认从框外取点。主体相对背景移动时，用同名 `--anchor` 选同一物体、同一平面上的清晰纹理，例如包装文字旁的印花。指定参照时剔除各检测框及其邻近范围，留够周边纹理。大幅转面或跨越不同深度时分段重选。
- 先看 `review_by_region`。每个区域分别列出有可比轮廓的疑点帧 `candidate_frames` 和跟踪、轮廓依据不足的帧 `insufficient_frames`。`review_frames` 是两类的并集。逐帧原因见 `rows[].regions` 中的 `cues`。
- 跟踪时逐区看 `tracking` 下的 `mode`、原画四角 `corners` 和 `state`。首尾参照另见 `tracking_endpoints`。目标被遮挡、跟丢 `lost` 或框出界 `outside` 时，逐区记录无法可靠比较的帧段。即使仍在跟踪 `tracked` 或已重新定位 `reacquired`，也要回到未稳像全幅，用另一处独立特征确认同一目标清晰可见后再比。参照匹配分 `confidence` 无法说明目标是否清晰。避免按标记帧数给版本排名。
- 复验光流时，对齐开启版和关闭版，用 `follow` 分框跟随灯和门框等目标。`check_warp.py` 筛查轮廓，可能漏掉单纯的亮度变化。逐帧对照同一部位的明暗和硬边形状，排除目标移出 `fixed` 框引起的明暗变化。亮度闪动与轮廓形变分开记录，各标出相对关闭版的首次偏离帧和峰值帧，峰值取可比帧中偏差最大的一帧。
- 将疑点帧号交给第 4 步的 `--frame`，用对应视频的扫描或运动报告定位。原速看全幅，再逐帧核对双影、弯曲或拉伸，排除正常运动模糊。确认由效果引入时，先撤掉问题帧上的效果，优先换用完整原帧或旧版。

## 3 查整片与两个边界

```powershell
python -B "$r/scan_anomalies.py" edit.mp4 --cut 627 --cut 723 --output scan.json
$scan = Get-Content -LiteralPath scan.json -Raw -Encoding utf8 | ConvertFrom-Json
$scan.events | Where-Object { $_.near_cut } | Format-Table frame,time,type,detail
$scan.audio.notes
```

- 以上例子插入第 627 至 722 帧，入口查 626→627，出口查 722→723，继续看 723→724 以及之后是否降速或反向。只核验插入的 96 帧会漏掉出口后的问题。指定接点要落在成片内，最后一帧之后没有接点。
- 全片逐帧计算，默认分析宽 480。先看所有标记位置，再查 `events` 中远离接点的高分项。分数表示查看优先级。黑场、真实回头、闪光、正常切镜、刻意升格和变帧率都可能触发。相邻同类提示会合并。自动检测依赖局部对比，极短窗口、长静止、严重模糊、强视差会漏报。长片有解码和内存成本，按用户授权控制范围。
- `audio` 记录第一音轨对画面的首尾时间差、可测音频包的间断与重叠。音轨在 10 分钟内且时间连续、长度可对齐时，检查指定接点前后各 80 毫秒的单声道电平，另看连续至少 30 毫秒的低电平。`levels` 只列触发的项目，接点太近片头片尾、取不满窗口时会跳过。无测量与无异常分开表述。电平只提示回听，气口、爆音、声道相消和口型需另听另看。纯画面可加 `--video-only`。

## 4 逐帧复看与交付

```powershell
python -B "$r/build_report.py" scan.json --video edit.mp4 --frame 723 --radius 12 --output review.html
python -B "$r/build_report.py" scan.json --video edit.mp4 --compare revised.json --compare-video revised.mp4 --limit 0 --radius 16 --output compare.html
```

输入为扫描或运动 JSON 及对应原文件。第二行先对修改版单独扫描。双片按相同帧号比较，需确认内容在同一时间线，尺寸、方向、像素比例和帧时匹配。发生删帧、移位或图片缩放时先分别出报告并核对映射。这里半径为帧数，`--limit` 控制附加疑点数，0 只看指定位置，无标记时抽取中段。键盘左右逐帧，点击曲线定位，切换全画面或共同区域。HTML 内嵌无声缩略图，按原片同等保密。原片原速复核后，再描述问题是否解决。

保留原版并只改有证据的部分。改变切点后重算两个边界。避免用补帧掩盖重复，或在手指、遮挡和相反运动间直接光流硬插。若用户仅要分析，到定位和方案为止。

技术依据见 [ffprobe 逐帧与逐包选项](https://ffmpeg.org/ffprobe.html#Main-options)、[FFmpeg 的帧同步方式](https://ffmpeg.org/ffmpeg.html#Advanced-options) 与 [OpenCV 光流追踪](https://docs.opencv.org/4.x/d4/dee/tutorial_optical_flow.html)。阈值为本工具筛查经验值。
