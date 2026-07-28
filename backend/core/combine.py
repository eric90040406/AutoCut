"""Cross-clip score normalization and combination (Q7, Q8).

Sharpness is a raw Laplacian variance and its scale depends heavily on
clip content/resolution, so it's only comparable across clips after
normalizing against the whole project's population -- unlike exposure
and shake, which scoring.py already self-normalizes to 0..1 per clip.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .scoring import ClipAnalysis


@dataclass
class ScoredClip:
    path: str
    analysis: ClipAnalysis
    combined: np.ndarray  # per-frame, 0..1, equal-weight avg of sharpness/exposure/shake


def combine_scores(clips: dict[str, ClipAnalysis]) -> list[ScoredClip]:
    all_sharp = np.concatenate([c.sharpness for c in clips.values()])
    lo, hi = np.percentile(all_sharp, [5, 95])
    span = max(hi - lo, 1e-8)

    scored = []
    for path, analysis in clips.items():
        sharp_norm = np.clip((analysis.sharpness - lo) / span, 0.0, 1.0)
        combined = (sharp_norm + analysis.exposure + analysis.shake) / 3.0
        scored.append(ScoredClip(path=path, analysis=analysis, combined=combined))
    return scored
