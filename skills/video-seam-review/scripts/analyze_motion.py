"""Trace display-frame motion around one or more joins, or over a complete clip."""
import argparse
from collections import deque
import math
import sys
from media import probe, decode, emit, np, cv


def vectors(a, b, mask=None):
    """LK flow with round-trip rejection. Distinguish low evidence from stillness."""
    p = cv.goodFeaturesToTrack(a, 360, .003, 7, mask=mask, blockSize=5)
    if p is None or len(p) < 6:
        return None
    opt = dict(winSize=(23,23), maxLevel=3)
    q,s,err = cv.calcOpticalFlowPyrLK(a,b,p,None,**opt)
    back,t,_ = cv.calcOpticalFlowPyrLK(b,a,q,None,**opt)
    ok = ((s[:,0]>0) & (t[:,0]>0) & (err[:,0]<22) &
          (np.linalg.norm((p-back)[:,0], axis=1)<1.5) &
          (q[:,0,0]>=0) & (q[:,0,0]<b.shape[1]) & (q[:,0,1]>=0) & (q[:,0,1]<b.shape[0]))
    if ok.sum() < 6:
        return None
    return p[ok,0], q[ok,0], len(p)


def displacement(a, b, sx, sy):
    data = vectors(a,b)
    if data is None:
        return dict(dx=None, dy=None, confidence=0, tracks=0)
    p,q,n = data
    h,w = a.shape
    m,mask = cv.estimateAffinePartial2D(p,q,ransacReprojThreshold=1.45)
    if m is None or mask.sum() < 5:
        return dict(dx=None, dy=None, confidence=0, tracks=len(p))
    center = np.array([w/2,h/2])
    shift = m[:,:2] @ center + m[:,2] - center
    med = np.median(q-p, axis=0)
    scale = np.linalg.norm(m[0,:2])
    spread = np.ptp(p[mask[:,0]>0],axis=0) / [w,h]
    confidence = min(1., float(mask.sum()) / 24) * float(mask.sum())/n
    confidence *= min(1., math.sqrt(np.prod(spread))*2.5)
    # If the fitted centre is an extrapolation from a small moving surface, prefer median flow.
    x,y = shift if confidence >= .25 and .75<scale<1.33 else med
    return dict(dx=round(float(x*sx),3),dy=round(float(y*sy),3),
                median_dx=round(float(med[0]*sx),3), median_dy=round(float(med[1]*sy),3),
                rotation_deg=round(math.degrees(math.atan2(m[1,0],m[0,0])),3),
                zoom_pct=round((scale-1)*100,3),confidence=round(confidence,3),tracks=len(p))


def areas(info, shape, boxes):
    h,w = shape
    sx,sy = info["width"]/w, info["height"]/h
    result = {}
    for raw in boxes:
        label,sep,coords = raw.partition("=")
        if not sep or not label or label in result:
            raise ValueError("--roi 名称=x,y,宽,高，每个名称只用一次。")
        x,y,b,d = map(int,coords.split(","))
        if min(x,y)<0 or min(b,d)<=0 or x+b>info["width"] or y+d>info["height"]:
            raise ValueError("区域越界。")
        l,r,t,u=round(x/sx),round((x+b)/sx),round(y/sy),round((y+d)/sy)
        if min(r-l,u-t)<20:
            raise ValueError("缩小后区域边长不足 20 像素，请增大 --width 或扩大区域。")
        result[label]=np.s_[t:u,l:r]
    return sx,sy,result


