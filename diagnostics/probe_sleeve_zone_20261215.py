"""¿Dónde mide CLIPSeg «sleeves» en la foto del top sin mangas (15/12 13:21)?

El log de la edición «top sin mangas» dio solape objetivo/persona 0,00 y
reconstrucción neutra: la zona «sleeves» (6835 px) no caía sobre la mujer.
Esta foto tiene dos personas con mangas (ella: top leopardo de manga larga;
él: camisa azul claro de manga larga). Se mide la máscara «sleeves» y su
solape con «the woman» / «the man» para saber de quién son las mangas
medidas. Solo lectura + CLIPSeg CPU.
"""

import numpy as np
from PIL import Image

from roop.img_editor.clipseg_masker import CLIPSegMasker


def arr(mask):
    return np.asarray(mask.convert("L")) > 127


def bbox(mask):
    ys, xs = np.nonzero(mask)
    return (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())) if len(xs) else None


def main() -> int:
    image = Image.open("img_editor/edit_1797337429.png").convert("RGB")
    print("foto:", image.size)
    masker = CLIPSegMasker()
    masker.device = "cpu"
    ok, msg = masker.initialize()
    if not ok:
        print("CLIPSeg no disponible:", msg)
        return 1

    sleeves = arr(masker.generate_mask(image, "sleeves"))
    woman = arr(masker.generate_mask(image, "the woman"))
    man = arr(masker.generate_mask(image, "the man"))
    print(f"sleeves: px={int(sleeves.sum())} bbox={bbox(sleeves)}")
    print(f"the woman: px={int(woman.sum())} bbox={bbox(woman)}")
    print(f"the man: px={int(man.sum())} bbox={bbox(man)}")
    if sleeves.any():
        print(f"solape sleeves∩woman = {float((sleeves & woman).sum()) / sleeves.sum():.2f}")
        print(f"solape sleeves∩man   = {float((sleeves & man).sum()) / sleeves.sum():.2f}")

    both = arr(masker.generate_mask(image, "shoes and stockings"))
    if both.any():
        print(f"shoes and stockings: px={int(both.sum())} bbox={bbox(both)}")
        print(f"  ∩woman={float((both & woman).sum()) / both.sum():.2f} "
              f"∩man={float((both & man).sum()) / both.sum():.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
