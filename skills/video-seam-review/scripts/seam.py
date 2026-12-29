"""Diagnose A tail to B head. Optionally fit a short, near-matching CFR seam."""
import argparse
import json
import subprocess as sp
from fractions import Fraction
from pathlib import Path

import cv2 as cv
import numpy as np


def probe(path):
    cmd = ['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(path)]
    streams = json.loads(sp.check_output(cmd))['streams']
    v = next(s for s in streams if s['codec_type'] == 'video')
    audio = [s for s in streams if s['codec_type'] == 'audio']
    if len(audio) > 1:
        raise ValueError('Select one audio stream per clip before joining.')
    if any(x.get('rotation', 0) for x in v.get('side_data_list', [])):
        raise ValueError('Bake rotation first.')
    if v.get('sample_aspect_ratio', '1:1') not in ('1:1', 'N/A'):
        raise ValueError('Use square pixels before matching.')
    if v.get('color_transfer') in ('smpte2084', 'arib-std-b67') or v['pix_fmt'] not in (
            'yuv420p','yuv422p','yuv444p','yuvj420p','gbrp','bgr0','rgb24','bgr24','nv12'):
        raise ValueError('This helper expects 8-bit SDR without alpha.')
    fps = Fraction(v['r_frame_rate'])
    if fps <= 0 or fps > 120:
        raise ValueError('Check the input frame rate.')
    ts = sp.check_output(['ffprobe','-v','error','-select_streams','v:0','-show_frames',
        '-show_entries','frame=best_effort_timestamp_time','-of','json',str(path)])
    pts = np.array([float(f['best_effort_timestamp_time']) for f in json.loads(ts)['frames']])
    if len(pts) < 2 or np.max(abs(pts - pts[0] - np.arange(len(pts))/float(fps))) > .002:
        raise ValueError('Need two or more consecutive CFR frames. Conform VFR explicitly first.')
    if audio and abs(float(audio[0].get('start_time',pts[0]))-pts[0]) > .01:
        raise ValueError('Align the audio and video starting timestamps first.')
    return (v['width'],v['height']),fps,len(pts),bool(audio)


def frames(path, wh, lo, hi):
    cmd = ['ffmpeg','-nostdin','-v','error','-xerror','-i',str(path),'-map','0:v:0',
           '-vf',f'trim=start_frame={lo}:end_frame={hi}', '-fps_mode','passthrough',
           '-pix_fmt','bgr24','-f','rawvideo','-']
    w,h = wh
    with sp.Popen(cmd,stdout=sp.PIPE) as p:
        for _ in range(hi-lo):
            buf = p.stdout.read(w*h*3)
            if len(buf) != w*h*3:
                raise ValueError('Unexpected frame count.')
            yield np.frombuffer(buf,np.uint8).reshape(h,w,3)
        if p.wait():
            raise RuntimeError('FFmpeg decode failed')


def diff(a,b):
    return round(float(cv.absdiff(a,b).mean()),4)


def holds(steps):
    # Index i measures the transition from frame i-1 into frame i.
    groups=[]
    for i in range(1,len(steps)):
        near=steps[max(1,i-6):i]+steps[i+1:i+7]
        med=float(np.median(near)) if near else 0.
        if steps[i]<=.02 or (med>=.45 and steps[i]<min(.8,med*.30)):
            if groups and groups[-1][1]==i-1:
                groups[-1][1]=i
            else:
                groups.append([i-1,i])
    return [[lo,hi] for lo,hi in groups if hi-lo>=2 or steps[hi]<=.02]


def grid(images, out):
    tw=280
    th=max(2,round(tw*images[0][1].shape[0]/images[0][1].shape[1]))
    tiles=[]
    for label,x in images:
        tile=cv.copyMakeBorder(cv.resize(x,(tw,th),interpolation=cv.INTER_AREA),
                               25,0,0,0,cv.BORDER_CONSTANT)
        cv.putText(tile,label,(6,18),cv.FONT_HERSHEY_SIMPLEX,.48,(245,245,245),1,cv.LINE_AA)
        tiles.append(tile)
    while len(tiles)%4:
        tiles.append(np.zeros_like(tiles[0]))
    pic=np.vstack([np.hstack(tiles[i:i+4]) for i in range(0,len(tiles),4)])
    cv.imencode('.jpg',pic,[cv.IMWRITE_JPEG_QUALITY,93])[1].tofile(str(out))


def correction(anchor,first):
    gray=lambda x:cv.cvtColor(x,cv.COLOR_BGR2GRAY)
    # Destination A coordinates sample source B. Reversing this sign doubles drift.
    dis=cv.DISOpticalFlow_create(cv.DISOPTICAL_FLOW_PRESET_MEDIUM)
    dis.setFinestScale(1)
    motion=dis.calc(gray(anchor),gray(first),None)
    m=cv.GaussianBlur(motion,(0,0),1.6)
    yy,xx=np.indices(anchor.shape[:2],dtype='f')
    def warp(img,v):
        return cv.remap(img,xx+m[:,:,0]*v,yy+m[:,:,1]*v,cv.INTER_CUBIC,
                        borderMode=cv.BORDER_REFLECT_101)
    test=warp(first,1.)
    offset=np.clip(np.median((anchor[::4,::4].astype('f')-test[::4,::4]),axis=(0,1)),-12,12)
    def fix(img,i,n):
        if i==0:
            return anchor
        if i>=n:
            return img
        t=i/n
        w=1-t*t*(3-2*t)
        return np.clip(warp(img,w).astype('f')+offset*w+.5,0,255).astype('uint8')
    fitted=np.clip(test.astype('f')+offset+.5,0,255).astype('uint8')
    info={'before_mae':diff(anchor,first),'fit_mae':diff(anchor,fitted),
          'p95_motion_px':round(float(np.percentile(np.linalg.norm(m,axis=2),95)),2),
          'bgr_offset':offset.tolist()}
    return fix,info,fitted


def render(args,wh,fps,na,nb,has_a,has_b,anchor,fix):
    a,b=args.a,args.b
    w,h=wh
    total=na+nb-1
    if w%2 or h%2:
        raise ValueError('Use even width and height for the MP4 preview.')
    cmd=['ffmpeg','-loglevel','error','-xerror','-nostdin','-n','-f','rawvideo',
         '-s',f'{w}x{h}','-r',str(fps),'-pix_fmt','bgr24','-i','-']
    if has_a or has_b:
        chain=[]
        def samples(n):return round(n*48000/fps)
        for k,(file,has,ns) in enumerate([(a,has_a,samples(na)),(b,has_b,samples(total)-samples(na)+samples(1))],1):
            if has:cmd+=['-i',str(file)]
            else:cmd+=['-f','lavfi','-i','anullsrc=r=48000:cl=stereo']
            chain.append(f'[{k}:a:0]aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS,apad,atrim=end_sample={ns}[s{k}]')
        chain.append(f'[s1][s2]acrossfade=ns={samples(1)}[mix]')
        cmd+=['-filter_complex',';'.join(chain),'-map','0:v','-map','[mix]','-c:a','pcm_s24le']
    master=args.out/'joined.mkv'
    cmd+=['-c:v','ffv1','-level','3','-pix_fmt','bgr0',str(master)]
    with sp.Popen(cmd,stdin=sp.PIPE) as p:
        for i,img in enumerate(frames(a,wh,0,na)):
            p.stdin.write((anchor if i==na-1 else img).tobytes())
        for i,img in enumerate(frames(b,wh,1,nb),1):
            p.stdin.write(fix(img,i,args.window).tobytes())
        p.stdin.close()
        if p.wait():raise RuntimeError('Encoding failed.')
    if probe(master)[2]!=total:raise ValueError('Check output frame count.')
    check=list(frames(master,wh,na-2,min(na+4,total)))
    if not np.array_equal(check[1],anchor):
        raise ValueError('Shared RGB frame mismatch.')
    grid([(f'out {i+na-2}',img) for i,img in enumerate(check)],args.out/'joined.jpg')
    sp.run(['ffmpeg','-v','error','-nostdin','-n','-i',str(master),'-c:v','libx264',
            '-crf','15','-preset','fast','-pix_fmt','yuv420p','-c:a','aac','-b:a','256k',
            '-movflags','+faststart',str(args.out/'preview.mp4')],check=True)
    return {'master_frames':total,'anchor_index':na-1,'anchor_rgb_equal':True,
            'join_step_mae':[diff(x,y) for x,y in zip(check,check[1:])]}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('a',type=Path)
    p.add_argument('b',type=Path)
    p.add_argument('--out',required=True,type=Path,help='new folder')
    p.add_argument('--reference',type=Path,help='find nearest frame, no changes by default')
    p.add_argument('--use-reference',action='store_true',help='replace retained A tail with reference')
    p.add_argument('--trim-a',type=int,default=0,help='number of final frames to omit from A')
    p.add_argument('--window',type=int,default=20,help='B frame where alignment correction ends')
    p.add_argument('--render',action='store_true',help='also join short, closely matched takes')
    args=p.parse_args()
    cv.setNumThreads(3)
    wh,fps,na,ha=probe(args.a)
    wh2,fps2,nb,hb=probe(args.b)
    if wh!=wh2 or fps!=fps2: p.error('Match frame rate and canvas before alignment.')
    if not 0<=args.trim_a<=na-2 or args.window<2: p.error('Invalid trim or correction window.')
    na-=args.trim_a
    a0=max(0,na-12)
    tail=list(frames(args.a,wh,a0,na))
    head=list(frames(args.b,wh,0,min(nb,8)))
    anchor=tail[-1]
    report={'size':wh,'fps':str(fps),'kept_a':na,'frames_b':nb}
    if args.reference:
        ref=cv.imdecode(np.fromfile(str(args.reference),np.uint8),cv.IMREAD_UNCHANGED)
        if ref is None or ref.shape!=anchor.shape or ref.dtype!=np.uint8:
            p.error('Reference must be 8-bit RGB, same canvas, without alpha.')
        report['nearest_a']=sorted([(a0+i,diff(x,ref)) for i,x in enumerate(tail)],key=lambda s:s[1])[:4]
        report['nearest_b']=sorted([(i,diff(x,ref)) for i,x in enumerate(head)],key=lambda s:s[1])[:4]
        if args.use_reference:anchor=ref
    elif args.use_reference:p.error('Specify --reference.')
    args.out.mkdir(parents=True,exist_ok=False)
    cv.imencode('.png',anchor)[1].tofile(str(args.out/'anchor.png'))
    fix,info,fitted=correction(anchor,head[0])
    report['b_head_step_mae']=[diff(x,y) for x,y in zip(head,head[1:])]
    report['b_head_hold_candidates']=holds([0.]+report['b_head_step_mae'])
    if report['b_head_hold_candidates']:
        print('Check repeated or low-motion B frames before approving this seam.',flush=True)
    report.update(info)
    grid([(f'A {i}',x) for i,x in enumerate(tail[-4:],na-len(tail[-4:]))]+
         [(f'B {i}',x) for i,x in enumerate(head[:4])]+
         [('fitted B 0',fitted),('shared anchor',anchor)]+
         [(f'out B {i}',fix(head[i],i,args.window)) for i in range(1,min(3,len(head)))],args.out/'seam.jpg')
    path=args.out/'report.json'
    path.write_text(json.dumps(report,indent=2),encoding='utf8')
    print(json.dumps(report),flush=True)
    if args.render:
        if nb<=args.window:p.error('Use a shorter window than clip B.')
        if info['fit_mae']>17 or info['p95_motion_px']>.09*min(wh) or (args.use_reference and diff(anchor,tail[-1])>15):
            p.error('Unsafe for the small-drift preset. Inspect seam.jpg, align separate regions or recut.')
        report.update(render(args,wh,fps,na,nb,ha,hb,anchor,fix))
        path.write_text(json.dumps(report,indent=2),encoding='utf8')
        print(json.dumps(report))
if __name__=='__main__':main()
