"""Packet timing and optional listening cues for the first local audio track."""
import math
import subprocess as sp

from media import SAFE, np, read_info


def _number(value):
    if value in (None, "N/A"):
        return None
    n = float(value)
    return n if math.isfinite(n) else None


def _levels(info, cuts, start, end, result):
    """Only map decoded samples to cuts when the packet timeline is continuous."""
    rate, window = 16000, 1280  # 80 ms on either side
    if not 0 < end - start <= 600:
        result["notes"].append("音轨时长超出短片分析范围，已跳过电平检查。")
        return
    cmd = ["ffmpeg", *SAFE, "-nostdin", "-xerror", "-i", info["path"],
           "-map", "0:a:0", "-ac", "1", "-ar", str(rate), "-t", "601",
           "-f", "s16le", "pipe:1"]
    p = sp.run(cmd, stdin=sp.DEVNULL, capture_output=True)
    samples = np.frombuffer(p.stdout, dtype="<i2")
    if p.returncode or p.stderr.strip() or abs(len(samples) / rate - (end - start)) > .04:
        result["notes"].append("解码长度或状态异常，已跳过切点电平定位。")
        return

    def db(chunk):
        rms = np.sqrt(np.mean(np.square(chunk.astype(float)))) / 32768
        return round(20 * math.log10(max(rms, 1e-5)), 1)

    levels = result["levels"] = []
    skipped = result["skipped_cuts"] = []
    for frame in cuts:
        pos = round((info["pts"][frame] + info["start"] - start) * rate)
        if window <= pos <= len(samples) - window:
            left, right = db(samples[pos-window:pos]), db(samples[pos:pos+window])
            # An offset of only a few ms can mask a long silent tail in an 80 ms RMS.
            chunks = samples[pos-window:pos+window].reshape(16, -1)
            quiet = [db(chunk) <= -55 for chunk in chunks]
            edges = []
            for start in range(14):
                if all(quiet[start:start+3]) and (start==0 or not quiet[start-1]):
                    edges.append((start-8)*10)
            if edges or min(left, right) <= -55 or abs(right - left) >= 12:
                levels.append(dict(frame=frame, before_dbfs=left, after_dbfs=right,
                                   quiet_runs_ms=edges))
        else:
            skipped.append(frame)
    if skipped:
        result["notes"].append(f"{len(skipped)} 个切点无法取满两侧 80 ms，已跳过电平分析。")
    if levels:
        result["notes"].append(f"单声道混合后有 {len(levels)} 处低电平或突变，建议回听。")
        for item in levels[:8]:
            result["notes"].append(f"第 {item['frame']} 帧前后各 80 ms 均方根约 "
                                   f"{item['before_dbfs']} → {item['after_dbfs']} dBFS。")
            if item["quiet_runs_ms"]:
                offset = item["quiet_runs_ms"][0]
                result["notes"].append(f"约从切点相对位置 {offset:+d} ms 起观测到连续至少 30 ms 的低电平。")


def audio_summary(info, cuts):
    """Offsets are audio minus video, in ms. Missing timing stays unknown."""
    if not info["has_audio"]:
        return {"notes": ["未检测到音轨。"], "has_audio": False}
    notes = []
    result = {"notes": notes, "has_audio": True}
    try:
        data = read_info(info["path"], "-select_streams", "a:0", "-show_packets",
                         "-show_streams", "-show_entries",
                         "stream=sample_rate,start_time,duration:packet=pts_time,duration_time:"
                         "packet_side_data=skip_samples,discard_padding")
        packets = data.get("packets", [])
        if not packets:
            notes.append("第一音轨缺少可分析的音频包。")
            return result
        stream = data["streams"][0]
        rate = _number(stream.get("sample_rate"))
        jumps = result["discontinuities"] = []
        starts = [_number(p.get("pts_time")) for p in packets]
        lengths = [_number(p.get("duration_time")) for p in packets]
        incomplete = False
        for i, (pts, duration) in enumerate(zip(starts, lengths)):
            if pts is None or not duration or duration < 0:
                incomplete = True
            elif i + 1 < len(starts) and starts[i+1] is not None:
                delta = starts[i+1] - (pts + duration)
                if abs(delta) > .002001 or starts[i+1] <= pts:  # tolerate ms time bases
                    jumps.append(dict(packet=i+1, at_ms=round((starts[i+1]-info["start"])*1000),
                                      gap_ms=round(delta*1000, 2)))
        if jumps:
            notes.append(f"第一音轨有 {len(jumps)} 处包时间戳间断或重叠，首处在画面起点后约 "
                         f"{jumps[0]['at_ms']} ms，间隔 {jumps[0]['gap_ms']:+g} ms。")
        if incomplete:
            notes.append("音频包时间戳或时长不完整，间断检查仅覆盖有效区段。")

        # Skip priming samples once. Some containers already trim playback boundaries.
        skip = sum(int(s.get("skip_samples", 0)) for s in packets[0].get("side_data_list", []))
        pad = sum(int(s.get("discard_padding", 0)) for s in packets[-1].get("side_data_list", []))
        stream_start = _number(stream.get("start_time"))
        duration = _number(stream.get("duration"))
        start = starts[0]
        if start is not None and skip:
            start = start + skip / rate if rate else None
        if stream_start is not None:
            start = max(stream_start, start) if start is not None else stream_start
        end = None
        if stream_start is not None and duration and duration > 0:
            end = stream_start + duration
        elif starts[-1] is not None and lengths[-1] and lengths[-1] > 0 and (rate or not pad):
            end = starts[-1] + lengths[-1] - (pad / rate if pad else 0)
        for key, label, stamp, ref in (("start", "起点", start, info["start"]),
                                       ("end", "终点", end, info["start"] + info["duration"])):
            if stamp is not None:
                offset = result[key + "_offset_ms"] = round((stamp - ref)*1000, 1)
                notes.append(f"第一音轨{label}相对画面约 {offset:+g} ms，正值表示偏晚。")
            else:
                notes.append(f"第一音轨{label}时间未知。")
        if cuts and not (incomplete or jumps) and start is not None and end is not None:
            _levels(info, cuts, start, end, result)
    except (OSError, ValueError, KeyError, IndexError, sp.SubprocessError):
        notes.append("音频检查未完成，请单独回听第一音轨。")
    return result
