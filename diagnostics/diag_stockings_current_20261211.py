import os
import sys
import time
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from roop.img_editor import flux_edit_comfy_client as fec
from roop.img_editor.img_editor_manager import get_img_editor_manager

SOURCE = "img_editor/edit_1796949074.png"
OUT = "diagnostics/out/diag_stockings_v1541.png"

_passes = {"n": 0}
_original_generate = fec.FluxEditComfyClient.generate


def _generate_with_capture(self, *args, **kwargs):
    result, note = _original_generate(self, *args, **kwargs)
    _passes["n"] += 1
    try:
        if result is not None and getattr(result, "image", None) is not None:
            path = f"diagnostics/out/pass_v1541_{_passes['n']:02d}.png"
            result.image.convert("RGB").save(path)
            print(f"PASS_IMAGE={path} size={result.image.size}", flush=True)
    except Exception as exc:
        print(f"PASS_IMAGE_ERROR={exc}", flush=True)
    return result, note


fec.FluxEditComfyClient.generate = _generate_with_capture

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
    result.convert("RGB").save(OUT)
    print(f"RESULT_IMAGE={OUT}", flush=True)
