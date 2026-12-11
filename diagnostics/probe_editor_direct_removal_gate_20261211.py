#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Probe v5.1542 — toda entrega de eliminación medida pasa el objetivo global.

Raíz medida 2026-12-11 («la mujer debe ir sin medias», Kontext,
`diagnostics/out/kontext5_result.png`): la ruta descrita agotó sus pasadas
por residual y cayó a la ruta DIRECTA (foto completa), que no volvía a medir
el objetivo. La media de la pierna extendida salió intacta con nota OK; la
misma medida sobre la foto guardada daba `_target_globally_remains=True`
(antes 8 641 px / después 8 501 px sobre persona ∪ zona).

Controles sintéticos de no-falsificación + caso real, sin hardcode nuevo:
el objetivo sale de `_requested_removal_target`, la región de la persona
medida unida a la zona medida, el umbral de `config/editor_selection.json`.
"""
import os
import sys

import numpy as np
from PIL import Image, ImageFilter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from roop.img_editor import selected_region_edit as sre  # noqa: E402
from roop.img_editor.img_editor_manager import (  # noqa: E402
    _skin_pixels, get_img_editor_manager,
)

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = os.path.join(REPO, "img_editor", "edit_1796949074.png")
RAW = "la mujer debe ir sin medias"
TRANSLATED = "The woman must go without stockings"

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" - {detail}" if detail else ""), flush=True)


manager = get_img_editor_manager()
original = Image.open(SOURCE).convert("RGB")

# --- Caso real (no necesita render): qué pasa con el modelo real -----------
left_real_false_pass = manager._measured_removal_left(
    original, original, RAW, TRANSLATED,
)
check(
    "el objetivo medido intacto hace fallar la entrega",
    bool(left_real_false_pass),
    left_real_false_pass,
)

# Si existe el resultado real ya producido por la ruta directa, verifícalo.
saved_false_pass = os.path.join(REPO, "diagnostics", "out", "kontext5_result.png")
if os.path.isfile(saved_false_pass):
    left_saved = manager._measured_removal_left(
        original, Image.open(saved_false_pass).convert("RGB"), RAW, TRANSLATED,
    )
    check(
        "la imagen mala REAL guardada por la ruta directa habría sido rechazada",
        bool(left_saved), left_saved,
    )

# --- Control sintético de no-rechazo falso -----------------------------------
masker = manager._get_clipseg_masker()
woman = masker.generate_mask(original, "The woman")
support = np.asarray(
    woman.convert("L").resize(original.size, Image.Resampling.NEAREST),
) > 127
zone = sre._measured_target_zone(manager, original, support, "stockings")
if zone is None:
    check("zona del objetivo medible", False)
else:
    check("zona del objetivo medible", True, f"{int(zone.sum())} px")
    photo = np.asarray(original.convert("RGB")).copy()
    dilated = np.asarray(
        Image.fromarray((zone.astype(np.uint8) * 255), "L").filter(ImageFilter.MaxFilter(9)),
    ).astype(bool)
    ring = dilated & support & ~zone
    skin_ring = ring & _skin_pixels(photo)
    if int(skin_ring.sum()) >= 48:
        photo[zone] = np.median(photo[skin_ring], axis=0)
    clean = Image.fromarray(photo, "RGB")
    left_clean = manager._measured_removal_left(
        original, clean, "sin medias", "without stockings", zone,
    )
    check(
        "zona medida limpia no se rechaza por falso residual",
        not left_clean, left_clean,
    )

# --- Objetivo fuera de la silueta de persona (v5.1545, caso real 19:15) -----
# En `img_editor/edit_1797013109.png` (guardada por la UI con «sin zapatos»)
# la máscara «The woman» no incluye los pies en primer plano: «shoes» mide
# 109.265 px a foto completa con SOLAPE 0 px sobre la persona. Con zona =
# solo la persona, el gate antiguo medía 0 px y aprobaba. La región debe
# incluir la máscara del objetivo medida antes sobre la foto completa.
saved_shoes = os.path.join(REPO, "img_editor", "edit_1797013109.png")
if os.path.isfile(saved_shoes):
    saved_img = Image.open(saved_shoes).convert("RGB")
    saved_woman = masker.generate_mask(saved_img, "The woman")
    saved_support = np.asarray(
        saved_woman.convert("L").resize(
            saved_img.size, Image.Resampling.NEAREST),
    ) > 127
    left_shoes_outside_person = manager._measured_removal_left(
        saved_img, saved_img, "sin zapatos", "without shoes", saved_support,
    )
    check(
        "objetivo fuera de la silueta de persona sigue detectado",
        bool(left_shoes_outside_person), left_shoes_outside_person,
    )

# --- Petición que no pide quitar nada no añade gate --------------------------
left_non_removal = manager._measured_removal_left(
    original, original, "la mujer debe estar de pie", "The woman must stand",
)
check("sin objetivo de eliminación no hay veredicto", not left_non_removal, left_non_removal)

# Genérico: otros objetivos medidos no son listas de prendas; la misma
# pregunta se contesta para lo que la instrucción nombre (zapatos, sombrero…).
other_target = manager._requested_removal_target("sin zapatos", "without shoes")
check(
    "otro objetivo se extrae igual, sin lista de prendas",
    bool(other_target), other_target,
)

# --- Sin zona + sin segmentador no se inventa veredicto -----------------------
original_get_masker = manager._get_clipseg_masker
try:
    manager._get_clipseg_masker = lambda: None
    left_no_masker = manager._measured_removal_left(
        original, original, "sin medias", "without stockings",
    )
finally:
    manager._get_clipseg_masker = original_get_masker
check(
    "sin segmentador y sin zona no se inventa veredicto",
    not left_no_masker, left_no_masker,
)

# --- Cableado: TODA entrega de la ruta directa pasa el gate -------------------
manager_source = open(
    os.path.join(REPO, "roop", "img_editor", "img_editor_manager.py"),
    encoding="utf-8",
).read()
check(
    "ruta directa normal pasa el gate antes de entregar",
    "_removal_left = self._measured_removal_left(" in manager_source
    and "sigue medido en la foto " in manager_source
    and "(cumplimiento visual no verificado)" in manager_source,
)
check(
    "ruta directa + calidad pasa el gate antes de entregar",
    manager_source.count("_removal_left = self._measured_removal_left(") >= 2,
)
check(
    "entrega final legacy pasa el gate antes del return final",
    "_tail_left = self._measured_removal_left(" in manager_source
    and manager_source.index("_tail_left = self._measured_removal_left(")
    < manager_source.index("return result, msg, final_mask"),
)
check(
    "el gate avisa en las tres entregas sin declarar cumplimiento",
    manager_source.count('"source": "measured_removal"') >= 3
    and manager_source.count("cumplimiento visual no verificado") >= 3,
)
check(
    "ninguna entrega devuelve la original por el gate (v5.1543)",
    "la edición no se aplica | foto original conservada" not in manager_source
    and "la edición no se aplica" not in manager_source,
)
check(
    "sin hardcoding nuevo: objetivo por medida, no por lista de palabras",
    "_requested_removal_target(raw_prompt, translated_prompt)" in manager_source,
)
_sre_source = open(
    os.path.join(REPO, "roop", "img_editor", "selected_region_edit.py"),
    encoding="utf-8",
).read()
check(
    "la región global incluye el objetivo medido antes y después (ambas rutas)",
    "region = region | _target_arr" in manager_source
    and "region = region | _after_arr" in manager_source
    and "_global_region = (" in _sre_source
    and "| _target_after" in _sre_source,
)
check(
    "la entrega compuesta también avisa si el objetivo sigue medido",
    "_compound_left = self._measured_removal_left(" in manager_source,
)
check(
    "la aceptación de la ruta descrita re-mide antes del OK",
    "_acc_left = self._measured_removal_left(" in manager_source,
)
check(
    "la selección manual también avisa si el objetivo sigue medido",
    "_selected_left = manager._measured_removal_left(" in _sre_source,
)
check(
    "sin presupuesto, el candidato descrito se entrega con aviso (no None)",
    "_budget_spent = passes_used >= max_passes" in manager_source
    and manager_source.count("sin presupuesto para la ruta directa") >= 2,
)
_events_source = open(
    os.path.join(REPO, "ui", "tabs", "img_editor", "events.py"),
    encoding="utf-8",
).read()
check(
    "la UI no repite la petición con el presupuesto agotado",
    "presupuesto de pasadas agotado" in _events_source,
)

passed = sum(1 for _name, ok in results if ok)
print(f"\n{passed}/{len(results)} comprobaciones", flush=True)
raise SystemExit(0 if passed == len(results) else 1)
