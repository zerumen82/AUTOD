import os
import sys
import time

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from roop.img_editor import flux_edit_comfy_client as fec
from roop.img_editor import lama_inpaint
from roop.img_editor import selected_region_edit as sre
from roop.img_editor.img_editor_manager import get_img_editor_manager

SOURCE = "img_editor/edit_1796949074.png"
TAG = os.environ.get("VARIANT_TAG", "variant")

# Variante A: umbral de medida del objetivo 0.35 -> 0.30 (el objeto
# translúcido mide 8,7k px a 0.40 y 33,8k a 0.30; a 0.35 el mapa cae en
# un acantilado). Variante B: cubierta de piel (mediana) en vez de LaMa.
_orig_target = sre._measured_target_zone


def _target_low_threshold(manager, image, support, query, faces=(),
                          max_ratio=0.5, threshold=0.35):
    return _orig_target(manager, image, support, query, faces,
                        max_ratio, float(os.environ.get("TARGET_THRESHOLD", "0.30")))


sre._measured_target_zone = _target_low_threshold
if os.environ.get("NO_LAMA", "1") == "1":
    lama_inpaint.is_available = lambda: False

_passes = {"n": 0}
_orig_generate = fec.FluxEditComfyClient.generate


def _capture(self, *args, **kwargs):
    result, note = _orig_generate(self, *args, **kwargs)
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
manager = get_img_editor_manager()
start = time.time()
result, note, _mask = manager.generate_intelligent(
    image,
    "la mujer debe ir sin medias",
    engine="auto",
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
