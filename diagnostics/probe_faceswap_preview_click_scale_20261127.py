"""Probe v5.1470 — el clic en «Vista Previa» debe añadir la cara en fotos grandes.

Reproduce el fallo reportado («selecciono una cara en vista previa y no se añade»):
la vista previa se pinta con el lado largo a 1280 px, así que `evt.index` de
Gradio llega en ese espacio, mientras que los `bbox` están en el frame original.
El probe comprueba, con estado simulado y sin UI:

1. Foto grande (2560x1440): un clic sobre el centro del bbox, expresado en
   píxeles de la imagen mostrada (1280x720), añade la cara a destino.
2. Foto pequeña (1100x800, no se reduce): el clic en coordenadas originales
   sigue funcionando igual.
3. La imagen devuelta a la vista previa queda reducida a lado largo 1280.
4. Un clic lejos de cualquier cara no añade nada.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import roop.globals  # noqa: E402
import ui.globals  # noqa: E402
import ui.tabs.faceswap.state as state  # noqa: E402
from ui.tabs.faceswap import events  # noqa: E402
from roop import capturer  # noqa: E402


class _Evt:
    def __init__(self, index):
        self.index = index


def _setup(shape, bbox):
    """Estado mínimo: un archivo activo y una cara detectada con su bbox."""
    frame = np.zeros(shape, dtype=np.uint8)
    frame[:, :] = (40, 60, 80)
    path = str(ROOT / "diagnostics" / "tmp_preview_click_photo.jpg")

    face_obj = SimpleNamespace(
        bbox=np.array(bbox, dtype=np.float32),
        embedding=np.ones(512, dtype=np.float32),
        face_img=np.full((80, 80, 3), 120, dtype=np.uint8),
        gender="female",
        det_score=0.9,
    )
    thumb = np.full((80, 80, 3), 120, dtype=np.uint8)

    state.list_files_process = [SimpleNamespace(filename=path, endframe=1)]
    state.selected_preview_index = 0
    state.SELECTION_FACES_DATA = [(face_obj, thumb)]
    state.ALL_DETECTED_FACES_DATA = state.SELECTION_FACES_DATA
    state.CURRENT_DETECTED_FRAME = 1
    state.CURRENT_DETECTED_KEY = events._face_detection_key(path, 1)
    state.current_target_page = 0

    roop.globals.TARGET_FACES = []
    roop.globals.selected_face_references = {}
    ui.globals.ui_target_thumbs = []

    capturer.get_image_frame = lambda _p: frame.copy()
    capturer.get_video_frame = lambda _p, _f: frame.copy()
    return frame, path


def _check(name, condition, detail=""):
    print(f"[{'PASS' if condition else 'FAIL'}] {name}{(' · ' + detail) if detail else ''}")
    return bool(condition)


def main():
    ok = True

    # 1) Foto grande: clic en píxeles de la vista previa (1280x720).
    frame, _ = _setup((1440, 2560, 3), (900, 400, 1400, 900))
    scale = events._preview_scale(frame)
    display_click = (int(((900 + 1400) / 2) * scale), int(((400 + 900) / 2) * scale))
    outs = events.on_preview_click(_Evt(display_click), 1)
    ok &= _check(
        "foto 2560x1440: clic en la vista previa añade la cara",
        len(roop.globals.TARGET_FACES) == 1 and len(ui.globals.ui_target_thumbs) == 1,
        f"clic mostrado={display_click} registradas={len(roop.globals.TARGET_FACES)}",
    )
    ok &= _check("la vista previa devuelta queda a lado largo <=1280", max(outs[4].shape[:2]) <= 1280, str(outs[4].shape))

    # 2) Foto pequeña: sin reducción, coordenadas originales.
    _setup((800, 1100, 3), (400, 250, 600, 450))
    outs = events.on_preview_click(_Evt((500, 350)), 1)
    ok &= _check(
        "foto 1100x800: clic en coordenadas originales sigue añadiendo",
        len(roop.globals.TARGET_FACES) == 1,
        f"registradas={len(roop.globals.TARGET_FACES)}",
    )

    # 3) Clic lejos de la cara (foto grande): no añade nada.
    frame, _ = _setup((1440, 2560, 3), (900, 400, 1400, 900))
    scale = events._preview_scale(frame)
    far_click = (int(200 * scale), int(1200 * scale))
    events.on_preview_click(_Evt(far_click), 1)
    ok &= _check(
        "clic lejos de la cara no añade nada",
        len(roop.globals.TARGET_FACES) == 0,
        f"registradas={len(roop.globals.TARGET_FACES)}",
    )

    print("RESULTADO:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
