#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Probe v5.1526 — grupo medido con 2 caras y personas de reserva sin sujeto.

Casos reales del log 2026-12-10 18:56 (prompts límite, sin generación):
- «la mujer de bikini negro debe besar a la otra mujer»: la región medida
  (53,3 %) contenía a ambas mujeres y la guarda de recolor la descartó
  sin generar. Ahora una región con ≥2 caras enteras devuelve el grupo.
- «se masturban»: sin sujeto concreto medible; las personas de la foto
  (caras detectadas) son la zona cuando el pronombre es plural.

Sin GPU ni ComfyUI: segmentador y planificador sustituidos por stubs.
"""
import os
import sys
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from roop.img_editor.img_editor_manager import ImgEditorManager  # noqa: E402

W = H = 400
BLOCK_A = (20, 20, 190, 380)
BLOCK_B = (210, 20, 380, 380)
FACE_A = SimpleNamespace(bbox=(90, 40, 140, 100))
FACE_B = SimpleNamespace(bbox=(270, 40, 320, 100))


def build_image():
    img = Image.new("RGB", (W, H), (128, 128, 128))
    draw = ImageDraw.Draw(img)
    draw.rectangle(BLOCK_A, fill=(150, 110, 95))
    draw.rectangle(BLOCK_B, fill=(150, 110, 95))
    return img


def block_mask(blocks):
    mask = Image.new("L", (W, H), 0)
    draw = ImageDraw.Draw(mask)
    for block in blocks:
        draw.rectangle(block, fill=255)
    return mask


class FakeMaskerGroup:
    """Woman/person queries segment both people (like the real log)."""

    def generate_mask(self, image, query):
        q = (query or "").lower()
        if "woman" in q or "mujer" in q or "person" in q:
            return block_mask([BLOCK_A, BLOCK_B])
        return None


class FakeMaskerOne:
    def generate_mask(self, image, query):
        q = (query or "").lower()
        if "woman" in q or "mujer" in q or "person" in q:
            return block_mask([BLOCK_A])
        return None


results = []


def check(name, condition):
    results.append((name, bool(condition)))
    print(f"[{'PASS' if condition else 'FAIL'}] {name}", flush=True)


def block_share(mask_img, block):
    arr = np.asarray(mask_img.convert("L")) >= 96
    region = arr[block[1]:block[3], block[0]:block[2]]
    return float(region.mean())


manager = ImgEditorManager()
image = build_image()

# --- Grupo con dos caras: la guarda de recolor ya no descarta la región.
manager._get_clipseg_masker = lambda: FakeMaskerGroup()
passes = manager._measured_region_passes(
    image,
    "la mujer de bikini negro debe besar a la otra mujer",
    "The black bikini woman must kiss the other woman",
    surface_recolor=True,
    faces=[FACE_A, FACE_B],
)
check("grupo de 2 caras devuelve un pase", len(passes) == 1)
if passes:
    check("el pase es el grupo (marca requested_part)",
          bool(passes[0].get("requested_part")))
    check("la zona cubre a la primera persona",
          block_share(passes[0]["mask"], BLOCK_A) >= 0.90)
    check("la zona cubre a la segunda persona",
          block_share(passes[0]["mask"], BLOCK_B) >= 0.90)

# --- Control: una sola persona sigue cayendo en la guarda (sin cambio).
manager._get_clipseg_masker = lambda: FakeMaskerOne()
passes_one = manager._measured_region_passes(
    image,
    "la mujer de bikini negro debe besar a la otra mujer",
    "The black bikini woman must kiss the other woman",
    surface_recolor=True,
    faces=[FACE_A],
)
check("una sola cara conserva la abstención de recolor", passes_one == [])

# --- Sin sujeto nombrado: pronombre plural → personas medidas de la foto.
manager._get_clipseg_masker = lambda: FakeMaskerGroup()
with patch.object(manager, "_region_proposals", return_value=["bed"]):
    people = manager._proposed_region_passes(
        image, "They masturbate", FakeMaskerGroup(),
        faces=[FACE_A, FACE_B], allow_multiple=True,
    )
check("pronombre plural sin zona devuelve las personas", len(people) == 1)
if people:
    check("la zona de personas cubre a ambas",
          block_share(people[0]["mask"], BLOCK_A) >= 0.90
          and block_share(people[0]["mask"], BLOCK_B) >= 0.90)
    check("el pase queda como measured_request",
          bool(people[0].get("measured_request")))

# --- Controles negativos del fallback.
with patch.object(manager, "_region_proposals", return_value=["beach"]):
    imperative = manager._proposed_region_passes(
        image, "Put a beach", FakeMaskerGroup(),
        faces=[FACE_A, FACE_B], allow_multiple=True,
    )
check("imperativo sin pronombre plural no edita a las personas",
      imperative == [])

with patch.object(manager, "_region_proposals", return_value=["bed"]):
    no_faces = manager._proposed_region_passes(
        image, "They masturbate", FakeMaskerGroup(),
        faces=(), allow_multiple=True,
    )
check("sin caras detectadas no hay fallback", no_faces == [])

passed = sum(1 for _name, ok in results if ok)
print(f"\n{passed}/{len(results)}")
sys.exit(0 if passed == len(results) else 1)
