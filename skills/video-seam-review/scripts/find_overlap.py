"""Find shared source frames near an edit. Emits candidates, never edits media."""
import argparse
from bisect import bisect_left, bisect_right
from pathlib import Path
from media import probe, decode, emit, np, cv


def load(info, lo, hi, height):
    if hi - lo > 240:
        raise ValueError("窗口超过 240 帧，请减小 --seconds")
    images = [cv.resize(f, (192, height), interpolation=cv.INTER_AREA)
              for f in decode(info, lo, hi, 288)]
    if not images or len(images) != hi - lo:
        raise ValueError("窗口解码不完整，请核对文件和时间戳")
    return images


def features(frames):
    # Compare luma layout and high-frequency structure separately.
    x = np.asarray(frames, np.float32)
    edges = x - np.stack([cv.GaussianBlur(f, (7, 7), 1.4) for f in x])
    level = x.mean(axis=(1, 2))
    return (x - level[:, None, None]).reshape(len(x), -1), edges.reshape(len(x), -1), level


def distance(a, b):
    def contrast(x, y, noise):
        gram = x @ y.T / x.shape[1]
        norm = (x*x).mean(1)[:, None] + (y*y).mean(1)
        return np.clip((norm - 2*gram) / (norm + noise**2), 0, 2)
    layout = contrast(a[0], b[0], 5)
    texture = contrast(a[1], b[1], 2)
    light = abs(a[2][:, None] - b[2])
    return .60*layout + .35*texture + .05*np.minimum(light/40, 1)


def transform(a, b):
    """Feature geometry at analysis resolution, omitting unreliable fits."""
    pts = cv.goodFeaturesToTrack(a, 140, .008, 5)
    if pts is None or len(pts) < 8:
        return None
    nxt, ok, err = cv.calcOpticalFlowPyrLK(a, b, pts, None, winSize=(17, 17))
    mask = (ok[:, 0] > 0) & (err[:, 0] < 22)
    if mask.sum() < 8:
        return None
    mat, inliers = cv.estimateAffinePartial2D(pts[mask], nxt[mask], ransacReprojThreshold=1.6)
    if mat is None or inliers.sum() < max(6, .32*len(pts)):
        return None
    center = np.array(a.shape[::-1]) / 2
    offset = mat @ np.r_[center, 1] - center
    return dict(dx=round(float(offset[0]), 3), dy=round(float(offset[1]), 3),
                angle_deg=round(float(np.degrees(np.arctan2(mat[1, 0], mat[0, 0]))), 3),
                scale=round(float(np.linalg.norm(mat[0, :2])), 5),
                inlier_fraction=round(float(inliers.sum()/len(pts)), 3))


def velocity(frames, pts, i, j):
    if i < 0 or j >= len(frames) or pts[j] <= pts[i]:
        return None
    m = transform(frames[i], frames[j])
    if m:
        return np.array([m["dx"], m["dy"]]) / (pts[j]-pts[i])


