import os
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from roop.img_editor import selected_region_edit as sre
from roop.img_editor.img_editor_manager import get_img_editor_manager
from roop.img_editor.lama_inpaint import is_available, lama_inpaint

SOURCE = "img_editor/edit_1796949074.png"
image = Image.open(SOURCE).convert("RGB")
manager = get_img_editor_manager()
masker = manager._get_clipseg_masker()
woman = masker.generate_mask(image, "The woman")
support = np.asarray(woman.convert("L").resize(image.size, Image.Resampling.NEAREST)) > 127

zone = sre._measured_target_zone(manager, image, support, "stockings")
print(f"ZONE={None if zone is None else int(zone.sum())}", flush=True)
if zone is not None:
    overlay = np.asarray(image).copy()
    overlay[zone] = (overlay[zone] * 0.3 + np.array([255, 0, 0]) * 0.7).astype(np.uint8)
    Image.fromarray(overlay).save("diagnostics/out/zone_v1541.png")
    ys, xs = np.nonzero(zone)
    print(f"ZONE_BBOX x{xs.min()}..{xs.max()} y{ys.min()}..{ys.max()}", flush=True)
    print(f"LAMA_AVAILABLE={is_available()}", flush=True)
    if is_available():
        covered = lama_inpaint(image, Image.fromarray(zone.astype(np.uint8) * 255, "L"))
        if covered is not None:
            covered.save("diagnostics/out/covered_v1541.png")
            print("COVERED=diagnostics/out/covered_v1541.png", flush=True)
    # Also the median cover used as fallback
    med = manager._covered_surface_view(
        image,
        Image.fromarray(zone.astype(np.uint8) * 255, "L"),
        Image.fromarray(support.astype(np.uint8) * 255, "L"),
    )
    if med is not None:
        med.save("diagnostics/out/covered_median_v1541.png")
        print("COVERED_MEDIAN=diagnostics/out/covered_median_v1541.png", flush=True)
