"""End-to-end CLI harness: import clips + music -> auto beat-synced cut
-> LUT/effects -> output video. No UI; used to validate the pipeline
before building the Electron front-end (this was the deliberate build
order: prove the algorithm works before spending time on the app shell).
"""
from __future__ import annotations

import argparse
import glob
import os
import sys

from core.assemble import assemble
from core.beats import detect_beats
from core.combine import combine_scores
from core.cutter import build_slots
from core.make_lut import write_cube
from core.scoring import analyze_clip


def main() -> None:
    parser = argparse.ArgumentParser(description="Auto-cut a vlog montage to music beats")
    parser.add_argument("--clips", required=True, help="glob pattern for source clips, e.g. 'footage/*.mp4'")
    parser.add_argument("--music", required=True, help="background music file")
    parser.add_argument("--out", required=True, help="output video path")
    parser.add_argument("--work-dir", default="_work", help="scratch directory for intermediate files")
    parser.add_argument("--lut", default=None, help=".cube LUT file; generates the teal-orange placeholder if omitted")
    parser.add_argument("--ffmpeg", default="ffmpeg", help="path to the ffmpeg binary")
    parser.add_argument("--aspect", choices=["16:9", "9:16", "1:1"], default="16:9")
    parser.add_argument("--preview", action="store_true", help="half-res ultrafast rough cut")
    parser.add_argument("--mode", choices=["mainstone", "montage"], default="mainstone")
    parser.add_argument("--shot-seconds", type=float, default=4.5)
    args = parser.parse_args()

    clip_paths = sorted(glob.glob(args.clips))
    if not clip_paths:
        sys.exit(f"no clips matched {args.clips!r}")

    print(f"[1/5] detecting beats in {args.music}")
    beats = detect_beats(args.music)
    print(f"      tempo={beats.tempo_bpm:.1f} bpm, {len(beats.beat_times)} beats, confident={beats.confident}")
    if not beats.confident:
        print("      warning: beat timing looks irregular for this track -- results may be uneven")

    print(f"[2/5] analyzing {len(clip_paths)} clips")
    analyses = {}
    for path in clip_paths:
        print(f"      {path}")
        analyses[path] = analyze_clip(path)

    print("[3/5] combining scores")
    scored = combine_scores(analyses)

    print("[4/5] building edit decision list")
    slots = build_slots(beats, scored, mode=args.mode, shot_seconds=args.shot_seconds)
    filled = sum(1 for s in slots if s.candidates)
    print(f"      {filled}/{len(slots)} slots filled")

    lut_path = args.lut
    if lut_path is None:
        os.makedirs(args.work_dir, exist_ok=True)
        lut_path = os.path.join(args.work_dir, "teal_orange_placeholder.cube")
        write_cube(lut_path, intensity=0.15 if args.mode=='mainstone' else 1.0)

    print(f"[5/5] assembling output -> {args.out}")
    mainstone = args.mode == "mainstone"
    assemble(slots, args.music, lut_path, args.out, args.work_dir, ffmpeg_bin=args.ffmpeg,
             aspect=args.aspect, preview=args.preview,
             natural_db=-18.0 if mainstone else 0.0, music_db=0.0 if mainstone else -15.0,
             letterbox=mainstone, hard_cuts_only=mainstone)
    print("done")


if __name__ == "__main__":
    main()
