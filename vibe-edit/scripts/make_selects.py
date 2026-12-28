# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Cut the kept takes out of a long raw recording, so cleaning, blurring and building only touch those.

  uv run make_selects.py <raw.mp4> <raw-transcript.json> <workdir> "[[10,23],[26,40]]"

The ranges are word numbers from pack.py's transcript of the RAW file (first and last word of each kept
take, in the order they should play). Writes into <workdir>:
  selects.mp4                 the kept takes joined, 30 fps, whole frames only (picture and sound stay locked)
  transcripts/selects.json    the same words on the new clock, renumbered from 0: run pack.py on it, and use
                              its word numbers in plan.json
  selects-map.json            raw word number -> selects word number, plus the source times of each piece
  orig.wav                    the audio alone (48 kHz mono), e.g. for Descript Studio Sound
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

FPS = 30


def main() -> None:
    if len(sys.argv) != 5:
        sys.exit(__doc__)
    raw, transcript, work = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    ranges = json.loads(sys.argv[4])
    (work / "transcripts").mkdir(parents=True, exist_ok=True)
    d = json.loads(Path(transcript).read_text(encoding="utf-8"))
    words = [w for w in d["words"] if w.get("type") == "word" and w["text"].strip()]

    pieces, out, idmap, frames_so_far = [], [], {}, 0
    for a, b in ranges:
        if not 0 <= a <= b < len(words):
            sys.exit(f"range [{a},{b}] is outside the transcript (0-{len(words) - 1})")
        before = words[a - 1]["end"] + 0.05 if a else 0.0
        after = words[b + 1]["start"] - 0.05 if b + 1 < len(words) else words[b]["end"] + 1.0
        s = max(words[a]["start"] - 0.25, before, 0.0)
        frames = max(1, int((min(words[b]["end"] + 0.30, after) - s) * FPS))
        off = frames_so_far / FPS
        pieces.append({"words": [a, b], "src_start": round(s, 3), "frames": frames, "out_start": round(off, 3)})
        for k in range(a, b + 1):
            w = words[k]
            idmap[k] = sum(1 for o in out if o["type"] == "word")
            t0, t1 = round(w["start"] - s + off, 3), round(w["end"] - s + off, 3)
            out.append({"type": "word", "text": w["text"], "speaker_id": w.get("speaker_id"), "start": t0, "end": t1})
            out.append({"type": "spacing", "text": " ", "start": t1, "end": t1})
        frames_so_far += frames

    fc, inputs = [], []
    for i, p in enumerate(pieces):  # one seeked input per take: a long 4K file is never read from the start
        dur = p["frames"] / FPS
        inputs += ["-ss", f"{p['src_start']:.3f}", "-t", f"{dur + 0.5:.3f}", "-i", raw]
        fc.append(f"[{i}:v]setpts=PTS-STARTPTS,fps={FPS},tpad=stop_mode=clone:stop_duration=1,"
                  f"trim=end_frame={p['frames']},setpts=PTS-STARTPTS[v{i}]")
        fc.append(f"[{i}:a]asetpts=PTS-STARTPTS,apad,atrim=end={dur:.6f}[a{i}]")
    fc.append("".join(f"[v{i}][a{i}]" for i in range(len(pieces))) + f"concat=n={len(pieces)}:v=1:a=1[v][a]")
    selects = str(work / "selects.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", ";".join(fc), "-map", "[v]",
                    "-map", "[a]", "-c:v", "libx264", "-preset", "fast", "-crf", "16", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "256k", selects], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", selects, "-vn", "-ac", "1", "-ar", "48000",
                    "-c:a", "pcm_s16le", str(work / "orig.wav")], check=True)
    text = " ".join(w["text"] for w in out if w["type"] == "word")
    (work / "transcripts" / "selects.json").write_text(
        json.dumps({"language_code": d.get("language_code", "spa"), "text": text, "words": out},
                   ensure_ascii=False), encoding="utf-8")
    (work / "selects-map.json").write_text(json.dumps({"pieces": pieces, "raw_to_selects": idmap}, indent=1),
                                           encoding="utf-8")
    print(f"wrote {selects}: {len(pieces)} pieces, {len(idmap)} words, {frames_so_far / FPS:.2f}s")


if __name__ == "__main__":
    main()
