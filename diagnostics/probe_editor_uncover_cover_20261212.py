"""v5.1552 — la cubierta de un uncover de cuerpo/ropa sale de la medición.

Caso real que lo motiva (`logs/ui_start_20261212_012117.log`): con
`target_query=''` la vista cubierta no se construía y el motor repintaba la
ropa que veía (63 % y 62 % de residual en dos pasadas de 24). Estas
comprobaciones no dependen de nombres de prendas:

1. `_uncover_verification_flags` enciende el guard de ropa solo por la
   zona medida (label), y lo apaga cuando hay objetivo nombrado.
2. `_measured_clothing_cover_mask` devuelve la ropa medida DENTRO de la
   zona (intersección), nunca la zona entera; sin segmentador o sin
   intersección devuelve None (no se cubre).
3. `_uncover_cover_enabled` lee `edit.covered_surface_for_uncover` y
   respeta el interruptor.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from roop.img_editor import selected_region_edit as sre


class _FakeSegmenter:
    def __init__(self, mask: np.ndarray):
        self._mask = mask
        self.calls = 0

    def is_available(self) -> bool:
        return True

    def segment_clothing(self, image, threshold=0.45):
        self.calls += 1
        return Image.fromarray(self._mask.astype(np.uint8) * 255, "L"), {}


class _FakeManager:
    def __init__(self, segmenter):
        self._segmenter = segmenter

    def _get_clothing_segmenter(self):
        return self._segmenter


def _check(name, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {name}" + (f" — {detail}" if detail else ""))
    return bool(condition)


def main() -> int:
    results = []

    # 1. Flags medidos: el guard de ropa depende del label, no del texto.
    clothing, state = sre._uncover_verification_flags(
        "uncover", "zona de ropa medida", has_named_target=False)
    results.append(_check(
        "uncover de ropa sin objetivo activa el guard de ropa",
        clothing is True and state is False, f"clothing={clothing} state={state}"))

    clothing_named, _ = sre._uncover_verification_flags(
        "uncover", "zona de ropa medida", has_named_target=True)
    results.append(_check(
        "objetivo nombrado no activa el guard de ropa entera",
        clothing_named is False, f"clothing={clothing_named}"))

    clothing_other, state_other = sre._uncover_verification_flags(
        "uncover", "zona medida del estado (piel del sujeto)")
    results.append(_check(
        "estado medido no activa el guard de ropa",
        clothing_other is False and state_other is True))

    # 2. La máscara de cubierta es la intersección, no la zona entera.
    image = Image.new("RGB", (100, 100), (128, 128, 128))
    zone = np.zeros((100, 100), dtype=bool)
    zone[:, :50] = True                      # zona medida (mitad izquierda)
    clothing_px = np.zeros((100, 100), dtype=bool)
    clothing_px[:, 40:60] = True             # ropa real cruza el borde

    seg = _FakeSegmenter(clothing_px)
    mask = sre._measured_clothing_cover_mask(_FakeManager(seg), image, zone)
    expected = clothing_px & zone
    results.append(_check(
        "cubierta = ropa medida dentro de la zona",
        mask is not None and np.array_equal(mask, expected),
        f"px={0 if mask is None else int(mask.sum())} esperado={int(expected.sum())}"))

    # Sin intersección (ropa solo fuera de la zona) no se cubre.
    clothing_outside = np.zeros((100, 100), dtype=bool)
    clothing_outside[:, 70:] = True
    mask_none = sre._measured_clothing_cover_mask(
        _FakeManager(_FakeSegmenter(clothing_outside)), image, zone)
    results.append(_check(
        "sin ropa dentro de la zona no se cubre",
        mask_none is None))

    # Sin segmentador disponible no se cubre (comportamiento anterior).
    results.append(_check(
        "sin segmentador no se cubre",
        sre._measured_clothing_cover_mask(_FakeManager(None), image, zone) is None))

    # 3. Interruptor de configuración.
    results.append(_check(
        "interruptor por defecto encendido",
        sre._uncover_cover_enabled() is True))

    original_load = sre.selection.load_settings

    def _settings_with(value):
        def _load():
            return {"edit": {"covered_surface_for_uncover": value}}
        return _load

    try:
        sre.selection.load_settings = _settings_with(False)
        results.append(_check(
            "interruptor false revierte",
            sre._uncover_cover_enabled() is False))
        sre.selection.load_settings = _settings_with("off")
        results.append(_check(
            "interruptor 'off' revierte",
            sre._uncover_cover_enabled() is False))
        sre.selection.load_settings = _settings_with(True)
        results.append(_check(
            "interruptor true activa",
            sre._uncover_cover_enabled() is True))
    finally:
        sre.selection.load_settings = original_load

    passed = sum(1 for r in results if r)
    total = len(results)
    print(f"\n{passed}/{total} PASS")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
