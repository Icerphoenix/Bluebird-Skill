"""Map a short edited range back to a known region in its source, without imposing order."""
import argparse
from pathlib import Path
from find_overlap import load, features, distance
from media import probe, emit, np, cv


def trace(source, edit, src_center, edit_center, radius, padding):
    w,h = source["width"],source["height"]
    height = round(192*h/w)
    if (not 32 <= height <= 576 or source["rotation"] != edit["rotation"]
            or abs(w*edit["height"]/(h*edit["width"])-1) > .03):
        raise ValueError("画幅或方向不适合逐帧回查。")
    def window(clip, center, radius):
        if not 0 <= center < clip["frames"]:
            raise ValueError("中心帧超出视频范围。")
        lo,hi = max(0,center-radius),min(clip["frames"],center+radius+1)
        return lo,load(clip,lo,hi,height)
    a, originals=window(source,src_center,radius+padding)
    b, edits=window(edit,edit_center,radius)
    if min(len(originals),len(edits)) < 2:
        raise ValueError("需要两段视频。")
    sf, ef = features(originals),features(edits)
    costs = distance(ef,sf)
    rows=[]
    for i, line in enumerate(costs):
        j,second = np.argsort(line,kind="stable")[:2]
        j=int(j)
        cost=float(line[j])
        # Retain weak nearest neighbours as clues but never infer skipped frames from them.
        flags=[]
        if cost>.07:
            flags.append("weak_match")
        if line[second] <= cost*1.15+.0002 or ef[0][i].std()<5:
            flags.append("ambiguous")
        if j in (0,len(originals)-1) and 0<a+j<source["frames"]-1:
            flags.append("edge_of_window")
        r=dict(frame=b+i,time=edit["pts"][b+i],source_frame=a+j,
               source_time=source["pts"][a+j],cost=round(cost,6),
               alternative=a+int(second),flags=flags)
        if i and not flags and not rows[-1]["flags"]:
            prev=rows[-1]
            delta=r["source_frame"]-prev["source_frame"]
            discrepancy=(r["source_time"]-prev["source_time"])-(r["time"]-prev["time"])
            r["source_step"]=delta
            if delta<=0:
                r["cue"]="回跳" if delta<0 else "重复"
            elif abs(discrepancy)>.55/min(source["fps"],edit["fps"]):
                r["cue"]="时间步幅有变化"
        rows.append(r)
    return dict(kind="trace",source=Path(source["path"]).name,edit=Path(edit["path"]).name,
                source_window=[a,a+len(originals)-1],edit_window=[b,b+len(edits)-1],
                convention="独立搜索相似帧。带 flags 的映射需人工定位。变速和抽帧也会改变时间步幅。",
                cues=[r for r in rows if r.get("cue")],rows=rows)


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source")
    p.add_argument("edit")
    p.add_argument("--source-frame",type=int,required=True)
    p.add_argument("--frame",type=int,required=True)
    p.add_argument("--radius",type=int,default=12)
    p.add_argument("--padding",type=int,default=12,help="Extra source search frames on each side")
    p.add_argument("--output")
    args=p.parse_args()
    if args.radius < 1 or args.padding<0 or args.radius+args.padding>119:
        p.error("radius ≥ 1, padding ≥ 0, radius + padding ≤ 119")
    try:
        emit(trace(probe(args.source),probe(args.edit),args.source_frame,args.frame,
                   args.radius,args.padding),args.output)
    except (OSError, ValueError, KeyError, cv.error) as exc:
        p.error(str(exc))
