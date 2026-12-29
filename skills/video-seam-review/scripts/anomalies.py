"""Rank unusual transitions, not editorial verdicts. A row labels the incoming frame."""
from collections import defaultdict
from math import hypot
from statistics import median


def detect(result):
    rows, meta = result["rows"], result["media"]
    fps, width = meta["fps"], meta["width"]
    step = 1 / fps
    span = min(30, max(5, round(.45 * fps)))
    cuts = result["cuts"]
    events = []

    def add(i, label, detail, score):
        r = rows[i]
        events.append(dict(frame=r["frame"], time=r["time"], type=label, detail=detail,
                           score=round(float(score), 3)))

    # Check content changes independently of how well features track through them.
    for i, r in enumerate(rows[1:], 1):
        if r["dt"] <= 0 or not .6 <= r["dt"]/step <= 1.5:
            add(i, "显示间隔异常", f'{1000*r["dt"]:.2f} ms，通常为 {1000*step:.2f} ms。核对变帧率。', 8)
        near = rows[max(1, i-span):i] + rows[i+1:i+1+span]
        if "return_frame" in r and r["color_delta"] >= 1.2:
            k = r["return_frame"]
            add(i, "疑似回跳", f'画面更接近第 {k} 帧，色差均值 {r["return_mad"]}，与上一帧为 {r["color_delta"]}。', 7)
        level = r["brightness"]
        if level < 5 <= rows[i-1]["brightness"] or level > 250 >= rows[i-1]["brightness"]:
            add(i, "暗场或亮场", f'平均亮度 {level:.1f}，检查是否刻意闪场。', 4)
        if not near:
            continue
        base = median(x["mad"] for x in near)
        if r["mad"] <= .18 and base >= 1:
            add(i, "近重复帧", f'亮度差均值 {r["mad"]}，邻域通常为 {base:.2f}。', 7)
        if r["mad"] >= max(10, 2.8*base) or r["color_delta"] > max(12, 3*median(x["color_delta"] for x in near)):
            add(i, "画面突变", f'亮度差均值 {r["mad"]}，邻域通常为 {base:.2f}。核对镜头切换或闪帧。', 8)
        elif r["tile_mad"] > max(24, 3.4*median(x["tile_mad"] for x in near)):
            x, y = r["tile"]
            add(i, "局部突变", f'16×9 分区左起第 {x+1} 列、上起第 {y+1} 行变化最大。', 4)

    # Express velocities as pixels per typical display interval, including for VFR.
    def motion(label, data):
        def velocity(i, threshold=.25):
            r = data[i]
            dt = rows[i].get("dt", 0)
            if dt > 0 and r.get("confidence",0) >= threshold and r.get("dx") is not None:
                return r["dx"]*step/dt, r["dy"]*step/dt

        def typical(idx):
            vals = [xy for j in idx if (xy := velocity(j, .18)) is not None]
            if len(vals) >= 3:
                return tuple(median(a) for a in zip(*vals))

        floor = max(1.4, width/480) * min(1.5, 24/fps)
        for i in range(1, len(data)):
            low, high = max(1, i-span), min(len(data), i+span+1)
            if label:
                m = data[i]["mad"]
                vals = [data[j]["mad"] for j in range(low, high) if i != j]
                if vals and m > max(6, 3*median(vals)):
                    add(i, label+"画面突变", f"区域亮度差均值 {m}，邻域通常为 {median(vals):.2f}。", 7)
            cur = velocity(i)
            if cur is None:
                continue
            prev = velocity(i-1)
            if prev and min(hypot(*prev), hypot(*cur)) >= floor:
                dot = sum(a*b for a,b in zip(prev,cur))
                cosine = dot/(hypot(*prev)*hypot(*cur))
                if cosine < -.55:
                    add(i, label+"反向运动", f"位移方向突变，相邻速度向量夹角余弦 {cosine:.2f}。", 6-cosine)
            # Isolated kick within a moving shot, including a spike along one axis.
            before = [v for j in range(max(1,i-3),i) if (v := velocity(j))]
            after = [v for j in range(i+1,min(len(data),i+4)) if (v := velocity(j))]
            if before and after and len(before)+len(after) >= 3:
                for axis in (0,1):
                    nearby = [v[axis] for v in before+after]
                    base = median(nearby)
                    err = abs(cur[axis]-base)
                    if err > max(2*floor, 5*median(abs(x-base) for x in nearby), .65*abs(base)):
                        add(i, label+"单步偏移", f'{"水平" if not axis else "垂直"}位移 {cur[axis]:.1f}，邻域通常为 {base:.1f} 像素/典型帧间隔。', 6+min(2,err/(5*floor)))
                        break
            # A few consecutive near-still frames can hide inside a smooth-looking ramp.
            gap = max(2, span//3)
            a = typical(range(low, i-gap))
            b = typical(range(i+gap+1, high))
            if not a or not b or min(hypot(*a),hypot(*b)) < floor:
                continue
            if sum(x*y for x,y in zip(a,b)) < .7*hypot(*a)*hypot(*b):
                continue
            axis = int(abs(a[1]+b[1]) > abs(a[0]+b[0]))
            ref = min(abs(a[axis]),abs(b[axis]))
            if ref >= floor and abs(cur[axis]) < .22*ref:
                add(i, label+"运动骤缓", f'{"水平" if not axis else "垂直"}位移 {a[axis]:.2f} → {cur[axis]:.2f} → {b[axis]:.2f} 像素/典型帧间隔。核对有意变速。', 8-abs(cur[axis])/ref)
    motion("", rows)
    for area in rows[-1]["regions"]:
        motion(area+" · ", [x["regions"].get(area,{}) for x in rows])
    # Collapse adjacent detections of the same symptom, keeping the strongest.
    keep = []
    seen = defaultdict(set)
    reach = max(2, span//2)
    for e in sorted(events, key=lambda x:-x["score"]):
        n, typ = e["frame"], e["type"]
        if n in seen[typ]:
            continue
        seen[typ].update(range(n-reach,n+reach+1))
        e["near_cut"] = any(abs(n-c) <= span for c in cuts)
        keep.append(e)
    return keep
