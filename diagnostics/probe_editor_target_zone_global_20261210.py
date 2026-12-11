#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Probe v5.1533 — zona del objetivo completa y residual global.

Casos reales (log 2026-12-10 23:30, «sin zapatos y sin medias»): la zona
medida en mitades quedó en un fragmento equivocado (1574 px) y el
residual dentro de ella aprobó con los zapatos intactos fuera. Sin GPU
ni ComfyUI: segmentador sustituido por bloques sintéticos.
"""
import os
import sys
from types import SimpleNamespace

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from roop.img_editor.selected_region_edit import (  # noqa: E402
    _measured_target_zone,
    _target_globally_remains,
)

W = H = 400
PERSON = (150, 20, 250, 380)
SHOE_A = (160, 340, 190, 375)
# v5.1540: B no toca la semilla de mitades (bloque 40–60 % del recorte);
# debe entrar por componente sobre la silueta con tamaño medible.
SHOE_B = (222, 340, 248, 375)
# v5.1541: C toca a A (mismo componente) y se aleja fuera de la silueta
# de la persona. La pierna extendida que la máscara de persona no dibuja
# (medido 2026-12-11, «sin medias») llegaba hasta aquí y se perdía.
SHOE_C = (40, 340, 160, 380)


def blocks_image(blocks, size=(W, H)):
    img = Image.new("L", size, 0)
    draw = ImageDraw.Draw(img)
    for block in blocks:
        draw.rectangle(block, fill=255)
    return img


class FakeMasker:
    """Mitades: probabilidad en la parte baja; foto completa: dos zapatos."""

    def probability(self, crop, query):
        arr = np.zeros((crop.height, crop.width), dtype=np.float32)
        arr[crop.height - 50:crop.height - 10,
            int(crop.width * 0.4):int(crop.width * 0.6)] = 0.9
        return arr

    def generate_mask(self, image, query):
        return blocks_image([SHOE_A, SHOE_B, SHOE_C], image.size)


class GrowingFakeMasker:
    """Antes por debajo del suelo de ruido; después el objeto se mide."""

    SMALL = (160, 30, 180, 40)
    LARGE = (160, 30, 190, 55)

    def generate_mask(self, image, query):
        marked = image.convert("RGB").getpixel((0, 0)) == (255, 0, 0)
        return blocks_image([self.SMALL] if marked else [self.LARGE], image.size)


class GlobalFakeMasker:
    """Devuelve los bloques solo si la imagen lleva la marca roja (0,0)."""

    def generate_mask(self, image, query):
        marked = image.convert("RGB").getpixel((0, 0)) == (255, 0, 0)
        return blocks_image([SHOE_A, SHOE_B] if marked else [], image.size)


results = []


def check(name, condition):
    results.append((name, bool(condition)))
    print(f"[{'PASS' if condition else 'FAIL'}] {name}", flush=True)


def share(zone, block):
    region = zone[block[1]:block[3], block[0]:block[2]]
    return float(region.mean())


support = np.zeros((H, W), dtype=bool)
support[PERSON[1]:PERSON[3], PERSON[0]:PERSON[2]] = True
image = Image.new("RGB", (W, H), (128, 128, 128))
manager = SimpleNamespace(_get_clipseg_masker=lambda: FakeMasker())

zone = _measured_target_zone(manager, image, support, "shoes", faces=())
check("zona del objetivo medida", zone is not None)
if zone is not None:
    check("la zona cubre el zapato A entero", share(zone, SHOE_A) >= 0.90)
    check("la zona cubre el zapato B entero", share(zone, SHOE_B) >= 0.90)
    check("el componente que sale de la silueta entra entero",
          share(zone, SHOE_C) >= 0.90)

settings = {
    "target_global_max_remaining_fraction": 0.5,
    "target_global_min_pixels": 400,
}
before = Image.new("RGB", (W, H), (128, 128, 128))
before.putpixel((0, 0), (255, 0, 0))
clean = Image.new("RGB", (W, H), (128, 128, 128))
global_manager = SimpleNamespace(_get_clipseg_masker=lambda: GlobalFakeMasker())

check("objetivo limpio en toda la persona: no queda",
      _target_globally_remains(global_manager, before, clean, support,
                               "shoes", settings) is False)
check("objetivo intacto en toda la persona: queda",
      _target_globally_remains(global_manager, before, before.copy(),
                               support, "shoes", settings) is True)
check("sin objetivo antes: no queda",
      _target_globally_remains(global_manager, clean, clean, support,
                               "shoes", settings) is False)
growing_manager = SimpleNamespace(_get_clipseg_masker=lambda: GrowingFakeMasker())
check("objetivo por debajo del ruido antes y medible después: queda",
      _target_globally_remains(growing_manager, before, clean, support,
                               "shoes", settings) is True)

passed = sum(1 for _name, ok in results if ok)
print(f"\n{passed}/{len(results)}")
sys.exit(0 if passed == len(results) else 1)
