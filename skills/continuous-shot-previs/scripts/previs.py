"""Offline pinhole previs. Requires NumPy and Pillow. Distances in metres."""
import argparse
import hashlib
import json
from itertools import product
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

UP = np.array([0., 0., 1.])
CORNERS = np.array(list(product([-1, 1], repeat=3)))
PALM = .055
BODY = np.array([.31, .31, .91])
RIG = np.full(3, .12)
WHITE, SUIT, GOLD = (247, 249, 248), (161, 190, 207), (255, 181, 62)


def unit(v):
    n = np.linalg.norm(v)
    if n < 1e-8:
        raise ValueError("undefined axis (check eye, aim and hand offset)")
    return v / n


def tracks(scene):
    frames = np.arange(scene["end"] + 1)
    for key, count in dict(root=2, yaw=1, hand=3, eye=3, aim=3, mm=1).items():
        a = np.array(scene[key], float)
        if a.ndim != 2 or not len(a) or a.shape[1] != count + 1 or not np.isfinite(a).all():
            raise ValueError(f"invalid {key} values")
        t = a[:, 0]
        if not np.isin(t, frames).all() or (np.diff(t) <= 0).any():
            raise ValueError(f"{key} needs increasing frame numbers in range")
        yield key, np.stack([np.interp(frames, t, v) for v in a[:, 1:].T], axis=1)


def crosses(a, b, bounds, pad):
    """Sweep a fixed box from a to b against a static obstacle, including both ends."""
    lo, hi = bounds[0] - pad - a, bounds[1] + pad - a
    d = b - a
    moving = abs(d) > 1e-10
    if np.any(~moving & ((lo > 0) | (hi < 0))):
        return False
    u, v = lo[moving] / d[moving], hi[moving] / d[moving]
    return np.minimum(u, v).max(initial=0.) <= np.maximum(u, v).min(initial=1.)


class Camera:
    def __init__(self, scene, eye, aim, mm):
        w, h = scene["size"]
        self.eye = eye
        front = unit(aim - eye)
        side = unit(np.cross(front, UP))
        self.axes = np.stack([side, np.cross(front, side), front])
        self.f = w * mm / scene["sensor"]
        self.mid = np.array([w, h]) / 2
        y, x = np.mgrid[:h, :w]
        xy = (np.stack([x, y], axis=2) + .5 - self.mid) / self.f
        # Ray parameter is optical-axis depth, not Euclidean range.
        self.ray = (xy @ self.axes[:2] + front).astype("f")
        self.inv = 1 / np.where(abs(self.ray) < 1e-9, 1e-9, self.ray)
        self.depth = np.full((h, w), np.inf, "f")
        self.rgb = np.full((h, w, 3), [221, 231, 237], np.uint8)
        self.ids = np.zeros((h, w), np.uint8)

    def floor(self, root):
        dz = self.ray[:, :, 2]
        hit = dz < -1e-6
        self.depth[hit] = -self.eye[2] / dz[hit]
        p = self.eye[:2] + self.depth[hit][:, None] * self.ray[hit, :2]
        grid = (abs((p + .25) % .5 - .25) < .006).any(axis=1)
        shadow = np.exp(-6 * ((p - root[:2]) ** 2).sum(axis=1))
        tone = 192 - 21 * grid - 49 * shadow
        self.rgb[hit] = tone[:, None] * np.array([.96, .99, 1.])

    def box(self, bounds, target):
        a, b = (bounds - self.eye).astype("f")
        near, far = a * self.inv, b * self.inv
        entry, leave = np.minimum(near, far), np.maximum(near, far)
        z = np.maximum(np.maximum(entry[..., 0], entry[..., 1]), entry[..., 2])
        end = np.minimum(np.minimum(leave[..., 0], leave[..., 1]), leave[..., 2])
        hit = (z > 0) & (z < self.depth) & (z <= end)
        face = entry[hit].argmax(axis=1)
        self.depth[hit] = z[hit]
        self.ids[hit] = 2 if target else 1
        light = np.array([.72, .94, 1.])[face] - np.minimum(z[hit] * .027, .23)
        self.rgb[hit] = light[:, None] * ((70, 169, 166) if target else WHITE)

    def limb(self, a, b, radius, color=WHITE, tag=3):
        # Bound an oriented ellipsoid on screen, then solve its ray quadratic.
        corners = (np.array([a, b])[:, None] + radius * CORNERS - self.eye) @ self.axes.T
        x, y = 0, 0
        h, w = self.depth.shape
        if corners[..., 2].min() > 0:
            uv = self.mid + self.f * corners[..., :2] / corners[..., 2:]
            x, y = np.maximum(0, np.floor(uv.min(axis=(0, 1))).astype(int))
            w, h = np.minimum([w, h], np.ceil(uv.max(axis=(0, 1))).astype(int))
        if x >= w or y >= h:
            return
        region = np.s_[y:h, x:w]
        d = self.ray[region]
        half = (b - a) / 2
        length = np.linalg.norm(half)
        axis = half / max(length, 1e-9)
        q = np.eye(3) - np.outer(axis, axis) * (1 - (radius / (length + radius)) ** 2)
        offset = self.eye - (a + b) / 2
        aa = ((d @ q) * d).sum(axis=2)
        bb = d @ (q @ offset)
        disc = bb**2 - aa * (offset @ q @ offset - radius**2)
        z = (-bb - np.sqrt(np.maximum(0, disc))) / aa
        hit = (disc >= 0) & (z > 0) & (z < self.depth[region])
        n = (offset + z[hit, None] * d[hit]) @ q
        n /= np.linalg.norm(n, axis=1)[:, None]
        light = .69 + .30 * (n @ unit(np.array([.48, .45, .75])))
        self.depth[region][hit] = z[hit]
        self.rgb[region][hit] = light[:, None] * color
        self.ids[region][hit] = tag


