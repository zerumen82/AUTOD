"""Diagnostico 2026-12-14: re-prueba v5.1562 («sin zapatos», muy mal).

Preguntas medidas sobre img_editor/edit_1797206835.png:
- mascara residual 'shoes' tras la edicion: componentes, piel/oscuro,
  solape con 'feet' (pie descalzo segmentado como zapato frente a
  calzado real retenido/regenerado);
- identidad de pixeles entre v5.1561 (edit_1797205092) y v5.1562 en la
  zona baja: lo identico entre corridas con distinta generacion es
  pixel original conservado fuera de la zona escrita; lo distinto lo
  escribio el motor en cada corrida.
"""
import sys

import cv2
import numpy as np
from PIL import Image

sys.path.insert(0, ".")
from roop.img_editor.img_editor_manager import get_img_editor_manager
from roop.img_editor.selected_region_edit import _skin_pixels

NEW = "img_editor/edit_1797206835.png"
OLD = "img_editor/edit_1797205092.png"


def mask_of(masker, im, query):
    mk = masker.generate_mask(im, query)
    if mk is None:
        return None
    return np.asarray(
        mk.convert("L").resize(im.size, Image.Resampling.NEAREST)) > 127


def main():
    new = Image.open(NEW).convert("RGB")
    old = Image.open(OLD).convert("RGB")
    print("foto nueva", new.size, "antigua", old.size, flush=True)
    a = np.asarray(new).astype(int)
    b = np.asarray(old).astype(int)
    if a.shape == b.shape:
        same = (np.abs(a - b).max(axis=2) <= 2)
        h = a.shape[0]
        for name, sl in (("tercio bajo", slice(2 * h // 3, h)),
                         ("mitad baja", slice(h // 2, h))):
            zone = same[sl]
            print(f"identicos v1561/v1562 en {name}: {zone.mean():.1%}",
                  flush=True)
    manager = get_img_editor_manager()
    masker = manager._get_clipseg_masker()
    arr = np.asarray(new)
    skin = _skin_pixels(arr)
    gray = arr.mean(axis=2)
    shoes = mask_of(masker, new, "shoes")
    feet = mask_of(masker, new, "feet")
    for name, mk in (("shoes", shoes), ("feet", feet)):
        print(name, None if mk is None else int(mk.sum()), flush=True)
    if shoes is not None:
        total = max(1, int(shoes.sum()))
        print(f"shoes residual: piel {skin[shoes].mean():.1%}, "
              f"oscuro(<80) {(gray[shoes] < 80).mean():.1%}, "
              f"claro(>180) {(gray[shoes] > 180).mean():.1%}", flush=True)
        if feet is not None:
            inter = int((shoes & feet).sum())
            print(f"shoes∩feet {inter} px ({inter / total:.1%} del residual)",
                  flush=True)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(
            shoes.astype(np.uint8), connectivity=8)
        comps = []
        for i in range(1, count):
            x, y, w, h, area = (int(v) for v in stats[i])
            if area < 400:
                continue
            comp = labels == i
            comps.append((area, x, y, w, h, float(skin[comp].mean()),
                          float((gray[comp] < 80).mean()),
                          float(same[comp].mean()) if a.shape == b.shape
                          else -1.0))
        comps.sort(reverse=True)
        print(f"componentes shoes >=400px: {len(comps)}", flush=True)
        for area, x, y, w, h, sk, dk, idn in comps[:12]:
            print(f"  area={area} bbox=({x},{y},{w}x{h}) piel={sk:.0%} "
                  f"oscuro={dk:.0%} identico_v1561={idn:.0%}", flush=True)
        out = arr.copy()
        out[shoes] = (out[shoes] * 0.35
                      + np.array([255, 0, 0]) * 0.65).astype(np.uint8)
        small = Image.fromarray(out)
        small.thumbnail((900, 1600))
        path = "diagnostics/out/v1562_shoesmask.png"
        small.save(path)
        print("overlay", path, small.size, flush=True)


if __name__ == "__main__":
    main()
