"""JSON-line event protocol for the Electron UI, split into two phases so
the candidate-swap review screen (Q17) never needs to re-run analysis:

    analyze  --clips ... --music ... --project out.json
        Runs beat detection + scoring + cutting once, writes every slot's
        full ranked candidate list to a project JSON file. This is the
        expensive, non-interactive phase.

    render   --project project.json --lut ... --out output.mp4
        Reads the project JSON back (respecting whatever `chosen` index
        the UI has since set per slot after swaps) and runs the FFmpeg
        assembly. Cheap to re-run after the user only changed choices.

Every stdout line is one JSON object: {"event": ..., ...}. Anything on
stderr is an unstructured FFmpeg/library log, not part of the protocol.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from core.assemble import assemble
from core.beats import detect_beats
from core.combine import combine_scores
from core.cutter import Slot, build_slots
from core.make_lut import write_cube
from core.scoring import analyze_clip
from core.subtitles import write_srt


def emit(event: str, **fields) -> None:
    print(json.dumps({"event": event, **fields}), flush=True)


def cmd_analyze(args: argparse.Namespace) -> None:
    clip_paths = args.clips
    if not clip_paths:
        emit("error", message="no clips provided")
        sys.exit(1)

    emit("progress", stage="beats", message="detecting beats")
    beats = detect_beats(args.music)
    emit(
        "beats_done",
        tempo_bpm=beats.tempo_bpm,
        n_beats=len(beats.beat_times),
        confident=beats.confident,
    )

    analyses = {}
    for i, path in enumerate(clip_paths):
        emit("progress", stage="analyze_clip", message=path, current=i, total=len(clip_paths))
        analyses[path] = analyze_clip(path)

    emit("progress", stage="combine", message="normalizing scores")
    scored = combine_scores(analyses)

    emit("progress", stage="cutter", message="building edit decision list")
    slots = build_slots(beats, scored)
    filled = sum(1 for s in slots if s.candidates)

    project = {
        "music_path": args.music,
        "clip_paths": clip_paths,
        "tempo_bpm": beats.tempo_bpm,
        "beat_confident": beats.confident,
        "slots": [s.to_dict() for s in slots],
    }
    os.makedirs(os.path.dirname(args.project) or ".", exist_ok=True)
    with open(args.project, "w", encoding="utf-8") as f:
        json.dump(project, f)

    emit(
        "analyze_done",
        project=project,
        project_path=args.project,
        n_slots=len(slots),
        n_filled=filled,
        beat_confident=beats.confident,
    )


def cmd_make_lut(args: argparse.Namespace) -> None:
    write_cube(args.out, intensity=args.intensity)
    emit("lut_done", out=args.out, intensity=args.intensity)


def cmd_render(args: argparse.Namespace) -> None:
    with open(args.project, "r", encoding="utf-8") as f:
        project = json.load(f)

    slots = [Slot.from_dict(d) for d in project["slots"]]

    os.makedirs(args.work_dir, exist_ok=True)
    lut_path = args.lut
    if lut_path is None:
        lut_path = os.path.join(args.work_dir, "teal_orange_placeholder.cube")
        write_cube(lut_path, intensity=args.lut_intensity)

    srt_path = None
    if args.subtitles:
        with open(args.subtitles, "r", encoding="utf-8") as f:
            cues = json.load(f)
        if cues:
            srt_path = os.path.join(args.work_dir, "subtitles.srt")
            write_srt(cues, srt_path)

    emit("progress", stage="render", message="assembling output", current=0, total=len(slots))
    assemble(
        slots, project["music_path"], lut_path, args.out, args.work_dir,
        ffmpeg_bin=args.ffmpeg,
        grain_strength=args.grain,
        vignette_strength=args.vignette,
        srt_path=srt_path,
    )
    emit("render_done", output_path=args.out)


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)

    p_analyze = sub.add_parser("analyze")
    p_analyze.add_argument("--clips", nargs="+", required=True)
    p_analyze.add_argument("--music", required=True)
    p_analyze.add_argument("--project", required=True, help="output path for the project JSON")
    p_analyze.set_defaults(func=cmd_analyze)

    p_make_lut = sub.add_parser("make-lut")
    p_make_lut.add_argument("--out", required=True)
    p_make_lut.add_argument("--intensity", type=float, default=1.0)
    p_make_lut.set_defaults(func=cmd_make_lut)

    p_render = sub.add_parser("render")
    p_render.add_argument("--project", required=True, help="project JSON from `analyze`, possibly edited")
    p_render.add_argument("--out", required=True)
    p_render.add_argument("--work-dir", default="_work")
    p_render.add_argument("--lut", default=None, help="pre-made .cube file; if omitted, one is generated at --lut-intensity")
    p_render.add_argument("--lut-intensity", type=float, default=1.0)
    p_render.add_argument("--grain", type=float, default=1.0)
    p_render.add_argument("--vignette", type=float, default=1.0)
    p_render.add_argument("--subtitles", default=None, help="path to a JSON file of [{start,end,text}, ...] cues")
    p_render.add_argument("--ffmpeg", default="ffmpeg")
    p_render.set_defaults(func=cmd_render)

    args = parser.parse_args()
    try:
        args.func(args)
    except Exception as exc:  # noqa: BLE001 -- top-level boundary must report, not crash silently
        emit("error", message=str(exc))
        sys.exit(1)


if __name__ == "__main__":
    main()
