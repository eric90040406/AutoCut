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


def _conform_segment(clip_path: str, in_time: float, out_time: float, dest: str, ffmpeg_bin: str) -> None:
    """Trim one slot's segment and conform it to a common fps/resolution
    (Q14: center-crop to 16:9, scale to 1080p, retime to 60fps), keeping
    its original audio track (PRD 4.8: never fully muted). Source clips
    without an audio stream (e.g. a muted camera mode) get silence muxed
    in instead, so every segment -- and the final concat -- always has an
    audio track for the mixdown stage to reference."""
    duration = out_time - in_time
    vf = f"scale={OUTPUT_WIDTH}:-2,crop={OUTPUT_WIDTH}:{OUTPUT_HEIGHT},fps={OUTPUT_FPS},setsar=1"

    if _has_audio_stream(clip_path, ffmpeg_bin):
        cmd = [
            ffmpeg_bin, "-y",
            "-ss", f"{in_time:.6f}",
            "-i", clip_path,
            "-t", f"{duration:.6f}",
            "-vf", vf,
            "-c:v", "libx264", "-preset", "fast", "-crf", "18",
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
            "-c:v", "libx264", "-preset", "fast", "-crf", "18",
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


def _escape_filter_path(path: str) -> str:
    """FFmpeg's filtergraph parser treats ':' and '\\' specially, so a
    Windows path (drive-letter colon, backslash separators) breaks a
    filter option like lut3d=file=... unless escaped."""
    posix = Path(path).resolve().as_posix()
    return posix.replace(":", r"\:")


def _grade_and_mix(
    concat_path: str,
    music_path: str,
    lut_path: str,
    output_path: str,
    ffmpeg_bin: str,
    grain_strength: float = 1.0,
    vignette_strength: float = 1.0,
    srt_path: str | None = None,
) -> None:
    """Apply LUT + grain/vignette (Q10, adjustable via sliders in the
    review screen) and mix the kept original audio with the background
    music at a fixed reduced volume (PRD 4.8). Optionally burns in
    user-authored subtitle cues (manual text + timeline, not ASR)."""
    grain_alls = max(0.0, grain_strength) * 8
    # vignette's `angle` param is inverted: PI/2 = no vignette, smaller = stronger.
    vignette_angle = (3.14159265 / 2) - max(0.0, min(1.0, vignette_strength)) * (3.14159265 / 4)

    filters = [f"lut3d=file='{_escape_filter_path(lut_path)}'"]
    if grain_alls > 0:
        filters.append(f"noise=alls={grain_alls:.2f}:allf=t+u")
    if vignette_strength > 0:
        filters.append(f"vignette={vignette_angle:.4f}")
    if srt_path:
        filters.append(f"subtitles='{_escape_filter_path(srt_path)}'")
    vf = ",".join(filters)

    filter_complex = (
        "[0:a]anull[orig];"
        f"[1:a]volume={MUSIC_VOLUME_DB}dB[music];"
        "[orig][music]amix=inputs=2:duration=first:dropout_transition=0[aout]"
    )
    cmd = [
        ffmpeg_bin, "-y",
        "-i", concat_path,
        "-i", music_path,
        "-filter_complex", filter_complex,
        "-map", "0:v", "-vf", vf,
        "-map", "[aout]",
        "-c:v", "libx264", "-preset", "medium", "-crf", "18",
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
) -> None:
    os.makedirs(work_dir, exist_ok=True)
    segment_paths = []
    for i, slot in enumerate(slots):
        if not slot.candidates:
            continue  # nothing fit this slot; leave a gap rather than crash (V1 accepts this)
        cand = slot.candidates[slot.chosen]
        seg_path = os.path.join(work_dir, f"seg_{i:04d}.mp4")
        _conform_segment(cand.clip_path, cand.in_time, cand.out_time, seg_path, ffmpeg_bin)
        segment_paths.append(seg_path)

    if not segment_paths:
        raise RuntimeError("no slots produced a usable segment")

    concat_path = os.path.join(work_dir, "concat.mp4")
    _concat(segment_paths, concat_path, ffmpeg_bin)
    _grade_and_mix(
        concat_path, music_path, lut_path, output_path, ffmpeg_bin,
        grain_strength=grain_strength, vignette_strength=vignette_strength, srt_path=srt_path,
    )