def measure(info, start, stop, width, boxes):
    rows=[]
    prev=None
    recent=deque(maxlen=9)
    prev_small=None
    for i,frame in enumerate(decode(info,start,stop,min(info["width"],width),color=True),start):
        a=cv.cvtColor(frame,cv.COLOR_BGR2GRAY)
        small=cv.resize(frame,(128,72),interpolation=cv.INTER_AREA)
        stamp=info["pts"][i]
        r=dict(frame=i,time=round(stamp,7),mad=None,dx=None,dy=None,confidence=0,
               brightness=round(cv.mean(a)[0],2), regions={})
        if prev is None:
            sx,sy,rois=areas(info,a.shape,boxes)
        else:
            dt=stamp-info["pts"][i-1]
            diff=cv.absdiff(prev,a)
            tile=cv.resize(diff,(16,9),interpolation=cv.INTER_AREA)
            _,peak,_,xy=cv.minMaxLoc(tile)
            r.update(displacement(prev,a,sx,sy))
            r.update(dt=round(dt,8),mad=round(cv.mean(diff)[0],3),
                     color_delta=round(sum(cv.mean(cv.absdiff(small,prev_small))[:3])/3,3),
                     tile_mad=peak,tile=list(xy))
            if r["dx"] is not None and dt>0:
                r['speed']=round(math.hypot(r['dx'],r['dy'])/dt,2)
            for name,sl in rois.items():
                r["regions"][name]=dict(mad=round(cv.mean(diff[sl])[0],3),
                                       **displacement(prev[sl],a[sl],sx,sy))
            # Look for a return to an earlier image after an excursion (A-B-A or similar).
            if len(recent)>=2:
                dist,index=min((round(sum(cv.mean(cv.absdiff(small,z))[:3])/3,3),k)
                               for k,z in list(recent)[:-1])
                if dist < .7*r["color_delta"]:
                    r.update(return_frame=index,return_mad=dist)
        recent.append((i,small))
        rows.append(r)
        prev,prev_small=a,small
    return rows


def parser(full=False):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("video")
    p.add_argument("--width",type=int,default=480,help="Analysis width, 240..1280 coded pixels")
    p.add_argument("--roi",action="append",default=[],help="name=x,y,width,height (coded pixels, repeatable)")
    p.add_argument("--cut",type=int,action="append",default=[],help="First incoming zero-based frame")
    p.add_argument("--cut-time",type=float,action="append",default=[],help="Nearest displayed frame, seconds from first")
    if not full:
        where=p.add_mutually_exclusive_group()
        where.add_argument("--at",type=float,help="Window centre in seconds")
        where.add_argument("--frame",type=int,help="Window centre in frames")
        p.add_argument("--radius",type=float,default=1.5,help="Window half-length in seconds")
    p.add_argument("--output",help="New local JSON, default stdout")
    return p


def inspect_clip(args,full=False):
    info=probe(args.video)
    if info["frames"]<2 or not 240<=args.width<=1280:
        raise ValueError("请提供至少 2 帧视频，分析宽度 240 至 1280。")
    pts=np.asarray(info["pts"])
    def nearest(t):
        if not 0<=t<info['duration']:
            raise ValueError("指定的秒数超出视频范围。")
        return int(np.argmin(abs(pts-t)))
    cuts=set(args.cut+[nearest(t) for t in args.cut_time])
    lo,hi=0,len(pts)
    if not full and (args.at is not None or args.frame is not None):
        n=nearest(args.at) if args.at is not None else args.frame
        if not 0<=n<len(pts) or not math.isfinite(args.radius) or args.radius<=0:
            raise ValueError("请检查中心帧与时间窗。")
        ids=np.flatnonzero(abs(pts-pts[n])<=args.radius+1e-8)
        lo,hi=int(ids.min()),int(ids.max()+1)
        if hi-lo<2:
            raise ValueError("窗口太窄。")
        cuts.add(n)
    if any(not lo<=k<hi for k in cuts):
        raise ValueError("指定的接点超出分析范围。")
    rows=measure(info,lo,hi,args.width,args.roi)
    meta={k:v for k,v in info.items() if k not in ("pts","path")}
    return dict(kind="scan" if full else "motion",media=meta,cuts=sorted(cuts),
                regions=args.roi,analysis_width=min(info['width'],args.width),
                events=[],rows=rows,audio={"notes":["本次仅分析画面。"]}),info


if __name__=="__main__":
    try:
        args=parser().parse_args()
        result,_=inspect_clip(args)
        from anomalies import detect
        result["events"]=detect(result)
        emit(result,args.output)
    except (OSError,ValueError,KeyError,cv.error) as e:
        sys.exit(f"analyze_motion: {e}")
