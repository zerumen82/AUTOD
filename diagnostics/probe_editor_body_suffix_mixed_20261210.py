#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Probe v5.1530 — el sufijo de desnudez no contradice una cláusula cover.

Caso real (log 2026-12-10 21:03): «sin blusa y con sujetador» se envió con
«No garment or covering of any kind may remain there». Sin GPU ni ComfyUI:
solo el analizador ligero de conceptos ya instalado.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from roop.img_editor.img_editor_manager import ImgEditorManager  # noqa: E402

results = []


def check(name, condition):
    results.append((name, bool(condition)))
    print(f"[{'PASS' if condition else 'FAIL'}] {name}", flush=True)


manager = ImgEditorManager()

suffix_mixed = manager._body_state_clause(
    "The woman must go without a blouse and wear a bra", "uncover", 0.9)
check("mixto uncover+cover medido: sin sufijo", suffix_mixed == "")

suffix_local = manager._body_state_clause(
    "The woman must go barefoot", "uncover", 0.9)
check("uncover local puro: sufijo de piel",
      "bare skin" in suffix_local)

suffix_blouse = manager._body_state_clause(
    "The woman must go without a blouse", "uncover", 0.9)
check("uncover sin cover: sufijo de piel",
      "bare skin" in suffix_blouse)

passed = sum(1 for _name, ok in results if ok)
print(f"\n{passed}/{len(results)}")
sys.exit(0 if passed == len(results) else 1)
