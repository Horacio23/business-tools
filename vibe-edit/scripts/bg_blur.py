# /// script
# requires-python = ">=3.10,<3.13"
# dependencies = ["mediapipe==0.10.21", "numpy<2", "opencv-python-headless<4.11"]
# ///
"""Blur the room behind a talking head (portrait look), at full resolution, on this computer.

  uv run bg_blur.py <in.mp4> <out.mov> [--audio <file.wav>] [--strength 0.1]

Why local: Descript's background blur looks right, but its exports on our plan are 720p with a
"descript" watermark, so only its Studio Sound audio is used (pass it with --audio). The person mask is
MediaPipe selfie segmentation (Apache-2.0; the model ships inside the pip wheel, nothing else is
downloaded). The mask is smoothed over time so the edge doesn't flicker, and the background is blurred
with the person left out of the blur, so no dark halo bleeds around the head.
Output: same size and frame rate as the input, h264 CRF 16, audio as PCM (from --audio, else the input's).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys

import cv2
import mediapipe as mp
import numpy as np


def probe(path: str) -> tuple[int, int, str, int]:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets",
                          "-show_entries", "stream=width,height,r_frame_rate,nb_read_packets", "-of", "json", path],
                         capture_output=True, text=True, check=True).stdout
    s = json.loads(out)["streams"][0]
    return s["width"], s["height"], s["r_frame_rate"], int(s.get("nb_read_packets") or 0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--audio", help="audio to put on the output (e.g. Descript Studio Sound wav)")
    ap.add_argument("--strength", type=float, default=0.1, help="0.1 = Descript background-blur look (default) .. 1.0 heavy")
    a = ap.parse_args()

    W, H, fps, n = probe(a.src)
    k = 4                                     # background is blurred at 1/4 size, then scaled back up
    sw, sh = W // k, H // k
    sigma = 3 + 14 * a.strength               # in 1/4-size pixels: 0.5 -> 10 (~40 px at full size)
    seg_w = 432                               # segmentation input width (aspect kept)
    seg_h = round(H * seg_w / W)

    rd = subprocess.Popen(["ffmpeg", "-v", "error", "-i", a.src, "-map", "0:v:0", "-f", "rawvideo",
                           "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE)
    aud = ["-i", a.audio] if a.audio else ["-i", a.src]
    wr = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}",
                           "-r", fps, "-i", "-", *aud, "-map", "0:v", "-map", "1:a:0?", "-c:v", "libx264",
                           "-preset", "fast", "-crf", "16", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", "-ar", "48000",
                           "-shortest", a.out], stdin=subprocess.PIPE)
    seg = mp.solutions.selfie_segmentation.SelfieSegmentation(model_selection=0)
    prev = None
    frame_bytes = W * H * 3
    i = 0
    while True:
        buf = rd.stdout.read(frame_bytes)
        if len(buf) < frame_bytes:
            break
        f = np.frombuffer(buf, np.uint8).reshape(H, W, 3)
        small = cv2.resize(f, (seg_w, seg_h), interpolation=cv2.INTER_AREA)
        m = seg.process(cv2.cvtColor(small, cv2.COLOR_BGR2RGB)).segmentation_mask.astype(np.float32)
        prev = m if prev is None else 0.55 * prev + 0.45 * m       # temporal smoothing: no edge flicker
        m = np.clip((prev - 0.25) / 0.5, 0, 1)                      # firm up the edge
        m = cv2.GaussianBlur(m, (0, 0), 1.6)                         # feather it
        # background: blur the frame with the person left out (normalized convolution -> no halo)
        fs = cv2.resize(f, (sw, sh), interpolation=cv2.INTER_AREA).astype(np.float32)
        ms = cv2.resize(m, (sw, sh), interpolation=cv2.INTER_AREA)
        inv = (1.0 - ms)[..., None]
        num = cv2.GaussianBlur(fs * inv, (0, 0), sigma)
        den = cv2.GaussianBlur(inv, (0, 0), sigma)
        den = den[..., None] if den.ndim == 2 else den
        bg = num / np.maximum(den, 1e-3)
        bg = np.where(den > 0.02, bg, cv2.GaussianBlur(fs, (0, 0), sigma))
        bg = cv2.resize(bg, (W, H), interpolation=cv2.INTER_LINEAR)
        mf = cv2.resize(m, (W, H), interpolation=cv2.INTER_LINEAR)[..., None]
        out = f.astype(np.float32) * mf + bg * (1.0 - mf)
        wr.stdin.write(np.clip(out + 0.5, 0, 255).astype(np.uint8).tobytes())
        i += 1
        if i % 300 == 0:
            print(f"  {i}/{n or '?'} frames", flush=True)
    wr.stdin.close()
    rd.wait()
    if wr.wait() != 0:
        sys.exit("ffmpeg write failed")
    print(f"wrote {a.out} ({i} frames, strength {a.strength})")


if __name__ == "__main__":
    main()
