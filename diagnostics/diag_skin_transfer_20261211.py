import os
import sys

import numpy as np
import cv2
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from roop.img_editor import selected_region_edit as sre
from roop.img_editor.img_editor_manager import _skin_pixels, get_img_editor_manager

SOURCE = "img_editor/edit_1796949074.png"
image = Image.open(SOURCE).convert("RGB")
photo = np.asarray(image).astype(np.float32)
manager = get_img_editor_manager()
masker = manager._get_clipseg_masker()
woman = masker.generate_mask(image, "The woman")
support = np.asarray(woman.convert("L").resize(image.size, Image.Resampling.NEAREST)) > 127
zone = sre._measured_target_zone(manager, image, support, "stockings")
print(f"ZONE={int(zone.sum())}", flush=True)

skin = _skin_pixels(np.clip(photo, 0, 255).astype(np.uint8)) & support & ~zone
ys, xs = np.nonzero(zone)
span = max(int(ys.max() - ys.min() + 1), int(xs.max() - xs.min() + 1), 1)
radius = max(6, int(round(span * 0.12)))
dist = cv2.distanceTransform((~zone).astype(np.uint8), cv2.DIST_L2, 5)
ring = (dist <= float(radius)) & ~zone & support & skin
print(f"RING_SKIN={int(ring.sum())}", flush=True)

lum = 0.299 * photo[..., 0] + 0.587 * photo[..., 1] + 0.114 * photo[..., 2]
skin_lum = float(np.median(lum[ring]))
print(f"SKIN_LUM={skin_lum:.1f}", flush=True)

# Local illumination of the target (low frequency): brighten the dark tint
# toward the measured skin luminance while keeping texture/contours.
local = cv2.GaussianBlur(lum, (0, 0), sigmaX=max(4, span * 0.06))
local = np.clip(local, 20.0, 255.0)
gain = np.clip(skin_lum / local, 1.0, 4.5)
gain = cv2.GaussianBlur(gain.astype(np.float32), (0, 0), sigmaX=max(2, span * 0.01))
gain = np.clip(gain, 1.0, 4.5)
out = np.clip(photo * gain[..., None], 0, 255)
only = photo.copy()
only[zone] = out[zone]
Image.fromarray(only.astype(np.uint8)).save(
    "diagnostics/out/skin_transfer_v1541.png")
print("SAVED diagnostics/out/skin_transfer_v1541.png", flush=True)

# Same but capped at 2.2 to avoid blowing highlights
gain2 = np.clip(skin_lum / local, 1.0, 2.2)
gain2 = cv2.GaussianBlur(gain2.astype(np.float32), (0, 0), sigmaX=max(2, span * 0.01))
out2 = np.clip(photo * np.clip(gain2, 1.0, 2.2)[..., None], 0, 255)
only2 = photo.copy()
only2[zone] = out2[zone]
Image.fromarray(only2.astype(np.uint8)).save(
    "diagnostics/out/skin_transfer_v1541_cap22.png")
print("SAVED diagnostics/out/skin_transfer_v1541_cap22.png", flush=True)
