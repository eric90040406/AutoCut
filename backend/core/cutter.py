"""Build the edit decision list: which clip fills each beat slot, and
which in/out points within that clip.

Design notes tying back to the PRD grilling session:
- Q11: per clip, slide a `slot_duration`-wide window and take the
  highest-average-score position (prefix sums over the already-computed
  per-frame `combined` score make this O(n), not the "expensive scan" it
  first sounds like).
- Q4: originally specced as a separate +/-N-frame nudge at the beat point
  to dodge motion blur / catch a motion peak. Implemented here as a small
  boundary refinement applied to the window Q11 already found, rather
  than a second independent search -- doing both in full would optimize
  the same thing twice. The peak-motion half of Q4 is not separately
  pursued; sharpness/shake already keep blurry or jittery frames out of
  the chosen window.
- Q8/Q17: every clip's best available window for a slot becomes one
  ranked candidate; the full ranked list is kept (not just the winner) so
  a future "next candidate" swap UI can cycle through it without
  recomputing anything.
- Dedup (Q8): once a clip's time range is used for a slot, later slots
  can't reuse the overlapping range. This is computed once, in slot
  order, assuming each slot keeps its top-ranked candidate; swapping a
  slot's choice later (Q17) does not retroactively recompute other slots.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .beats import BeatResult
from .combine import ScoredClip

BOUNDARY_REFINE_FRAMES = 5


@dataclass
class Candidate:
    clip_path: str
    in_time: float
    out_time: float
    score: float


@dataclass
class Slot:
    slot_start: float
    slot_end: float
    candidates: list[Candidate]  # sorted best-first; [] if nothing fit
    chosen: int = 0
    # Transition used when cutting INTO this slot from the previous one
    # (PRD 4.7): None = hard cut, else an FFmpeg xfade transition name.
    # Slot 0 is always None -- there's no previous slot to transition from.
    transition_in: str | None = None

    def to_dict(self) -> dict:
        return {
            "slot_start": self.slot_start,
            "slot_end": self.slot_end,
            "chosen": self.chosen,
            "transition_in": self.transition_in,
            "candidates": [
                {"clip_path": c.clip_path, "in_time": c.in_time, "out_time": c.out_time, "score": c.score}
                for c in self.candidates
            ],
        }

    @staticmethod
    def from_dict(d: dict) -> "Slot":
        return Slot(
            slot_start=d["slot_start"],
            slot_end=d["slot_end"],
            chosen=d.get("chosen", 0),
            transition_in=d.get("transition_in"),
            candidates=[Candidate(**c) for c in d["candidates"]],
        )


def _prefix_sums(arr: np.ndarray) -> np.ndarray:
    p = np.zeros(len(arr) + 1)
    np.cumsum(arr, out=p[1:])
    return p


def _best_window(
    combined: np.ndarray,
    prefix: np.ndarray,
    need_frames: int,
    used: list[tuple[int, int]],
    scene_cuts: np.ndarray | None = None,
) -> tuple[int, float] | None:
    n = len(combined)
    if need_frames <= 0 or need_frames > n:
        return None
    # Vectorized: window averages from prefix sums, invalid starts masked
    # out (used ranges + windows straddling a hard scene cut -- the chosen
    # segment should be one continuous shot).
    starts = np.arange(0, n - need_frames + 1)
    avgs = (prefix[starts + need_frames] - prefix[starts]) / need_frames
    valid = np.ones(len(starts), dtype=bool)
    for u_start, u_end in used:
        valid &= ~((starts < u_end) & (starts + need_frames > u_start))
    if scene_cuts is not None and len(scene_cuts):
        for cut in scene_cuts:
            valid &= ~((starts < cut) & (starts + need_frames > cut))
    if not valid.any():
        return None
    avgs = np.where(valid, avgs, -np.inf)
    best_start = int(np.argmax(avgs))
    return best_start, float(avgs[best_start])


def _refine_boundary(sharpness: np.ndarray, frame: int) -> int:
    """Nudge a cut-edge frame index to the sharpest frame within +/-N
    frames, so the exact transition instant isn't blurred even if it fell
    inside the window's high-scoring average (Q4)."""
    n = len(sharpness)
    lo = max(0, frame - BOUNDARY_REFINE_FRAMES)
    hi = min(n, frame + BOUNDARY_REFINE_FRAMES + 1)
    window = sharpness[lo:hi]
    return lo + int(np.argmax(window))


STRONG_BEAT_TRANSITIONS = ["fadewhite", "zoomin"]  # PRD 4.7: flash / zoom impact


def build_slots(beats: BeatResult, clips: list[ScoredClip]) -> list[Slot]:
    used_ranges: dict[str, list[tuple[int, int]]] = {c.path: [] for c in clips}
    slots: list[Slot] = []
    strong_count = 0

    for i, (slot_start, slot_end) in enumerate(zip(beats.beat_times[:-1], beats.beat_times[1:])):
        slot_duration = float(slot_end - slot_start)

        transition_in = None
        if i > 0 and bool(beats.is_strong[i]):
            transition_in = STRONG_BEAT_TRANSITIONS[strong_count % len(STRONG_BEAT_TRANSITIONS)]
            strong_count += 1
        candidates: list[tuple[float, ScoredClip, int, int]] = []  # score, clip, start, end

        for clip in clips:
            fps = clip.analysis.fps
            need_frames = int(round(slot_duration * fps))
            prefix = _prefix_sums(clip.combined)
            result = _best_window(clip.combined, prefix, need_frames, used_ranges[clip.path],
                                  scene_cuts=clip.analysis.scene_cuts)
            if result is None:
                continue
            start_frame, score = result
            # Strong beat -> reward action: scale the motion bonus by how
            # strong this beat is, so peak movement lands on peak music.
            if clip.motion is not None and i < len(beats.strength):
                motion_avg = float(clip.motion[start_frame:start_frame + need_frames].mean())
                score = score + 0.15 * float(beats.strength[i]) * motion_avg
            candidates.append((score, clip, start_frame, start_frame + need_frames))

        candidates.sort(key=lambda c: c[0], reverse=True)

        cand_objs = []
        for score, clip, start_frame, end_frame in candidates:
            fps = clip.analysis.fps
            refined_start = _refine_boundary(clip.analysis.sharpness, start_frame)
            refined_end = _refine_boundary(clip.analysis.sharpness, end_frame - 1) + 1
            cand_objs.append(Candidate(
                clip_path=clip.path,
                in_time=refined_start / fps,
                out_time=refined_end / fps,
                score=float(score),
            ))

        slots.append(Slot(
            slot_start=float(slot_start), slot_end=float(slot_end),
            candidates=cand_objs, transition_in=transition_in,
        ))

        if cand_objs:
            top = candidates[0]
            _, top_clip, top_start, top_end = top
            used_ranges[top_clip.path].append((top_start, top_end))

    return slots
