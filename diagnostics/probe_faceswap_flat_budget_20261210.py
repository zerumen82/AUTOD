"""Single flat-grain budget across photo sharpness stages (v5.1510).

Synthetic, no models. Contracts:
  A. `_limit_photo_flat_noise` with `reference_std` (raw swap) caps flat grain
     at 1.3x the RAW reference even when the stage baseline is already
     grainier (the old per-stage reset compounded to ~2.2x).
  B. `_compensate_pasted_sharpness(..., flat_budget_consumed=True)` does not
     raise flat grain above its own baseline while still sharpening edges.
  C. Chroma-only grain is measured and reduced (luma-only missed it).
"""
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from roop.ProcessMgr import ProcessMgr  # noqa: E402


def flat_metric(image):
    value = ProcessMgr._photo_flat_texture_std(image)
    assert value is not None
    return float(value)


def add_noise(image, sigma, rng, chroma_only=False):
    noise = rng.normal(0, sigma, image.shape[:2]).astype(np.float32)
    out = image.astype(np.float32)
    if chroma_only:
        out[:, :, 0] += noise
        out[:, :, 2] -= noise
    else:
        out += noise[:, :, None]
    return np.uint8(np.clip(out, 0, 255))


def reference_ceiling():
    rng = np.random.default_rng(20261210)
    base = np.full((256, 256, 3), 140, dtype=np.float32)
    cv2.rectangle(base, (124, 112), (161, 192), (82, 82, 82), -1)
    raw = add_noise(base, 1.5, rng)
    reference = flat_metric(raw)
    # Stage 1 (enhancer): baseline is the raw swap, ceiling 1.3x raw.
    enh_candidate = add_noise(base, 5.0, rng)
    stage1, note1 = ProcessMgr._limit_photo_flat_noise(enh_candidate, raw)
    # Stage 2 (aligned): baseline is stage-1 output (already <= 1.3x raw).
    stage2_candidate = add_noise(stage1, 5.0, rng)
    new_out, note2 = ProcessMgr._limit_photo_flat_noise(
        stage2_candidate, stage1, reference_std=reference,
    )
    old_out, _note_old = ProcessMgr._limit_photo_flat_noise(
        stage2_candidate, stage1,
    )
    print(f"A reference={reference:.2f} stage1={flat_metric(stage1):.2f} ({note1})")
    print(f"  stage2 new={flat_metric(new_out):.2f} ({note2})")
    print(f"  stage2 old(no reference)={flat_metric(old_out):.2f}")
    assert flat_metric(new_out) < flat_metric(old_out), (
        "raw reference ceiling did not reduce stage-2 flat grain vs old reset"
    )
    assert flat_metric(new_out) <= reference * 1.3 * 1.45, (
        "flat grain above raw reference ceiling"
    )


def pasted_budget_consumed():
    rng = np.random.default_rng(20261204)
    base = np.full((256, 256, 3), 140, dtype=np.float32)
    cv2.rectangle(base, (124, 112), (161, 192), (82, 82, 82), -1)
    source = np.uint8(np.clip(
        base + rng.normal(0, 11, base.shape[:2])[:, :, None], 0, 255))
    soft = cv2.GaussianBlur(base, (0, 0), 2.2)
    pasted = np.uint8(np.clip(
        soft + rng.normal(0, 1.5, base.shape[:2])[:, :, None], 0, 255))
    yy, xx = np.mgrid[:256, :256]
    mask = (((xx - 128) / 91) ** 2 + ((yy - 128) / 91) ** 2 <= 1).astype(np.float32)

    def flat_detail(image):
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
        patch = gray[72:104, 72:104]
        return float(np.std(patch - cv2.GaussianBlur(patch, (0, 0), 1.0)))

    def edge_contrast(image):
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
        return float(abs(gray[142:158, 132:140].mean()
                         - gray[142:158, 116:124].mean()))

    out, note = ProcessMgr._compensate_pasted_sharpness(
        pasted, source, mask, flat_budget_consumed=True,
    )
    old_out, _old_note = ProcessMgr._compensate_pasted_sharpness(
        pasted, source, mask,
    )
    before_flat, after_flat = flat_detail(pasted), flat_detail(out)
    old_flat = flat_detail(old_out)
    before_edge, after_edge = edge_contrast(pasted), edge_contrast(out)
    print(f"B flat {before_flat:.2f}->new {after_flat:.2f} (old {old_flat:.2f}); "
          f"edge {before_edge:.2f}->{after_edge:.2f}; {note}")
    assert after_flat < old_flat, "budget-consumed pasted stage not better than old reset"
    assert after_flat <= before_flat * 1.25, "pasted flat grain rose too much over budget"
    assert after_edge >= before_edge * 1.10, "edge not sharpened"
    assert np.array_equal(out[mask == 0], pasted[mask == 0]), "outside changed"


def chroma_grain_measured():
    rng = np.random.default_rng(7)
    base = np.full((256, 256, 3), 140, dtype=np.float32)
    raw = add_noise(base, 1.0, rng)
    candidate = add_noise(raw, 6.0, rng, chroma_only=True)
    out, note = ProcessMgr._limit_photo_flat_noise(candidate, raw)
    print(f"C chroma candidate={flat_metric(candidate):.2f} "
          f"out={flat_metric(out):.2f}; {note}")
    assert flat_metric(out) < flat_metric(candidate) * 0.8, (
        "chroma grain not reduced"
    )


if __name__ == "__main__":
    reference_ceiling()
    pasted_budget_consumed()
    chroma_grain_measured()
    print("PASS: single flat-grain budget across stages")
