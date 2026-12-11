import time
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, ".")
from roop.img_editor.img_editor_manager import get_img_editor_manager

SOURCE = "img_editor/edit_1796949074.png"
CASES = [
    ("angulo", "cambia el angulo de la camara"),
    ("pov", "vista desde arriba"),
    ("pelo", "la mujer debe estar calva"),
    ("postura", "la mujer debe estar de pie"),
    ("ropa_sin_medias", "la mujer debe ir sin medias"),
    ("eliminar_persona", "quita al hombre de la foto"),
    ("eliminar_cosa", "quita el cojin del sofa"),
    ("entorno", "que este en una playa"),
]

manager = get_img_editor_manager()
manager._max_generation_passes = lambda: 1
image = Image.open(SOURCE).convert("RGB")
source_arr = np.asarray(image)

for slug, prompt in CASES:
    print(f"\n=== CASE {slug}: {prompt} ===", flush=True)
    start = time.time()
    try:
        result, note, _mask = manager.generate_intelligent(
            image,
            prompt,
            engine="auto",
            negative_prompt="",
            seed=424242,
            use_rewriter=False,
            use_semantic=False,
            scope_hint="auto",
            enhance_faces=False,
        )
    except Exception as exc:
        print(f"CASE {slug} EXCEPTION {type(exc).__name__}: {exc}", flush=True)
        continue
    seconds = time.time() - start
    if result is None:
        print(f"CASE {slug} RESULT=None SECONDS={seconds:.1f}", flush=True)
        print(f"CASE {slug} NOTE={str(note)[:300]}", flush=True)
        continue
    out_path = f"diagnostics/out/matrix_{slug}.png"
    result.convert("RGB").save(out_path)
    is_original = (
        result.size == image.size
        and bool(np.array_equal(np.asarray(result.convert("RGB")), source_arr))
    )
    print(f"CASE {slug} IMAGE={out_path} SECONDS={seconds:.1f}", flush=True)
    print(f"CASE {slug} ES_ORIGINAL={is_original}", flush=True)
    print(f"CASE {slug} NOTE={str(note)[:500]}", flush=True)

print("\nMATRIX_DONE", flush=True)
