"""Write user-entered subtitle cues (manual text + timeline, not speech
recognition) to an .srt file for FFmpeg's `subtitles` filter to burn in."""
from __future__ import annotations


def _format_timestamp(seconds: float) -> str:
    ms_total = round(seconds * 1000)
    hours, ms_total = divmod(ms_total, 3_600_000)
    minutes, ms_total = divmod(ms_total, 60_000)
    secs, ms = divmod(ms_total, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def write_srt(cues: list[dict], path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for i, cue in enumerate(cues, start=1):
            start = _format_timestamp(float(cue["start"]))
            end = _format_timestamp(float(cue["end"]))
            text = str(cue["text"]).replace("\n", "\n")
            f.write(f"{i}\n{start} --> {end}\n{text}\n\n")
