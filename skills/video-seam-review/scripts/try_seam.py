"""Build a four-second registration exercise from geometric test charts."""
import subprocess as sp
import sys
from pathlib import Path
import json
import numpy as np
import cv2 as cv
from seam import frames,probe,diff

def chart(frame,dx,dy):
    y,x=np.indices((270,480),dtype='f')
    f=np.stack((75+x*.15,38+y*.12,22+y*.10),axis=2)
    f=np.clip(f+10*np.sin(x[:,:,None]*.084+y[:,:,None]*.025),0,255).astype('uint8')
    for i in range(24,480,49):
        for j in range(15,270,38):cv.circle(f,(i,j),2,(151,118,110),-1)
    cx=77+3*frame
    cy=145+round(19*np.sin(frame/11))
    cv.line(f,(0,214),(480,214),(165,150,150),2)
    cv.circle(f,(cx,cy),47,(65,175,235),-1,cv.LINE_AA)
    cv.circle(f,(cx,cy),31,(60,83,113),-1,cv.LINE_AA)
    cv.line(f,(cx,cy),(cx+22,cy-6),(210,220,238),3,cv.LINE_AA)
    cv.putText(f,'24 FPS   /   TEST',(24,47),cv.FONT_HERSHEY_DUPLEX,.64,(240,236,215),1,cv.LINE_AA)
    m=np.float32([[1,0,dx],[0,1,dy]])
    return cv.warpAffine(f,m,(480,270),borderMode=cv.BORDER_REFLECT_101)

def main():
    out=Path(sys.argv[1] if len(sys.argv)==2 else 'seam-test')
    out.mkdir(parents=True,exist_ok=False)
    ref=out/'reference.png'
    cv.imencode('.png',chart(47,0,0))[1].tofile(str(ref))
    for b in (False,True):
        path=out/('B.mkv' if b else 'A.mkv')
        cmd=['ffmpeg','-v','error','-nostdin','-n','-f','rawvideo','-s','480x270','-r','24',
            '-pix_fmt','bgr24','-i','-','-f','lavfi','-i','sine=frequency=288:sample_rate=48000:duration=2.041667',
            '-af','volume=0.15','-c:a','pcm_s16le','-c:v','ffv1','-pix_fmt','bgr0',str(path)]
        with sp.Popen(cmd,stdin=sp.PIPE) as p:
            for i in range(49):
                img=chart(i+47,6,-3) if b else chart(i,0,0)
                p.stdin.write(img.tobytes())
            p.stdin.close()
            if p.wait():raise RuntimeError('FFmpeg failed')
    base=[sys.executable,str(Path(__file__).with_name('seam.py')),str(out/'A.mkv'),str(out/'B.mkv'),
          '--reference',str(ref)]
    sp.run(base+['--out',str(out/'scan')],check=True)
    assert json.loads((out/'scan/report.json').read_text())['nearest_a'][0]==[47,0.]
    sp.run(base+['--out',str(out/'result'),'--trim-a','1','--use-reference','--render'],check=True)
    result=out/'result/joined.mkv'
    assert probe(result)[2:]==(96,True)
    imgs=list(frames(result,(480,270),47,50))
    assert np.array_equal(imgs[0],chart(47,0,0))
    assert 0<diff(imgs[0],imgs[1])<diff(chart(47,0,0),chart(48,6,-3))
    print('PASS  96 frames / 4 s / anchor frame 47 / next frame in motion')
if __name__=='__main__':main()
