"""Diagnostico real: 'sin zapatos' sobre la foto de sandalias (850x1280).

Mide que produce el motor con la configuracion actual, guarda la salida y
la medicion residual, para saber si el modelo repinta el calzado o si la
medicion es un falso positivo.
"""
import time
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, ".")
from roop.img_editor.img_editor_manager import get_img_editor_manager

SOURCE = "img_editor/edit_1797013109.png"
PROMPT = "la mujer debe ir sin zapatos"
TAG = sys.argv[1] if len(sys.argv) > 1 else "current"
HINT = sys.argv[2] if len(sys.argv) > 2 else "auto"

manager = get_img_editor_manager()
manager._max_generation_passes = lambda: 3
image = Image.open(SOURCE).convert("RGB")

print(f"=== DIAG {TAG} hint={HINT} ===", flush=True)
start = time.time()
try:
    result, note, mask = manager.generate_intelligent(
        image,
        PROMPT,
        engine="auto",
        negative_prompt="",
        seed=424242,
        use_rewriter=False,
        use_semantic=False,
        scope_hint=HINT,
        enhance_faces=False,
    )
except Exception as exc:
    print(f"EXCEPTION {type(exc).__name__}: {exc}", flush=True)
    raise
seconds = time.time() - start
print(f"SECONDS={seconds:.1f}", flush=True)
print(f"NOTE={note}", flush=True)
if result is None:
    print("RESULT=None", flush=True)
else:
    out = f"diagnostics/out/shoes_{TAG}.png"
    result.convert("RGB").save(out)
    same = bool(np.array_equal(np.asarray(result.convert("RGB")),
                               np.asarray(image)))
    print(f"IMAGE={out} ES_ORIGINAL={same}", flush=True)
print("DIAG_DONE", flush=True)
