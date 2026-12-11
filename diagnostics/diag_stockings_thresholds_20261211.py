import os
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from roop.img_editor.clipseg_masker import get_clipseg_masker

img = Image.open("img_editor/edit_1796949074.png").convert("RGB")
m = get_clipseg_masker()
m.initialize()

for query in ("stockings", "legs", "bare legs"):
    prob = m.probability(img, query)
    if prob is None:
        print(f"Q {query!r}: none", flush=True)
        continue
    for thr in (0.40, 0.30, 0.25, 0.20, 0.15):
        binary = prob > thr
        ys, xs = np.nonzero(binary)
        if xs.size:
            print(
                f"Q {query!r} thr={thr:.2f} px={int(binary.sum())} "
                f"bbox=x{xs.min()}..{xs.max()} y{ys.min()}..{ys.max()}",
                flush=True,
            )
        else:
            print(f"Q {query!r} thr={thr:.2f} px=0", flush=True)
    for thr in (0.30, 0.20):
        arr = np.asarray(img).copy()
        binm = prob > thr
        arr[binm] = (arr[binm] * 0.35 + np.array([255, 0, 0]) * 0.65).astype(np.uint8)
        Image.fromarray(arr).save(f"diagnostics/out/prob_{query.replace(' ', '_')}_{int(thr*100)}.png")
