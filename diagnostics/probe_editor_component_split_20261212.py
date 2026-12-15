#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Probe v5.1551 — pasadas por componente de la zona medida y anillo de escritura.

Caso real (log 2026-12-12, foto 2608x4263 «sin zapatos»): dos pies en un
unico recorte 1903x2048 reducido a 720x768; los restos finos de sandalia
quedaban fuera de la mascara medida. Sin GPU: geometria sintetica sobre
`_split_zone_components`, `_target_write_margin_px` y la politica config.
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from roop.img_editor import selected_region_edit as sre  # noqa: E402
from roop.img_editor import element_selection as selection  # noqa: E402

results = []


def check(name, condition, detail=""):
    results.append((name, bool(condition)))
    print(f"[{'PASS' if condition else 'FAIL'}] {name}"
          + (f" — {detail}" if detail else ""), flush=True)


def rect(x, y, w, h, shape=(400, 400)):
    m = np.zeros(shape, dtype=bool)
    m[y:y + h, x:x + w] = True
    return m


# Dos componentes separados y sustanciales: se parten.
zone = rect(20, 20, 100, 100) | rect(280, 280, 100, 100)
parts = sre._split_zone_components(zone)
cover = np.zeros_like(zone)
for p in parts:
    cover |= p
check("dos partes separadas: split en 2", len(parts) == 2,
      f"partes={len(parts)}")
check("split cubre la zona exacta una vez",
      bool(np.array_equal(cover, zone))
      and not (parts[0] & parts[1]).any() if len(parts) == 2 else False)

# Componentes cercanos: la bbox conjunta no gana resolucion -> una pasada.
zone_close = rect(20, 20, 180, 100) | rect(220, 20, 180, 100)
parts_close = sre._split_zone_components(zone_close)
check("partes cercanas: una sola pasada",
      len(parts_close) == 1 and bool(np.array_equal(parts_close[0], zone_close)))

# Un solo componente: comportamiento anterior intacto.
zone_one = rect(50, 60, 120, 90)
parts_one = sre._split_zone_components(zone_one)
check("un componente: lista de uno identica",
      len(parts_one) == 1 and bool(np.array_equal(parts_one[0], zone_one)))

# Mas componentes sustanciales que el maximo de config: no se parte.
zone_many = np.zeros((400, 400), dtype=bool)
for i in range(5):
    zone_many |= rect(10 + i * 75, 10 + i * 70, 40, 40)
parts_many = sre._split_zone_components(zone_many)
check("5 partes sustanciales (>max config): una sola pasada",
      len(parts_many) == 1)

# Fragmento pequeno: se asigna al componente sustancial mas cercano.
zone_frag = rect(20, 20, 100, 100) | rect(280, 280, 100, 100) | rect(150, 25, 30, 30)
parts_frag = sre._split_zone_components(zone_frag)
frag = rect(150, 25, 30, 30)
owner = [i for i, p in enumerate(parts_frag) if int((p & frag).sum()) == int(frag.sum())]
near_a = rect(20, 20, 100, 100)
check("fragmento menor asignado al componente cercano",
      len(parts_frag) == 2 and len(owner) == 1
      and int((parts_frag[owner[0]] & near_a).sum()) == int(near_a.sum())
      and int((parts_frag[owner[0]] & rect(280, 280, 100, 100)).sum()) == 0)

# Anillo de escritura: escala con sqrt(area) y la fraccion de config.
settings = selection.load_settings()["edit"]
fraction = float(settings["target_write_margin_fraction"])
zone_margin = rect(10, 10, 100, 200, shape=(300, 300))
expected = int(round(fraction * (int(zone_margin.sum()) ** 0.5)))
check("margen = round(fraccion_config * sqrt(area))",
      sre._target_write_margin_px(zone_margin, settings) == expected,
      f"esperado={expected}")
check("margen de zona vacia = 0",
      sre._target_write_margin_px(np.zeros((10, 10), dtype=bool), settings) == 0)

# Politica invalida en config: error, no silencio.
try:
    sre._component_split_policy({"component_split_min_share": 0.0,
                                 "component_split_max_components": 4,
                                 "component_split_min_bbox_gain": 1.5})
    raised = False
except ValueError:
    raised = True
check("min_share=0 en config -> ValueError", raised)
try:
    sre._component_split_policy({"component_split_min_share": 0.1,
                                 "component_split_max_components": 1,
                                 "component_split_min_bbox_gain": 1.5})
    raised = False
except ValueError:
    raised = True
check("max_components=1 en config -> ValueError", raised)

passed = sum(1 for _, ok in results if ok)
print(f"\n{passed}/{len(results)}")
sys.exit(0 if passed == len(results) else 1)
