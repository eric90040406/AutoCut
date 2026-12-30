"""Assemble the final video from an EDL: conform each slot's clip to a
common format, hard-cut concat them, then apply LUT + post effects and
mix in the background music.

Ties back to: Q9 (hard cuts only, no transition logic in V1), Q10 (LUT +
grain/vignette applied at the output stage, not per-clip), Q14 (conform
mixed 4K 60/120fps sources to one working format before assembly), Q15
(fixed 1080p60 H.264 output), and PRD 4.8 (original audio kept, music
mixed underneath at a fixed low volume, no ducking).
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from .cutter import Slot

OUTPUT_WIDTH = 1920
OUTPUT_HEIGHT = 1080
OUTPUT_FPS = 60

# aspect -> (width, height) at full quality; preview renders at half size.
ASPECTS = {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080)}
MUSIC_VOLUME_DB = -15  # fixed reduced level; no auto-ducking (PRD 4.8)


def _run(cmd: list[str]) -> None:
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {' '.join(cmd)}\n{result.stderr}")


def _ffprobe_bin(ffmpeg_bin: str) -> str:
    p = Path(ffmpeg_bin)
    candidate = p.with_name(p.name.replace("ffmpeg", "ffprobe"))
    return str(candidate) if candidate.exists() else "ffprobe"


def _has_audio_stream(clip_path: str, ffmpeg_bin: str) -> bool:
    cmd = [
        _ffprobe_bin(ffmpeg_bin), "-v", "error",
        "-select_streams", "a", "-show_entries", "stream=index",
        "-of", "csv=p=0", clip_path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    return bool(result.stdout.strip())


def _conform_segment(clip_path: str, in_time: float, out_time: float, dest: str, ffmpeg_bin: str,
                     width: int = OUTPUT_WIDTH, height: int = OUTPUT_HEIGHT,
                     fps: int = OUTPUT_FPS, preset: str = "fast", crf: str = "18") -> None:
    """Trim one slot's segment and conform it to a common fps/resolution
    (Q14: center-crop to 16:9, scale to 1080p, retime to 60fps), keeping
    its original audio track (PRD 4.8: never fully muted). Source clips
    without an audio stream (e.g. a muted camera mode) get silence muxed
    in instead, so every segment -- and the final concat -- always has an
    audio track for the mixdown stage to reference."""
    duration = out_time - in_time
    # Cover-crop to the target aspect: scale so both dims cover, then center-crop.
    vf = (f"scale={width}:{height}:force_original_aspect_ratio=increase,"
          f"crop={width}:{height},fps={fps},setsar=1")

    if _has_audio_stream(clip_path, ffmpeg_bin):
        cmd = [
            ffmpeg_bin, "-y",
            "-ss", f"{in_time:.6f}",
            "-i", clip_path,
            "-t", f"{duration:.6f}",
            "-vf", vf,
            "-c:v", "libx264", "-preset", preset, "-crf", crf,
            "-c:a", "aac", "-b:a", "192k",
            dest,
        ]
    else:
        cmd = [
            ffmpeg_bin, "-y",
            "-ss", f"{in_time:.6f}",
            "-i", clip_path,
            "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
            "-t", f"{duration:.6f}",
            "-vf", vf,
            "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-preset", preset, "-crf", crf,
            "-c:a", "aac", "-b:a", "192k", "-shortest",
            dest,
        ]
    _run(cmd)


def _concat(segment_paths: list[str], dest: str, ffmpeg_bin: str) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        for p in segment_paths:
            f.write(f"file '{Path(p).resolve().as_posix()}'\n")
        list_path = f.name
    try:
        cmd = [ffmpeg_bin, "-y", "-f", "concat", "-safe", "0", "-i", list_path, "-c", "copy", dest]
        _run(cmd)
    finally:
        os.unlink(list_path)


def _ffprobe_duration(path: str, ffmpeg_bin: str) -> float:
    cmd = [_ffprobe_bin(ffmpeg_bin), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path]
    result = subprocess.run(cmd, capture_output=True, text=True)
    return float(result.stdout.strip())


# Below this, a transition isn't perceptible anyway (falls back to a hard
# cut); above this, cap the overlap so it can't eat a big chunk of either
# adjacent segment's visible content.
MIN_TRANSITION_DURATION = 0.12
MAX_TRANSITION_DURATION = 0.25


def _concat_with_transitions(
    segment_paths: list[str],
    transitions: list[str | None],
    dest: str,
    ffmpeg_bin: str,
    fps: int = OUTPUT_FPS,
    preset: str = "fast",
    crf: str = "18",
) -> None:
    """Join segments with a mix of hard cuts and xfade transitions (PRD
    4.7: strong beats get a flash/zoom impact, everything else a hard
    cut). `transitions[i]` is the join between segment_paths[i] and
    segment_paths[i+1] -- None for a hard cut, else an xfade transition
    name. Falls back to the cheap stream-copy concat demuxer when no
    transitions are needed at all, since re-encoding through a filter
    graph is only necessary once xfade is involved."""
    if not any(transitions):
        _concat(segment_paths, dest, ffmpeg_bin)
        return

    durations = [_ffprobe_duration(p, ffmpeg_bin) for p in segment_paths]

    inputs: list[str] = []
    for p in segment_paths:
        inputs += ["-i", p]

    filter_parts = []
    # xfade refuses to combine two inputs whose filtergraph timebases
    # differ, which a raw decoded stream (tbn from the source) and a
    # concat/xfade filter output (an internal microsecond timebase)
    # always do. Pin every video label -- inputs and every intermediate
    # output -- to the same explicit timebase so any node can feed any
    # other node later in the chain.
    for i in range(len(segment_paths)):
        filter_parts.append(f"[{i}:v]settb=1/{fps},fps={fps}[vn{i}]")

    prev_v, prev_a = "vn0", "0:a"
    cursor = durations[0]  # cumulative duration of prev_v/prev_a's timeline so far

    for i in range(1, len(segment_paths)):
        trans = transitions[i - 1]
        cur_v, cur_a = f"vn{i}", f"{i}:a"
        out_v, out_a = f"v{i}", f"a{i}"

        # Audio always hard-joins regardless of the video transition --
        # PRD only asks for a visual flash/zoom, not an audio crossfade.
        filter_parts.append(f"[{prev_a}][{cur_a}]concat=n=2:v=0:a=1[{out_a}]")

        dur = min(MAX_TRANSITION_DURATION, cursor * 0.4, durations[i] * 0.4) if trans else 0.0
        if trans and dur >= MIN_TRANSITION_DURATION:
            offset = cursor - dur
            filter_parts.append(
                f"[{prev_v}][{cur_v}]xfade=transition={trans}:duration={dur:.3f}:offset={offset:.3f},"
                f"settb=1/{fps}[{out_v}]"
            )
            cursor = cursor + durations[i] - dur
        else:
            # No transition requested, or the adjacent segments are too
            # short for one to fit safely -- hard cut instead.
            filter_parts.append(f"[{prev_v}][{cur_v}]concat=n=2:v=1:a=0,settb=1/{fps}[{out_v}]")
            cursor = cursor + durations[i]

        prev_v, prev_a = out_v, out_a

    filter_complex = ";".join(filter_parts)
    cmd = [
        ffmpeg_bin, "-y", *inputs,
        "-filter_complex", filter_complex,
        "-map", f"[{prev_v}]", "-map", f"[{prev_a}]",
        "-c:v", "libx264", "-preset", preset, "-crf", crf,
        "-c:a", "aac", "-b:a", "192k",
        dest,
    ]
    _run(cmd)


def _escape_filter_path(path: str) -> str:
    """FFmpeg's filtergraph parser treats ':' and '\\' specially, so a
    Windows path (drive-letter colon, backslash separators) breaks a
    filter option like lut3d=file=... unless escaped."""
    posix = Path(path).resolve().as_posix()
    return posix.replace(":", r"\:")


def letterbox_filter(width: int, height: int) -> str:
    """Cinematic bars: crop to ~2.39:1 picture, pad back to full frame.
    Output dimensions never change; bars are pure black."""
    pic_h = int(height * 0.76) // 2 * 2
    bar = (height - pic_h) // 2
    return f"crop={width}:{pic_h}:0:{bar},pad={width}:{height}:0:{bar}:black"


def _grade_and_mix(
    concat_path: str,
    music_path: str,
    lut_path: str,
    output_path: str,
    ffmpeg_bin: str,
    grain_strength: float = 1.0,
    vignette_strength: float = 1.0,
    srt_path: str | None = None,
    preset: str = "medium",
    crf: str = "18",
    natural_db: float = 0.0,
    music_db: float = MUSIC_VOLUME_DB,
    letterbox: bool = False,
    width: int = OUTPUT_WIDTH,
    height: int = OUTPUT_HEIGHT,
) -> None:
    """Apply LUT + grain/vignette (Q10, adjustable via sliders in the
    review screen) and mix the kept original audio with the background
    music at a fixed reduced volume (PRD 4.8). Optionally burns in
    user-authored subtitle cues (manual text + timeline, not ASR)."""
    grain_alls = max(0.0, grain_strength) * 8
    # vignette's `angle` param is inverted: PI/2 = no vignette, smaller = stronger.
    vignette_angle = (3.14159265 / 2) - max(0.0, min(1.0, vignette_strength)) * (3.14159265 / 4)

    filters = []
    if letterbox:
        filters.append(letterbox_filter(width, height))
    filters.append(f"lut3d=file='{_escape_filter_path(lut_path)}'")
    if grain_alls > 0:
        filters.append(f"noise=alls={grain_alls:.2f}:allf=t+u")
    if vignette_strength > 0:
        filters.append(f"vignette={vignette_angle:.4f}")
    if srt_path:
        filters.append(f"subtitles='{_escape_filter_path(srt_path)}'")
    vf = ",".join(filters)

    # Natural sound (waves/wind from the clips) under the music: mainstone
    # mode defaults natural -18dB relative to music; montage keeps legacy
    # original-full + music -15dB. normalize=0 keeps levels as set.
    filter_complex = (
        f"[0:a]volume={natural_db:.1f}dB[orig];"
        f"[1:a]volume={music_db:.1f}dB[music];"
        "[orig][music]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[aout]"
    )
    cmd = [
        ffmpeg_bin, "-y",
        "-i", concat_path,
        "-i", music_path,
        "-filter_complex", filter_complex,
        "-map", "0:v", "-vf", vf,
        "-map", "[aout]",
        "-c:v", "libx264", "-preset", preset, "-crf", crf,
        "-c:a", "aac", "-b:a", "192k",
        "-shortest",
        output_path,
    ]
    _run(cmd)


def assemble(
    slots: list[Slot],
    music_path: str,
    lut_path: str,
    output_path: str,
    work_dir: str,
    ffmpeg_bin: str = "ffmpeg",
    grain_strength: float = 1.0,
    vignette_strength: float = 1.0,
    srt_path: str | None = None,
    aspect: str = "16:9",
    preview: bool = False,
    natural_db: float = 0.0,
    music_db: float = MUSIC_VOLUME_DB,
    letterbox: bool = False,
    hard_cuts_only: bool = False,
) -> None:
    width, height = ASPECTS.get(aspect, ASPECTS["16:9"])
    fps, preset, crf = OUTPUT_FPS, "fast", "18"
    if preview:
        # Rough-cut preview: half resolution, 30fps, ultrafast -- meant to
        # be regenerated on every edit, not to be the deliverable.
        width, height = width // 2, height // 2
        fps, preset, crf = 30, "ultrafast", "26"
    os.makedirs(work_dir, exist_ok=True)
    segment_paths: list[str] = []
    transitions: list[str | None] = []
    for i, slot in enumerate(slots):
        if not slot.candidates:
            continue  # nothing fit this slot; leave a gap rather than crash (V1 accepts this)
        cand = slot.candidates[slot.chosen]
        seg_path = os.path.join(work_dir, f"seg_{i:04d}.mp4")
        _conform_segment(cand.clip_path, cand.in_time, cand.out_time, seg_path, ffmpeg_bin,
                         width=width, height=height, fps=fps, preset=preset, crf=crf)
        if segment_paths:
            transitions.append(None if hard_cuts_only else slot.transition_in)
        segment_paths.append(seg_path)

    if not segment_paths:
        raise RuntimeError("no slots produced a usable segment")

    concat_path = os.path.join(work_dir, "concat.mp4")
    _concat_with_transitions(segment_paths, transitions, concat_path, ffmpeg_bin,
                             fps=fps, preset=preset, crf=crf)
    _grade_and_mix(
        concat_path, music_path, lut_path, output_path, ffmpeg_bin,
        grain_strength=grain_strength, vignette_strength=vignette_strength, srt_path=srt_path,
        preset="ultrafast" if preview else "medium", crf=crf,
        natural_db=natural_db, music_db=music_db,
        letterbox=letterbox, width=width, height=height,
    )
