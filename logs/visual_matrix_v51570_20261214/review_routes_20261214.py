"""Which route did each matrix case take? mask saved + note + exterior vs that mask."""
import json
from pathlib import Path

import numpy as np
from PIL import Image

BASE = Path(__file__).parent
report = json.loads((BASE / "report.json").read_text(encoding="utf-8"))


def arr(p):
    return np.array(Image.open(p).convert("RGB")).astype(int)


source = arr(BASE / "source.png")
for case in report["cases"]:
    cat, key = case["category"], case["engine_key"]
    out = BASE / f"{cat}__{key}.png"
    mask = BASE / f"{cat}__{key}_mask.png"
    changed_total = int((np.abs(source - arr(out)).max(axis=2) > 0).sum()) if out.exists() else None
    outside = None
    if mask.exists() and out.exists():
        inside = np.array(Image.open(mask).convert("L")) > 0
        outside = int(((np.abs(source - arr(out)).max(axis=2) > 0) & ~inside).sum())
    print(f"{cat:10s} {key:5s} mask={mask.exists()!s:5s} changed_total={changed_total} "
          f"outside_mask={outside} compliant={case.get('compliant')}")
    print(f"           note: {case.get('note')}")
