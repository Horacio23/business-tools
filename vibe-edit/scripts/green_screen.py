# /// script
# requires-python = ">=3.10,<3.13"
# dependencies = ["mediapipe==0.10.21", "numpy<2", "opencv-python-headless<4.11"]
# ///
"""Green-screen look without a green screen: the speaker cut out small at the bottom, over a background
image (a report or article page) that moves to the part being talked about.

  uv run green_screen.py <selects.mp4> <background.png> <shots.json> <composite.mov> [--audio studio.wav]

shots.json: a list, in source time (the selects file's own clock), each entry starting a new framing:
  {"t": 7.8,                      # source seconds; the move glides in over --glide seconds from here
   "roi": [x0, y0, x1, y1],       # the part of the image to show (image pixels)
   "at": [540, 505],              # optional: where the ROI's centre lands in the 1080x1920 frame
   "box": [960, 630],             # optional: the size the ROI is fitted into
   "person": [540, 0.36]}         # speaker: centre x in the frame, scale of the source frame
The ROI is fitted into the box (never smaller than the frame width allows) and kept inside the image.
The speaker's chin (source frame at --chin-frac of its height) sits at --chin-y; the body fades out
at the bottom and sides, with a soft shadow. The person mask is MediaPipe selfie segmentation, as in
bg_blur.py (model inside the wheel, nothing downloaded). Output: 1080x1920 at the source frame rate,
h264 CRF 16, PCM audio (from --audio, else the source's). Build it with style "green-screen".
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys

import cv2
import mediapipe as mp
import numpy as np

OW, OH = 1080, 1920


def probe(path: str) -> tuple[int, int, str, int]:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets",
                          "-show_entries", "stream=width,height,r_frame_rate,nb_read_packets", "-of", "json", path],
                         capture_output=True, text=True, check=True).stdout
    s = json.loads(out)["streams"][0]
    return s["width"], s["height"], s["r_frame_rate"], int(s.get("nb_read_packets") or 0)


def frame_state(shot: dict, IW: int, IH: int) -> tuple[float, float, float]:
    """(k, cx, cy): image scale, and the image point shown at the frame centre."""
    x0, y0, x1, y1 = shot["roi"]
    ax, ay = shot.get("at", [540, 505])
    bw, bh = shot.get("box", [960, 630])
    k = min(bw / (x1 - x0), bh / (y1 - y0))
    k = min(max(k, OW / IW), 2.2)
    rx, ry = (x0 + x1) / 2, (y0 + y1) / 2
    # image point at the frame centre, then keep the whole frame inside the image
    cx, cy = rx + (OW / 2 - ax) / k, ry + (OH / 2 - ay) / k
    hw, hh = OW / 2 / k, OH / 2 / k
    cx = min(max(cx, hw), IW - hw)
    cy = min(max(cy, hh), IH - hh)
    return k, cx, cy


def ease(p: float) -> float:
    p = min(max(p, 0.0), 1.0)
    return p * p * (3 - 2 * p)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("bg")
    ap.add_argument("shots")
    ap.add_argument("out")
    ap.add_argument("--audio")
    ap.add_argument("--glide", type=float, default=0.35)
    ap.add_argument("--chin-y", type=float, default=1560)
    ap.add_argument("--chin-frac", type=float, default=0.77)
    a = ap.parse_args()

    shots = sorted(json.load(open(a.shots, encoding="utf-8")), key=lambda s: s["t"])
    img = cv2.imread(a.bg, cv2.IMREAD_COLOR)
    if img is None:
        sys.exit(f"can't read {a.bg}")
    IH, IW = img.shape[:2]
    half = cv2.resize(img, (IW // 2, IH // 2), interpolation=cv2.INTER_AREA)
    states = [frame_state(s, IW, IH) for s in shots]

    W, H, fps, n = probe(a.src)
    num, den = (int(x) for x in fps.split("/")) if "/" in fps else (float(fps), 1)
    rate = num / den
    dw, dh = W // 2, H // 2                    # decode at half size: the speaker is drawn well below that
    seg_w, seg_h = 432, round(H * 432 / W)

    rd = subprocess.Popen(["ffmpeg", "-v", "error", "-i", a.src, "-map", "0:v:0", "-vf", f"scale={dw}:{dh}",
                           "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE)
    aud = ["-i", a.audio] if a.audio else ["-i", a.src]
    wr = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{OW}x{OH}",
                           "-r", fps, "-i", "-", *aud, "-map", "0:v", "-map", "1:a:0?", "-c:v", "libx264",
                           "-preset", "fast", "-crf", "16", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", "-ar", "48000",
                           "-shortest", a.out], stdin=subprocess.PIPE)
    seg = mp.solutions.selfie_segmentation.SelfieSegmentation(model_selection=0)
    prev = None
    fb = dw * dh * 3
    i = 0
    while True:
        buf = rd.stdout.read(fb)
        if len(buf) < fb:
            break
        f = np.frombuffer(buf, np.uint8).reshape(dh, dw, 3)
        t = i / rate
        # ---- which framing, and how far into its glide
        j = max([k for k, s in enumerate(shots) if s["t"] <= t] or [0])
        p = ease((t - shots[j]["t"]) / a.glide) if j > 0 else 1.0
        (k0, x0, y0), (k1, x1, y1) = states[max(j - 1, 0)], states[j]
        k = float(np.exp(np.log(k0) + (np.log(k1) - np.log(k0)) * p))
        cx, cy = x0 + (x1 - x0) * p, y0 + (y1 - y0) * p
        src, kk, ccx, ccy = (half, k * 2, cx / 2, cy / 2) if k < 0.8 else (img, k, cx, cy)
        M = np.float32([[kk, 0, OW / 2 - kk * ccx], [0, kk, OH / 2 - kk * ccy]])
        bg = cv2.warpAffine(src, M, (OW, OH), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
        px0, ps0 = shots[max(j - 1, 0)]["person"]
        px1, ps1 = shots[j]["person"]
        px, ps = px0 + (px1 - px0) * p, ps0 + (ps1 - ps0) * p

        # ---- the speaker's mask (smoothed over time, firm edge, feathered)
        small = cv2.resize(f, (seg_w, seg_h), interpolation=cv2.INTER_AREA)
        m = seg.process(cv2.cvtColor(small, cv2.COLOR_BGR2RGB)).segmentation_mask.astype(np.float32)
        prev = m if prev is None else 0.55 * prev + 0.45 * m
        m = np.clip((prev - 0.3) / 0.45, 0, 1)

        pw, ph = max(2, round(W * ps)), max(2, round(H * ps))
        person = cv2.resize(f, (pw, ph), interpolation=cv2.INTER_AREA).astype(np.float32)
        al = cv2.GaussianBlur(cv2.resize(m, (pw, ph), interpolation=cv2.INTER_LINEAR), (0, 0), 1.2)
        # fade the body out at the bottom and the sides of the source frame (it's cut there)
        fy = np.clip((ph - 1 - np.arange(ph)) / (0.13 * ph), 0, 1)
        fx = np.clip(np.minimum(np.arange(pw), pw - 1 - np.arange(pw)) / (0.06 * pw), 0, 1)
        al = al * (fy[:, None] ** 1.5) * fx[None, :]
        X = round(px - pw / 2)
        Y = round(a.chin_y - a.chin_frac * ph)
        # paste region, clipped to the frame
        ox0, oy0, ox1, oy1 = max(X, 0), max(Y, 0), min(X + pw, OW), min(Y + ph, OH)
        if ox1 > ox0 and oy1 > oy0:
            sx0, sy0 = ox0 - X, oy0 - Y
            sl = (slice(sy0, sy0 + oy1 - oy0), slice(sx0, sx0 + ox1 - ox0))
            A = al[sl][..., None]
            # soft shadow just below and behind
            sh = cv2.GaussianBlur(al, (0, 0), 14)
            sh = np.roll(sh, 12, axis=0)[sl][..., None]
            reg = bg[oy0:oy1, ox0:ox1]
            reg *= (1 - 0.32 * sh)
            bg[oy0:oy1, ox0:ox1] = reg * (1 - A) + person[sl] * A
        wr.stdin.write(np.clip(bg + 0.5, 0, 255).astype(np.uint8).tobytes())
        i += 1
        if i % 300 == 0:
            print(f"  {i}/{n or '?'} frames", flush=True)
    wr.stdin.close()
    rd.wait()
    if wr.wait() != 0:
        sys.exit("ffmpeg write failed")
    print(f"wrote {a.out} ({i} frames, {len(shots)} framings)")


if __name__ == "__main__":
    main()
