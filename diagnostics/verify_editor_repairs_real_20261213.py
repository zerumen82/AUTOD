"""Run production editor repairs on real photos without overwriting prior evidence."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ["NO_ALBUMENTATIONS_UPDATE"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402
import torch  # noqa: E402

from roop.img_editor.img_editor_manager import ImgEditorManager  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", nargs="+")
    parser.add_argument("--tag", required=True)
    args = parser.parse_args()
    torch.set_num_threads(4)
    output = Path("diagnostics/out/editor_repairs_20261213") / args.tag
    output.mkdir(parents=True, exist_ok=False)
    portrait = "diagnostics/out/editor_camera_neutral_20261110/before.png"
    cases = (
        ("features", portrait, "Change the astronaut's hair to black", "features"),
        ("clothing", portrait, "Change the astronaut suit to blue", "clothing"),
        ("material", portrait, "Change the astronaut suit to blue velvet", "clothing"),
        ("uniform", "diagnostics/out/audit_fix_faceswap_photo_20261025/composition_cpu_1792953171947952700/case_0_grace_hopper/original.png", "Change the uniform to burgundy", "clothing"),
        ("body", portrait, "Make the astronaut taller", "body"),
        ("background", portrait, "Change the background to a forest", "background"),
        ("remove", portrait, "Remove the black helmet from the photo", "remove"),
        ("dog", "img_editor/edit_1797112390.png", "elimina al perro", "remove"),
    )
    manager = ImgEditorManager()
    report = []
    for name, path, prompt, scope in cases:
        if args.cases and name not in args.cases:
            continue
        source = Image.open(path).convert("RGB")
        source.save(output / (name + "_source.png"))
        started = time.monotonic()
        row = dict(case=name, source=path, prompt=prompt, scope=scope)
        print("CASE", name, prompt, flush=True)
        try:
            image, note, mask = manager.generate_intelligent(
                source, prompt, engine="auto", scope_hint=scope, seed=424242,
                use_semantic=False, use_rewriter=False, enhance_faces=False,
                auto_upscale=False, quality_mode=False)
            row["note"] = note
            row["compliance"] = manager._last_instruction_compliance
            if image is None:
                row["error"] = "No image returned"
            else:
                image.save(output / (name + ".png"))
                row["output"] = str(output / (name + ".png"))
                if image.size == source.size:
                    changed = np.any(np.asarray(image) != np.asarray(source), axis=2)
                    row["changed_pixels"] = int(changed.sum())
                    yy, xx = np.where(changed)
                    row["changed_bbox"] = [int(xx.min()), int(yy.min()), int(xx.max()+1), int(yy.max()+1)] if xx.size else None
                if mask is not None:
                    mask.save(output / (name + "_mask.png"))
        except Exception as error:
            import traceback
            traceback.print_exc()
            row["error"] = f"{type(error).__name__}: {error}"
        row["seconds"] = round(time.monotonic()-started, 2)
        report.append(row)
        (output / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print("RESULT", json.dumps(row, ensure_ascii=False), flush=True)
    manager._release_local_gpu_before_comfy()


if __name__ == "__main__":
    main()
