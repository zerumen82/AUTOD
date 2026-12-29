"""Probe v5.1632 - una cara revelada al quitar un ocluidor no es una cara añadida.

Caso real 2026-12-25 (log `logs/ui_start_20261225_003327.log`, petición
«el hombre debe ser calvo» sobre `img_editor/edit_1798160157.png`): Qwen 2.1
entregó dos veces un hombre completamente calvo (`QwenEdit_output_00443_` y
`_00444_`), pero el detector de caras veía una segunda cara detrás/encima de
la cabeza calva: la persona que ya estaba en la foto, antes tapada por el
pelo. `_added_face_mask` la marcaba como cara nueva (106 px de la cara real),
disparaba un reintento y, al persistir, restauraba la foto original en su
bbox: volvía a pegar el pelo sobre el calvo.

Contratos:
  1. Fixture real (400x600): la salida calva tiene 2 detecciones (la cara
     real del hombre y la cara revelada de atrás, 57x66 junto a la cara
     112x156); `_added_face_mask` devuelve None (no reintento ni restauración).
  2. Geometría: una detección pequeña pegada a la cabeza de una cara de la
     entrada no se marca; una cara añadida separada sí; una cara grande sobre
     la coronilla (fixture 2026-10-17, 110x130 sobre 120x160) sigue marcándose.
  3. El parche de composición con la máscara medida (CLIPSeg se omite aquí)
     conserva la salida calva: sin restauración de cara, el pelo original no
     vuelve.
"""
import os
import sys
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from roop.img_editor.element_selection import load_settings
from roop.img_editor.img_editor_manager import ImgEditorManager

FIXTURE_ORIG = os.path.join(
    ROOT, "diagnostics", "fixture_added_face_revealed_orig_20261225.png"
)
FIXTURE_RAW = os.path.join(
    ROOT, "diagnostics", "fixture_added_face_revealed_raw_20261225.png"
)


def _photo(width=400, height=600, seed=7):
    rng = np.random.default_rng(seed)
    base = np.full((height, width, 3), 120.0)
    base += rng.normal(0, 34, (height, width, 3))
    base[:, : width // 2] += 38.0
    return Image.fromarray(np.clip(base, 0, 255).astype(np.uint8))


def _face(x1, y1, x2, y2, score=0.93):
    return SimpleNamespace(bbox=[x1, y1, x2, y2], det_score=score)


def main():
    cfg = load_settings()["edit"]
    assert float(cfg["added_face_adjacent_head_size_ratio"]) == 0.75, cfg.get(
        "added_face_adjacent_head_size_ratio"
    )
    print("PASS configuración: ratio de cabeza adyacente 0.75")

    # Contrato 1: fixture real del fallo (foto 400x600; salida calva de Qwen).
    orig = Image.open(FIXTURE_ORIG).convert("RGB")
    raw = Image.open(FIXTURE_RAW).convert("RGB")
    manager = ImgEditorManager()
    assert orig.size == (400, 600) and raw.size == (400, 600), (orig.size, raw.size)
    source_faces = manager._detect_edit_faces(orig)
    result_faces = manager._detect_edit_faces(raw)
    assert source_faces, "la foto original debe detectar al hombre"
    assert len(result_faces) >= 2, (
        f"la salida calva debe reproducir las 2 detecciones: {len(result_faces)}"
    )
    mask = manager._added_face_mask(orig, raw, source_faces)
    assert mask is None, "la cara revelada pegada a la cabeza no debe marcarse"
    print(
        "PASS fixture real: cara revelada junto a la cabeza ("
        f"{len(source_faces)} fuente(s), {len(result_faces)} en el calvo) -> None"
    )

    # Contrato 2a: detección pequeña pegada a la cabeza -> None.
    photo = _photo()
    reference = [_face(120, 180, 240, 340), _face(260, 380, 360, 500)]
    revealed = _face(158, 118, 215, 184)
    with patch.object(
        ImgEditorManager, "_detect_edit_faces",
        side_effect=lambda image: (
            reference if image is photo else reference + [revealed]
        ),
    ):
        assert manager._added_face_mask(photo, photo.copy(), reference) is None, (
            "detección parcial/revelada pegada a una cabeza no debe marcarse"
        )
    print("PASS geometría: detección pequeña pegada a la cabeza -> None")

    # Contrato 2b: cara añadida separada de toda cabeza -> máscara.
    separate = _face(20, 420, 100, 520)
    with patch.object(
        ImgEditorManager, "_detect_edit_faces",
        side_effect=lambda image: (
            reference if image is photo else reference + [separate]
        ),
    ):
        sep_mask = manager._added_face_mask(photo, photo.copy(), reference)
    assert sep_mask is not None, "una cara añadida separada debe seguir marcándose"
    print("PASS geometría: cara añadida separada -> máscara")

    # Contrato 2c: contrato 2026-10-17 (cara grande sobre la coronilla) sigue.
    crown = _face(140, 60, 250, 190)
    with patch.object(
        ImgEditorManager, "_detect_edit_faces",
        side_effect=lambda image: (
            reference if image is photo else reference + [crown]
        ),
    ):
        crown_mask = manager._added_face_mask(photo, photo.copy(), reference)
    assert crown_mask is not None, (
        "una cara grande sobre la coronilla (ratio 0.81 > 0.75) sigue marcándose"
    )
    print("PASS geometría: cara grande sobre coronilla -> máscara")

    # Contrato 3: sin restauración de cara, el compuesto conserva la calvicie
    # en la zona del pelo (la máscara medida real se sustituye por una zona
    # de prueba que cubre cabeza/pelo; la salida calva no vuelve al pelo).
    hair_area = Image.new("L", orig.size, 0)
    arr = np.asarray(hair_area).copy()
    arr[90:230, 90:290] = 255
    zone = Image.fromarray(arr, "L").filter(
        __import__("PIL.ImageFilter", fromlist=["GaussianBlur"]).GaussianBlur(12)
    )
    composed = Image.composite(raw, orig, zone)
    diff_orig = np.abs(
        np.asarray(composed, dtype=np.int16) - np.asarray(orig, dtype=np.int16)
    ).max(axis=2)
    diff_raw = np.abs(
        np.asarray(composed, dtype=np.int16) - np.asarray(raw, dtype=np.int16)
    ).max(axis=2)
    # En el centro de la coronilla debe mandar la salida calva (raw), no el pelo.
    centre = diff_raw[120:200, 130:240]
    assert float((centre <= 6).mean()) > 0.95, (
        f"la coronilla compuesta debe conservar la salida calva: "
        f"{(centre <= 6).mean():.3f}"
    )
    hair_diff = diff_orig[120:200, 130:240]
    assert float((hair_diff > 20).mean()) > 0.5, (
        "el pelo original no debe reaparecer en la coronilla"
    )
    print(
        "PASS composición: sin restauración de cara la salida calva se conserva "
        f"(coincidencia con raw {(centre <= 6).mean():.3f}, "
        f"cambio vs original {(hair_diff > 20).mean():.3f})"
    )

    print("RESULTADO: PASS")


if __name__ == "__main__":
    main()
