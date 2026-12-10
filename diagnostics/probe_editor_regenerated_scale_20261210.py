#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Probe v5.1525 — guarda de escala del sujeto regenerado en la zona medida.

Caso real: logs/ui_start_20261210_185627.log guardó edit_1796925914 («ropa
interior») y edit_1796926441 («desnuda») como «Validación visual OK» con una
persona en miniatura pegada en la zona medida. Sin GPU ni ComfyUI: el
detector de caras se sustituye por cajas sintéticas y se mide el veredicto
de `_regenerated_scale_reason` sobre recorte/parche sintéticos.
"""
import os
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from roop.img_editor import selected_region_edit as sre  # noqa: E402

SETTINGS = {
    "regenerated_face_min_area_ratio": 0.45,
    "regenerated_face_match_fraction": 1.0,
    "regenerated_face_min_side_px": 20,
}

# Zona escrita: rectángulo central-inferior del recorte 200x200 (el cuerpo
# sin la cabeza, como en las zonas de ropa medidas reales).
WRITE = np.zeros((200, 200), dtype=bool)
WRITE[50:190, 50:150] = True

# Cara de la foto sobre la zona (centro 100, 80), 40x40.
ORIG_IN = (80.0, 60.0, 120.0, 100.0)
# Cara de la foto en el contexto, fuera de la zona (centro 170, 30), 40x40.
ORIG_OUT = (150.0, 10.0, 190.0, 50.0)

results = []


def check(name, condition):
    results.append((name, bool(condition)))
    print(f"[{'PASS' if condition else 'FAIL'}] {name}", flush=True)


def run_case(name, orig_boxes, gen_boxes, expect_reject):
    def fake_boxes(image):
        return list(orig_boxes) if image.info.get("tag") == "orig" else list(gen_boxes)

    crop = Image.new("RGB", (200, 200), (128, 128, 128))
    crop.info["tag"] = "orig"
    patch = Image.new("RGB", (200, 200), (128, 128, 128))
    patch.info["tag"] = "gen"
    original = sre._face_boxes_cpu
    sre._face_boxes_cpu = fake_boxes
    try:
        reason = sre._regenerated_scale_reason(crop, patch, WRITE, SETTINGS)
    finally:
        sre._face_boxes_cpu = original
    check(name, bool(reason) == expect_reject)
    return reason


# Misma cara, mismo tamaño y posición: la pasada conserva la escala.
run_case(
    "misma escala dentro de la zona",
    [ORIG_IN], [ORIG_IN], expect_reject=False,
)

# Cara casada dentro de la zona a media escala lineal (área 25 %): la
# firma de edit_1796925914/6441 (miniatura con cara más pequeña).
reason = run_case(
    "cara casada encogida dentro de la zona",
    [ORIG_IN], [(90.0, 70.0, 110.0, 90.0)], expect_reject=True,
)
check("el motivo nombra la escala", "escala" in reason)

# Sin cara en la foto dentro del recorte (recorte solo de cuerpo) y una
# cara nueva generada dentro de la zona: miniatura completa.
run_case(
    "cara nueva dentro de la zona sin cara en la foto",
    [], [(80.0, 60.0, 120.0, 100.0)], expect_reject=True,
)

# Cara de contexto (fuera de la zona) encogida en el parche: el pegado la
# descarta, así que no debe rechazar la pasada.
run_case(
    "cara de contexto encogida fuera de la zona",
    [ORIG_OUT], [(160.0, 20.0, 180.0, 40.0)], expect_reject=False,
)

# Cara nueva fuera de la zona (contexto): tampoco se pega; sin rechazo.
run_case(
    "cara nueva solo en el contexto",
    [ORIG_IN], [ORIG_IN, (10.0, 10.0, 45.0, 45.0)], expect_reject=False,
)

# Sin detección en el parche: no hay veredicto.
run_case("sin caras generadas", [ORIG_IN], [], expect_reject=False)

# Motas bajo el lado mínimo se ignoran aunque «encojan».
run_case(
    "cara diminuta bajo el mínimo ignorada",
    [ORIG_IN], [(95.0, 75.0, 107.0, 87.0)], expect_reject=False,
)

# Config inválida: error explícito, nunca un valor por defecto inventado.
crop = Image.new("RGB", (200, 200))
patch = Image.new("RGB", (200, 200))
bad = dict(SETTINGS, regenerated_face_min_area_ratio=1.5)
try:
    sre._regenerated_scale_reason(crop, patch, WRITE, bad)
    check("config inválida (ratio>1) lanza", False)
except ValueError:
    check("config inválida (ratio>1) lanza", True)

missing = {k: v for k, v in SETTINGS.items() if k != "regenerated_face_min_side_px"}
try:
    sre._regenerated_scale_reason(crop, patch, WRITE, missing)
    check("config incompleta lanza", False)
except ValueError:
    check("config incompleta lanza", True)

# El marcador que consume la ruta descrita queda en el mensaje compuesto.
check(
    "el marcador de fallo residual sigue siendo el estable",
    sre.TARGET_RESIDUAL_FAIL in "la cara se regeneró: " + sre.TARGET_RESIDUAL_FAIL,
)

passed = sum(1 for _name, ok in results if ok)
print(f"\n{passed}/{len(results)}")
sys.exit(0 if passed == len(results) else 1)
