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
    slots = build_slots(beats, scored, mode=args.mode, shot_seconds=args.shot_seconds)
    filled = sum(1 for s in slots if s.candidates)

    project = {
        "version": 2,
        "music_path": args.music,
        "clip_paths": clip_paths,
        "clips": [{"path": pth, "duration": round(float(analyses[pth].duration), 3)}
                  for pth in clip_paths],
        "tempo_bpm": beats.tempo_bpm,
        "beat_confident": beats.confident,
        "duration": round(float(beats.duration), 3),
        "beat_times": [round(float(t), 3) for t in beats.beat_times],
        "beat_strength": [round(float(x), 3) for x in beats.strength],
        "waveform": [round(float(x), 3) for x in (beats.waveform if beats.waveform is not None else [])],
        "slots": [s.to_dict() for s in slots],
        # UI-owned state, persisted in the same JSON so autosave = one file.
        # Mainstone natural mode is the default: hard cuts, natural grade,
        # no grain/vignette, letterbox, natural sound -18dB under music,
        # subtitles off. Montage keeps the beat-cut defaults.
        "settings": (
            {"mode": "mainstone", "analyzed_mode": "mainstone", "aspect": "16:9", "style": "natural",
             "style_intensity": 1.0, "shot_seconds": args.shot_seconds,
             "natural_db": -18.0, "music_db": 0.0, "letterbox": True,
             "subtitles_enabled": False}
            if args.mode == "mainstone" else
            {"mode": "montage", "analyzed_mode": "montage", "aspect": "16:9", "style": "cinema",
             "style_intensity": 1.0, "shot_seconds": args.shot_seconds,
             "natural_db": 0.0, "music_db": -15.0, "letterbox": False,
             "subtitles_enabled": True}
        ),
        "subtitles": [],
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


# Style preset -> (lut_intensity, grain, vignette) at intensity 1.0.
# The UI previews these with CSS filters; render applies the real thing.
STYLE_PRESETS = {
    "natural": (0.15, 0.0, 0.0),  # mainstone: barely-there grade, no effects
    "original": (0.0, 0.0, 0.0),
    "cinema": (1.0, 1.0, 1.0),
    "clean": (0.35, 0.0, 0.25),
    "vivid": (0.7, 0.3, 0.5),
    "mono": (0.0, 0.8, 1.0),  # lut off; grain+vignette only (true mono needs its own LUT)
}


def cmd_render(args: argparse.Namespace) -> None:
    with open(args.project, "r", encoding="utf-8") as f:
        project = json.load(f)

    slots = [Slot.from_dict(d) for d in project["slots"]]

    os.makedirs(args.work_dir, exist_ok=True)
    lut_path = args.lut

    srt_path = None
    cues = project.get("subtitles", [])
    if args.subtitles:
        with open(args.subtitles, "r", encoding="utf-8") as f:
            cues = json.load(f)
    settings0 = project.get("settings", {})
    if cues and settings0.get("subtitles_enabled", True):
        srt_path = os.path.join(args.work_dir, "subtitles.srt")
        write_srt(cues, srt_path)

    settings = project.get("settings", {})
    aspect = args.aspect or settings.get("aspect", "16:9")
    style = args.style or settings.get("style", "cinema")
    intensity = args.style_intensity if args.style_intensity is not None \
        else float(settings.get("style_intensity", 1.0))
    lut_i, grain, vignette = STYLE_PRESETS.get(style, STYLE_PRESETS["cinema"])
    # Explicit legacy flags still win when provided.
    if args.lut_intensity is not None:
        lut_i = args.lut_intensity
    if args.grain is not None:
        grain = args.grain
    if args.vignette is not None:
        vignette = args.vignette
    if lut_path is None or args.style or args.style_intensity is not None:
        lut_path = os.path.join(args.work_dir, "style.cube")
        write_cube(lut_path, intensity=lut_i * intensity)

    emit("progress", stage="render", message="assembling output", current=0, total=len(slots))
    mode = settings.get("mode", "montage")
    assemble(
        slots, project["music_path"], lut_path, args.out, args.work_dir,
        ffmpeg_bin=args.ffmpeg,
        grain_strength=grain * intensity,
        vignette_strength=vignette * intensity,
        srt_path=srt_path,
        aspect=aspect,
        preview=args.preview,
        natural_db=float(settings.get("natural_db", 0.0)),
        music_db=float(settings.get("music_db", -15.0)),
        letterbox=bool(settings.get("letterbox", False)),
        hard_cuts_only=(mode == "mainstone"),
    )
    emit("preview_done" if args.preview else "render_done",
         output_path=args.out, aspect=aspect, preview=args.preview)


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)

    p_analyze = sub.add_parser("analyze")
    p_analyze.add_argument("--clips", nargs="+", required=True)
    p_analyze.add_argument("--music", required=True)
    p_analyze.add_argument("--project", required=True, help="output path for the project JSON")
    p_analyze.add_argument("--mode", choices=["mainstone", "montage"], default="mainstone")
    p_analyze.add_argument("--shot-seconds", type=float, default=4.5,
                           help="mainstone long-shot length target (3-6s)")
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
    p_render.add_argument("--lut-intensity", type=float, default=None)
    p_render.add_argument("--grain", type=float, default=None)
    p_render.add_argument("--vignette", type=float, default=None)
    p_render.add_argument("--aspect", choices=["16:9", "9:16", "1:1"], default=None)
    p_render.add_argument("--style", choices=list(STYLE_PRESETS), default=None)
    p_render.add_argument("--style-intensity", type=float, default=None)
    p_render.add_argument("--preview", action="store_true",
                          help="half-res ultrafast rough cut for in-app preview")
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
