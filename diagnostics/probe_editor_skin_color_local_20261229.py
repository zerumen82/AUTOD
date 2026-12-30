#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regresión v5.1647 — revisión de logs Image Editor 2026-12-29 14:40.

Tres defectos medidos en `logs/ui_start_20261229_144022.log`:

1. «la mujer debe ir sin medias en las piernas»: la piel medida aceptaba el
   objetivo (parche 32 %→57 %, entregada 57 %) pero la pasada local seguía
   marcando «el motor no lo quitó» y gastaba un reintento (~50 s). La
   reconciliación local (`_skin_passes_strongly`) estaba definida y no se
   consultaba en la rama de fallo.
2. «la piel debe ser de color natural»: el analizador devolvía
   BodyTransform=0.25 y dirección uncover solo porque la palabra genérica
   «skin»/«piel» estaba en las anclas de cuerpo/retirada/edad; la guarda de
   cuerpo sin selección conservaba la foto sin editar.
3. CLIPSeg recalculaba la misma máscara 5-6 veces por intento (misma foto
   y misma consulta).

Sin GPU ni ComfyUI: analizador local, helper de piel y CLIPSeg con
`probability` simulado.
"""
import os
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from roop.img_editor.nlp.semantic_analyzer import LightLocalIntentAnalyzer  # noqa: E402
from roop.img_editor import selected_region_edit as sre  # noqa: E402
from roop.img_editor.clipseg_masker import CLIPSegMasker  # noqa: E402

results = []


def check(name, condition, detail=""):
    ok = bool(condition)
    results.append(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""), flush=True)


# ------------------------------------------------ 1. reconciliación local
check("piel: 32%->57% entregada 57% acepta (caso del log)",
      sre._skin_shares_pass_strongly(0.32, 0.57, 0.57))
check("piel: sin mejora de 10 puntos no acepta",
      not sre._skin_shares_pass_strongly(0.60, 0.65, 0.65))
check("piel: parche menor de 55% no acepta",
      not sre._skin_shares_pass_strongly(0.10, 0.50, 0.90))
check("piel: zona entregada menor de 55% no acepta",
      not sre._skin_shares_pass_strongly(0.10, 0.80, 0.50))

_src_sre = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             "roop", "img_editor", "selected_region_edit.py"),
                encoding="utf-8").read()
check("pasada: la rama de fallo consulta la aceptación local por piel",
      "_local_skin_accepted = bool(_skin_passes_strongly())" in _src_sre)

# ------------------------------------------------ 2. analizador de piel
analyzer = LightLocalIntentAnalyzer()
for text in ("la piel debe ser de color natural",
             "the skin should be of natural colour"):
    body = analyzer.get_body_transform_intensity(text)
    direction = analyzer.get_body_direction(text)
    check(f"piel color: '{text}' no es cambio corporal",
          body < 0.08, f"body={body:.3f}")
    check(f"piel color: '{text}' no es uncover",
          direction != "uncover", f"dir={direction}")
check("piel color EN: se mide como recolor",
      analyzer.is_recolor_request("the skin should be of natural colour"))
for text in ("la mujer debe ir sin zapatos",
             "LA MUJER DEBE IR SIN ZAPATOS Y DEBE IR SIN PANTALONES",
             "la mujer debe estar desnuda",
             "show bare skin",
             "quitar la camiseta"):
    check(f"exposición intacta: '{text}' sigue uncover",
          analyzer.get_body_direction(text) == "uncover",
          f"dir={analyzer.get_body_direction(text)} body={analyzer.get_body_transform_intensity(text):.3f}")

# ------------------------------------------------ 3. caché de CLIPSeg
masker = CLIPSegMasker()
masker._initialized = True
masker.device = "cpu"
calls = []


def fake_probability(image, prompt):
    calls.append(prompt)
    heat = np.zeros((image.height, image.width), dtype=np.float32)
    heat[10:60, 10:60] = 0.9
    return heat


masker.probability = fake_probability
img = Image.new("RGB", (200, 200), (120, 90, 70))
m1 = masker.generate_mask(img, "stockings in her legs")
m2 = masker.generate_mask(img, "stockings in her legs")
m3 = masker.generate_mask(img, "shoes")
check("CLIPSeg: misma foto y prompt usa caché (1 inferencia)",
      len(calls) == 2 and calls.count("stockings in her legs") == 1,
      f"calls={calls}")
check("CLIPSeg: máscara cacheada conserva tamaño y modo",
      m1 is not None and m2 is not None and m2.size == m1.size
      and m2.mode == "L" and (np.asarray(m1) == np.asarray(m2)).all())
check("CLIPSeg: prompt distinto no reutiliza la máscara",
      "shoes" in calls and m3 is not None and m3.size == m1.size)
check("CLIPSeg: el tope de caché está acotado",
      getattr(masker, "_mask_cache_max", 0) > 0
      and len(masker._mask_cache) <= masker._mask_cache_max)

passed = sum(1 for ok in results if ok)
print(f"\n{passed}/{len(results)} comprobaciones")
sys.exit(0 if passed == len(results) else 1)
