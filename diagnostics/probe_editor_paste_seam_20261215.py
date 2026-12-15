# -*- coding: utf-8 -*-
"""Guarda de costura de pegado en zonas (v5.1581).

Medido 2026-12-15 (sesión 13:41): edit_1797339778 pegó un parche con
costura recta visible sobre la silueta de la niña y se aceptó por piel
(30 %→90 %); ninguna verificación miraba el borde. La guarda mide el
paso interior/exterior a través del MISMO contorno de la zona en la
foto original y en la entrega: la costura real dio ratio mediano 3,50
(delta +15,0) y la sintética de desplazamiento duro 4,33 (+20,0),
mientras el pegado limpio real (edit_1797341149 sobre su entrada
edit_1797340840) dio ratios 0,12–0,40 con deltas negativas.

Grupos: política de config; sintéticas identidad/dura/feather sobre la
foto real de la sesión B (zona niña reconstruida con CLIPSeg); la
costura real 9778 contra su original aproximado 0439 (misma foto); el
pegado limpio real 1149 contra su entrada real 0840; y la guarda de
pares mínimos con una máscara diminuta.
"""
import sys
from types import SimpleNamespace

sys.path.insert(0, ".")

import numpy as np
from PIL import Image, ImageFilter

from roop.img_editor.img_editor_manager import ImgEditorManager as M
from roop.img_editor.selected_region_edit import (
    _described_subject_mask,
    _face_boxes_cpu,
    _faces_inside,
    _head_ellipse,
    _head_with_hair,
    _paste_seam_metrics,
    _paste_seam_reason,
    _seam_policy,
    _target_mask_bool,
)

FAILURES = []


def check(label, ok, detail=""):
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILURES.append(label)


def girl_zone(manager, image):
    subject, _ = _described_subject_mask(manager, image, ["the girl", "la niña"])
    if subject is None:
        return None
    zone = np.asarray(subject, dtype=bool).copy()
    faces = [SimpleNamespace(bbox=b) for b in _face_boxes_cpu(image)]
    for face in _faces_inside(subject, faces):
        head = _head_ellipse(face, zone.shape)
        if head is not None:
            zone &= ~_head_with_hair(head, subject)
    return zone


def main():
    # Política desde el JSON real (los umbrales medidos, no inventados).
    policy = _seam_policy()
    check("política de config medida",
          policy == {"median_ratio_min": 2.0, "mean_ratio_min": 2.0,
                     "median_delta_min": 8.0, "min_pairs": 100,
                     "step_floor": 2.0},
          str(policy))

    manager = M()
    base = Image.open("img_editor/edit_1797340439.png").convert("RGB")
    zone = girl_zone(manager, base)
    if zone is None:
        check("zona niña reconstruida en la foto real", False, "CLIPSeg sin sujeto")
        print(f"\nRESULTADO: FAIL ({len(FAILURES)})")
        return 1
    print(f"zona niña: {int(zone.sum())} px")

    # Sintéticas construidas sobre la foto real.
    mask_img = Image.fromarray(zone.astype(np.uint8) * 255, "L")
    check("sintética identidad no rechaza",
          _paste_seam_reason(base, base.copy(), zone) == "")

    shifted = Image.fromarray(np.roll(np.asarray(base), 10, axis=1))
    hard = Image.composite(shifted, base, mask_img)
    metrics = _paste_seam_metrics(base, hard, zone)
    check("sintética desplazamiento duro rechaza",
          _paste_seam_reason(base, hard, zone) != "",
          str(metrics))

    feathered = mask_img.filter(ImageFilter.GaussianBlur(8))
    soft = Image.composite(shifted, base, feathered)
    check("sintética desplazamiento con feather no rechaza",
          _paste_seam_reason(base, soft, zone) == "",
          str(_paste_seam_metrics(base, soft, zone)))

    # Costura real de la sesión contra su original aproximado (0439 es la
    # misma foto regenerada sin esa edición; la geometría se conserva).
    delivered_bad = Image.open("img_editor/edit_1797339778.png").convert("RGB")
    bad_metrics = _paste_seam_metrics(base, delivered_bad, zone)
    check("costura real 1797339778 rechaza",
          _paste_seam_reason(base, delivered_bad, zone) != "",
          str(bad_metrics))

    # Pegado limpio real contra su entrada real (1149 se editó desde 0840).
    original_clean = Image.open("img_editor/edit_1797340840.png").convert("RGB")
    delivered_clean = Image.open("img_editor/edit_1797341149.png").convert("RGB")
    slipper_mask = _target_mask_bool(manager, original_clean, "slippers")
    if slipper_mask is None or not slipper_mask.any():
        check("máscara slippers en la entrada real 0840", False)
    else:
        clean_metrics = _paste_seam_metrics(
            original_clean, delivered_clean, slipper_mask)
        check("pegado limpio real 1797341149 no rechaza",
              _paste_seam_reason(
                  original_clean, delivered_clean, slipper_mask) == "",
              str(clean_metrics))

    # Sin pares suficientes no hay veredicto (ni rechazo inventado).
    tiny = np.zeros(base.size[::-1], dtype=bool)
    tiny[100:106, 100:106] = True
    check("máscara diminuta sin medida ni rechazo",
          _paste_seam_metrics(base, base.copy(), tiny) is None
          and _paste_seam_reason(base, base.copy(), tiny) == "")

    print(f"\nRESULTADO: {'PASS' if not FAILURES else 'FAIL'} ({len(FAILURES)} fallos)")
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    raise SystemExit(main())
