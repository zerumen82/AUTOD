# -*- coding: utf-8 -*-
"""Asociación de cabeza focal con caras detectadas (v5.1582).

Medido 2026-12-15 (edit_1797344063, «el hombre debe ser calvo»): la
cara del hombre en primer plano (perfil, det 0,402) quedaba fuera del
suelo de credibilidad (0,433) y el plan solo competía entre caras
creíbles; con solape 0,000 devolvía None y el respaldo de «única
cabeza creíble» editaba a la mujer. Ambos fallos en dos muestras.

Corrección general (sin palabras del caso): compiten todas las caras
detectadas por solape con la región medida; una ganadora no creíble
solo se acepta si su área es ≥ `focal_head_min_area_fraction` de la
mayor candidata (la «cara» de los dedos sigue vetada). Grupos: foto
real (viejo=None, nuevo=cabeza del hombre), sintética decisiva,
sintética diminuta vetada, ambigüedad intacta y config.
"""
import sys
from types import SimpleNamespace

sys.path.insert(0, ".")

import cv2
import numpy as np
from PIL import Image

from roop.img_editor.img_editor_manager import ImgEditorManager as M

FAILURES = []


def check(label, ok, detail=""):
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILURES.append(label)


def face(box):
    return SimpleNamespace(bbox=tuple(float(v) for v in box))


def centroid_x_frac(mask_img):
    arr = np.asarray(mask_img.convert("L")) > 128
    if not arr.any():
        return None
    ys, xs = np.nonzero(arr)
    return float(xs.mean()) / float(arr.shape[1])


def main():
    from roop.img_editor.element_selection import load_settings

    fraction = load_settings()["edit"].get("focal_head_min_area_fraction")
    check("config focal_head_min_area_fraction=0.1", fraction == 0.1, str(fraction))
    cortes = load_settings()["edit"]
    check("config cortes de cabeza (antes literales en código)",
          cortes.get("focal_head_min_overlap") == 0.08
          and cortes.get("focal_head_min_separation") == 0.12,
          f"overlap={cortes.get('focal_head_min_overlap')} "
          f"separation={cortes.get('focal_head_min_separation')}")

    manager = M()

    # --- foto real de la sesión: viejo=None, nuevo=cabeza del hombre ---
    img = Image.open("img_editor/edit_1797344063.png").convert("RGB")
    from roop.face_util import detect_faces_robust, get_face_analyser

    bgr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
    detected = detect_faces_robust(bgr, get_face_analyser(), 0.20) or []
    credible = manager._credible_faces(detected)
    check("foto real: 2 detectadas, 1 creíble",
          len(detected) == 2 and len(credible) == 1,
          f"det={len(detected)} cred={len(credible)}")
    region = manager._get_clipseg_masker().generate_mask(img, "man")
    old = manager._head_mask_from_region_plan(img, credible, region)
    check("comportamiento anterior (solo creíbles) no asocia", old is None)
    new = manager._head_mask_from_region_plan(
        img, detected, region, eligible_faces=credible)
    cx = centroid_x_frac(new) if new is not None else None
    check("nuevo: cabeza del hombre (centroide derecha)",
          new is not None and cx is not None and cx > 0.5,
          f"cx_frac={cx}")

    # --- sintéticas: geometría pura, sin depender del caso ---
    blank = Image.new("RGB", (400, 300), (120, 120, 120))
    half = Image.fromarray(
        np.pad(np.full((300, 200), 255, np.uint8),
               ((0, 0), (200, 0)), constant_values=0), "L")

    cred_left = face((20, 80, 90, 180))          # fuera de la región (score 0)
    big_right = face((250, 70, 370, 210))        # dentro, área grande
    decided = manager._head_mask_from_region_plan(
        blank, [cred_left, big_right], half, eligible_faces=[cred_left])
    cx2 = centroid_x_frac(decided) if decided is not None else None
    check("sintética: no creíble decisiva y grande gana",
          decided is not None and cx2 is not None and cx2 > 0.5, f"cx_frac={cx2}")

    tiny_inside = face((305, 125, 325, 145))     # 20×20 px: 5,7 % del área creíble
    vetoed = manager._head_mask_from_region_plan(
        blank, [cred_left, tiny_inside], half, eligible_faces=[cred_left])
    check("sintética: detección diminuta vetada", vetoed is None)

    both_inside = Image.fromarray(np.full((300, 400), 255, np.uint8), "L")
    ambiguous = manager._head_mask_from_region_plan(
        blank, [cred_left, big_right], both_inside,
        eligible_faces=[cred_left, big_right])
    check("sintética: ambigüedad sin separación se abstiene", ambiguous is None)

    print(f"\nRESULTADO: {'PASS' if not FAILURES else 'FAIL'} ({len(FAILURES)} fallos)")
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    raise SystemExit(main())
