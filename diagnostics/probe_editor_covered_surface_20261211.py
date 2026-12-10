#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Probe v5.1535 — la vista cubierta no se descarta si el relleno es piel.

Caso real (log 2026-12-11 00:40): zona «shoes and stockings» al 37 % de la
persona, cubierta descartada por el tope del 35 %, el modelo volvió a ver
los zapatos y los repintó en las 3 pasadas. Sin GPU ni ComfyUI: la vista
cubierta se mide sobre imágenes sintéticas.
"""
import os
import sys

from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from roop.img_editor.img_editor_manager import ImgEditorManager  # noqa: E402

results = []


def check(name, condition):
    results.append((name, bool(condition)))
    print(f"[{'PASS' if condition else 'FAIL'}] {name}", flush=True)


manager = ImgEditorManager()
SKIN = (210, 160, 130)
DARK = (30, 30, 30)
GREY = (120, 120, 120)


def person_mask(person_rect, size=(200, 200)):
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rectangle(person_rect, fill=255)
    return mask


def zone_mask(zone_rect, size=(200, 200)):
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rectangle(zone_rect, fill=255)
    return mask


# Objetivo grande dentro de la persona con anillo de piel: se permite.
photo = Image.new("RGB", (200, 200), GREY)
draw = ImageDraw.Draw(photo)
draw.rectangle((60, 20, 140, 120), fill=SKIN)      # persona (piel)
draw.rectangle((60, 70, 140, 120), fill=DARK)       # zona objetivo oscura
covered = manager._covered_surface_view(
    photo, zone_mask((60, 70, 140, 120)),
    person_mask((60, 20, 140, 120)),
)
check("objetivo grande con anillo de piel: cubierta permitida",
      covered is not None)

# Placeholder de piernas (piel) con anillo de ropa: se sigue descartando.
photo2 = Image.new("RGB", (200, 200), GREY)
draw2 = ImageDraw.Draw(photo2)
draw2.rectangle((60, 20, 140, 120), fill=SKIN)
draw2.rectangle((60, 20, 140, 70), fill=DARK)       # ropa del anillo
covered2 = manager._covered_surface_view(
    photo2, zone_mask((60, 70, 140, 120)),
    person_mask((60, 20, 140, 120)),
)
check("placeholder con anillo de ropa: cubierta descartada",
      covered2 is None)

passed = sum(1 for _name, ok in results if ok)
print(f"\n{passed}/{len(results)}")
sys.exit(0 if passed == len(results) else 1)
