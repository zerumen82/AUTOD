#!/usr/bin/env python3
"""Relevo v5.1650: retirada de zapatillas sobre el caso real 1798590559.

Reproduce la reproducción del relevo (2026-12-30) con la rama descrita en
docs/RELEVO_2026-12-30.md: entrada img_editor/edit_1798590559.png, sin
selección, motor qwen_edit, instrucción «la mujer debe ir sin zapatillas»,
semilla 71 y acabado desactivado. No reinicia ni cierra ComfyUI.
"""
import hashlib
import os
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from roop.img_editor.img_editor_manager import get_img_editor_manager  # noqa: E402

SOURCE = ROOT / "img_editor" / "edit_1798590559.png"
OUT_DIR = ROOT / "diagnostics" / "out" / "relevo_20261230"
OUT = OUT_DIR / "shoes_v51650.png"
PROMPT = sys.argv[1] if len(sys.argv) > 1 else "la mujer debe ir sin zapatillas"
TAG = sys.argv[2] if len(sys.argv) > 2 else "v51650"
OUT = OUT_DIR / f"shoes_{TAG}.png"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    assert SOURCE.is_file(), SOURCE
    image = Image.open(SOURCE).convert("RGB")
    print(f"[RELEVO] source={SOURCE} size={image.size} sha256={sha256(SOURCE)}",
          flush=True)

    manager = get_img_editor_manager()
    manager._max_generation_passes = lambda: 3
    started = time.time()
    result, note, mask = manager.generate_intelligent(
        image=image,
        prompt=PROMPT,
        engine="qwen_edit",
        use_rewriter=os.environ.get("RELEVO_REWRITER", "1") != "0",
        use_semantic=True,
        enhance_faces=False,
        auto_upscale=False,
        quality_mode=False,
        seed=71,
    )
    elapsed = time.time() - started
    print(f"[RELEVO] seconds={elapsed:.1f}", flush=True)
    print(f"[RELEVO] note={note}", flush=True)
    if result is None:
        print("[RELEVO] RESULT=None", flush=True)
        return 2

    result.convert("RGB").save(OUT)
    print(f"[RELEVO] output={OUT} size={result.size} "
          f"sha256={sha256(OUT)}", flush=True)
    same = bool(np.array_equal(
        np.asarray(result.convert("RGB")), np.asarray(image),
    ))
    print(f"[RELEVO] ES_ORIGINAL={same}", flush=True)
    print("[RELEVO] DONE", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())