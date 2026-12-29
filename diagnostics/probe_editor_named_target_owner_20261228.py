#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regresión: objetivo nombrado en la otra persona (v5.1641).

Foto real de dos mujeres y zapatos en el borde inferior izquierdo (el caso
«la mujer debe ir sin zapatos» del log 2026-12-28). La silueta «The woman»
elige a la mujer de la derecha, pero «shoes» mide los zapatos de la de la
izquierda. La guarda anterior descartaba el objetivo entero y editaba a la
mujer equivocada; ahora se reasigna el sujeto a la persona que lleva el
objetivo y se mide el objetivo sobre ella.

Solo CLIPSeg CPU y geometría: no genera imagen ni usa ComfyUI.
"""

import os
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from roop.img_editor import selected_region_edit as sre  # noqa: E402
from roop.img_editor import element_selection as selection  # noqa: E402
from roop.img_editor.img_editor_manager import get_img_editor_manager  # noqa: E402

SOURCE = ROOT / "img_editor" / "edit_1798456678.png"
TARGET = "shoes"


def center(face):
    x1, y1, x2, y2 = [float(v) for v in face.bbox]
    return (x1 + x2) / 2, (y1 + y2) / 2


def main():
    failures = []

    def check(name, ok, detail=""):
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)
        if not ok:
            failures.append(name)

    if not SOURCE.exists():
        print(f"FAIL falta fuente: {SOURCE}")
        return 1
    image = Image.open(SOURCE).convert("RGB")
    manager = get_img_editor_manager()
    masker = manager._get_clipseg_masker()
    faces = list(manager._detect_edit_faces(image))
    check("dos personas detectadas", len(faces) == 2, f"{len(faces)} caras")
    if len(faces) != 2:
        return 1

    woman = masker.generate_mask(image, "The woman")
    subject = np.asarray(
        woman.convert("L").resize(image.size, Image.Resampling.NEAREST)) > 127
    inside = sre._faces_inside(subject, faces)
    settings = selection.load_settings()["edit"].get("local_target_refinement", {})

    old_center = center(inside[0]) if inside else None
    old_px = int(subject.sum())
    target_zone = sre._measured_target_zone(manager, image, subject, TARGET, inside)
    check("objetivo medible en la foto", target_zone is not None,
          f"{0 if target_zone is None else int(target_zone.sum())} px")
    if target_zone is None:
        return 1
    kept, dropped = sre._drop_wrong_person_components(
        manager, image, target_zone, subject, settings)
    check("el objetivo está en la otra persona",
          int(np.asarray(kept).sum()) < 400,
          f"conservados={int(np.asarray(kept).sum())} descartados={int(dropped)}")

    new_subject, new_inside, switched = sre._resolve_named_target_owner(
        manager, image, subject, faces, inside, TARGET, settings)
    check("se reasigna el sujeto al dueño del objetivo", switched)
    if not switched:
        return 1
    check("el nuevo sujeto es una sola persona", len(new_inside) == 1,
          f"{len(new_inside)} caras")
    check("el nuevo sujeto no es el anterior",
          new_subject is not subject or int(new_subject.sum()) != old_px,
          f"px={int(new_subject.sum())} vs {old_px}")
    new_center = center(new_inside[0])
    ys, xs = np.nonzero(target_zone)
    tx, ty = float(xs.mean()), float(ys.mean())
    old_dist = (old_center[0] - tx) ** 2 + (old_center[1] - ty) ** 2
    new_dist = (new_center[0] - tx) ** 2 + (new_center[1] - ty) ** 2
    check("la nueva cara es la más cercana al objetivo",
          new_dist < old_dist,
          f"nueva={new_dist:.0f} anterior={old_dist:.0f}")

    zone, confirmed, initial, lower = sre._confirm_named_target_zone(
        manager, image, new_subject, TARGET, tuple(new_inside),
        np.zeros_like(new_subject), settings)
    check("el objetivo queda confirmado sobre el nuevo sujeto",
          zone is not None and confirmed,
          f"zona={0 if zone is None else int(zone.sum())} px confirmed={confirmed}")
    if zone is not None:
        check("la zona incluye el objetivo medido",
              int((zone & target_zone.astype(bool)).sum()) > 0,
              f"solape={int((zone & target_zone.astype(bool)).sum())}")
        check("la zona no es la persona entera",
              int(zone.sum()) < int(new_subject.sum()) * 0.8,
              f"zona={int(zone.sum())} sujeto={int(new_subject.sum())}")

    print(f"\nFallos: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())