def actor(cam, root, yaw, hand, travel, stride):
    angle = np.radians(yaw)
    front = np.array([np.sin(angle), np.cos(angle), 0])
    right = np.cross(front, UP)
    hip, shoulder = root + .9 * UP, root + 1.4 * UP
    head = root + 1.65 * UP
    cam.limb(hip, shoulder - .13 * UP, .19, SUIT)
    cam.limb(shoulder - .17 * right, shoulder + .17 * right, .095, SUIT)
    cam.limb(shoulder, head, .079)
    cam.limb(head - .042 * UP, head + .042 * UP, .125, WHITE, 4)
    nose = head + .119 * front
    cam.limb(nose, nose, .033, WHITE, 4)
    phase = np.pi * travel / .58
    for s in (-1, 1):
        thigh = hip + s * .105 * right
        step = s * .21 * np.sin(phase) * stride
        lift = .07 * max(0, s * np.cos(phase)) * stride
        foot = thigh - (.839 - lift) * UP + step * front
        knee = (thigh + foot) / 2 + .058 * front
        cam.limb(thigh, knee, .093)
        cam.limb(knee, foot, .066)
        cam.limb(foot, foot + .14 * front, .061, SUIT)

        base = shoulder + s * .2 * right
        local = hand if s == 1 else [-.065, .04 - step * .65, -.57]
        v = local @ np.stack([right, front, UP])
        # Two equal arm segments. Clamp the rendered hand and report unreachable keys.
        reach = np.linalg.norm(v)
        axis = unit(v)
        palm = base + axis * min(.64, reach)
        pole = s * right * .5 - front - UP
        bend = pole - axis * (axis @ pole)
        if np.linalg.norm(bend) < 1e-6:
            bend = np.cross(axis, UP)
        elbow = (base + palm) / 2 + unit(bend) * np.sqrt(max(0, .32**2 - (reach / 2)**2))
        cam.limb(base, elbow, .067)
        cam.limb(elbow, palm, .048)
        cam.limb(palm, palm, PALM, GOLD if s == 1 else WHITE, 5 if s == 1 else 3)
    return palm, reach, head, front


