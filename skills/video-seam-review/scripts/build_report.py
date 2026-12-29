"""Build a portable local HTML report from a scan or motion JSON and its source."""
import argparse
import base64
import json
from pathlib import Path

from media import cv, decode_ranges, probe


def read_scan(scan, video):
    if str(scan).startswith(("//", "\\\\")) or "://" in str(scan):
        raise ValueError("请指定本地 JSON")
    path = Path(scan).resolve(strict=True)
    if str(path).startswith(("//", "\\\\")) or not path.is_file():
        raise ValueError("请指定本地 JSON")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or data.get("kind") not in ("scan", "motion"):
        raise ValueError("需要 scan_anomalies 或 analyze_motion 的 JSON")
    src = probe(video)
    meta = data["media"]
    path = Path(src["path"])
    times = [float(t - src["pts"][0]) for t in src["pts"]]
    for k, v in (("name", path.name), ("size", path.stat().st_size), ("frames", len(times)),
                 ("width", src["width"]), ("height", src["height"]), ("rotation", src["rotation"])):
        if k in meta and meta[k] != v:
            raise ValueError(f"{path.name} 与扫描记录的 {k} 不一致，请用对应文件")
    rows = {int(r["frame"]): r for r in data["rows"]}
    if not rows or min(rows) < 0 or max(rows) >= len(times):
        raise ValueError("扫描数据为空或帧号越界")
    if any(abs(times[n]-row["time"]) > 1e-5 for n, row in rows.items()):
        raise ValueError("扫描记录和视频的逐帧时间不一致，请使用对应版本")
    return data, src, times, rows


def select(scans, args):
    chosen = set(args.frame)
    events = {}
    for i, (data, *_rest) in enumerate(scans):
        chosen.update(map(int, data.get("cuts", [])))
        for event in data.get("events", []):
            events.setdefault(int(event["frame"]), []).append({
                "label": ("AB"[i] + " · " if len(scans) > 1 else "") + str(event["type"]),
                "detail": str(event.get("detail", "")), "score": float(event.get("score", 0))})
    fixed = chosen.copy()
    for key in sorted(events, key=lambda n: max(x["score"] for x in events[n]), reverse=True):
        if len(chosen) - len(fixed) >= args.limit:
            break
        if all(abs(key - n) > args.radius for n in chosen):
            chosen.add(key)
    if not chosen:
        rows = scans[0][3]
        chosen.add(sorted(rows)[len(rows) // 2])
    length = len(scans[0][2])
    if min(chosen) < 0 or max(chosen) >= length:
        raise ValueError("接点超出主片范围")
    windows = []
    needed = set()
    for n in dict.fromkeys([*args.frame, *sorted(chosen)]):
        lo, hi = max(n - args.radius, 0), min(n + args.radius + 1, length)
        needed.update(range(lo, hi))
        if len(needed) * len(scans) > 1800:
            raise ValueError("预览超过 1800 张，请缩短 --radius、调低 --limit 或分段出报告")
        hits = [{"frame": j, **e} for j in range(lo, hi) for e in events.get(j, [])]
        hits.sort(key=lambda e: (abs(e["frame"] - n), -e["score"]))
        label = "指定接点" if n in fixed else hits[0]["label"] if hits else "片段抽看"
        windows.append(dict(frame=n, lo=lo, hi=hi, hits=hits, label=label))
    return windows, sorted(needed)


def collect(item, ids):
    data, info, pts, rows = item
    samples = {}
    # Merge nearby windows without retaining whole videos in memory.
    spans = []
    for n in ids:
        if not spans or n - spans[-1][1] > 24:
            spans.append([n, n])
        spans[-1][1] = n
    wanted = set(ids)
    width = min(info["width"], 512, max(16, round(512 * info["width"] / info["height"])))
    ranges = [(start, end + 1) for start, end in spans]
    for n, frame in decode_ranges(info, ranges, width, color=True):
        if n not in wanted:
            continue
        ok, buf = cv.imencode(".jpg", frame, [cv.IMWRITE_JPEG_QUALITY, 85])
        if not ok:
            raise ValueError(f"第 {n} 帧预览失败")
        row = rows.get(n, {})
        samples[n] = {k: row.get(k) for k in ("dx", "dy", "mad", "confidence", "dt", "regions")}
        samples[n].update(t=round(pts[n], 6), image=base64.b64encode(buf).decode("ascii"))
    if len(samples) != len(ids):
        raise ValueError("未能完整读取预览帧")
    return dict(name=Path(info["path"]).name, samples=samples, regions=data.get("regions", []),
                audio=(data.get("audio") or {}).get("notes") or [])


def build(args):
    if (args.output.suffix.lower() not in (".htm", ".html")
            or str(args.output).startswith(("//", "\\\\"))
            or str(args.output.resolve()).startswith(("//", "\\\\"))):
        raise ValueError("请指定本地 .html 输出文件")
    if args.output.exists():
        raise FileExistsError(f"{args.output} 已存在，请换用新文件名")
    scans = [read_scan(args.scan, args.video)]
    if args.compare:
        scans.append(read_scan(args.compare, args.compare_video))
    windows, ids = select(scans, args)
    src, t = scans[0][1:3]
    if args.compare:
        other, t2 = scans[1][1:3]
        if (any(src[k] != other[k] for k in ("width", "height", "rotation", "sar"))
                or abs(src["fps"] - other["fps"]) > .001 * src["fps"]
                or ids[-1] >= len(t2) or any(abs(t[i] - t2[i]) > .5 / src["fps"] for i in ids)):
            raise ValueError("两片尺寸、方向或时间基准不同，请分别出报告")
    payload = dict(windows=windows, files=[collect(x, ids) for x in scans],
                   fps=round(src["fps"], 4), width=src["width"], height=src["height"])
    js = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    template = Path(__file__).with_name("report.html").read_text(encoding="utf-8")
    with args.output.open("x", encoding="utf-8") as target:
        target.write(template.replace("%%DATA%%", js.replace("<", "\\u003c")))
    print(f"{args.output} · {len(windows)} 个窗口，{len(ids)} 帧 × {len(scans)} 条视频")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("scan")
    cli.add_argument("--video", required=True)
    cli.add_argument("--output", required=True, type=Path)
    cli.add_argument("--compare")
    cli.add_argument("--compare-video")
    cli.add_argument("--limit", type=int, default=8, help="附加自动疑点数，指定接点另外保留")
    cli.add_argument("--radius", type=int, default=8, help="每个接点两侧的帧数")
    cli.add_argument("--frame", action="append", type=int, default=[], help="手选帧，可重复")
    args = cli.parse_args()
    if not 1 <= args.radius <= 180 or not 0 <= args.limit <= 100:
        cli.error("--radius 范围 1..180，--limit 范围 0..100")
    if bool(args.compare) != bool(args.compare_video):
        cli.error("--compare 与 --compare-video 需要一起提供")
    try:
        build(args)
    except (KeyError, TypeError, OSError, RuntimeError, ValueError, cv.error) as error:
        cli.error(str(error))
