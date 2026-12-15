import os
import sys
import time

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from roop.img_editor import flux_edit_comfy_client as fec
from roop.img_editor import lama_inpaint
from roop.img_editor.img_editor_manager import _skin_pixels, get_img_editor_manager

SOURCE = "img_editor/edit_1796949074.png"
TAG = os.environ.get("VARIANT_TAG", "cover")
COVER = os.environ.get("COVER", "skin")
DENOISE = float(os.environ.get("DENOISE", "0.85"))


def _skin_fill_view(image, mask, person=None):
    """Experimental: fill the removal zone with the person's own skin tone."""
    photo = np.asarray(image.convert("RGB")).copy()
    zone = np.asarray(
        mask.convert("L").resize(image.size, Image.Resampling.NEAREST)
    ) >= 160
    if person is not None:
        subject = np.asarray(
            person.convert("L").resize(image.size, Image.Resampling.NEAREST)
        ) >= 96
    else:
        subject = np.ones(zone.shape, dtype=bool)
    skin = _skin_pixels(photo) & subject & ~zone
    import cv2
    ys, xs = np.nonzero(zone)
    span = max(int(ys.max() - ys.min() + 1), int(xs.max() - xs.min() + 1), 1)
    radius = max(3, int(round(span * 0.12)))
    dist = cv2.distanceTransform((~zone).astype(np.uint8), cv2.DIST_L2, 5)
    ring = (dist <= float(radius)) & ~zone & subject
    near_skin = skin & ring
    src = near_skin if int(near_skin.sum()) >= 200 else skin
    if int(src.sum()) < 48:
        return None
    fill = np.median(photo[src], axis=0)
    print(
        f"[Cover] skin fill={fill.round(0).tolist()} src={int(src.sum())} "
        f"zone={int(zone.sum())}", flush=True)
    photo[zone] = fill
    return Image.fromarray(photo, "RGB")


manager = get_img_editor_manager()
if os.environ.get("MAX_PASSES"):
    manager._max_generation_passes = lambda: int(os.environ["MAX_PASSES"])
if COVER == "skin":
    lama_inpaint.is_available = lambda: False
    manager._covered_surface_view = _skin_fill_view
elif COVER == "none":
    lama_inpaint.is_available = lambda: False
    manager._covered_surface_view = lambda image, mask, person=None: None

_passes = {"n": 0}
_original_generate = fec.FluxEditComfyClient.generate


SIMPLE_PROMPT = (
    "The woman must go without stockings. Her legs are bare skin with no "
    "stockings or tights on them. Keep the same pose, framing, lighting and "
    "every other person exactly as they are."
)


def _capture(self, *args, **kwargs):
    kwargs["denoise"] = DENOISE
    if os.environ.get("PROMPT_MODE", "route") == "simple":
        kwargs["prompt"] = SIMPLE_PROMPT
    result, note = _original_generate(self, *args, **kwargs)
    _passes["n"] += 1
    try:
        if result is not None and getattr(result, "image", None) is not None:
            path = f"diagnostics/out/{TAG}_pass_{_passes['n']:02d}.png"
            result.image.convert("RGB").save(path)
            print(f"PASS_IMAGE={path}", flush=True)
    except Exception as exc:
        print(f"PASS_IMAGE_ERROR={exc}", flush=True)
    return result, note


fec.FluxEditComfyClient.generate = _capture

image = Image.open(SOURCE).convert("RGB")
start = time.time()
result, note, _mask = manager.generate_intelligent(
    image,
    "la mujer debe ir sin medias",
    engine=os.environ.get("ENGINE", "auto"),
    negative_prompt="",
    seed=424242,
    use_rewriter=False,
    use_semantic=False,
    scope_hint="auto",
    enhance_faces=False,
)
print(f"RESULT_NOTE={note}", flush=True)
print(f"RESULT_SECONDS={time.time() - start:.1f}", flush=True)
if result is None:
    print("RESULT_IMAGE=None", flush=True)
else:
    out = f"diagnostics/out/{TAG}_result.png"
    result.convert("RGB").save(out)
    print(f"RESULT_IMAGE={out}", flush=True)
