"""Diagnostico 2026-12-14: tono de pies en edit_1797208507.png (v5.1563).

El log aplico shifts Lab de -66/-67 a la piel del parche con
referencia L~103, y los pies salieron oscuro-rojos frente a las
piernas. Preguntas medidas sobre la salida:
- L de la piel de las piernas (persona segmentada, fuera de la zona);
- L del anillo de 28 px alrededor de los pies con _skin_pixels
  (la referencia que usa _harmonize_patch sin person_mask);
- que fraccion del anillo es suelo clasificado como piel;
- L de los pies entregados (residual 'shoes'/'feet' con piel).
"""
import sys

import cv2
import numpy as np
from PIL import Image

sys.path.insert(0, ".")
from roop.img_editor.img_editor_manager import _skin_pixels, get_img_editor_manager
from roop.img_editor.selected_region_edit import _dilate

SRC = "img_editor/edit_1797208507.png"


def mask_of(masker, im, query):
    mk = masker.generate_mask(im, query)
    if mk is None:
        return None
    return np.asarray(
        mk.convert("L").resize(im.size, Image.Resampling.NEAREST)) > 127


def lab_mean(arr, mask):
    lab = cv2.cvtColor(arr, cv2.COLOR_RGB2LAB).astype(float)
    return lab[mask].mean(axis=0) if mask.any() else None


def main():
    im = Image.open(SRC).convert("RGB")
    arr = np.asarray(im)
    print("foto", im.size, flush=True)
    manager = get_img_editor_manager()
    masker = manager._get_clipseg_masker()
    skin = _skin_pixels(arr)
    shoes = mask_of(masker, im, "shoes")
    feet = mask_of(masker, im, "feet")
    person = mask_of(masker, im, "The woman")
    zone = shoes if shoes is not None else feet
    ring = _dilate(zone, 28) & ~zone
    ring_skin = ring & skin
    print(f"anillo 28px: {int(ring.sum())} px, piel-clasificada "
          f"{int(ring_skin.sum())} ({ring_skin.sum() / max(1, ring.sum()):.0%})",
          flush=True)
    print("Lab media anillo-piel:", lab_mean(arr, ring_skin), flush=True)
    if person is not None:
        exposed = person & skin & ~_dilate(zone, 28)
        print(f"piel persona expuesta: {int(exposed.sum())} px",
              flush=True)
        print("Lab media persona-piel:", lab_mean(arr, exposed), flush=True)
        ring_person = ring_skin & person
        print(f"anillo-piel dentro de persona: {int(ring_person.sum())} px",
              flush=True)
        print("Lab media anillo-piel∩persona:",
              lab_mean(arr, ring_person), flush=True)
    if feet is not None and shoes is not None:
        foot_zone = shoes & feet & skin
        print(f"pies entregados (shoes∩feet∩piel): {int(foot_zone.sum())} px",
              flush=True)
        print("Lab media pies:", lab_mean(arr, foot_zone), flush=True)
    # Piernas: persona∩piel por encima de los pies (tercio inferior
    # sin llegar a la zona).
    if person is not None:
        h = arr.shape[0]
        legs = person & skin
        legs[h * 3 // 4:, :] = False
        legs &= ~_dilate(zone, 28)
        print(f"piernas (persona∩piel, 3/4 hacia arriba): "
              f"{int(legs.sum())} px", flush=True)
        print("Lab media piernas:", lab_mean(arr, legs), flush=True)


if __name__ == "__main__":
    main()
