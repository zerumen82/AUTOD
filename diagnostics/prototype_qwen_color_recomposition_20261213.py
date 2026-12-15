"""Offline A/B: real cached Qwen decisions plus saved neural edits; no production mutation."""

import os
import sys
import json
import time
import hashlib
from pathlib import Path

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
import numpy as np  # noqa: E402 -- project root and offline setup
import torch  # noqa: E402 -- project root and offline setup
from PIL import Image  # noqa: E402 -- project root and offline setup
from roop.img_editor.img_editor_manager import ImgEditorManager  # noqa: E402 -- project root and offline setup
from roop.img_editor.measured_contour import measure_contour  # noqa: E402 -- project root and offline setup
from roop.img_editor.element_selection import load_settings  # noqa: E402 -- project root and offline setup

torch.set_num_threads(4)
folder = root / "diagnostics/out/perfect_20261213/qwen_color_prototype"
folder.mkdir(exist_ok=False)
measured_path = root / "logs/perfect_20261213/qwen_surface_policy/report.json"
classification = json.loads(measured_path.read_text(encoding="utf-8"))
rows = [r for r in classification["rows"] if not r["repeat"]]
fixtures = [
    dict(
        name="uniform",
        prompt="Change the uniform to burgundy",
        source="diagnostics/out/editor_repairs_20261213/perfect_final/uniform_source.png",
        raw="ui/tob/ComfyUI/output/FastEdit_01706_.png",
        previous="diagnostics/out/editor_repairs_20261213/perfect_final/uniform.png",
    ),
    dict(
        name="clothing",
        prompt="Change the astronaut suit to blue",
        source="diagnostics/out/editor_repairs_20261213/perfect_final/clothing_source.png",
        raw="ui/tob/ComfyUI/output/FastEdit_01702_.png",
        previous="diagnostics/out/editor_repairs_20261213/perfect_final/clothing.png",
    ),
    dict(
        name="material",
        prompt="Change the astronaut suit to blue velvet",
        source="diagnostics/out/editor_repairs_20261213/perfect_final/material_source.png",
        raw="ui/tob/ComfyUI/output/FastEdit_01703_.png",
        previous="diagnostics/out/editor_repairs_20261213/perfect_final/material.png",
    ),
]
manager = ImgEditorManager()
report = []
for fixture in fixtures:
    started = time.monotonic()
    row = dict(
        **fixture,
        evidence_mode="saved_raw_recomposition",
        classifier_report=str(measured_path),
        classifier_report_sha256=hashlib.sha256(measured_path.read_bytes()).hexdigest(),
    )
    decision = next(r for r in rows if r["prompt"] == fixture["prompt"])
    row["classifier_result"] = decision["result"]
    row["pure_color"] = decision["predicted"]
    source = Image.open(root / fixture["source"]).convert("RGB")
    raw = Image.open(root / fixture["raw"]).convert("RGB")
    prior = Image.open(root / fixture["previous"]).convert("RGB")
    result = None
    print("CASE", fixture["name"], decision["result"], flush=True)
    if decision["predicted"]:
        faces = manager._credible_faces(manager._detect_edit_faces(source))
        passes = manager._measured_subject_passes(
            source, fixture["prompt"], fixture["prompt"], faces
        )
        if len(passes) != 1:
            raise RuntimeError("No single measured source support")
        masker = manager._get_clipseg_masker()
        settings = load_settings()["edit"]["measured_contour"]
        for query in manager._request_change_queries([fixture["prompt"]]):
            measured = measure_contour(
                source, passes[0]["mask"], query, masker.probability, settings, faces
            )
            if measured is None:
                continue
            mask, protected = measured
            if len(protected) != len(faces):
                continue
            result = manager._recolor_source_texture(source, raw, mask)
            if result is None:
                continue
            allowed = np.asarray(mask) > 0
            original = np.asarray(source)
            result = Image.fromarray(
                np.where(allowed[..., None], np.asarray(result), original).astype(
                    np.uint8
                )
            )
            mask.save(folder / (fixture["name"] + "_mask.png"))
            row["outside_changed_pixels"] = int(
                np.any(np.asarray(result)[~allowed] != original[~allowed], axis=1).sum()
            )
            row["protected_face_rois"] = []
            for face_box in protected:
                x1, y1, x2, y2 = face_box
                row["protected_face_rois"].append(
                    dict(
                        bbox=face_box,
                        changed_pixels=int(
                            np.any(
                                np.asarray(result)[y1:y2, x1:x2]
                                != original[y1:y2, x1:x2],
                                axis=2,
                            ).sum()
                        ),
                    )
                )
            break
    else:
        result = prior
        row["preserves_previous_rgb"] = True
    row["applied"] = result is not None
    if result is not None:
        destination = folder / (fixture["name"] + ".png")
        result.save(destination)
        source.save(folder / (fixture["name"] + "_source.png"))
        row["output"] = str(destination)
        row["changed_pixels"] = int(
            np.any(np.asarray(result) != np.asarray(source), axis=2).sum()
        )
    row["seconds"] = round(time.monotonic() - started, 3)
    report.append(row)
    (folder / "report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(json.dumps(row, ensure_ascii=False), flush=True)
manager._release_local_gpu_before_comfy()