def search(left, right, seconds=1.5, top=5, reference=None, keep_tail=False):
    for other in (right, reference):
        if not other:
            continue
        if left["rotation"] != other["rotation"]:
            raise ValueError("素材旋转方向不同，先对齐显示方向")
        ratio = left["width"]*other["height"]/(left["height"]*other["width"])
        if abs(ratio - 1) > .03:
            raise ValueError("宽高比不符，请先确定相同构图或共用裁切范围")
    ta, tb = left["pts"], right["pts"]
    if min(len(ta), len(tb)) < 2 or any(np.any(np.diff(t) <= 0) for t in (ta, tb)):
        raise ValueError("两段视频都应有至少两帧、递增的显示时间")
    off = bisect_left(ta, ta[-1]-seconds)
    height = round(192*left["height"]/left["width"])
    if not 32 <= height <= 576:
        raise ValueError("画幅过窄或过长，请先确定比较区域")
    a = load(left, off, len(ta), height)
    b = load(right, 0, bisect_right(tb, tb[0]+seconds), height)
    if min(len(a), len(b)) < 2:
        raise ValueError("搜索范围不足两帧，请增大 --seconds")
    fa, fb = features(a), features(b)
    cost = distance(fa, fb)
    result = dict(kind="overlap", inputs=[Path(v["path"]).name for v in (left, right)],
                  seconds=seconds, keep_a_tail=keep_tail, analysis_size=[192, height],
                  a_window=[off, len(ta)-1], b_window=[0, len(b)-1],
                  convention="从 0 编号，时间为相对各片首帧的秒，范围含两端。位移按分析画幅。分数越低越接近，仅供选点。",
                  candidates=[], status="no_match")
    priority = cost.copy()
    if reference:
        ref = features(load(reference, 0, 1, height))
        ra, rb = distance(fa, ref)[:, 0], distance(fb, ref)[:, 0]
        result["reference"] = dict(name=Path(reference["path"]).name,
            a_frame=off+int(ra.argmin()), b_frame=int(rb.argmin()),
            a_cost=round(float(ra.min()), 5), b_cost=round(float(rb.min()), 5))
        priority += .5*(ra[:, None]+rb)
    # Consecutive, near-mutual matches are stronger evidence than a lone pair.
    good = ((cost < .155) & (cost <= cost.min(1)[:, None]+.018)
            & (cost <= cost.min(0)+.018))
    spans = {}
    for i, j in zip(*np.where(good)):
        if (i, j) in spans:
            continue
        n = 1
        while i+n < len(a) and j+n < len(b) and good[i+n, j+n]:
            n += 1
        for k in range(n):
            spans[int(i+k), int(j+k)] = int(i), int(j), n
    result["best_pair_cost"] = round(float(cost.min()), 5)
    ranked = []
    for (i, j), (ai, bj, n) in spans.items():
        # Keep the A anchor once, resume after its counterpart in B.
        if j+1 >= len(b) or (keep_tail and i != len(a)-1):
            continue
        loss = float(priority[i, j]) + .006*max(0, 6-n)
        loss += .002*(len(a)-1-i+j) / max(len(a), len(b))
        ranked.append((loss, -i, j))
    if not ranked:
        result["reason"] = "无足够接近的可用锚点。检查方向、构图和搜索范围，保留原段。"
        return result
    ranked.sort()
    choices = []
    for score, neg_i, j in ranked[:max(36, 4*top)]:
        i = -neg_i
        ai, bj, n = spans[i, j]
        geom = transform(a[i], b[j])
        pre = velocity(a, ta[off:], max(0, i-2), i)
        post = velocity(b, tb, j, min(j+2, len(b)-1))
        flags, cosine, speed_ratio = [], None, None
        if pre is not None and post is not None:
            x, y = map(float, (np.linalg.norm(pre), np.linalg.norm(post)))
            if max(x, y) >= 5:
                speed_ratio = round(min(x, y)/max(x, y), 3)
                if speed_ratio < .25:
                    flags.append("speed_change")
                    score += .025
                if min(x, y) >= 3:
                    cosine = round(float(np.clip(pre @ post / (x*y), -1, 1)), 3)
                    if cosine < -.2:
                        flags.append("opposite_motion")
                        score += .05
        else:
            flags.append("motion_uncertain")
            score += .004
        if not geom or min(fa[0][i].std(), fb[0][j].std()) < 5:
            flags.append("low_texture_or_unstable_geometry")
        elif (abs(geom["scale"]-1) > .012 or abs(geom["angle_deg"]) > .8
              or np.hypot(geom["dx"], geom["dy"]) > 1.2):
            flags.append("geometry_shift")
        if n < 3:
            flags.append("short_match")
        if abs(fa[2][i]-fb[2][j]) > 10:
            flags.append("brightness_shift")
        if reference and max(ra[i], rb[j]) > .155:
            flags.append("reference_mismatch")
        if any(np.count_nonzero(line <= float(cost[i, j])+.006) >= 3
               or np.any(np.abs(np.flatnonzero(line <= float(cost[i, j])+.006)-k)>1)
               for line, k in ((cost[i], j), (cost[:, j], i))):
            flags.append("ambiguous_repeat")
        if cv.norm(b[j], b[j+1], cv.NORM_L1)/b[j].size < .3:
            flags.append("possible_hold")
            score += .02
        a_step = ta[off+i]-ta[off+i-1] if off+i else None
        b_step = tb[j+1]-tb[j]
        if ((a_step and abs(a_step-b_step) > .06*max(a_step,b_step))
            or (n > 1 and abs((ta[off+ai+n-1]-ta[off+ai])-(tb[bj+n-1]-tb[bj])) > .025)):
            flags.append("timing_mismatch")
        choices.append(dict(a_frame=off+i, b_frame=j, a_pts=ta[off+i], b_pts=tb[j],
            keep_a_through=off+i, keep_b_from=j+1, resume_b_pts=tb[j+1],
            shared_a=[off+ai, off+ai+n-1], shared_b=[bj, bj+n-1], matched_frames=n,
            cost=round(float(cost[i, j]), 5), rank_cost=round(score, 5),
            mean_luma_change=round(float(fb[2][j]-fa[2][i]), 2),
            geometry=geom, direction_cosine=cosine, slower_to_faster_ratio=speed_ratio,
            flags=flags))
    for c in sorted(choices, key=lambda p: p["rank_cost"]):
        if any(max(abs(c[k]-r[k]) for k in ("a_frame","b_frame")) < 2
               for r in result["candidates"]):
            continue
        result["candidates"].append(c)
        if len(result["candidates"]) >= top:
            break
    best = result["candidates"][0]
    result["status"] = "review" if best["flags"] or best["cost"] > .07 else "overlap"
    result["reason"] = "只在确认同一动作重叠后才跳过重复帧。静止、重复纹理或方向冲突时先看连续画面。"
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("first")
    p.add_argument("second")
    p.add_argument("--seconds", type=float, default=1.5)
    p.add_argument("--top", type=int, default=5)
    p.add_argument("--reference", help="Optional shared anchor image")
    p.add_argument("--keep-a-tail",action="store_true",help="Keep A through its last frame")
    p.add_argument("--output")
    args = p.parse_args()
    if not (0 < args.seconds <= 10 and 1 <= args.top <= 20):
        p.error("use 0 < --seconds <= 10, 1 <= --top <= 20")
    try:
        ref = probe(args.reference) if args.reference else None
        if ref and len(ref["pts"]) != 1:
            raise ValueError("--reference 必须为单张图像")
        emit(search(probe(args.first), probe(args.second), args.seconds, args.top, ref, args.keep_a_tail), args.output)
    except (ValueError, OSError, RuntimeError, cv.error) as e:
        p.error(str(e))


if __name__ == "__main__":
    main()
