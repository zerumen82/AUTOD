"""Intersecciones residual∩zona-proxy sobre entregas reales (15/12).

El verificador mide residual = mascara_objetivo ∩ zona (zona = mascara del
objetivo ANTES). Sin la foto original guardada, la zona se aproxima con la
mascara de la parte corporal ya desnuda («legs», «bare feet»): si la
interseccion «pants»∩«legs» cae sobre piel en la entrega sin pantalones y la
mascara «skirt» sobre una falda presente no, el cociente piel-dentro-del-
residual∩zona distingue ambos casos. Solo lectura + CLIPSeg CPU.
"""

import numpy as np
from PIL import Image

from roop.img_editor.clipseg_masker import CLIPSegMasker
from roop.img_editor.img_editor_manager import _skin_pixels


def mask_of(masker, image, prompt):
    mask = masker.generate_mask(image, prompt)
    if mask is None:
        return None
    return np.asarray(mask.convert("L")) > 127


def main() -> int:
    masker = CLIPSegMasker()
    masker.device = "cpu"
    ok, msg = masker.initialize()
    if not ok:
        print(f"CLIPSeg no disponible: {msg}")
        return 1

    bare = Image.open("img_editor/edit_1797324327.png").convert("RGB")
    skin = _skin_pixels(np.asarray(bare))
    masks = {p: mask_of(masker, bare, p) for p in
             ("pants", "legs", "shoes", "bare feet", "shoes and pants")}
    print("entrega sin zapatos ni pantalones (edit_1797324327):")
    for a, b in (("pants", "legs"), ("shoes", "bare feet"),
                 ("shoes and pants", "legs"), ("shoes and pants", "bare feet")):
        inter = masks[a] & masks[b]
        if inter is None or not inter.any():
            print(f"  {a} ∩ {b}: sin interseccion")
            continue
        print(f"  {a} ∩ {b}: px={int(inter.sum())} "
              f"piel={float(skin[inter].mean()):.1%}")

    present = Image.open("img_editor/edit_1797028222.png").convert("RGB")
    skin_p = _skin_pixels(np.asarray(present))
    skirt = mask_of(masker, present, "skirt")
    if skirt is not None and skirt.any():
        print(f"control falda PRESENTE (edit_1797028222): "
              f"px={int(skirt.sum())} piel_dentro={float(skin_p[skirt].mean()):.1%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
