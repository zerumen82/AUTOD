"""Contrato de la reconciliación por piel del residual (v5.1576).

Sintético, sin GPU ni modelos reales: un segmentador falso devuelve la
máscara del rectángulo de la prenda en ambas fotos. Casos:

1. Prenda retirada (rectángulo oscuro -> piel, misma máscara): acepta.
2. Prenda presente (rectángulo oscuro intacto): no acepta.
3. Sin mejora de piel (la prenda ya medía como piel antes): no acepta.
4. Máscara residual vacía después: sin evidencia, no acepta.
5. `_measured_residual` conserva su medida con el refactor a `_target_mask_bool`.
6. Política inválida en config: ValueError, no silencio.
7. La config real carga los umbrales nuevos.

Medidas reales que fijan los umbrales (15/12, CLIPSeg CPU):
diagnostics/probe_residual_skin_share_20261215.py (shoes descalzo 68-78 % de
piel de producción) y probe_residual_intersection_20261215.py (75,1 % en
«shoes»∩«bare feet»; control prenda presente «skirt» 6,4 %).
"""

import numpy as np
from PIL import Image

from roop.img_editor.selected_region_edit import (
    _measured_residual,
    _residual_skin_accepts,
    _residual_skin_policy,
)

SETTINGS = {
    "residual_skin_accept_fraction": 0.55,
    "residual_skin_improvement_fraction": 0.25,
}
SKIN = (200, 150, 120)
DARK = (30, 30, 30)
BEIGE = (205, 155, 125)


def photo(rect_color):
    arr = np.tile(np.array(SKIN, np.uint8), (100, 100, 1))
    arr[40:60, 40:60] = rect_color
    return Image.fromarray(arr, "RGB")


def rect_mask(fill=255):
    arr = np.zeros((100, 100), np.uint8)
    arr[40:60, 40:60] = fill
    return Image.fromarray(arr, "L")


class StubMasker:
    def __init__(self, masks):
        self.masks = masks

    def generate_mask(self, image, prompt, threshold=0.4):
        return self.masks.get(id(image))


class StubManager:
    def __init__(self, masks):
        self.masker = StubMasker(masks)

    def _get_clipseg_masker(self):
        return self.masker


def main() -> int:
    failures = []

    def check(name, got, want):
        ok = got == want
        print(f"{'PASS' if ok else 'FAIL'} {name}: got={got!r} want={want!r}")
        if not ok:
            failures.append(name)

    zone = np.zeros((100, 100), bool)
    zone[40:60, 40:60] = True

    # 1. Retirada: oscura antes, piel después, la máscara sigue disparando.
    before, after = photo(DARK), photo(SKIN)
    mgr = StubManager({id(before): rect_mask(), id(after): rect_mask()})
    accepted, after_share, before_share = _residual_skin_accepts(
        mgr, before, after, zone, "garment", SETTINGS)
    check("retirada acepta", accepted, True)
    check("retirada piel después", round(after_share, 3), 1.0)
    check("retirada piel antes", round(before_share, 3), 0.0)

    # 2. Presente: el rectángulo oscuro sigue ahí.
    before2, after2 = photo(DARK), photo((35, 35, 35))
    mgr2 = StubManager({id(before2): rect_mask(), id(after2): rect_mask()})
    accepted2, after_share2, _ = _residual_skin_accepts(
        mgr2, before2, after2, zone, "garment", SETTINGS)
    check("presente no acepta", accepted2, False)
    check("presente piel después", round(after_share2, 3), 0.0)

    # 3. Sin mejora: la prenda ya era color piel antes del cambio.
    before3, after3 = photo(BEIGE), photo(SKIN)
    mgr3 = StubManager({id(before3): rect_mask(), id(after3): rect_mask()})
    accepted3, _, _ = _residual_skin_accepts(
        mgr3, before3, after3, zone, "garment", SETTINGS)
    check("sin mejora no acepta", accepted3, False)

    # 4. Sin máscara residual después.
    before4, after4 = photo(DARK), photo(SKIN)
    empty = Image.fromarray(np.zeros((100, 100), np.uint8), "L")
    mgr4 = StubManager({id(before4): rect_mask(), id(after4): empty})
    accepted4, share4, _ = _residual_skin_accepts(
        mgr4, before4, after4, zone, "garment", SETTINGS)
    check("residual vacío no acepta", (accepted4, share4), (False, None))

    # 5. La medida del residual no cambia con el refactor.
    check("residual en zona",
          _measured_residual(mgr, after, zone, "garment"), 400)
    check("residual fuera de zona",
          _measured_residual(mgr, after, np.zeros((100, 100), bool), "garment"), 0)
    check("residual sin máscara", _measured_residual(mgr4, after4, zone, "garment"), 0)

    # 6. Config inválida: error, no silencio.
    try:
        _residual_skin_policy({"residual_skin_accept_fraction": 1.5})
        check("política inválida", "sin error", "ValueError")
    except ValueError:
        check("política inválida", "ValueError", "ValueError")

    # 7. La config real del proyecto carga los umbrales.
    check("config real", _residual_skin_policy(), (0.55, 0.25))

    print(f"\n{7 - len([f for f in failures])}/7 grupos sin fallo"
          f" ({len(failures)} fallos: {failures})")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
