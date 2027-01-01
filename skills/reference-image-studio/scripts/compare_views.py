"""比较两张同向参考图的固定边缘。仅读取本地静帧，依赖 ffmpeg。"""
import argparse
import json
import math
import subprocess
from pathlib import Path


def gray(path, width):
    if not path.is_file() or path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
        raise ValueError(f"请提供本机 PNG、JPEG 或 WebP 图片：{path}")
    # 统一显示宽度并按比例缩放，不把不同画幅强行拉齐。
    raw = subprocess.run([
        "ffmpeg", "-v", "error", "-protocol_whitelist", "pipe", "-f", "image2pipe", "-i", "pipe:0",
        "-vf", f"scale={width}:-1:flags=area,format=gray", "-frames:v", "1",
        "-c:v", "pgm", "-f", "image2pipe", "pipe:1",
    ], input=path.read_bytes(), stdout=subprocess.PIPE, check=True, timeout=20).stdout
    magic, shape, maximum, pixels = raw.split(b"\n", 3)
    w, h = map(int, shape.split())
    if (magic, maximum) != (b"P5", b"255") or len(pixels) != w * h or h < 12:
        raise ValueError("无法读取有效灰度图")
    return pixels, w, h


def compare(a, b, width, height):
    """按区域核对同一位置的有向亮度差。忽略平墙和纯黑区域。"""
    cols, rows = 6, 4
    # 仅汇报同位置的有向边缘余弦相似度 × 100。阈值是提示，不参与通过/否决。
    grid = []
    for row in range(rows):
        scores = []
        for col in range(cols):
            aa = bb = ab = count = 0
            for y in range(max(1, height * row // rows), min(height - 1, height * (row + 1) // rows)):
                for x in range(max(1, width * col // cols), min(width - 1, width * (col + 1) // cols)):
                    i = y * width + x
                    for step in (1, width):
                        u = a[i + step] - a[i - step]
                        v = b[i + step] - b[i - step]
                        if max(abs(u), abs(v)) < 4:
                            continue
                        aa += u * u
                        bb += v * v
                        ab += u * v
                        count += 1
            enough = count >= max(5, width // 20) and aa * bb
            score = round(100 * ab / math.sqrt(aa * bb)) if enough else None
            scores.append(score)
        grid.append(scores)
    valid = [v for row in grid for v in row if v is not None]
    return {"有效格": len(valid), "高重合格": sum(v >= 80 for v in valid), "分区": grid}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path)
    args = parser.parse_args()
    try:
        result = {}
        for label, width in [("布局", 96), ("细部", 480)]:
            a, w, h = gray(args.first, width)
            b, w2, h2 = gray(args.second, width)
            if (w, h) != (w2, h2):
                raise ValueError("画幅不同，请直接核对取景与裁切")
            result[label] = compare(a, b, w, h)
        result["说明"] = "高重合仅指相同位置的边缘相似。空格表示信息不足。低重合不能证明机位移动。"
        print(json.dumps(result, ensure_ascii=False))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
