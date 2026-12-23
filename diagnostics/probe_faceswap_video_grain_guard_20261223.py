"""Verify FaceSwap video flat-grain guard config and limiter behavior.

Run with PYTHONPATH=. : the synthetic patch has a sharp facial edge plus
flat skin-like areas. The candidate adds high-frequency grain over the raw
swap baseline; the video guard must keep flat grain at the raw level while
preserving the edge.
"""

import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from roop.ProcessMgr import ProcessMgr  # noqa: E402
from roop.faceswap_config import get_faceswap_config  # noqa: E402


def main():
    cfg = get_faceswap_config()
    assert "video_flat_noise_max_gain" in cfg, "missing video_flat_noise_max_gain"
    assert "video_flat_noise_min_std" in cfg, "missing video_flat_noise_min_std"
    assert float(cfg["video_flat_noise_max_gain"]) <= 1.0, (
        "video grain ceiling must not exceed the raw swap level"
    )

    rng = np.random.default_rng(20261223)
    base = np.full((256, 256, 3), 140, dtype=np.float32)
    cv2.rectangle(base, (124, 112), (161, 192), (82, 82, 82), -1)
    baseline = np.uint8(np.clip(base + rng.normal(0, 2.0, base.shape[:2])[:, :, None], 0, 255))
    candidate = np.uint8(np.clip(base + rng.normal(0, 4.0, base.shape[:2])[:, :, None], 0, 255))

    out, note = ProcessMgr._limit_photo_flat_noise(
        candidate, baseline,
        min_std_override=float(cfg["video_flat_noise_min_std"]),
        reference_std=ProcessMgr._photo_flat_texture_std(baseline),
        max_gain_override=float(cfg["video_flat_noise_max_gain"]),
    )

    def flat_detail(img):
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
        patch = gray[20:60, 20:60]
        return float(np.std(patch - cv2.GaussianBlur(patch, (0, 0), 1.0)))

    def edge_contrast(img):
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
        return float(abs(gray[142:158, 132:140].mean() - gray[142:158, 116:124].mean()))

    before = flat_detail(candidate)
    after = flat_detail(out)
    raw = flat_detail(baseline)
    edge_before = edge_contrast(candidate)
    edge_after = edge_contrast(out)
    print(f"flat grain candidate {before:.2f}, raw {raw:.2f}, guarded {after:.2f}; "
          f"edge {edge_before:.2f}->{edge_after:.2f}; {note}")
    assert after <= before * 0.80, "video guard did not reduce added flat grain"
    assert edge_after >= edge_before * 0.98, "guard flattened the facial edge"
    print("PASS: video added flat grain reduced, edge preserved")


if __name__ == "__main__":
    main()
