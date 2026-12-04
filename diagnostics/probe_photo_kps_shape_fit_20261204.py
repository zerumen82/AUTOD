"""Photo alignment recovery must correct containment without deforming shape.

The clamp projects each landmark to the bbox edge. On a large face the relaxed
margin permits a move of tens of pixels, which changes eye/nose/mouth geometry.
The photo path now fits a uniform scale about the centroid, preserving shape.
"""

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from roop.ProcessMgr import ProcessMgr  # noqa: E402
from roop.faceswap_config import landmarks_fit_bbox  # noqa: E402


def procrustes_residual(a, b):
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    a = a - a.mean(axis=0)
    b = b - b.mean(axis=0)
    u, s, vt = np.linalg.svd(a.T @ b)
    aligned = (a * (s.sum() / max(np.sum(a ** 2), 1e-9))) @ (u @ vt)
    return float(np.mean(np.linalg.norm(aligned - b, axis=1)))


def main():
    checks = []

    def check(name, condition, detail):
        checks.append((name, bool(condition)))
        print(f"{'PASS' if condition else 'FAIL'} {name}: {detail}")

    # A 400 px face: a landmark 12 px outside the bbox is inside the relaxed
    # 5 % margin (20 px), so the old clamp accepted it and moved it 12 px.
    bbox = np.array([100, 100, 500, 500], dtype=np.float32)
    kps = np.array([
        [88, 220], [300, 210], [210, 315], [160, 385], [275, 390],
    ], dtype=np.float32)
    assert landmarks_fit_bbox(kps, bbox, relaxed=True)
    assert not landmarks_fit_bbox(kps, bbox)

    fitted = ProcessMgr._fit_kps_similarity_to_bbox(kps, bbox)
    check("photo fit returns points", fitted is not None, fitted is not None)
    if fitted is not None:
        check("fitted landmarks stay inside strict bbox",
              landmarks_fit_bbox(fitted, bbox), "strict containment")
        residual = procrustes_residual(kps, fitted)
        check("photo fit preserves landmark shape", residual < 0.05,
              f"shape residual {residual:.4f}px")
        clamped = ProcessMgr._clamp_kps_to_bbox(kps, bbox)
        clamp_residual = procrustes_residual(kps, clamped)
        check("old clamp was the deforming option", clamp_residual > residual,
              f"clamp {clamp_residual:.2f}px vs fit {residual:.2f}px")

    # A broken set far outside the face must be rejected, not squeezed into a
    # tiny face. Better no swap than a deformed one.
    far = kps.copy()
    far[0] = [-400, -400]
    check("degenerate recovery rejected",
          ProcessMgr._fit_kps_similarity_to_bbox(far, bbox) is None,
          "scale floor")

    failed = [name for name, passed in checks if not passed]
    print(f"RESULT: {len(checks) - len(failed)}/{len(checks)} PASS")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
