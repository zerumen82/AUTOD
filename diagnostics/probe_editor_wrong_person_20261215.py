"""Guarda de persona equivocada en el objetivo local (v5.1578) + ejes «actual».

Sintético: un componente sobre otra persona se descarta; uno sobre la sujeto
y uno fuera de toda persona (bajo la silueta) se conservan. Real (CLIPSeg
CPU, foto edit_1797337429): «sleeves» mide 100 % sobre el hombre / 0 % sobre
la mujer; la guarda debe descartarlo entero. Al final se imprimen los ejes
que mide el analizador para «que la foto parezca actual» y para el prompt
compuesto que se omitio entero el 2026-12-15 13:21 (solo informativo).
"""

import numpy as np
from PIL import Image

from roop.img_editor.clipseg_masker import CLIPSegMasker
from roop.img_editor.img_editor_manager import ImgEditorManager
from roop.img_editor.nlp.semantic_analyzer import LightLocalIntentAnalyzer
from roop.img_editor.selected_region_edit import (
    _drop_wrong_person_components,
    _wrong_person_fraction,
)

SETTINGS = {"wrong_person_component_fraction": 0.5}


def rect(x1, y1, x2, y2, fill):
    arr = np.zeros((100, 100), np.uint8)
    arr[y1:y2, x1:x2] = fill
    return arr


class StubMasker:
    def __init__(self, person_arr):
        self.person = Image.fromarray(person_arr, "L")

    def generate_mask(self, image, prompt, threshold=0.4):
        return self.person if prompt == "person" else None


class StubManager:
    def __init__(self, masker):
        self.masker = masker

    def _get_clipseg_masker(self):
        return self.masker


def main() -> int:
    failures = []

    def check(name, got, want):
        ok = got == want
        print(f"{'PASS' if ok else 'FAIL'} {name}: got={got!r} want={want!r}")
        if not ok:
            failures.append(name)

    # --- Sintetico ---
    subject = rect(0, 0, 30, 100, 1).astype(bool)
    person = rect(0, 0, 70, 100, 255)
    zone = (
        rect(40, 10, 60, 30, 1)      # otra persona: 400 px a descartar
        | rect(10, 80, 30, 100, 1)   # sobre la sujeto: conservar
        | rect(80, 80, 100, 100, 1)  # fuera de toda persona: conservar
    ).astype(bool)
    image = Image.fromarray(np.zeros((100, 100, 3), np.uint8), "RGB")
    mgr = StubManager(StubMasker(person))
    kept, dropped = _drop_wrong_person_components(
        mgr, image, zone, subject, SETTINGS)
    check("sintetico descartados", dropped, 400)
    check("sintetico conservados", int(kept.sum()), 800)

    try:
        _wrong_person_fraction({"wrong_person_component_fraction": 1.5})
        check("politica invalida", "sin error", "ValueError")
    except ValueError:
        check("politica invalida", "ValueError", "ValueError")

    # --- Real: la zona «sleeves» era del hombre ---
    photo = Image.open("img_editor/edit_1797337429.png").convert("RGB")
    masker = CLIPSegMasker()
    masker.device = "cpu"
    ok, msg = masker.initialize()
    if not ok:
        print(f"CLIPSeg no disponible: {msg}")
        return 1
    real_mgr = StubManager(masker)

    def mask_of(prompt):
        return np.asarray(
            masker.generate_mask(photo, prompt).convert("L")) > 127

    woman = mask_of("the woman")
    sleeves = mask_of("sleeves")
    kept_s, dropped_s = _drop_wrong_person_components(
        real_mgr, photo, sleeves, woman, SETTINGS)
    print(f"real sleeves: px={int(sleeves.sum())} descartados={dropped_s} "
          f"conservados={int(kept_s.sum())}")
    check("real sleeves todo descartado", int(kept_s.sum()), 0)

    both = mask_of("shoes and stockings")
    kept_b, dropped_b = _drop_wrong_person_components(
        real_mgr, photo, both, woman, SETTINGS)
    print(f"real shoes and stockings: px={int(both.sum())} "
          f"descartados={dropped_b} conservados={int(kept_b.sum())}")
    check("real combinado descarta algo ajeno", dropped_b > 0, True)

    # --- Informativo: ejes de «que la foto parezca actual» y del compuesto ---
    analyzer = LightLocalIntentAnalyzer()
    for text in (
        "haz que la foto parezca actual",
        "make the photo look current",
        "haz que la foto parezca actual con ropa moderna y peinado actual",
        "la mujer debe ser mas delgada y debe llevar un top sin manga",
        "the woman should be thinner and wear a sleeveless top",
    ):
        axes = {k: round(v, 2) for k, v in analyzer.get_axis_scores(text).items() if v > 0}
        print(f"ejes {text!r}: bias={analyzer.get_structural_bias(text)} "
              f"split={ImgEditorManager._split_compound_instruction(text)} {axes}")

    print(f"\nFallos: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
