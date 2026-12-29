"""Read local frames without producing files. Frame numbers start at zero."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

def local(name):
    if name.startswith(("\\\\", "//")) or "://" in name:
        raise ValueError("local media files only")
    path = Path(name).resolve(strict=True)
    if not path.is_file() or path.suffix.lower() not in {
        ".mp4",".mov",".mkv",".avi",".m4v",".webm",".png",".jpg",".jpeg",".bmp",".webp",".tiff",".tif"}:
        raise ValueError("expected a local video or still image")
    return str(path)

def run(cmd):
    p = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True)
    if p.returncode:
        raise ValueError(p.stderr.decode("utf8","replace")[-450:])
    return p.stdout

def inspect(path, nums, roi, audio):
    info = json.loads(run(["ffprobe","-v","error","-protocol_whitelist","file,pipe",
        "-show_entries","stream=codec_type,codec_name,width,height,pix_fmt,avg_frame_rate,r_frame_rate,nb_frames,start_time,duration,color_space,color_transfer,color_range,sample_rate,channels:stream_side_data=rotation",
        "-of","json",path]))["streams"]
    v = next((s for s in info if s["codec_type"]=="video"),None)
    if not v:
        raise ValueError("video stream missing")
    w,h = v["width"],v["height"]
    if w*h>40000000:
        raise ValueError("frame too large for this diagnostic")
    if roi:
        x,y,b,d = roi
        if min(x,y)<0 or min(b,d)<1 or x+b>w or y+d>h or b*d==w*h:
            raise ValueError("invalid exclusion rectangle")
    base = ["ffmpeg","-v","error","-nostdin","-xerror","-protocol_whitelist","file,pipe",
            "-noautorotate","-i",path]
    cmd = base + ["-map","0:v:0","-vf","select="+"+".join(f"eq(n\\,{n})" for n in nums)+",format=rgb24",
                  "-fps_mode","passthrough","-frames:v",str(len(nums)),"-f","rawvideo","pipe:1"]
    hashes = []
    with subprocess.Popen(cmd,stdout=subprocess.PIPE,stdin=subprocess.DEVNULL) as proc:
        try:
            for n in nums:
                frame=proc.stdout.read(w*h*3)
                if len(frame)!=w*h*3:
                    raise ValueError(f"missing frame {n} or incomplete decode")
                sha=hashlib.sha256()
                if roi:
                    data=memoryview(frame)
                    sha.update(data[:y*w*3])
                    for r in range(y,y+d):
                        sha.update(data[r*w*3:(r*w+x)*3])
                        sha.update(data[(r*w+x+b)*3:(r+1)*w*3])
                    sha.update(data[(y+d)*w*3:])
                else:
                    sha.update(frame)
                hashes.append({"frame":n,"sha256":sha.hexdigest()})
            if proc.wait():
                raise ValueError("ffmpeg failed")
        finally:
            if proc.poll() is None:
                proc.kill()
    out={"file":Path(path).name,"streams":info,"samples":hashes}
    if audio:
        out["audio_packet_hash"]=None
        if any(s["codec_type"]=="audio" for s in info):
            out["audio_packet_hash"]=run(base+["-map","0:a:0","-c:a","copy","-f","hash","-hash","sha256","pipe:1"]).decode().strip()
    return out

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("first")
    p.add_argument("second",nargs="?")
    p.add_argument("--a",default="0",help="ascending comma-separated frame indices")
    p.add_argument("--b",help="second set, defaults to --a")
    p.add_argument("--exclude",help="ignore one edited rectangle x,y,width,height in coded pixels")
    p.add_argument("--audio",action="store_true",help="also hash first audio stream payload")
    args=p.parse_args()
    def ids(s):
        if not re.fullmatch(r"\d+(,\d+)*",s):
            raise ValueError("invalid indices")
        seq=list(map(int,s.split(",")))
        if sorted(set(seq))!=seq or len(seq)>64:
            raise ValueError("use 1..64 strictly ascending frame indices")
        return seq
    a,b=ids(args.a),ids(args.b or args.a)
    if len(a)!=len(b) or (args.b and not args.second):
        p.error("supply paired indices and both files")
    roi=list(map(int,args.exclude.split(","))) if args.exclude else None
    if roi is not None and len(roi)!=4:
        p.error("expected x,y,width,height")
    files=[local(s) for s in (args.first,args.second) if s]
    rows=[inspect(f,nums,roi,args.audio) for f,nums in zip(files,(a,b))]
    result={"format":"stored orientation RGB24, zero-based decoded frames","excluded":roi,"inputs":rows}
    if len(rows)==2:
        def size(row):
            v=next(s for s in row["streams"] if s["codec_type"]=="video")
            return v["width"],v["height"]
        if size(rows[0])!=size(rows[1]):
            raise ValueError("different coded dimensions; compare geometry first")
        result["equal_samples"]=[u["sha256"]==v["sha256"] for u,v in zip(*(r["samples"] for r in rows))]
        if args.audio:
            x,y=(r["audio_packet_hash"] for r in rows)
            result["equal_audio_payload"]=(x==y) if x and y else None
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=="__main__":
    try:
        main()
    except (OSError,ValueError,KeyError) as exc:
        sys.exit(f"check_frames: {exc}")
