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
    combined: np.ndarray  # per-frame, 0..1 quality+motion blend (see below)
    motion: np.ndarray = None  # per-frame 0..1 normalized flow magnitude


def combine_scores(clips: dict[str, ClipAnalysis]) -> list[ScoredClip]:
    all_sharp = np.concatenate([c.sharpness for c in clips.values()])
    lo, hi = np.percentile(all_sharp, [5, 95])
    span = max(hi - lo, 1e-8)

    all_flow = np.concatenate([c.flow_magnitude for c in clips.values()])
    flo, fhi = np.percentile(all_flow, [50, 95])
    fspan = max(fhi - flo, 1e-8)

    scored = []
    for path, analysis in clips.items():
        sharp_norm = np.clip((analysis.sharpness - lo) / span, 0.0, 1.0)
        quality = (sharp_norm + analysis.exposure + analysis.shake) / 3.0
        # Motion is a plus, not just a shake risk: the liveliest moment of a
        # surf/action clip is usually the keeper. Quality still dominates
        # (0.75) so blurry chaos doesn't win; cutter.py adds a further
        # strong-beat bonus so big action lands on big beats.
        motion = np.clip((analysis.flow_magnitude - flo) / fspan, 0.0, 1.0)
        combined = 0.75 * quality + 0.25 * motion
        scored.append(ScoredClip(path=path, analysis=analysis, combined=combined, motion=motion))
    return scored
