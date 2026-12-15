"""Cociente piel-dentro-del-residual: ¿distingue prenda presente de piel desnuda?

Motivo: el verificador de objetivo nombrado marca TARGET_RESIDUAL_FAIL cuando
la mascara CLIPSeg del objetivo cubre >= residual_failure_fraction de la zona
(5 %). En las entregas descalzas del 15/12 la mascara «shoes» sigue midiendo
el pie desnudo (probe anterior: 76,5 % de sus pixeles son piel HSV), asi que
el cociente de zona dispara un reintento inutil de ~50 s. Este probe mide, con
la definicion de piel de PRODUCCION (`_skin_pixels` del manager) y el umbral
por defecto del masker, que fraccion de la mascara residual cae sobre piel en:

- entregas SIN la prenda (pies/piernas desnudos): edit_1797324059/4327
- imagen CON prenda presente (zapatillas y leggings): edit_1797291621

Solo lectura + CLIPSeg en CPU: sin GPU, ComfyUI ni UI.
"""

import os
import sys

import numpy as np
from PIL import Image

from roop.img_editor.clipseg_masker import CLIPSegMasker
from roop.img_editor.img_editor_manager import _skin_pixels

FILES = tuple(sys.argv[1:]) or (
    "img_editor/edit_1797324059.png",   # sin zapatos (entregada 15/12 09:40)
    "img_editor/edit_1797324327.png",   # sin zapatos y sin pantalones (09:45)
    "img_editor/edit_1795522333.png",   # CON botas puestas (24/11, control)
)
PROMPTS = ("shoes", "pants", "shoes and pants")


def main() -> int:
    masker = CLIPSegMasker()
    masker.device = "cpu"
    ok, msg = masker.initialize()
    if not ok:
        print(f"CLIPSeg no disponible: {msg}")
        return 1

    for path in FILES:
        if not os.path.exists(path):
            print(f"ausente: {path}")
            continue
        image = Image.open(path).convert("RGB")
        skin = _skin_pixels(np.asarray(image))
        print(f"\n{path} {image.size}")
        for prompt in PROMPTS:
            mask = masker.generate_mask(image, prompt)
            if mask is None:
                print(f"  {prompt:18} sin mascara")
                continue
            arr = np.asarray(mask.convert("L")) > 127
            if not arr.any():
                print(f"  {prompt:18} cobertura 0")
                continue
            share = float(skin[arr].mean())
            print(
                f"  {prompt:18} cobertura={float(arr.mean()):6.2%} "
                f"piel_dentro_residual={share:6.1%} px={int(arr.sum())}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
