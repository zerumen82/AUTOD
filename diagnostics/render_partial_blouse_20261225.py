"""Render real de retirada parcial (v5.1635) sin la UI.

Uso:
    python diagnostics/render_partial_blouse_20261225.py [entrada] [salida]

Por defecto usa la salida del paso anterior (ropa interior) como origen y
pide "sin blusa dejando parte de la tela". El manager arranca ComfyUI si
está parado. No toca la UI activa.
"""

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PIL import Image  # noqa: E402

from roop.img_editor.img_editor_manager import get_img_editor_manager  # noqa: E402

INPUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "img_editor", "edit_1798235139.png")
OUTPUT = sys.argv[2] if len(sys.argv) > 2 else os.path.join(
    ROOT, "img_editor", f"partial_blouse_{int(time.time())}.png"
)
PROMPT = "la mujer debe ir sin blusa dejando parte de la tela"


def main():
    if not os.path.exists(INPUT):
        print(f"[render] falta la entrada: {INPUT}", flush=True)
        return 2
    image = Image.open(INPUT).convert("RGB")
    print(f"[render] entrada={INPUT} tamano={image.size}", flush=True)
    print(f"[render] prompt={PROMPT}", flush=True)
    manager = get_img_editor_manager()
    started = time.monotonic()
    result, message, _mask = manager.generate_intelligent(
        image=image,
        prompt=PROMPT,
        engine="qwen_edit",
        use_rewriter=True,
        enhance_faces=False,
    )
    elapsed = time.monotonic() - started
    print(f"[render] mensaje={message}", flush=True)
    if result is None:
        print(f"[render] sin resultado en {elapsed:.1f}s", flush=True)
        return 3
    result.save(OUTPUT)
    print(f"[render] guardado={OUTPUT} tamano={result.size} tiempo={elapsed:.1f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())