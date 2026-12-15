import os
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from roop.img_editor.img_editor_manager import get_img_editor_manager

manager = get_img_editor_manager()
source = Image.open("img_editor/edit_1796949074.png").convert("RGB")
result = Image.open("diagnostics/out/kontext5_result.png").convert("RGB")

left = manager._measured_removal_left(
    source, result,
    "la mujer debe ir sin medias",
    "The woman must go without stockings",
)
print(f"REMAINS_ON_REAL_FALSE_PASS={left!r}", flush=True)

left_no_target = manager._measured_removal_left(
    source, result, "la mujer debe estar de pie", "The woman must stand",
)
print(f"NO_REMOVAL_REQUEST={left_no_target!r}", flush=True)

left_unrelated = manager._measured_removal_left(
    source, result, "sin zapatos", "without shoes",
)
print(f"OTHER_TARGET_STILL_SIMPLE={left_unrelated!r}", flush=True)

left_original = manager._measured_removal_left(
    source, source, "sin medias", "without stockings",
)
print(f"ORIGINAL_VS_ORIGINAL={left_original!r}", flush=True)
