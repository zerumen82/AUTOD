import sys, numpy as np, cv2
from PIL import Image
sys.path.insert(0, ".")
from roop.img_editor.img_editor_manager import get_img_editor_manager
m = get_img_editor_manager()
im = Image.open("img_editor/edit_1797013109.png").convert("RGB")
masker = m._get_clipseg_masker()
def mask(q):
    mk = masker.generate_mask(im, q)
    return np.asarray(mk.convert("L").resize(im.size, Image.Resampling.NEAREST)) > 127
per = mask("The woman"); sh = mask("shoes")
print("person", int(per.sum()), "shoes", int(sh.sum()), "overlap", int((per & sh).sum()))
n, lab = cv2.connectedComponents(sh.astype(np.uint8), connectivity=8)
print("components", n-1, [int((lab == i).sum()) for i in range(1, n)][:10])
for grow in (13, 26, 39):
    d = cv2.dilate(per.astype(np.uint8), np.ones((grow, grow), np.uint8)) > 0
    print("grow", grow, "shoes near person", int((sh & d).sum()))
