"""Compare native-resolution contours after a local warp or between two clean frames."""
import argparse
from contextlib import closing
from itertools import repeat
from pathlib import Path

from analyze_motion import areas, vectors
from media import cv, decode_ranges, emit, np, probe


def contours(gray):
    image = cv.GaussianBlur(gray, (5, 5), .9)
    edge = cv.Canny(image, 24, 60, L2gradient=True)
    strength = cv.magnitude(cv.Sobel(image, cv.CV_32F, 1, 0), cv.Sobel(image, cv.CV_32F, 0, 1))
    return edge, strength


def local_change(stable, missing, added):
    """A small bend may affect too little of the entire moving box."""
    h, w = stable.shape
    for y in (0, h//4, h//2):
        for x in (0, w//4, w//2):
            sl = np.s_[y:y+(h+1)//2, x:x+(w+1)//2]
            support = int(stable[sl].sum())
            moved = min(int(missing[sl].sum()), int(added[sl].sum()))
            if support >= 20 and moved >= max(8, .2*support):
                return True
    return False


def compare(left, right, current, tracked=False):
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
    added = (c > 0) & (cv.dilate(a | b, kernel) == 0)
    extra = int(added.sum())
    flags = []
    metrics = dict(reference_edges=ref, stable_edges=n, current_edges=total,
                   new_edges=extra, comparable=n >= max(20, .45*ref), cues=flags)
    if not metrics["comparable"]:
        flags.append("共同轮廓不足，人工对照")
        return metrics
    if ref >= 20 and total > 1.35*ref:
        flags.append("边缘增多，查双影")
    missing = stable & (cv.dilate(c, kernel) == 0)
    lost = int(missing.sum())
    strength = np.minimum(ga, cv.dilate(gb, kernel))[stable]
    ratio = float(np.median(cv.dilate(gc, kernel)[stable]/np.maximum(strength, 1)))
    metrics.update(lost_edges=lost, edge_strength_ratio=round(ratio,3))
    if tracked and lost > .9*n and (total < .2*ref or ratio < .2):
        metrics.update(comparable=False, cues=["目标轮廓难以辨认，核对遮挡、失焦或缺失"])
        return metrics
    if lost >= max(8, .12*n) and extra >= max(8, .12*n):
        flags.append("轮廓移位，查弯曲或拉伸")
    elif tracked and min(lost, extra) >= 8 and local_change(stable, missing, added):
        flags.append("局部轮廓移位，查变形或遮挡")
    elif extra >= max(8, .12*ref) and not flags:
        flags.append("新增轮廓，查重影")
    elif lost >= max(8, .12*n):
        flags.append("局部轮廓缺失")
    if ratio < .65 and (lost < .5*n or total < .6*ref):
        flags.append("边缘变软，查细节融化")
    return metrics


def sample(frame, matrix, size):
    """Map coordinates in a reference patch to original coded pixels."""
    return cv.warpAffine(frame, matrix[:2], size, flags=cv.INTER_LINEAR | cv.WARP_INVERSE_MAP)


def rect(sl):
    ys, xs = sl
    return xs.start, ys.start, xs.stop, ys.stop


def fit(p, q, count, area):
    """Reject sparse, inconsistent or clustered matches. Score is a heuristic."""
    if len(p) < 8:
        return None
    m, keep = cv.estimateAffine2D(p, q, ransacReprojThreshold=1.8, maxIters=600)
    if m is None or not np.isfinite(m).all():
        return None
    pts = p[keep.ravel() > 0]
    frac = len(pts) / len(p)
    spread = cv.contourArea(cv.convexHull(pts)) / area if len(pts) >= 3 else 0
    if len(pts) < max(8, .12 * count) or frac < .6 or spread < .035:
        return None
    quality = frac * min(1., len(pts) / 24) * min(1., spread / .25) * min(1., len(pts) / (.5 * count))
    if quality < .15:
        return None
    return np.vstack((m, [0., 0., 1.])), len(pts), round(quality, 3)


class RegionTrack:
    """Register a local plane to its initial view. Keep the measurement independent."""

    def __init__(self, first, box, anchor, exclude):
        h, w = first.shape
        x, y, r, b = rect(box)
        self.corners = np.float32([[x,y], [r-1,y], [r-1,b-1], [x,b-1]])
        self.origin = np.float64([[1,0,x], [0,1,y], [0,0,1]])
        self.size = (r-x, b-y)
        if anchor is not None:
            u, v, right, bottom = rect(anchor)
        elif exclude:
            pad = max(56, min(r-x, b-y) // 2)
            u, v, right, bottom = max(0,x-pad), max(0,y-pad), min(w,r+pad), min(h,b+pad)
        else:
            u, v, right, bottom = x, y, r, b
        # Limit the tracking cost only. Contour checks use the original resolution.
        step = max(1., (right-u)/720, (bottom-v)/720)
        self.basis = np.float64([[step,0,u], [0,step,v], [0,0,1]])
        self.inv = np.linalg.inv(self.basis)
        self.dims = (round((right-u)/step), round((bottom-v)/step))
        self.ref = sample(first, self.basis, self.dims)
        self.mask = np.full(self.ref.shape, 255, np.uint8)
        # Leave half an LK window around held-out areas.
        for other in exclude:
            a, d, c, e = rect(other)
            cv.rectangle(self.mask, (int((a-u)/step)-12, int((d-v)/step)-12),
                         (int((c-u)/step)+12, int((e-v)/step)+12), 0, -1)
        self.last = np.eye(3)
        self.mask_area = cv.countNonZero(self.mask)
        if anchor is not None and not self.mask_area:
            raise ValueError("参照框需覆盖检测区域之外可跟踪的纹理，请扩大或移动 --anchor。")
        self.key = None
        self.lost = False

    def locate(self, frame):
        if not self.mask_area:
            return None
        # Predict from the previous good pose, but refine against the original features.
        for wide in (False, True):
            guess = self.recover(frame) if wide else self.last
            if guess is None:
                break
            flow = vectors(self.ref, sample(frame, guess @ self.basis, self.dims), self.mask)
            result = fit(*flow, self.mask_area) if flow is not None else None
            if result is None:
                continue
            motion, support, score = result
            mat = guess @ self.basis @ motion @ self.inv
            hi, lo = np.linalg.svd(mat[:2,:2], compute_uv=False)
            if np.linalg.det(mat[:2,:2]) > 0 and lo >= .25 and hi <= 4 and hi <= 2*lo:
                return mat, support, score, wide
        return None

    def recover(self, frame):
        """A wider search only proposes a pose. Optical flow must confirm it."""
        orb = cv.ORB_create(nfeatures=2400, edgeThreshold=12, fastThreshold=10)
        if self.key is None:
            self.key = orb.detectAndCompute(self.ref, self.mask)
        src, descriptors = self.key
        if descriptors is None or len(src) < 8:
            return None
        factor = min(1., 1/self.basis[0,0], 1920/max(frame.shape))
        image = cv.resize(frame, None, fx=factor, fy=factor, interpolation=cv.INTER_AREA) if factor < 1 else frame
        dst, found = orb.detectAndCompute(image, None)
        if found is None or len(dst) < 8:
            return None
        matches = cv.BFMatcher(cv.NORM_HAMMING).knnMatch(descriptors, found, k=2)
        good = [a for a,b in matches if a.distance < .72*b.distance]
        if len({a.trainIdx for a in good}) < 8:
            return None
        p = np.float32([src[a.queryIdx].pt for a in good])
        q = np.float32([dst[a.trainIdx].pt for a in good])
        result = fit(p, q, len(p), self.mask_area)
        if result:
            return np.diag([1/factor,1/factor,1.]) @ result[0] @ self.inv

    def update(self, frame, first):
        res = (np.eye(3), 0, None, False) if first else self.locate(frame)
        if res is None:
            self.lost = True
            return None, dict(state="lost", confidence=0, corners=None)
        mat, support, score, wide = res
        points = self.corners @ mat[:2, :2].T + mat[:2, 2]
        state = "initial" if first else ("reacquired" if self.lost or wide else "tracked")
        self.lost = False
        self.last = mat
        moved = float(np.linalg.norm(points - self.corners, axis=1).max())
        meta = dict(state=state, confidence=score, inliers=support,
                    corners=points.round(2).tolist(), max_shift=round(moved,2))
        if (points < -.01).any() or (points > np.array(frame.shape[::-1]) - 1 + .01).any():
            meta["state"] = "outside"
            self.lost = True
            return None, meta
        return mat @ self.origin, meta


def tracked_frames(args, after, before, lo, boxes, anchors, endpoints):
    start, end = args.frames
    tracks = {}
    ends = {}
    moving = set(boxes) if args.tracking == "follow" else set()

    def update(frame):
        initial = not tracks
        if initial:
            for name, sl in boxes.items():
                # The unedited clip can supply the features inside the box. On
                # edited footage hold out every measured region, including peers.
                exclude = list(boxes.values()) if args.between or name in anchors else []
                tracks[name] = RegionTrack(frame, sl, anchors.get(name), exclude)
        poses = {name: tr.update(frame, initial) for name, tr in tracks.items()}
        # Once motion exceeds small registration jitter, keep following.
        for name, (pose, info) in poses.items():
            if pose is not None and info["max_shift"] > 1.5:
                moving.add(name)
        return poses

    def extract(image, name, pose):
        if name not in moving:
            return contours(image[boxes[name]])
        return contours(sample(image, pose, tracks[name].size))

    def inspect_frame(image, poses, ref=None):
        results = {}
        for name, (pose, info) in poses.items():
            info["mode"] = "follow" if name in moving else "fixed"
            if pose is None:
                info["mode"] = None
            if pose is None or (ref is None and name not in ends):
                reason = "跟踪丢失或检测框出界" if pose is None else "尾帧未能定位同一区域"
                result = dict(comparable=False, cues=[reason])
            else:
                if ref is None:
                    a, b = ends[name]
                else:
                    a = b = extract(ref, name, pose)
                result = compare(a, b, extract(image, name, pose), tracked=True)
            results[name] = dict(result, tracking=info)
        return results

    if before:
        # Use exactly the same map on both clips. Never fit away the edit.
        refs = decode_ranges(before, [(lo, lo+end-start+1)], before["width"])
        frames = decode_ranges(after, [(start, end+1)], after["width"])
        with closing(frames), closing(refs):
            for (i, frame), (_, ref) in zip(frames, refs, strict=True):
                yield i, inspect_frame(frame, update(ref), ref)
        return

    # Keep small poses, not a whole window of full-resolution frames. Both
    # endpoints must be known before testing any intermediate contours.
    path = {}
    with closing(decode_ranges(after, [(start, end+1)], after["width"])) as frames:
        for i, frame in frames:
            if i == start:
                first = frame
            path[i] = update(frame)
    for name, (pose, last_meta) in path[end].items():
        start_pose, start_meta = path[start][name]
        endpoints[name] = dict(first=start_meta, last=last_meta)
        if pose is not None:
            ends[name] = extract(first, name, start_pose), extract(frame, name, pose)
    with closing(decode_ranges(after, [(start+1, end)], after["width"])) as frames:
        for i, image in frames:
            yield i, inspect_frame(image, path[i])


def inspect(args):
    after = probe(args.edit)
    start, end = args.frames
    if not (0 <= start <= end < after["frames"]) or end-start > 239:
        raise ValueError("给出片内连续的 1 至 240 帧，含两端。")
    shape = after["height"], after["width"]
    _, _, boxes = areas(after, shape, args.roi)
    tracking = getattr(args, "tracking", "fixed")
    _, _, anchors = areas(after, shape, getattr(args, "anchor", []) or [])
    if anchors and (tracking == "fixed" or not anchors.keys() <= boxes.keys()):
        raise ValueError("参照框需要同名 --roi 和 --tracking auto 或 follow。")
    before = lo = None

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

    def fixed_frames():
        shift = int(args.between)
        with closing(read(after, [(start+shift, end-shift+1)])) as frames, closing(controls()) as refs:
            for i, (f, (a, b)) in enumerate(zip(frames, refs, strict=True), start+shift):
                yield i, {k: compare(a[k], b[k], f[k]) for k in boxes}

    endpoints = {}
    if tracking == "fixed":
        frames = fixed_frames()
    else:
        frames = tracked_frames(args, after, before, lo, boxes, anchors, endpoints)
    with closing(frames):
        for i, regions in frames:
            for name, result in regions.items():
                if not result["comparable"]:
                    review_by_region[name]["insufficient_frames"].append(i)
                elif result["cues"]:
                    review_by_region[name]["candidate_frames"].append(i)
            rows.append(dict(frame=i, time=after["pts"][i], regions=regions))
    extra = {}
    note = "固定框不跟随物体，需核对原始动作和遮挡。"
    if tracking != "fixed":
        extra = dict(tracking=tracking, anchors=getattr(args, "anchor", []) or [])
        if endpoints:
            extra["tracking_endpoints"] = endpoints
        note = "跟踪框以首帧为准，原图坐标见 tracking.corners。跟丢、出界或重新定位时核对原画。"
    return dict(kind="warp", edit=Path(after["path"]).name, frames=[start,end], regions=args.roi,
                before=Path(before["path"]).name if args.before else None,
                before_start=lo if args.before else None, between=args.between,
                review_by_region=review_by_region,
                review_frames=[r["frame"] for r in rows if any(v["cues"] for v in r["regions"].values())],
                rows=rows, note="复核清单包含疑点及依据不足的帧，按区域分开查看。" + note, **extra)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("edit")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--before", help="Control cut with the effect disabled")
    mode.add_argument("--between", action="store_true", help="Use the first and last frame as controls")
    p.add_argument("--frames", type=int, nargs=2, required=True, metavar=("FIRST","LAST"))
    p.add_argument("--before-start",type=int,help="Control frame corresponding to FIRST")
    p.add_argument("--roi",required=True,action="append",help="name=x,y,width,height (repeatable)")
    p.add_argument("--tracking", choices=("fixed", "auto", "follow"), default="fixed",
                   help="Keep fixed boxes (default), follow motion automatically, or always follow")
    p.add_argument("--anchor", action="append", default=[], metavar="NAME=X,Y,W,H",
                   help="Same-plane tracking reference for a named ROI, in first-frame pixels")
    p.add_argument("--output")
    args=p.parse_args()
    try:
        emit(inspect(args),args.output)
    except (ValueError,OSError,KeyError,cv.error) as err:
        p.error(str(err))
