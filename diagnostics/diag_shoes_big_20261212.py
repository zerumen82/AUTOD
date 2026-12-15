"""Diagnostico 2026-12-12: donde cae la mascara 'shoes' sobre la salida real
del usuario (edit_1797028222.png, foto 2608x4263, v5.1550).

Preguntas medidas:
- componentes de la mascara 'shoes' tras la edicion (tamano y bbox),
- que fraccion de esos pixeles es piel segun _skin_pixels (pie descalzo
  segmentado como zapato = falso positivo del verificador),
- que fraccion es oscura (resto de sandalia real),
- solape con la consulta 'feet'.
Guarda overlays reducidos en diagnostics/out/.
"""
import sys

import cv2
import numpy as np
from PIL import Image

sys.path.insert(0, ".")
from roop.img_editor.img_editor_manager import get_img_editor_manager
from roop.img_editor.selected_region_edit import _skin_pixels

SRC = "img_editor/edit_1797028222.png"


def mask_of(masker, im, query):
    mk = masker.generate_mask(im, query)
    if mk is None:
        return None
    return np.asarray(
        mk.convert("L").resize(im.size, Image.Resampling.NEAREST)) > 127


def main():
    im = Image.open(SRC).convert("RGB")
    arr = np.asarray(im)
    print("foto", im.size, flush=True)
    manager = get_img_editor_manager()
    masker = manager._get_clipseg_masker()
    skin = _skin_pixels(arr)
    gray = arr.mean(axis=2)

    shoes = mask_of(masker, im, "shoes")
    feet = mask_of(masker, im, "feet")
    sandals = mask_of(masker, im, "sandals")
    for name, mk in (("shoes", shoes), ("feet", feet), ("sandals", sandals)):
        if mk is None:
            print(name, "None", flush=True)
            continue
        print(name, int(mk.sum()), f"({100.0 * mk.mean():.2f} % de la foto)", flush=True)

    if shoes is not None:
        total = max(1, int(shoes.sum()))
        print(f"shoes residual: piel {_skin_pixels(arr)[shoes].mean():.1%}, "
              f"oscuro(<80) {(gray[shoes] < 80).mean():.1%}, "
              f"claro(>180) {(gray[shoes] > 180).mean():.1%}", flush=True)
        if feet is not None:
            inter = int((shoes & feet).sum())
            print(f"shoes∩feet {inter} px ({inter / total:.1%} del residual; "
                  f"{inter / max(1, int(feet.sum())):.1%} de 'feet')", flush=True)
        count, _labels, stats, _ = cv2.connectedComponentsWithStats(
            shoes.astype(np.uint8), connectivity=8)
        comps = []
        for i in range(1, count):
            x, y, w, h, area = (int(v) for v in stats[i])
            if area < 400:
                continue
            comp = _labels == i
            comps.append((area, x, y, w, h, float(skin[comp].mean()),
                          float((gray[comp] < 80).mean())))
        comps.sort(reverse=True)
        print(f"componentes shoes >=400px: {len(comps)}", flush=True)
        for area, x, y, w, h, sk, dk in comps[:12]:
            print(f"  area={area} bbox=({x},{y},{w}x{h}) piel={sk:.0%} oscuro={dk:.0%}",
                  flush=True)

    for name, mk in (("shoes", shoes), ("feet", feet)):
        if mk is None:
            continue
        out = arr.copy()
        out[mk] = (out[mk] * 0.35 + np.array([255, 0, 0]) * 0.65).astype(np.uint8)
        small = Image.fromarray(out)
        small.thumbnail((900, 1600))
        path = f"diagnostics/out/bigmask_{name}.png"
        small.save(path)
        print("overlay", path, small.size, flush=True)


if __name__ == "__main__":
    main()
