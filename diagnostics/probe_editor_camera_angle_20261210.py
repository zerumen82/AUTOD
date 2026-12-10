#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Probe v5.1529 — «cambia el angulo» debe cambiar el ángulo de verdad.

Caso real (log 2026-12-10 20:08): el azimut genérico por hash cayó en
«front view» (el de la propia foto) y la firma de encuadre declaró el
cambio medido (score 0,47) por un solo indicador en jitter. Sin GPU ni
ComfyUI: rotación de pose sintética y firma real sobre el par guardado.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image  # noqa: E402

from roop.img_editor.measured_verification import framing_change  # noqa: E402
from roop.img_editor.qwen_camera_comfy_client import (  # noqa: E402
    camera_pose,
    rotate_camera_pose,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
results = []


def check(name, condition):
    results.append((name, bool(condition)))
    print(f"[{'PASS' if condition else 'FAIL'}] {name}", flush=True)


# --- Rotación de azimut -------------------------------------------------
check(
    "front +2 pasos = right side",
    rotate_camera_pose("<sks> front view eye-level shot medium shot", 2)
    == "<sks> right side view eye-level shot medium shot",
)
check(
    "front-right +2 = back-right",
    rotate_camera_pose("<sks> front-right quarter view eye-level shot medium shot", 2)
    == "<sks> back-right quarter view eye-level shot medium shot",
)
check(
    "pose desconocida intacta",
    rotate_camera_pose("sin pose conocida", 2) == "sin pose conocida",
)

# --- Firma sobre el par real que se dio por bueno ---------------------
before_path = os.path.join(ROOT, "img_editor", "edit_1796930043.png")
after_path = os.path.join(ROOT, "img_editor", "edit_1796930475.png")
if os.path.isfile(before_path) and os.path.isfile(after_path):
    before = Image.open(before_path).convert("RGB")
    after = Image.open(after_path).convert("RGB")
    report = framing_change(before, after)
    print(f"par real: {report}", flush=True)
    check("par real medible", report.get("medible") is True)
    check("par real ya no se declara cambio de ángulo",
          report.get("changed") is False)
    check("par real: menos de 2 indicadores sobre el umbral",
          int(report.get("changed_indicators", 99)) < 2)
    same = framing_change(before, before.copy())
    check("imagen idéntica sin cambio", same.get("changed") is False)
else:
    check("par real presente (omisión marcada como fallo)", False)

# --- Pool genérico sin frontal (v5.1531); el frontal nombrado manda.
generic = camera_pose("cambia el angulo", "changes the angle")
check("genérico nunca elige front view",
      not generic.startswith("<sks> front view "))
check("frontal nombrado sigue siendo frontal",
      camera_pose("vista frontal", "front view").startswith(
          "<sks> front view "))
check("solo altura mantiene el frente",
      camera_pose("desde arriba", "from above").startswith(
          "<sks> front view "))

passed = sum(1 for _name, ok in results if ok)
print(f"\n{passed}/{len(results)}")
sys.exit(0 if passed == len(results) else 1)
