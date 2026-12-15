"""Saved-raw prototype: transfer palette statistics, never displaced pixel geometry."""

from pathlib import Path
import json
import time
import cv2
import numpy as np
from PIL import Image

root = Path(__file__).resolve().parents[1]
parent = root / "diagnostics/out/perfect_20261213/qwen_color_prototype"
out = root / "diagnostics/out/perfect_20261213/qwen_palette_prototype"
out.mkdir(exist_ok=False)
cfg = json.loads(
    (
        root / "logs/perfect_20261213/qwen_surface_policy/palette_transfer.json"
    ).read_text(encoding="utf-8-sig")
)
prior = json.loads((parent / "report.json").read_text(encoding="utf-8"))
report = []
for row in prior:
    if not row["pure_color"]:
        result = Image.open(row["output"]).convert("RGB")
        result.save(out / (row["name"] + ".png"))
        report.append(
            dict(
                name=row["name"],
                mode="unchanged_noncolor_rgb",
                identical_to_previous=True,
            )
        )
        continue
    started = time.monotonic()
    name = row["name"]
    source = Image.open(root / row["source"]).convert("RGB")
    raw = Image.open(root / row["raw"]).convert("RGB").resize(source.size)
    mask = (
        np.asarray(Image.open(parent / (name + "_mask.png"))) >= cfg["mask_threshold"]
    )
    original = np.asarray(source)
    lab = cv2.cvtColor(original, cv2.COLOR_RGB2LAB).astype(np.float32)
    generated = cv2.cvtColor(np.asarray(raw), cv2.COLOR_RGB2LAB).astype(np.float32)
    before = np.median(lab[mask], axis=0)
    after = np.median(generated[mask], axis=0)
    chroma = float(np.linalg.norm(before[1:] - 128))
    if chroma <= cfg["neutral_chroma_maximum"]:
        distances = np.linalg.norm(lab - before, axis=2)
        transformed = lab.copy()
        transformed[..., 1:] += after[1:] - before[1:]
        mode = "achromatic_lab_translation"
    else:
        distances = np.linalg.norm(lab[..., 1:] - before[1:], axis=2)
        old = before[1:] - 128
        new = after[1:] - 128
        angle = np.arctan2(new[1], new[0]) - np.arctan2(old[1], old[0])
        ratio = np.linalg.norm(new) / np.linalg.norm(old)
        rotation = (
            np.array(
                [[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]],
                dtype=np.float32,
            )
            * ratio
        )
        transformed = lab.copy()
        transformed[..., 1:] = (lab[..., 1:] - 128) @ rotation.T + 128
        mode = "chromatic_rotation_scale"
    values = distances[mask]
    center = float(np.median(values))
    mad = float(np.median(np.abs(values - center)))
    radius = max(
        cfg["minimum_cluster_radius"],
        center + cfg["cluster_sigma_multiplier"] * cfg["mad_scale"] * mad,
    )
    support = mask & (distances <= radius)
    transformed[..., 0] += after[0] - before[0]
    coloured = cv2.cvtColor(
        np.clip(np.rint(transformed), 0, 255).astype(np.uint8), cv2.COLOR_LAB2RGB
    )
    result = Image.fromarray(
        np.where(support[..., None], coloured, original).astype(np.uint8)
    )
    result.save(out / (name + ".png"))
    Image.fromarray(support.astype(np.uint8) * 255).save(out / (name + "_write.png"))
    exterior = np.any(np.asarray(result)[~mask] != original[~mask], axis=1).sum()
    record = dict(
        name=name,
        evidence_mode="saved_raw_palette_recomposition",
        mode=mode,
        source_median=before.tolist(),
        target_median=after.tolist(),
        cluster_radius=radius,
        surface_pixels=int(mask.sum()),
        written_pixels=int(support.sum()),
        outside_changes=int(exterior),
        seconds=round(time.monotonic() - started, 3),
    )
    report.append(record)
    print(json.dumps(record), flush=True)
(out / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
