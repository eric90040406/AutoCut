"""Generate a placeholder teal-orange .cube LUT from the PRD's appendix
description (Q10): warm white balance, lifted/faded blacks, low contrast,
shadows pushed teal, highlights pushed amber/orange.

This stands in for a hand-graded LUT until one is sourced -- swapping it
out later is just pointing FFmpeg's lut3d filter at a different .cube
file, no code changes needed.
"""
from __future__ import annotations

import numpy as np


def _generate(size: int, intensity: float = 1.0) -> np.ndarray:
    axis = np.linspace(0.0, 1.0, size)
    b0, g0, r0 = np.meshgrid(axis, axis, axis, indexing="ij")  # b slowest-varying to match .cube order below
    r, g, b = r0, g0, b0

    # Lift blacks + lower contrast: compress the low end upward, whole
    # range toward mid-gray a bit ("陰影褪色不死黑", "低對比柔和畫面").
    lift = 0.06
    contrast = 0.85
    r = (r - 0.5) * contrast + 0.5 + lift * (1 - r)
    g = (g - 0.5) * contrast + 0.5 + lift * (1 - g)
    b = (b - 0.5) * contrast + 0.5 + lift * (1 - b)

    # Warm white balance: push red up, blue down globally.
    r = r + 0.05
    b = b - 0.05

    # Split-tone by luminance: shadows -> teal (boost G/B, cut R),
    # highlights -> orange/amber (boost R, cut B).
    luma = 0.299 * r + 0.587 * g + 0.114 * b
    shadow_w = np.clip(1.0 - luma * 1.6, 0.0, 1.0)
    highlight_w = np.clip((luma - 0.4) * 1.6, 0.0, 1.0)

    r = r - 0.05 * shadow_w + 0.08 * highlight_w
    g = g + 0.02 * shadow_w + 0.02 * highlight_w
    b = b + 0.06 * shadow_w - 0.08 * highlight_w

    graded = np.stack([r, g, b], axis=-1)
    identity = np.stack([r0, g0, b0], axis=-1)
    # intensity blends graded <-> identity so a UI slider can dial the
    # look in/out without needing a second LUT file.
    blended = identity + (graded - identity) * np.clip(intensity, 0.0, 1.0)
    return np.clip(blended, 0.0, 1.0)


def write_cube(path: str, size: int = 33, intensity: float = 1.0) -> None:
    lut = _generate(size, intensity)
    with open(path, "w") as f:
        f.write("TITLE \"teal_orange_placeholder\"\n")
        f.write(f"LUT_3D_SIZE {size}\n")
        f.write("DOMAIN_MIN 0.0 0.0 0.0\n")
        f.write("DOMAIN_MAX 1.0 1.0 1.0\n")
        # .cube order: red fastest, then green, then blue slowest.
        for bi in range(size):
            for gi in range(size):
                for ri in range(size):
                    r, g, b = lut[bi, gi, ri]
                    f.write(f"{r:.6f} {g:.6f} {b:.6f}\n")


if __name__ == "__main__":
    import sys

    out = sys.argv[1] if len(sys.argv) > 1 else "teal_orange_placeholder.cube"
    intensity = float(sys.argv[2]) if len(sys.argv) > 2 else 1.0
    write_cube(out, intensity=intensity)
    print(f"wrote {out} at intensity={intensity}")
