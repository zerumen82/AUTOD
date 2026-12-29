#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regresión 2026-12-26: la máscara focal de una cabeza no puede invadir a otra.

Caso real (edit_1798280671 / log 11:03): dos personas en primer plano, una
mujer arriba y un hombre abajo; "el hombre de pelo negro debe ser calvo"
eligió bien la cara del hombre, pero la elipse de cabeza 0.88x1.35 cubrió
51,4% -> 60,9% de la foto e incluyó a la mujer. El composite pegó sobre las
dos cabezas la edición de Qwen, que había afeitado a la mujer.

La prueba es geométrica y sintética (sin GPU, sin ComfyUI, sin CLIPSeg):
1. La elipse de una cara no debe cubrir la caja de una cara vecina en un
   primer plano con cajas solapadas.
2. La finalización de la región medida no puede reabrir una cabeza protegida.
3. El plan focal devuelve protección de las otras caras.
4. Una edición de apariencia sin otro eje medido (solo atributo) se ancla a
   la cabeza del sujeto; una con ejes competidores (pose/estructura/ropa) no.
5. El recorte focal deja fuera el centro de la otra cara.
"""
import os
import sys
from types import SimpleNamespace

import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from roop.img_editor.img_editor_manager import ImgEditorManager  # noqa: E402


def coverage(mask: np.ndarray, bbox) -> float:
    x1, y1, x2, y2 = [int(round(float(v))) for v in bbox]
    region = mask[max(0, y1):y2, max(0, x1):x2]
    return float(region.mean()) if region.size else 0.0


def main() -> int:
    manager = ImgEditorManager.__new__(ImgEditorManager)
    width, height = 900, 1200
    image = Image.new("RGB", (width, height), (110, 130, 140))
    # Dos caras en primer plano con cajas solapadas, como el caso real.
    woman = SimpleNamespace(bbox=(270, 120, 620, 545), det_score=0.86)
    man = SimpleNamespace(bbox=(135, 525, 465, 965), det_score=0.68)
    faces = [woman, man]

    # 1. Geometría acotada: la elipse del hombre no baña la caja de la mujer.
    man_head = manager._head_mask_from_faces(image, [man])
    assert man_head is not None, "sin máscara de cabeza del hombre"
    man_arr = np.asarray(man_head) >= 96
    woman_cover_old = 0.797  # medido con 0.88x1.35 el 2026-12-26
    woman_cover = coverage(man_arr, woman.bbox)
    man_cover = coverage(man_arr, man.bbox)
    assert man_cover > 0.85, f"la cabeza medida no cubre su cara: {man_cover:.2%}"
    assert woman_cover < 0.55, f"la elipse del hombre cubre a la mujer: {woman_cover:.2%}"
    assert woman_cover < woman_cover_old, "la geometría no redujo el solape"
    print(
        f"[OK] elipse acotada: hombre={man_cover:.1%} mujer={woman_cover:.1%} "
        f"(antes {woman_cover_old:.1%})"
    )

    # 2. La finalización no reabre píxeles de una cabeza protegida.
    protection = manager._head_mask_from_faces(image, [woman])
    assert protection is not None
    protection_arr = np.asarray(protection) >= 96
    seed = np.zeros((height, width), dtype=np.uint8)
    seed[560:900, 180:430] = 255  # zona del hombre, toca la protección
    region = np.zeros((height, width), dtype=np.uint8)
    region[120:965, 135:620] = 255  # componente visual que abarca ambas
    completed = manager._complete_localized_region_mask(
        Image.fromarray(seed, "L"), Image.fromarray(region, "L"),
        protected_mask=protection,
    )
    completed_arr = np.asarray(completed) >= 128
    assert int((completed_arr & protection_arr).sum()) == 0, (
        "la máscara completada reabrió la cabeza protegida"
    )
    assert int((completed_arr & (seed >= 128)).sum()) > 0, (
        "la máscara completada perdió la cabeza pedida"
    )
    print("[OK] la finalización respeta la protección: 0 px protegidos")

    # 3. El plan focal elige al hombre y devuelve la protección de la mujer.
    region_measure = np.zeros((height, width), dtype=np.uint8)
    man_patch = region_measure[540:950, 150:450]
    man_patch[:, :] = 255
    region_mask = Image.fromarray(region_measure, "L")
    focus, protected = manager._head_mask_from_region_plan(
        image, faces, region_mask, continue_region=False,
        return_protection=True, protection_faces=faces,
        eligible_faces=faces,
    )
    assert focus is not None and protected is not None, "el plan focal no devolvió foco y protección"
    focus_arr = np.asarray(focus) >= 96
    protected_arr = np.asarray(protected) >= 96
    final = manager._complete_localized_region_mask(
        focus, region_mask, protected_mask=protected,
    )
    final_arr = np.asarray(final) >= 128
    assert coverage(focus_arr, man.bbox) > 0.85, "el foco no es la cara del hombre"
    assert coverage(protected_arr, woman.bbox) > 0.90, "la protección no cubre a la mujer"
    assert int((final_arr & protected_arr).sum()) == 0, "el composite final pisa a la mujer"
    print(
        "[OK] plan focal: hombre "
        f"{coverage(focus_arr, man.bbox):.1%}; mujer protegida "
        f"{coverage(protected_arr, woman.bbox):.1%}; final protegido 0 px"
    )

    # 4. Ruteo de apariencia: solo atributo -> cabeza; con ejes -> no.
    base = {
        "affected_regions": ["man"],
        "appearance_score": 0.23,
        "axis_scores": {"attribute": 0.23},
    }
    assert manager._head_only_plan(
        base, "subject", body_transform=False, cloth_mask_rejected=False,
        high_structural=False, body_direction="change",
    ), "una apariencia pura del sujeto no se ancló a la cabeza"
    competing = {
        "affected_regions": ["shirt"],
        "appearance_score": 0.29,
        "axis_scores": {"attribute": 0.29, "pose": 0.30, "structural": 0.30},
    }
    assert not manager._head_only_plan(
        competing, "subject", body_transform=False, cloth_mask_rejected=False,
        high_structural=False, body_direction="change",
    ), "una edición con ejes competidores se colapsó a cabeza"
    assert not manager._head_only_plan(
        competing, "subject", body_transform=False, cloth_mask_rejected=False,
        high_structural=True, body_direction="change",
    ), "una edición estructural se colapsó a cabeza"
    print("[OK] ruteo: atributo puro -> cabeza; ejes competidores -> región propia")

    # 5. El recorte focal de Qwen oculta la cabeza protegida en la
    #    referencia y conserva visible la del hombre que se edita.
    from roop.img_editor.element_selection import blind_mask_in_image

    crop = manager._crop_focal_context(image, final, max_area=1.0)
    assert crop is not None, "no se pudo recortar la cabeza focal"
    _crop_img, _crop_mask, box = crop
    protected_crop = np.asarray(protected.crop(box).convert("L")) > 0
    selected_crop = np.asarray(final.crop(box).convert("L")) >= 128
    hide = protected_crop & ~selected_crop

    def _crop_box(bbox):
        return (
            max(0, int(round(bbox[0])) - box[0]),
            max(0, int(round(bbox[1])) - box[1]),
            min(_crop_img.width, int(round(bbox[2])) - box[0]),
            min(_crop_img.height, int(round(bbox[3])) - box[1]),
        )

    wx1, wy1, wx2, wy2 = _crop_box(woman.bbox)
    woman_hidden = float(hide[wy1:wy2, wx1:wx2].mean())
    assert woman_hidden > 0.85, (
        f"la cabeza de la mujer no queda oculta en el recorte de Qwen: {woman_hidden:.1%}"
    )
    mx1, my1, mx2, my2 = _crop_box(man.bbox)
    man_visible = float(selected_crop[my1:my2, mx1:mx2].mean())
    assert man_visible > 0.30, (
        f"el recorte de Qwen pierde la cara del hombre: {man_visible:.1%}"
    )
    reference = blind_mask_in_image(
        _crop_img, Image.fromarray(hide.astype(np.uint8) * 255, "L"),
        dilate_radius=6,
    )
    ref_arr = np.asarray(reference)
    wcx = (woman.bbox[0] + woman.bbox[2]) // 2 - box[0]
    wcy = (woman.bbox[1] + woman.bbox[3]) // 2 - box[1]
    mcx = (man.bbox[0] + man.bbox[2]) // 2 - box[0]
    mcy = (man.bbox[1] + man.bbox[3]) // 2 - box[1]
    if 0 <= wcy < ref_arr.shape[0] and 0 <= wcx < ref_arr.shape[1]:
        assert tuple(ref_arr[wcy, wcx]) == (127, 127, 127), (
            "la mujer no está cegada en la referencia de Qwen"
        )
    assert tuple(ref_arr[mcy, mcx]) != (127, 127, 127), (
        "la referencia de Qwen cegó al hombre seleccionado"
    )
    print(
        f"[OK] recorte focal Qwen {box}: mujer oculta {woman_hidden:.1%}"
        f", hombre visible {man_visible:.1%}"
    )

    print("PASS — la máscara y el recorte focales no invaden la otra cabeza")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
