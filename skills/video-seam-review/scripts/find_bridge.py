"""Locate a forward span between two fixed edit anchors in specified older cuts."""
import argparse
from bisect import bisect_left
from itertools import islice
from pathlib import Path

from find_overlap import distance, features, load
from media import cv, decode, emit, np, probe


def compatible(base, other):
    aspect = base["width"]*other["height"] / (other["width"]*base["height"])
    if (base["rotation"] != other["rotation"] or abs(aspect-1) > .03
            or (base["sar"] or "1:1") != (other["sar"] or "1:1")):
        raise ValueError("方向、画幅或像素比例不同。")
    if other["frames"] < 2 or np.any(np.diff(other["pts"]) <= 0):
        raise ValueError("需要显示时间递增的视频。")


def match_costs(old, anchors, height):
    # Stream old cuts once. Retain only six distances per frame, not full images.
    parts = []
    stream = decode(old, 0, old["frames"], 288)
    while batch := list(islice(stream, 32)):
        samples = [cv.resize(im, (192, height), interpolation=cv.INTER_AREA) for im in batch]
        parts.append(distance(anchors, features(samples)))
    return np.concatenate(parts, axis=1)


def endpoint(costs):
    # Row 0 is the anchor. Remaining rows are its neighbours going away from the join.
    context = np.zeros_like(costs[0])
    for k, line in enumerate(costs[1:], 1):
        context += np.r_[np.full(k, .25), line[:-k]].clip(max=.25)
    rank = costs[0] + .2*context/max(1, len(costs)-1)
    rank[costs[0] > .155] = np.inf
    return rank


def candidate(old, costs, split, limit, flags):
    pts = old["pts"]
    a = endpoint(costs[:split][::-1])
    b = endpoint(costs[split:, ::-1])[::-1]
    best = None
    for j in np.flatnonzero(np.isfinite(b[2:]))+2:
        j = int(j)
        # Keep A and B once. The old footage starts AFTER i and ends BEFORE j.
        lo = max(0, bisect_left(pts, pts[j]-limit-1e-8)-1)
        if lo >= j-1:
            continue
        i = lo + int(np.argmin(a[lo:j-1]))
        if np.isfinite(a[i]):
            key = float(a[i]+b[j]), pts[j]-pts[i+1], i, j
            if best is None or key < best:
                best = key
    if best is None:
        return None
    score, duration, i, j = best
    risks = list(flags)
    for side, idx, seq, step in (("A", i, costs[:split][::-1], -1),
                                 ("B", j, costs[split:], 1)):
        if seq[0,idx] > .07:
            risks.append(side+"_weak")
        if np.count_nonzero(seq[0] <= seq[0,idx]+.006) > 1:
            risks.append(side+"_ambiguous")
        if len(seq)<2 or not 0 <= idx+step < len(pts) or seq[1,idx+step] > .155:
            risks.append(side+"_context_uncertain")
        elif seq[1,idx-step]+.006 < seq[1,idx+step]:
            risks.append(side+"_possible_reversal")
    return dict(matched_frames=[i,j], start_frame=i+1, end_exclusive=j,
                start_s=pts[i+1], end_s=pts[j], duration_s=round(duration,6),
                costs=[round(float(costs[k,t]),5) for k,t in ((split-1,i),(split,j))],
                rank=round(score,6), flags=risks)


def search(args):
    left, right = probe(args.left), probe(args.right)
    compatible(left, left)
    compatible(left, right)
    height = round(192*left["height"]/left["width"])
    i = left["frames"]-1 if args.left_frame is None else args.left_frame
    j = args.right_frame
    if not (32 <= height <= 576 and 0 <= i < left["frames"] and 0 <= j < right["frames"]):
        raise ValueError("画幅或指定帧号越界。")
    before = load(left, max(0,i-2), i+1, height)
    after = load(right, j, min(j+3,right["frames"]), height)
    anchors = features(before+after)
    flags = []
    if min(before[-1].std(),after[0].std()) < 5:
        flags.append("low_texture")
    hits, missed, skipped = [], [], []
    for label in dict.fromkeys(args.versions):
        try:
            old = probe(label)
            compatible(left, old)
            risks = flags.copy()
            if any(abs(old["fps"]/s["fps"]-1)>.01 or s["irregular"] for s in (left,right,old)):
                risks.append("check_timing")
            entry = candidate(old, match_costs(old,anchors,height), len(before), args.max_seconds, risks)
            if entry:
                hits.append(dict(version=label, **entry))
            else:
                missed.append(label)
        except (OSError, ValueError, KeyError, cv.error) as error:
            skipped.append(dict(version=label, reason=str(error)))
    hits.sort(key=lambda x:(bool(x["flags"]),x["rank"],x["duration_s"]))
    return dict(kind="bridge", left=Path(args.left).name, right=Path(args.right).name,
                keep_left_through=i, keep_right_from=j, candidates=hits,
                no_pair=missed, skipped=skipped,
                convention="只列待复核的正序片段。帧号从 0 起，旧版取 [start_frame, end_exclusive)，两端锚帧由 A、B 保留。")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("left")
    cli.add_argument("right")
    cli.add_argument("versions",nargs="+",help="Local older cuts of the same scene")
    cli.add_argument("--left-frame",type=int,help="Last retained A frame, default last frame")
    cli.add_argument("--right-frame",type=int,default=0,help="First retained B frame")
    cli.add_argument("--max-seconds",type=float,default=float("inf"))
    cli.add_argument("--output")
    args = cli.parse_args()
    if not args.max_seconds > 0:
        cli.error("--max-seconds 应为正数。")
    try:
        emit(search(args), args.output)
    except (ValueError, OSError, KeyError, cv.error) as exc:
        cli.error(str(exc))
