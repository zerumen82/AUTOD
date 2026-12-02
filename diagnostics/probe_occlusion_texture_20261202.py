"""CPU evidence for overflow in the real foreground detector; no model inference.

Records actual OpenCV threshold inputs/outputs without replacing their result.
The before variant restores only the two derivative uint8 casts in memory.
Photographic crops are pre-existing diagnostic artifacts, not synthetic faces.
"""

import argparse
import inspect
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from roop.quality_enhancements import detect_foreground_occlusion  # noqa: E402


def observed_call(function, photo):
    original = cv2.threshold
    records = []

    def observe(values, threshold, maximum, mode):
        result = original(values, threshold, maximum, mode)
        records.append({
            "input": values.copy(), "output": result[1].copy(),
            "threshold": threshold,
        })
        return result

    with patch.object(cv2, "threshold", side_effect=observe):
        mask = function(photo, photo)
    return mask, records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("photos", type=Path, nargs="*")
    parser.add_argument("--report", type=Path, default=ROOT / "diagnostics/out/occlusion_texture_20261202")
    args = parser.parse_args()
    photos = args.photos or [
        ROOT / "diagnostics/out/audit_fix_faceswap_photo_20261025/composition_cpu_1792953171947952700/case_0_grace_hopper/target_crop.png",
        ROOT / "diagnostics/out/mouth_math_review_20261006/oral_evidence_cpu_1791267282986338200/0_current_aligned_0.png",
        ROOT / "diagnostics/out/mouth_math_review_20261006/oral_evidence_cpu_1791267174954865800/0_current_aligned_0.png",
    ]
    output = args.report / str(time.time_ns())
    output.mkdir(parents=True)
    source = inspect.getsource(detect_foreground_occlusion)
    before_source = source
    for variable in ("tgt_sob_mag", "tgt_lap_abs"):
        before_source = before_source.replace(
            f"cv2.threshold({variable},", f"cv2.threshold({variable}.astype(np.uint8),",
        )
    namespace = {"cv2": cv2, "np": np}
    exec(compile(before_source, "before_uint8_detector", "exec"), namespace)
    before = namespace["detect_foreground_occlusion"]
    report = {"scope": "CPU detector only; no claim of semantic occlusion or visual FaceSwap quality", "cases": []}
    recovered_total = 0
    for index, path in enumerate(photos):
        photo = cv2.imread(str(path))
        assert photo is not None, path
        baseline, old_calls = observed_call(before, photo)
        current, calls = observed_call(detect_foreground_occlusion, photo)
        assert len(calls) == len(old_calls) and len(calls) in (2, 4)
        assert current.shape == photo.shape[:2] and current.dtype == np.float32
        assert np.isfinite(current).all() and current.min() >= 0 and current.max() <= 1
        stages = []
        for stage, (new, old) in enumerate(zip(calls, old_calls)):
            values = new["input"]
            if stage in (0, len(calls) - 1):
                assert values.dtype == np.float32, "Derivative threshold received wrapped uint8 values"
            else:
                assert np.array_equal(values, old["input"]), "Unrelated LAB behavior changed"
            expected = (values > new["threshold"]) * 255
            assert np.array_equal(new["output"], expected)
            lost = int(((values > 255) & (expected > 0) & (old["output"] == 0)).sum())
            recovered_total += lost
            stages.append({"maximum": float(values.max()), "threshold": float(new["threshold"]), "recovered_overflow_edges": lost})
        if all(float(call["input"].max()) <= 255 for call in (calls[0], calls[-1])):
            assert np.array_equal(current, baseline), "Non-overflow photograph changed"
        # Detector remains swap-independent: replacing the generated face must
        # not change what is measured from the unmodified destination photo.
        invariant = detect_foreground_occlusion(np.zeros_like(photo), photo)
        assert np.array_equal(invariant, current)
        # The measured interior remains authoritative despite extra strong edges.
        empty_domain = detect_foreground_occlusion(photo, photo, interior_mask=np.zeros(photo.shape[:2], np.float32))
        assert np.count_nonzero(empty_domain) == 0
        changed = int(np.count_nonzero(current != baseline))
        for label, mask in (("before", baseline), ("after", current)):
            assert cv2.imwrite(str(output / f"{index}_{label}_mask.png"), np.rint(mask * 255).astype(np.uint8))
        report["cases"].append({"photo": str(path), "stages": stages, "changed_mask_pixels": changed,
                                "before_fraction": float((baseline > .1).mean()), "after_fraction": float((current > .1).mean())})
    assert recovered_total > 0, "Real crops did not reproduce overflow"
    report["recovered_overflow_edges"] = recovered_total
    report["passed"] = True
    (output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({"passed": True, "photos": len(photos), "recovered_overflow_edges": recovered_total, "output": str(output)}))


if __name__ == "__main__":
    main()
