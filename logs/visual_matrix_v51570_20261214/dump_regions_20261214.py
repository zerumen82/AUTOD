"""Dump measured selector regions for the matrix photo (read-only)."""
import os
import sys
import time
from pathlib import Path

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", NO_ALBUMENTATIONS_UPDATE="1")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from PIL import Image  # noqa: E402
from roop.img_editor import element_selection as es  # noqa: E402

source = Image.open(ROOT / "diagnostics/out/editor_camera_neutral_20261110/before.png").convert("RGB")
t = time.monotonic()
analysis = es.analyze_elements(source)
print("message:", analysis.message, "seconds:", round(time.monotonic() - t, 1))
for r in analysis.regions:
    print(r.id, "| kind=", r.kind, "| bbox=", r.bbox, "| label=", getattr(r, "label", None))
