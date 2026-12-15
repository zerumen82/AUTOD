"""Compare actual legacy five-pass and single-pass person masks on a photo."""
import ast
import json
import os
from pathlib import Path
import sys
import time

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ["CUDA_VISIBLE_DEVICES"] = "-1"
os.environ["NO_ALBUMENTATIONS_UPDATE"] = "1"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402
import torch  # noqa: E402
from roop.img_editor.img_editor_manager import ImgEditorManager  # noqa: E402


def main():
    torch.set_num_threads(4)
    baseline = (ROOT / "logs/fix_all_20261213/before/roop/img_editor/img_editor_manager.py").read_text(encoding="utf-8-sig")
    node = next(n for n in ast.walk(ast.parse(baseline)) if isinstance(n, ast.FunctionDef) and n.name == "_build_clipseg_person_mask")
    node.name = "legacy_person_mask"
    namespace = {"Image": Image, "Optional": __import__("typing").Optional, "np": np, "torch": torch}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])), "legacy_person_mask", "exec"), namespace)
    manager = ImgEditorManager()
    source = Image.open(ROOT / "diagnostics/out/editor_camera_neutral_20261110/before.png").convert("RGB")
    segmenter = manager._get_clothing_segmenter()
    assert segmenter.is_available()
    started = time.monotonic()
    old = namespace["legacy_person_mask"](manager, source)
    old_seconds = time.monotonic() - started
    started = time.monotonic()
    new = manager._build_clipseg_person_mask(source)
    new_seconds = time.monotonic() - started
    assert old is not None and new is not None
    assert np.array_equal(np.asarray(old), np.asarray(new)), "single-pass mask differs from the original pipeline"
    report = dict(identical_pixels=True, source_size=source.size, legacy_seconds=old_seconds, single_seconds=new_seconds)
    (ROOT / "logs/fix_all_20261213/person_mask_real_ab.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("PASS REAL PERSON MASK", report, flush=True)


if __name__ == "__main__":
    main()