def plan(boxes, target, paths, i, cam, root, front, palm, gap):
    # Orthographic plan. Overhead obstacles are outlined to expose the passage.
    dims = np.vstack([paths["root"], paths["eye"][:, :2], *(b[:, :2] for b in boxes.values())])
    center = (dims.max(0) + dims.min(0)) / 2
    scale = 356 / max(1., np.ptp(dims, axis=0).max())
    def xy(p):
        return tuple([200, 200] + (p[:2] - center) * [scale, -scale])
    im = Image.new("RGB", (400, 434), "#eff3f5")
    draw = ImageDraw.Draw(im)
    for key, (lo, hi) in boxes.items():
        fill = "#409a98" if key == target else "#89959d" if lo[2] < BODY[2] * 2 else None
        draw.rectangle([xy([lo[0], hi[1]]), xy([hi[0], lo[1]])], fill, "#58676e")
    for key, pos, half, direction, color in [
        ("eye", cam.eye, RIG, cam.axes[2], "#126396"),
        ("root", root, BODY, front, "#1a7961")
    ]:
        draw.line([xy(p) for p in paths[key]], fill=color, width=2)
        draw.rectangle([xy(pos + half * [-1, 1, 0]), xy(pos + half * [1, -1, 0])], outline=color, width=2)
        draw.line([xy(pos), xy(pos + .52 * direction)], fill=color, width=4)
    for s in (-1, 1):
        edge = cam.axes[2] + cam.axes[0] * s * cam.mid[0] / cam.f
        draw.line([xy(cam.eye), xy(cam.eye + edge * 3)], fill="#559cbe")
    draw.line([xy(root), xy(palm)], fill="#b47716", width=2)
    draw.ellipse([xy(palm + [-.065, .065, 0]), xy(palm + [.065, -.065, 0])], fill="#dc8215")
    label = "" if gap is None else f"     palm gap {gap * 1000:+.1f} mm"
    draw.text((14, 403), f"TOP    f{i}    camera / actor{label}", fill="#213a4a", font_size=15)
    return im


