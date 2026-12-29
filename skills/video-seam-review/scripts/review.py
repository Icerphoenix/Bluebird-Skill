"""Decode the exported film and locate possible jumps. An outlier is a review point, not an error."""
import argparse
import json
from pathlib import Path
import re
import subprocess as sp
import cv2 as cv
import numpy as np
from seam import grid,holds

def read(*args):
    return sp.check_output(list(map(str,args)))

def info(path):
    return json.loads(read('ffprobe','-v','error','-show_streams','-of','json',path))['streams']

def signature(f,kind):
    sel={'audio':'a:0','video':'v:0'}[kind]
    stats=read('ffprobe','-v','error','-select_streams',sel,'-show_packets','-show_data_hash','sha256',
               '-show_entries','packet=pts_time,duration_time,data_hash','-of','csv=p=0',f)
    if not stats.strip():raise ValueError('Missing '+kind+' stream')
    return stats

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('video',type=Path)
    p.add_argument('--out',type=Path,required=True,help='new directory')
    p.add_argument('--at',type=int,nargs='+',default=[],help='additional zero-based frame numbers')
    p.add_argument('--same',choices=['audio','video'])
    p.add_argument('--original',type=Path)
    a=p.parse_args()
    if bool(a.same)!=bool(a.original):p.error('Supply both --original and --same.')
    streams=info(a.video)
    v=next(x for x in streams if x['codec_type']=='video')
    audio=next((x for x in streams if x['codec_type']=='audio'),None)
    a.out.mkdir(parents=True,exist_ok=False)
    vf='blackdetect=d=0.14:pic_th=0.98:pix_th=0.04,freezedetect=n=-57dB:d=0.5'
    cmd=['ffmpeg','-nostdin','-v','info','-nostats','-xerror','-i',str(a.video),'-map','0:v:0','-vf',vf]
    if audio:cmd+=['-map','0:a:0','-af','ebur128=peak=true:framelog=verbose']
    log=sp.run(cmd+['-f','null','-'],capture_output=True,check=True).stderr.decode('utf8','replace')
    (a.out/'decode.log').write_text(log,encoding='utf8')
    cmd=['ffmpeg','-v','error','-nostdin','-xerror','-i',str(a.video),'-map','0:v:0',
         '-vf','scale=224:126:flags=area,format=gray','-fps_mode','passthrough','-f','rawvideo','-']
    diff=[0.]
    region=[0.]
    prev=None
    with sp.Popen(cmd,stdout=sp.PIPE) as proc:
        while True:
            raw=proc.stdout.read(224*126)
            if not raw:break
            pic=np.frombuffer(raw,np.uint8).reshape(126,224)
            if prev is not None:
                d=cv.absdiff(prev,pic)
                diff.append(float(d.mean()))
                region.append(float(d[7:100].mean()))
            prev=pic
        if proc.wait():raise RuntimeError('Cannot decode frames.')
    count=len(diff)
    if count<2 or ('nb_frames' in v and int(v['nb_frames'])!=count):
        raise ValueError('Decoded frame count mismatch')
    if any(f<0 or f>=count for f in a.at):p.error('Requested frame is outside the timeline.')
    rows=[]
    for i,d in enumerate(region[1:],1):
        near=region[max(1,i-6):i]+region[i+1:i+7]
        baseline=float(np.median(near)) if near else 0
        if d>max(4.,3*baseline) or d>=10:
            rows.append((i,round(d,2),round(baseline,2)))
    peaks=sorted(x[0] for x in sorted(rows,key=lambda r:r[1],reverse=True)[:24])
    low=holds(region)
    picks=sorted(set(peaks+a.at+[lo+1 for lo,hi in low[:16]]))
    (a.out/'steps.csv').write_text('frame,whole,upper_region\n'+''.join(
        f'{i},{x:.3f},{region[i]:.3f}\n' for i,x in enumerate(diff)),encoding='utf8')
    if picks:
        idx=sorted(set(min(count-1,max(0,i+j)) for i in picks for j in (-5,-1,0,5)))
        w=320
        h=max(2,round(w*v['height']/v['width']))
        select='+'.join(f'eq(n\\,{n})' for n in idx)
        b=read('ffmpeg','-nostdin','-v','error','-xerror','-noautorotate','-i',a.video,'-map','0:v:0',
               '-vf',f'select={select},scale={w}:{h}','-fps_mode','passthrough','-pix_fmt','bgr24',
               '-f','rawvideo','-')
        lookup=dict(zip(idx,np.frombuffer(b,np.uint8).reshape(len(idx),h,w,3)))
        for k in range(0,len(picks),8):
            take=[min(count-1,max(0,i+j)) for i in picks[k:k+8] for j in (-5,-1,0,5)]
            grid([(str(i),lookup[i]) for i in take],a.out/f'cuts-{k//8+1:02}.jpg')
    summary={'frames':count,'fps':v.get('avg_frame_rate'),'canvas':[v['width'],v['height']],
             'video_seconds':v.get('duration'),'audio_seconds':audio.get('duration') if audio else None,
             'events':[s for s in log.splitlines() if 'black_start' in s or 'freeze_' in s],
             'levels':re.findall(r'(?:I:|Peak:)\s+(-?[\d.]+ (?:LUFS|dBFS))',log)[-2:],
             'review_frames':picks,'hold_candidates_inclusive':low,'candidates_frame_delta_local_median':rows}
    if a.same:
        summary[a.same+'_packets_and_times_match']=signature(a.video,a.same)==signature(a.original,a.same)
    (a.out/'report.json').write_text(json.dumps(summary,indent=2),encoding='utf8')
    print({k:v for k,v in summary.items() if k!='candidates_frame_delta_local_median'})
    if a.same and not summary[a.same+'_packets_and_times_match']:
        raise SystemExit('Stream or timestamps differ. Check whether the requested edit permits this.')
if __name__=='__main__':main()
