import sys, numpy as np
from PIL import Image
sys.path.insert(0, ".")
from roop.img_editor.img_editor_manager import get_img_editor_manager

m = get_img_editor_manager()
im = Image.open("img_editor/edit_1797013109.png").convert("RGB")
masker = m._get_clipseg_masker()
for q in ("shoes", "feet", "sandals"):
    mk = masker.generate_mask(im, q)
    if mk is None:
        print(q, "None"); continue
    a = np.asarray(mk.convert("L").resize(im.size, Image.Resampling.NEAREST)) > 127
    ys, xs = np.nonzero(a)
    print(q, int(a.sum()), "bbox", (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())))
    out = np.asarray(im).copy(); out[a] = (out[a] * 0.4 + np.array([255,0,0]) * 0.6).astype(np.uint8)
    Image.fromarray(out).save(f"diagnostics/out/mask_{q}.png")
