"""Reproduce grain amplification when a noisy photo drives pasted sharpness.

No models or user photos are loaded. The source has a measurable edge and a
noisy flat area; the pasted face starts softer with faint high-frequency noise.
The contract checks the final image, including a real edge and pixels outside
the blend support, rather than the implementation's pass count.
"""

import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from roop.ProcessMgr import ProcessMgr  # noqa: E402


def flat_detail(image):
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    patch = gray[72:104, 72:104]
    return float(np.std(patch - cv2.GaussianBlur(patch, (0, 0), 1.0)))


def edge_contrast(image):
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    return float(abs(gray[142:158, 132:140].mean() - gray[142:158, 116:124].mean()))


def main():
    rng = np.random.default_rng(20261204)
    base = np.full((256, 256, 3), 140, dtype=np.float32)
    cv2.rectangle(base, (124, 112), (161, 192), (82, 82, 82), -1)
    source = np.uint8(np.clip(base + rng.normal(0, 11, base.shape[:2])[:, :, None], 0, 255))
    soft = cv2.GaussianBlur(base, (0, 0), 2.2)
    pasted = np.uint8(np.clip(soft + rng.normal(0, 1.5, base.shape[:2])[:, :, None], 0, 255))
    yy, xx = np.mgrid[:256, :256]
    mask = (((xx - 128) / 91) ** 2 + ((yy - 128) / 91) ** 2 <= 1).astype(np.float32)
    out, note = ProcessMgr._compensate_pasted_sharpness(pasted, source, mask)
    before_noise, after_noise = flat_detail(pasted), flat_detail(out)
    before_edge, after_edge = edge_contrast(pasted), edge_contrast(out)
    print(f"flat detail {before_noise:.2f} -> {after_noise:.2f}; "
          f"edge contrast {before_edge:.2f} -> {after_edge:.2f}; {note}")
    assert after_noise <= before_noise * 1.5, "flat grain amplified"
    assert after_edge >= before_edge * 1.10, "facial edge not sharpened meaningfully"
    assert np.array_equal(out[mask == 0], pasted[mask == 0]), "outside changed"
    print("PASS: flat grain controlled, edge preserved, exterior unchanged")


if __name__ == "__main__":
    main()
