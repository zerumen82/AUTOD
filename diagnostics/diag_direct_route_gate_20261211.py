import os
import sys

import numpy as np
from PIL import Image, ImageFilter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from roop.img_editor import selected_region_edit as sre
from roop.img_editor import element_selection as selection
from roop.img_editor.img_editor_manager import get_img_editor_manager

SOURCE = "img_editor/edit_1796949074.png"
RESULTS = [
    "diagnostics/out/kontext5_result.png",
    "diagnostics/out/skin085_pass_03.png",
]

manager = get_img_editor_manager()
masker = manager._get_clipseg_masker()
image = Image.open(SOURCE).convert("RGB")
woman = masker.generate_mask(image, "The woman")
support = np.asarray(woman.convert("L").resize(image.size, Image.Resampling.NEAREST)) > 127
zone = sre._measured_target_zone(manager, image, support, "stockings")
print(f"SUPPORT={int(support.sum())} ZONE={int(zone.sum()) if zone is not None else None}", flush=True)
region = (np.asarray(zone, bool) | support) if zone is not None else support
settings = selection.load_settings()["edit"]
def skin_share(photo, zone_arr):
    arr = np.asarray(photo.convert("RGB"))
    return float((sre._skin_pixels(arr) & zone_arr).sum()) / max(1, int(zone_arr.sum()))


for path in RESULTS:
    result = Image.open(path).convert("RGB")
    remains = sre._target_globally_remains(
        manager, image, result, region, "stockings", settings,
    )
    before = sre._measured_residual(manager, image, region, "stockings")
    after = sre._measured_residual(manager, result, region, "stockings")
    print(f"{path}: before={before} after={after} remains={remains}", flush=True)
    if result.size == image.size:
        print(
            f"  skin before={skin_share(image, zone):.2f} "
            f"after={skin_share(result, zone):.2f}",
            flush=True,
        )

# Synthetic control: a genuinely clean zone must NOT be rejected. Fill the
# measured target with the median of the surrounding skin. This is not an
# anatomy fix; it only checks the gate can tell a clean zone from stockings.
photo = np.asarray(image.convert("RGB")).copy()
ring = (
    np.asarray(
        Image.fromarray((np.asarray(zone, np.uint8) * 255), "L").filter(
            ImageFilter.MaxFilter(9)
        )
    ).astype(bool)
) & support & ~np.asarray(zone, bool)
skin_ring = ring & sre._skin_pixels(photo)
if int(skin_ring.sum()) >= 48:
    photo[np.asarray(zone, bool)] = np.median(photo[skin_ring], axis=0)
    clean = Image.fromarray(photo, "RGB")
    after_clean = sre._measured_residual(manager, clean, region, "stockings")
    remains_clean = sre._target_globally_remains(
        manager, image, clean, region, "stockings", settings,
    )
    print(
        f"CLEAN_CONTROL: after={after_clean} remains={remains_clean} "
        f"skin_after={skin_share(clean, zone):.2f}",
        flush=True,
    )
