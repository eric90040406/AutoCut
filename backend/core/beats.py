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
    strength: np.ndarray  # 0..1 per beat_times entry, onset energy at that instant
    is_strong: np.ndarray  # bool per beat_times entry (PRD 4.7 transition grading)
    duration: float = 0.0  # music length in seconds
    waveform: np.ndarray = None  # 0..1 peak envelope (~600 buckets) for the timeline UI


# Above this coefficient of variation, beat intervals are considered too
# irregular to trust as a strong rhythmic pulse. Tune once real music is
# tested (Q19) -- this is a starting guess, not a calibrated threshold.
IRREGULARITY_THRESHOLD = 0.35

# Beats at or above this percentile of onset-envelope energy are "strong"
# (PRD 4.7: strong beats get a flash/zoom transition, others a hard cut).
STRONG_BEAT_PERCENTILE = 65


def _compute_strength(y: np.ndarray, sr: int, beat_times: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    if len(beat_times) == 0:  # ambient music with no detectable pulse
        return np.zeros(0), np.zeros(0, dtype=bool)
    onset_env = librosa.onset.onset_strength(y=y, sr=sr)
    onset_times = librosa.times_like(onset_env, sr=sr)
    raw = np.interp(beat_times, onset_times, onset_env)
    span = raw.max() - raw.min()
    strength = (raw - raw.min()) / span if span > 1e-8 else np.zeros_like(raw)

    if len(strength) <= 2:
        is_strong = np.zeros(len(strength), dtype=bool)
    else:
        # Endpoints aren't real transition joins (nothing precedes the
        # first slot or follows the last), so the threshold is judged
        # only over interior beats.
        threshold = np.percentile(strength[1:-1], STRONG_BEAT_PERCENTILE)
        is_strong = strength >= threshold
        is_strong[0] = is_strong[-1] = False

    return strength, is_strong


def _waveform_peaks(y: np.ndarray, buckets: int = 600) -> np.ndarray:
    if len(y) == 0:
        return np.zeros(0)
    edges = np.linspace(0, len(y), min(buckets, len(y)) + 1).astype(int)
    peaks = np.array([np.max(np.abs(y[edges[i]:edges[i+1]])) if edges[i+1] > edges[i] else 0.0
                      for i in range(len(edges) - 1)])
    m = peaks.max()
    return peaks / m if m > 1e-8 else peaks


def detect_beats(audio_path: str) -> BeatResult:
    y, sr = librosa.load(audio_path, sr=None, mono=True)
    duration = float(len(y) / sr) if sr else 0.0
    waveform = _waveform_peaks(y)
    tempo, beat_frames = librosa.beat.beat_track(y=y, sr=sr)
    beat_times = librosa.frames_to_time(beat_frames, sr=sr)

    if len(beat_times) < 3:
        # Not enough beats to judge regularity; treat as unreliable.
        strength, is_strong = _compute_strength(y, sr, beat_times)
        return BeatResult(
            beat_times=beat_times,
            tempo_bpm=float(np.asarray(tempo).item()),
            confident=False,
            interval_cv=float("inf"),
            strength=strength,
            is_strong=is_strong,
            duration=duration,
            waveform=waveform,
        )

    intervals = np.diff(beat_times)
    cv = float(np.std(intervals) / np.mean(intervals))
    confident = cv <= IRREGULARITY_THRESHOLD
    strength, is_strong = _compute_strength(y, sr, beat_times)

    return BeatResult(
        beat_times=beat_times,
        tempo_bpm=float(np.asarray(tempo).item()),
        confident=confident,
        interval_cv=cv,
        strength=strength,
        is_strong=is_strong,
        duration=duration,
        waveform=waveform,
    )
