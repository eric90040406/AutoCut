"""Per-frame quality scoring for source clips: sharpness, exposure, shake.

Runs on a low-resolution proxy decode (Q15) so the background analysis
queue stays fast even on 4K 60/120fps action-cam footage.

Two optical-flow-derived signals show up across this codebase but measure
different things from the same flow field:
- `shake` (this file): frame-to-frame flow-magnitude *jitter* (local
  variance), used as a clip-quality signal in candidate ranking (Q7/Q8) --
  a smooth pan or a static tripod shot should both score well; only
  jittery handheld shake should be penalized.
- motion peak (see cutter.py arbitration): raw flow *magnitude*, used only
  to pick the liveliest frame within a beat's +/-N-frame window (Q4).
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

PROXY_HEIGHT = 320  # analyze at low-res, cut/export at source res (480 was ~3x slower for no ranking gain)


@dataclass
class ClipAnalysis:
    fps: float
    frame_count: int
    duration: float
    sharpness: np.ndarray       # Laplacian variance, raw (normalized later against the whole project's population, not per-clip)
    exposure: np.ndarray        # 0..1, self-normalized (1 = well exposed)
    flow_magnitude: np.ndarray  # raw mean optical-flow magnitude per frame
    shake: np.ndarray           # 0..1, self-normalized (1 = stable)
    scene_cuts: np.ndarray = None  # frame indices where a hard scene cut starts


def _resize_proxy(frame: np.ndarray) -> np.ndarray:
    h, w = frame.shape[:2]
    if h <= PROXY_HEIGHT:
        return frame
    scale = PROXY_HEIGHT / h
    return cv2.resize(frame, (int(w * scale), PROXY_HEIGHT))


def analyze_clip(video_path: str) -> ClipAnalysis:
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise IOError(f"cannot open {video_path}")

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0

    sharpness: list[float] = []
    exposure: list[float] = []
    flow_mag: list[float] = []

    prev_gray = None
    prev_small = None
    prev_hist = None
    scene_cuts: list[int] = []
    frame_idx = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        proxy = _resize_proxy(frame)
        gray = cv2.cvtColor(proxy, cv2.COLOR_BGR2GRAY)

        lap = cv2.Laplacian(gray, cv2.CV_64F)
        sharpness.append(float(lap.var()))

        hist = cv2.calcHist([gray], [0], None, [64], [0, 256]).flatten()
        hist = hist / (hist.sum() + 1e-8)
        if prev_hist is not None:
            # Histogram-intersection distance: a hard cut swaps most of the
            # tonal distribution in one frame, normal motion does not.
            dist = 1.0 - float(np.minimum(hist, prev_hist).sum())
            if dist > 0.55:
                scene_cuts.append(frame_idx)
        prev_hist = hist
        frame_idx += 1
        hist = cv2.calcHist([gray], [0], None, [256], [0, 256]).flatten()
        total = hist.sum()
        frac_over = hist[250:].sum() / total
        frac_under = hist[:5].sum() / total
        exposure.append(max(0.0, 1.0 - float(frac_over + frac_under)))

        if prev_gray is not None:
            # Flow on a half-size gray: magnitude ranking is preserved,
            # cost drops ~4x. Farneback dominates analysis time.
            small = cv2.resize(gray, None, fx=0.5, fy=0.5)
            flow = cv2.calcOpticalFlowFarneback(
                prev_small, small, None, 0.5, 2, 11, 2, 5, 1.1, 0
            )
            mag = np.sqrt(flow[..., 0] ** 2 + flow[..., 1] ** 2)
            flow_mag.append(float(mag.mean()))
        else:
            flow_mag.append(0.0)
        prev_gray = gray
        prev_small = cv2.resize(gray, None, fx=0.5, fy=0.5)

    cap.release()

    frame_count = len(sharpness)
    if frame_count == 0:
        raise ValueError(f"no frames decoded from {video_path}")

    flow_arr = np.asarray(flow_mag, dtype=np.float64)

    # Jitter = local std-dev of flow magnitude over a short rolling window;
    # a smooth pan has near-constant magnitude (low jitter) even though the
    # magnitude itself is high, so this isolates shake from intended motion.
    window = 5
    jitter = np.zeros_like(flow_arr)
    for i in range(frame_count):
        lo = max(0, i - window // 2)
        hi = min(frame_count, i + window // 2 + 1)
        jitter[i] = flow_arr[lo:hi].std()
    jitter_norm = jitter / (jitter.max() + 1e-8)
    shake_score = 1.0 - jitter_norm

    return ClipAnalysis(
        fps=fps,
        frame_count=frame_count,
        duration=frame_count / fps,
        sharpness=np.asarray(sharpness, dtype=np.float64),
        exposure=np.asarray(exposure, dtype=np.float64),
        flow_magnitude=flow_arr,
        shake=shake_score,
        scene_cuts=np.asarray(scene_cuts, dtype=np.int64),
    )
