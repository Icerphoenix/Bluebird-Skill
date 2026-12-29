"""Common, local-only display-frame indexing. No frame-rate conversion."""
from fractions import Fraction
import json
import math
from pathlib import Path
import subprocess as sp
import sys

from check_frames import local

try:
    import numpy as np
    import cv2 as cv
except ImportError as exc:
    sys.exit(f"需要已有 NumPy、OpenCV 环境。请查 references/seam-review.md。{exc}")

cv.setNumThreads(2)
SAFE = ["-v", "error", "-protocol_whitelist", "file,pipe"]
BASE = ["ffmpeg", *SAFE, "-nostdin", "-xerror", "-threads", "4", "-noautorotate"]


def read_info(path, *args):
    cmd = ["ffprobe", *SAFE, *args, "-of", "json", str(path)]
    p = sp.run(cmd, stdin=sp.DEVNULL, capture_output=True)
    if p.returncode or p.stderr.strip():
        raise ValueError("ffprobe: " + p.stderr.decode("utf8", "replace")[-600:])
    return json.loads(p.stdout)


def probe(path):
    path = local(str(path))
    if str(path).startswith(("\\\\", "//")):
        raise ValueError("local media only")
    meta = read_info(path, "-show_streams")["streams"]
    v = next((x for x in meta if x["codec_type"] == "video"), None)
    if not v or v.get("disposition", {}).get("attached_pic"):
        raise ValueError("找不到可用的第一视频流，或其为封面。")
    w, h = v["width"], v["height"]
    if not 0 < w*h <= 40000000 or max(w/h, h/w) > 12:
        raise ValueError("帧尺寸超出分析范围。")
    frames = read_info(path, "-select_streams", "v:0", "-threads", "4", "-show_frames",
                       "-show_entries", "frame=best_effort_timestamp,duration,width,height")["frames"]
    if not frames or any((f["width"], f["height"]) != (w, h) for f in frames):
        raise ValueError("没有可解码帧，或视频中途改变了分辨率。")
    tb = float(Fraction(v['time_base']))
    stamps = [f.get("best_effort_timestamp") for f in frames]
    if len(stamps) == 1 and stamps[0] is None:
        stamps = [0]
    if None in stamps:
        raise ValueError("缺少逐帧显示时间，无法可靠建立时间线。")
    pts = [(p - stamps[0])*tb for p in stamps]
    intervals = np.diff(pts)
    good = intervals[intervals > 0]
    step = float(np.median(good)) if good.size else float(frames[0].get("duration", 1))*tb
    if not math.isfinite(step) or step <= 0:
        raise ValueError("无有效帧间隔。")
    end = pts[-1] + ((frames[-1].get("duration", 0)*tb) or step)
    rot = next((x["rotation"] for x in v.get("side_data_list", []) if "rotation" in x), 0)
    return dict(name=Path(path).name, path=path, size=Path(path).stat().st_size,
                width=w, height=h, rotation=int(rot), sar=v.get("sample_aspect_ratio"),
                pts=pts, frames=len(pts), start=stamps[0]*tb, duration=end,
                fps=round(1/step, 6), time_base=v["time_base"], avg_rate=v.get("avg_frame_rate"),
                irregular=bool(np.any(abs(intervals-step) > max(tb*1.1, step*.02))),
                has_audio=any(s['codec_type']=='audio' for s in meta))


def decode_ranges(info, ranges, width, color=False):
    """Yield (zero-based index, array). Full decode up to last needed frame, no seeking."""
    ranges = list(ranges)
    if not ranges:
        return
    last = 0
    filters = []
    for a,b in ranges:
        if not last <= a < b <= info["frames"]:
            raise ValueError("帧范围非递增或越界。")
        filters.append(f"between(n\\,{int(a)}\\,{int(b)-1})")
        last = b
    width = int(width)
    if not 1 <= width <= 8192:
        raise ValueError("invalid decode width")
    height = max(1, round(info["height"]*width/info["width"]))
    shape = (height, width, 3) if color else (height, width)
    pix = "bgr24" if color else "gray"
    vf = "select=" + "+".join(filters) + f",scale={width}:{height}:flags=area,format={pix}"
    if len(vf) > 24000:
        raise ValueError("过多分散的帧段，请拆分报告。")
    cmd = [*BASE, "-i", info["path"], "-map", "0:v:0", "-vf", vf,
           "-fps_mode", "passthrough", "-frames:v", str(sum(b-a for a,b in ranges)),
           "-threads", "1", "-f", "rawvideo", "pipe:1"]
    with sp.Popen(cmd, stdout=sp.PIPE, stdin=sp.DEVNULL) as proc:
        try:
            for a,b in ranges:
                for i in range(a,b):
                    raw = proc.stdout.read(math.prod(shape))
                    if len(raw) != math.prod(shape):
                        raise ValueError(f"第 {i} 帧解码不完整。")
                    yield i, np.frombuffer(raw, np.uint8).reshape(shape)
            if proc.wait():
                raise ValueError("ffmpeg 解码失败。")
        finally:
            if proc.poll() is None:
                proc.kill()


def decode(info, start, stop, width, color=False):
    for _, im in decode_ranges(info, [(start, stop)], width, color):
        yield im


def emit(obj, output):
    data = json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"
    if output:
        target = Path(output)
        if str(target.resolve()).startswith(("\\\\", "//")) or target.suffix.lower() != ".json":
            raise ValueError("请指定新的本地 .json 文件。")
        with target.open("x", encoding="utf8") as f:
            f.write(data)
    else:
        if hasattr(sys.stdout, "buffer"):
            sys.stdout.buffer.write(data.encode("utf8"))
        else:
            print(data, end="")
