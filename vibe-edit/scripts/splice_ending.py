# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Green-screen reel that ends on camera: from a given moment, swap the composite for the full-frame speaker
with the room softly blurred.

  uv run splice_ending.py <composite.mov> <selects.mp4> <seconds> <out.mov> --audio <studio-sound.wav>
                          [--strength 0.1]

Both videos run on the same clock (green_screen.py makes the composite from the selects). Pick <seconds>
in the silence between the last green-screen word and the first on-camera word. Then, in plan.json, use
<out.mov> as the source and give the on-camera segments "zoom" (1.0 / 1.12, alternating on the cuts), a
"caption_y" under the chin (about 1518) and a section title.
"""
from __future__ import annotations

import argparse
import subprocess
import tempfile
from pathlib import Path

FPS = 30


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("composite")
    ap.add_argument("selects")
    ap.add_argument("at", type=float)
    ap.add_argument("out")
    ap.add_argument("--audio", required=True)
    ap.add_argument("--strength", type=float, default=0.1)
    a = ap.parse_args()
    cut = round(a.at * FPS)  # counted in frames: the composite has exactly one frame per selects frame
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        tail, soft = str(Path(t) / "tail.mp4"), str(Path(t) / "tail-blur.mov")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", a.selects, "-vf",
                        f"trim=start_frame={cut},setpts=PTS-STARTPTS", "-an", "-c:v", "libx264", "-preset",
                        "fast", "-crf", "14", "-pix_fmt", "yuv420p", tail], check=True)
        subprocess.run(["uv", "run", "-q", str(Path(__file__).with_name("bg_blur.py")), tail, soft,
                        "--strength", str(a.strength)], check=True)
        fc = (f"[0:v]trim=end_frame={cut},setpts=PTS-STARTPTS,setsar=1,format=yuv420p[a];"
              f"[1:v]setpts=PTS-STARTPTS,scale=1080:1920:flags=lanczos,setsar=1,format=yuv420p[b];"
              f"[a][b]concat=n=2:v=1:a=0[v]")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", a.composite, "-i", soft, "-i", a.audio,
                        "-filter_complex", fc, "-map", "[v]", "-map", "2:a", "-c:v", "libx264", "-preset", "fast",
                        "-crf", "15", "-c:a", "pcm_s16le", a.out], check=True)
    print(f"wrote {a.out} (on camera from {cut / FPS:.3f}s)")


if __name__ == "__main__":
    main()
