"""Compare native-resolution contours after a local warp or between two clean frames."""
import argparse
from contextlib import closing
from itertools import repeat
from pathlib import Path

from analyze_motion import areas
from media import cv, decode_ranges, emit, np, probe


def contours(gray):
    image = cv.GaussianBlur(gray, (5, 5), .9)
    edge = cv.Canny(image, 24, 60, L2gradient=True)
    strength = cv.magnitude(cv.Sobel(image, cv.CV_32F, 1, 0), cv.Sobel(image, cv.CV_32F, 0, 1))
    return edge, strength


def compare(left, right, current):
    """Look for new/doubled edges, displaced outlines and missing fine detail."""
    kernel = np.ones((5, 5), np.uint8)
    a, ga = left
    b, gb = right
    c, gc = current
    # Only expect edges supported by both controls. Allow two pixels of drift.
    stable = (a > 0) & (cv.dilate(b, kernel) > 0)
    n = int(stable.sum())
    ref = max(cv.countNonZero(a), cv.countNonZero(b))
    total = cv.countNonZero(c)
    extra = int(((c > 0) & (cv.dilate(a | b, kernel) == 0)).sum())
    flags = []
    metrics = dict(reference_edges=ref, stable_edges=n, current_edges=total,
                   new_edges=extra, comparable=n >= max(20, .45*ref), cues=flags)
    if not metrics["comparable"]:
        flags.append("共同轮廓不足，人工对照")
        return metrics
    if ref >= 20 and total > 1.35*ref:
        flags.append("边缘增多，查双影")
    lost = int((stable & (cv.dilate(c, kernel) == 0)).sum())
    strength = np.minimum(ga, cv.dilate(gb, kernel))[stable]
    ratio = float(np.median(cv.dilate(gc, kernel)[stable]/np.maximum(strength, 1)))
    metrics.update(lost_edges=lost, edge_strength_ratio=round(ratio,3))
    if lost >= max(8, .12*n) and extra >= max(8, .12*n):
        flags.append("轮廓移位，查弯曲或拉伸")
    elif extra >= max(8, .12*ref) and not flags:
        flags.append("新增轮廓，查重影")
    elif lost >= max(8, .12*n):
        flags.append("局部轮廓缺失")
    if ratio < .65 and (lost < .5*n or total < .6*ref):
        flags.append("边缘变软，查细节融化")
    return metrics


def inspect(args):
    after = probe(args.edit)
    start, end = args.frames
    if not (0 <= start <= end < after["frames"]) or end-start > 239:
        raise ValueError("给出片内连续的 1 至 240 帧，含两端。")
    shape = after["height"], after["width"]
    _, _, boxes = areas(after, shape, args.roi)

    def read(info, ranges):
        for _, frame in decode_ranges(info, ranges, info["width"]):
            yield {name: contours(frame[sl]) for name, sl in boxes.items()}

    def stamps(info, i, j):
        ts = np.asarray(info["pts"][i:j+1])
        if np.any(np.diff(ts) <= 0):
            raise ValueError("指定窗口的显示时间未递增。")
        return ts-ts[0]

    ts = stamps(after, start, end)
    if args.before:
        before = probe(args.before)
        lo = start if args.before_start is None else args.before_start
        hi = lo+end-start
        if not 0 <= lo <= hi < before["frames"]:
            raise ValueError("对照帧越界。")
        if (any(before[k] != after[k] for k in ("width","height","rotation","sar"))
                or np.max(np.abs(stamps(before,lo,hi)-ts)) > .5 / after["fps"]):
            raise ValueError("对照版本的尺寸、方向或帧间时间不匹配，请按动作重新对齐。")
    elif end-start < 2 or args.before_start is not None:
        raise ValueError("两张参照帧之间至少留一帧。仅 --before 模式可指定 --before-start。")

    def controls():
        if args.before:
            for ref in read(before, [(lo, hi+1)]):
                yield ref, ref
        else:
            left, right = read(after, [(start, start+1), (end, end+1)])
            yield from repeat((left, right), end-start-1)

    rows = []
    # A featureless box should not mask useful signals from other regions.
    review_by_region = {k: dict(candidate_frames=[], insufficient_frames=[]) for k in boxes}
    shift = int(args.between)
    with closing(read(after, [(start+shift, end-shift+1)])) as frames, closing(controls()) as refs:
        for i, (f, (a, b)) in enumerate(zip(frames, refs, strict=True), start+shift):
            regions = {k: compare(a[k], b[k], f[k]) for k in boxes}
            for name, result in regions.items():
                if not result["comparable"]:
                    review_by_region[name]["insufficient_frames"].append(i)
                elif result["cues"]:
                    review_by_region[name]["candidate_frames"].append(i)
            rows.append(dict(frame=i, time=after["pts"][i], regions=regions))
    return dict(kind="warp", edit=Path(after["path"]).name, frames=[start,end], regions=args.roi,
                before=Path(before["path"]).name if args.before else None,
                before_start=lo if args.before else None, between=args.between,
                review_by_region=review_by_region,
                review_frames=[r["frame"] for r in rows if any(v["cues"] for v in r["regions"].values())],
                rows=rows, note="复核清单包含疑点及依据不足的帧，按区域分开查看。固定框不跟随物体，需核对原始动作和遮挡。")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("edit")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--before", help="Control cut with the effect disabled")
    mode.add_argument("--between", action="store_true", help="Use the first and last frame as controls")
    p.add_argument("--frames", type=int, nargs=2, required=True, metavar=("FIRST","LAST"))
    p.add_argument("--before-start",type=int,help="Control frame corresponding to FIRST")
    p.add_argument("--roi",required=True,action="append",help="name=x,y,width,height (repeatable)")
    p.add_argument("--output")
    args=p.parse_args()
    try:
        emit(inspect(args),args.output)
    except (ValueError,OSError,KeyError,cv.error) as err:
        p.error(str(err))
