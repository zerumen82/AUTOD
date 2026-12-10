#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Probe v5.1532 — con objetivo nombrado, manda su residual, no el de toda la ropa.

Caso real (log 2026-12-10 23:02, «sin zapatos»): la zona cayó a la ropa
entera y el residual de toda la ropa (85 %) bloqueó las 6 pasadas aunque
«shoes» midió 0 px en todas. Sin GPU ni ComfyUI: la decisión de flags se
mide directamente sobre `_uncover_verification_flags`.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from roop.img_editor.selected_region_edit import (  # noqa: E402
    _uncover_verification_flags,
)

results = []


def check(name, condition):
    results.append((name, bool(condition)))
    print(f"[{'PASS' if condition else 'FAIL'}] {name}", flush=True)


# Objetivo nombrado + zona de ropa de reserva: sin guard de ropa entera.
check_clothing, check_skin = _uncover_verification_flags(
    "uncover", "zona de ropa medida", has_named_target=True)
check("objetivo nombrado en ropa entera: sin guard de ropa",
      check_clothing is False)

# Control: sin objetivo nombrado, la guarda de ropa sigue como antes.
check_clothing, _ = _uncover_verification_flags(
    "uncover", "zona de ropa medida", has_named_target=False)
check("sin objetivo: la guarda de ropa se conserva",
      check_clothing is True)

# Control: en la zona de la instrucción la guarda no cambia.
check_clothing, _ = _uncover_verification_flags(
    "uncover", "zona medida de la instrucción (segmentador)",
    has_named_target=True)
check("zona de instrucción con objetivo: guarda intacta",
      check_clothing is True)

# Persona entera y estado de ropa tampoco se ven afectados.
check_clothing, check_skin = _uncover_verification_flags(
    "uncover", "persona medida menos la cabeza", has_named_target=True)
check("persona entera: guardas intactas",
      check_clothing is True and check_skin is True)

passed = sum(1 for _name, ok in results if ok)
print(f"\n{passed}/{len(results)}")
sys.exit(0 if passed == len(results) else 1)