def run(scene, out, depth, lock):
    n, fps = scene["end"] + 1, scene["fps"]
    if not isinstance(n, int) or n < 2 or not 0 < fps <= 1000 or not 0 < scene["sensor"] < np.inf:
        raise ValueError("check end, fps and sensor")
    if len(scene["size"]) != 2 or any(type(x) is not int or x < 1 for x in scene["size"]):
        raise ValueError("size needs two positive integers")
    paths = dict(tracks(scene))
    if paths["mm"].min() <= 0 or paths["eye"][:, 2].min() <= 0:
        raise ValueError("lens and camera height must be positive")
    boxes = {k: np.asarray(v, float).reshape(2, 3) for k, v in scene["boxes"].items()}
    for key, bounds in boxes.items():
        if not np.isfinite(bounds).all() or not (bounds[0] < bounds[1]).all():
            raise ValueError(f"invalid box {key}")
    event = scene.get("contact")
    target = None
    if event is not None:
        target = event["box"]
        start, stop = event["frames"]
        if (target not in boxes or not all(type(f) is int for f in (start, stop))
                or not 0 <= start <= stop < n or not 0 <= event["tolerance"] < np.inf):
            raise ValueError("invalid contact")
    if lock:
        old = json.loads((Path(lock[0]) / "frames.json").read_text(encoding="utf-8"))
        cut = int(lock[1])
        if not 0 <= cut < len(old["frames"]):
            raise ValueError("lock frame outside baseline")

    out.mkdir(parents=True, exist_ok=False)
    if depth:
        (out / "depth").mkdir()
    steps = np.linalg.norm(np.diff(paths["root"], axis=0), axis=1)
    travel = np.r_[0., np.cumsum(steps)]
    stride = np.minimum(1., np.minimum(np.r_[0., steps], np.r_[steps, 0.]) * fps)
    frames, shots, plans, errors = [], [], [], []
    for i in range(n):
        root = np.r_[paths["root"][i], 0.]
        eye, aim, mm = paths["eye"][i], paths["aim"][i], paths["mm"][i, 0]
        cam = Camera(scene, eye, aim, mm)
        cam.floor(root)
        for key, box in boxes.items():
            cam.box(box, key == target)
            for name, half in [("root", BODY), ("eye", RIG)]:
                a, b = paths[name][max(i - 1, 0)], paths[name][i]
                if name == "root":
                    a, b = np.r_[a, half[2]], np.r_[b, half[2]]
                if crosses(a, b, box, half):
                    errors.append(f"f{i} {name} intersects {key}")
        if eye[2] <= RIG[2]:
            errors.append(f"f{i} rig intersects floor")
        palm, reach, head, front = actor(cam, root, paths["yaw"][i, 0], paths["hand"][i], travel[i], stride[i])
        if reach > .64 + 1e-8:
            errors.append(f"f{i} unreachable hand")
        gap = None
        if event:
            lo, hi = boxes[target]
            q = np.maximum(lo - palm, palm - hi)
            gap = float(np.linalg.norm(q.clip(min=0)) + min(0, q.max()) - PALM)
            if (start <= i <= stop and abs(gap) > event["tolerance"]) or gap < -event["tolerance"]:
                errors.append(f"f{i} contact gap {gap * 1000:+.2f} mm")
        if depth:
            np.save(out / "depth" / f"{i:05d}.npy", cam.depth)
        state = {k: v[i].tolist() for k, v in paths.items()}
        counts = np.bincount(cam.ids.ravel(), minlength=6)
        blocks = [k for k, box in boxes.items() if crosses(eye, head, box, 0)]
        frames.append(dict(frame=i, **state, palm=palm.tolist(), gap=gap, head_blockers=blocks,
                           head_px=int(counts[4]), palm_px=int(counts[5]), target_px=int(counts[2]),
                           rgb=hashlib.sha256(cam.rgb.tobytes()).hexdigest()))
        shots.append(Image.fromarray(cam.rgb))
        plans.append(plan(boxes, target, paths, i, cam, root, front, palm, gap))

    if lock:
        for key in ("fps", "end", "size", "sensor"):
            if scene[key] != old[key]:
                errors.append(f"lock drift: {key}")
        for i in range(cut, min(n, len(old["frames"]))):
            diff = [k for k in frames[i] if frames[i][k] != old["frames"][i][k]]
            if diff:
                errors.append(f"f{i} lock drift: {', '.join(diff)}")
    report = {k: scene[k] for k in ("fps", "end", "size", "sensor")}
    report.update(frames=frames, errors=errors)
    (out / "frames.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    delays = np.diff(np.rint(np.arange(n + 1) * 1000 / fps)).astype(int).tolist()
    for name, images in [("camera", shots), ("plan", plans)]:
        # Clear the canvas between samples so encoders also retain held frames.
        images[0].save(out / f"{name}.png", save_all=True, append_images=images[1:],
                       duration=delays, disposal=1, loop=0)
    hidden = sum(row["head_px"] == 0 for row in frames)
    print(f"{n} samples, {len(errors)} issues, head invisible in {hidden}. See {out / 'frames.json'}")
    for message in errors[:8]:
        print(message)
    return int(bool(errors))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path, help="editable JSON scene")
    parser.add_argument("out", type=Path, help="new output directory")
    parser.add_argument("--depth", action="store_true", help="save camera Z in metres as float32 arrays")
    parser.add_argument("--lock", nargs=2, metavar=("OLD_DIR", "FRAME"), help="compare tail, inclusive")
    args = parser.parse_args()
    try:
        raise SystemExit(run(json.loads(args.scene.read_text(encoding="utf-8-sig")), args.out, args.depth, args.lock))
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.error(str(exc))
