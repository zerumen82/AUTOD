import os
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from roop.img_editor import selected_region_edit as sre
from roop.img_editor.img_editor_manager import get_img_editor_manager
from roop.img_editor.element_selection import load_settings

BEFORE = "img_editor/edit_1796949074.png"
AFTER = "img_editor/edit_1796950024.png"

manager = get_img_editor_manager()
before = Image.open(BEFORE).convert("RGB")
after = Image.open(AFTER).convert("RGB")

masker = manager._get_clipseg_masker()
woman = masker.generate_mask(before, "The woman")
support = np.asarray(woman.convert("L").resize(before.size, Image.Resampling.NEAREST)) > 127
print(f"SUPPORT px={int(support.sum())}", flush=True)

settings = load_settings()["edit"]
print(f"CONFIG global_fraction={settings['target_global_max_remaining_fraction']} "
      f"min_pixels={settings['target_global_min_pixels']}", flush=True)

for name, img in (("before", before), ("after", after)):
    zone_px = sre._measured_residual(manager, img, support, "stockings")
    print(f"RESIDUAL_SUPPORT {name}={zone_px}", flush=True)

try:
    remains = sre._target_globally_remains(
        manager, before, after, support, "stockings", settings,
    )
    print(f"GLOBAL_REMAINS={remains}", flush=True)
except Exception as exc:
    print(f"GLOBAL_EXCEPTION={type(exc).__name__}: {exc}", flush=True)

# overlay masks for visual check
for name, img in (("before", before), ("after", after)):
    m = masker.generate_mask(img, "stockings")
    arr = np.asarray(img).copy()
    mm = np.asarray(m.convert("L").resize(img.size, Image.Resampling.NEAREST)) > 127
    arr[mm] = (arr[mm] * 0.35 + np.array([255, 0, 0]) * 0.65).astype(np.uint8)
    Image.fromarray(arr).save(f"diagnostics/out/mask_{name}.png")
    print(f"MASK_OVERLAY diagnostics/out/mask_{name}.png coverage_px={int(mm.sum())}", flush=True)
