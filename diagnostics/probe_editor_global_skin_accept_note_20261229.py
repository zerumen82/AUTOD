#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regresión v5.1644 — sesión real 2026-12-29 01:40 (v5.1642/1643).

Dos fallos medidos en `logs/ui_start_20261229_014011.log`:

1. «LA MUJER DEBE IR SIN ZAPATOS Y DEBE IR SIN PANTALONES»: la verificación
   global por piel («considera el objetivo eliminado», 72 % y 91 % de piel)
   quedaba tapada por el aviso local «el motor no lo quitó» de la pasada.
   Ambas cláusulas se marcaban «aplicada pero NO confirmada» y la UI
   reintentaba el compuesto completo, perdiendo el resultado bueno.
2. El dueño del objetivo nombrado no se reasignaba: la medida cruda
   conservaba un resto sobre el sujeto (≥400 px) y la medida localizada caía
   entera sobre la otra persona (373.260 → 0 px). `_confirm_named_target_zone`
   descartaba la zona y se editaba una zona genérica.

Solo geometría y stubs: sin GPU ni ComfyUI.
"""
import os
import sys
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from roop.img_editor import selected_region_edit as sre  # noqa: E402
from roop.img_editor.img_editor_manager import (  # noqa: E402
    _supersede_residual_note,
)

results = []


def check(name, condition, detail=""):
    ok = bool(condition)
    results.append(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""), flush=True)


# ---------------------------------------------------------------- 1. nota
local_fail = (
    "OK (51.5s) | el objetivo «shoes» sigue medido en la zona "
    "(321646 px, 48 % de lo medido antes): el motor no lo quitó | "
    "diagnostico piel parche=24%->42% entregada=42%"
)
cleaned = _supersede_residual_note(local_fail, "skin_accepted")
check("nota: se retira el marcador local de fallo",
      sre.TARGET_RESIDUAL_FAIL not in cleaned, cleaned)
check("nota: conserva el resto de la medición local",
      "diagnostico piel parche=24%->42%" in cleaned)
check("nota: añade la verificación final por piel",
      "piel resultado de la edición" in cleaned)
check("nota: ya no reporta residual fallido",
      not sre._note_reports_residual_failure(cleaned))
clean_note = _supersede_residual_note(local_fail, "clean")
check("nota: veredicto limpio añade verificación final",
      "Verificación final: el objetivo ya no se mide" in clean_note
      and "piel resultado" not in clean_note
      and not sre._note_reports_residual_failure(clean_note))

# ---------------------------------------------------------------- 2. veredicto
settings = {
    "target_global_max_remaining_fraction": 0.5,
    "target_global_min_pixels": 400,
}
with patch.object(sre, "_measured_residual", side_effect=[1000, 700]), \
        patch.object(sre, "_residual_skin_accepts",
                     return_value=(True, 0.91, 0.01)):
    remains, verdict = sre._target_global_verdict(
        None, None, None, np.ones((10, 10), dtype=bool), "pants", settings)
check("veredicto: piel con mejora -> no queda / skin_accepted",
      remains is False and verdict == "skin_accepted", f"{remains},{verdict}")
with patch.object(sre, "_measured_residual", side_effect=[1000, 700]), \
        patch.object(sre, "_residual_skin_accepts",
                     return_value=(False, 0.10, 0.01)):
    remains, verdict = sre._target_global_verdict(
        None, None, None, np.ones((10, 10), dtype=bool), "pants", settings)
check("veredicto: sin piel y residual alto -> queda / remains",
      remains is True and verdict == "remains", f"{remains},{verdict}")
with patch.object(sre, "_measured_residual", side_effect=[1000, 100]):
    remains, verdict = sre._target_global_verdict(
        None, None, None, np.ones((10, 10), dtype=bool), "pants", settings)
check("veredicto: residual por debajo del tope -> clean",
      remains is False and verdict == "clean", f"{remains},{verdict}")

# ---------------------------------------------------------------- 3. dueño
W = H = 400
SUBJECT_RECT = (200, 50, 260, 350)     # mujer nombrada (derecha)
OWNER_RECT = (20, 50, 180, 350)        # mujer que lleva el objetivo
SMALL_ON_SUBJECT = (205, 310, 225, 335)   # 500 px: resto crudo sobre el sujeto
BIG_ON_OWNER = (20, 300, 180, 350)        # 8000 px: objetivo localizado


def blocks(rects, size=(W, H)):
    img = Image.new("L", size, 0)
    draw = ImageDraw.Draw(img)
    for rect in rects:
        draw.rectangle(rect, fill=255)
    return img


def rect_mask(rect):
    arr = np.zeros((H, W), dtype=bool)
    x1, y1, x2, y2 = rect
    arr[y1:y2, x1:x2] = True
    return arr


class FakeMasker:
    def generate_mask(self, image, query):
        return blocks([SUBJECT_RECT, OWNER_RECT])


manager = SimpleNamespace(_get_clipseg_masker=lambda: FakeMasker())
image = Image.new("RGB", (W, H), (128, 128, 128))
subject = rect_mask(SUBJECT_RECT)
raw_zone = rect_mask(BIG_ON_OWNER) | rect_mask(SMALL_ON_SUBJECT)
localized_zone = rect_mask(BIG_ON_OWNER)
faces = [
    SimpleNamespace(bbox=[80, 80, 130, 140]),    # dueña (izquierda)
    SimpleNamespace(bbox=[215, 80, 245, 140]),   # sujeto nombrado (derecha)
]
inside = [faces[1]]
local_settings = {
    "wrong_person_component_fraction": 0.5,
}


def fake_localize(image_, seed, query, masker, settings_, protected=None):
    return localized_zone.copy(), True


with patch.object(sre, "_measured_target_zone", return_value=raw_zone), \
        patch("roop.img_editor.object_grounding.localize_target_mask",
              side_effect=fake_localize):
    new_subject, new_inside, switched = sre._resolve_named_target_owner(
        manager, image, subject, faces, inside, "shoes", local_settings)
check("dueño: se reasigna cuando la zona final cae entera en otra persona",
      switched is True, f"switched={switched}")
check("dueño: el sujeto nuevo es el componente de la dueña",
      new_subject is not None and int((new_subject & rect_mask(OWNER_RECT)).sum()) > 5000,
      f"px={0 if new_subject is None else int(new_subject.sum())}")
check("dueño: la cara nueva es la de la dueña",
      len(new_inside) == 1 and new_inside[0].bbox == faces[0].bbox)

# Caso legítimo: el objetivo sí toca al sujeto -> no se cambia de dueño.
subject_owned_zone = rect_mask(SUBJECT_RECT) & rect_mask((205, 100, 240, 160))
with patch.object(sre, "_measured_target_zone", return_value=subject_owned_zone), \
        patch("roop.img_editor.object_grounding.localize_target_mask",
              side_effect=lambda *a, **k: (subject_owned_zone.copy(), True)):
    same_subject, same_inside, switched2 = sre._resolve_named_target_owner(
        manager, image, subject, faces, inside, "shoes", local_settings)
check("dueño: no se cambia si el objetivo pertenece al sujeto",
      switched2 is False and same_subject is subject and same_inside is inside)

passed = sum(1 for ok in results if ok)
print(f"\n{passed}/{len(results)} comprobaciones")
sys.exit(0 if passed == len(results) else 1)
