"""Beat detection: turn a music file into a list of cut-point timestamps.

Q4 / Q19 decisions this implements:
- librosa.beat.beat_track drives the primary timeline (music-first).
- Beat-interval regularity is checked; irregular audio (ambient/no clear
  pulse) still produces beats but is flagged so the caller can warn the
  user without blocking the pipeline.
"""
from __future__ import annotations

from dataclasses import dataclass

import librosa
import numpy as np


@dataclass
class BeatResult:
    beat_times: np.ndarray  # seconds, monotonically increasing
    tempo_bpm: float
    confident: bool
    interval_cv: float  # coefficient of variation of beat intervals


# Above this coefficient of variation, beat intervals are considered too
# irregular to trust as a strong rhythmic pulse. Tune once real music is
# tested (Q19) -- this is a starting guess, not a calibrated threshold.
IRREGULARITY_THRESHOLD = 0.35


def detect_beats(audio_path: str) -> BeatResult:
    y, sr = librosa.load(audio_path, sr=None, mono=True)
    tempo, beat_frames = librosa.beat.beat_track(y=y, sr=sr)
    beat_times = librosa.frames_to_time(beat_frames, sr=sr)

    if len(beat_times) < 3:
        # Not enough beats to judge regularity; treat as unreliable.
        return BeatResult(
            beat_times=beat_times,
            tempo_bpm=float(np.asarray(tempo).item()),
            confident=False,
            interval_cv=float("inf"),
        )

    intervals = np.diff(beat_times)
    cv = float(np.std(intervals) / np.mean(intervals))
    confident = cv <= IRREGULARITY_THRESHOLD

    return BeatResult(
        beat_times=beat_times,
        tempo_bpm=float(np.asarray(tempo).item()),
        confident=confident,
        interval_cv=cv,
    )
