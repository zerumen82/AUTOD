#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Medición del caso real del log 2026-12-29 01:40 (v5.1642/1643).

Entrada de la sesión: img_editor/edit_1798503947.png (2842x4263, lo último
guardado antes de la petición). Petición: «LA MUJER DEBE IR SIN ZAPATOS Y
DEBE IR SIN PANTALONES». Solo mide con CLIPSeg local; no genera imagen.
"""
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from roop.img_editor import selected_region_edit as sre  # noqa: E402
from roop.img_editor import element_selection as selection  # noqa: E402
from roop.img_editor.img_editor_manager import get_img_editor_manager  # noqa: E402

SOURCE = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "img_editor" / "edit_1798503947.png"
TARGET = "shoes"


def main():
    image = Image.open(SOURCE).convert("RGB")
    print(f"Imagen {SOURCE.name} {image.size}", flush=True)
    manager = get_img_editor_manager()
    masker = manager._get_clipseg_masker()
    faces = list(manager._detect_edit_faces(image))
    print(f"caras={len(faces)}", flush=True)
    woman = masker.generate_mask(image, "The woman")
    subject = np.asarray(
        woman.convert("L").resize(image.size, Image.Resampling.NEAREST)
    ) > 127
    inside = sre._faces_inside(subject, faces)
    print(f"sujeto={int(subject.sum())} px caras_dentro={len(inside)}", flush=True)
    settings = selection.load_settings()["edit"].get("local_target_refinement", {})
    raw = sre._measured_target_zone(manager, image, subject, TARGET, inside)
    if raw is None:
        print("raw=None", flush=True)
        return 1
    raw_arr = np.asarray(raw, dtype=bool)
    kept, dropped = sre._drop_wrong_person_components(
        manager, image, raw_arr, subject, settings
    )
    print(f"raw={int(raw_arr.sum())} kept={int(np.asarray(kept).sum())} dropped={int(dropped)}", flush=True)
    from roop.img_editor.object_grounding import localize_target_mask

    localized, confirmed = localize_target_mask(
        image, raw_arr, TARGET, masker, settings,
        protected=np.zeros_like(raw_arr, dtype=bool),
    )
    lk, ld = sre._drop_wrong_person_components(
        manager, image, localized, subject, settings
    )
    print(f"localized={int(np.asarray(localized).sum())} confirmed={confirmed} "
          f"kept={int(np.asarray(lk).sum())} dropped={int(ld)}", flush=True)
    new_subject, new_inside, switched = sre._resolve_named_target_owner(
        manager, image, subject, faces, inside, TARGET, settings
    )
    print(f"resolve switched={switched} nuevo_sujeto={int(np.asarray(new_subject).sum())} "
          f"caras={len(new_inside)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
