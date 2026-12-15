"""Mide qué llama CLIPSeg «shoes» y «pants» en las entregas del 15/12 09:37-09:45.

Motivo (log ui_start_20261215_093429.log): «LA MUJER DEBE IR SIN ZAPATOS»
terminó con `Verificación del objetivo: el objetivo «shoes» sigue medido en
la zona (251898 px, 69 %)` y un reintento de 50 s; «sin zapatos y sin
pantalones» repitió el patrón (88 % y 95 %). Antes de tocar el verificador hay
que saber si la máscara residual cae sobre la prenda real o sobre la piel que
la sustituyó.

Solo lee imágenes y CLIPSeg en CPU: no hay GPU, ComfyUI ni UI.
"""

import os
import sys

import numpy as np
import cv2
from PIL import Image

from roop.img_editor.clipseg_masker import CLIPSegMasker

OUT = os.path.join("diagnostics", "out")
PROMPTS = ("shoes", "shoe", "pants", "legs", "bare feet")


def skin_mask(rgb: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    return (h <= 25) & (s >= 40) & (s <= 200) & (v >= 60)


def main() -> int:
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        "img_editor", "edit_1797324327.png",
    )
    image = Image.open(path).convert("RGB")
    print(f"imagen: {path} {image.size}")
    rgb = np.asarray(image)
    skin = skin_mask(rgb)

    masker = CLIPSegMasker()
    masker.device = "cpu"
    ok, msg = masker.initialize()
    if not ok:
        print(f"CLIPSeg no disponible: {msg}")
        return 1

    os.makedirs(OUT, exist_ok=True)
    overlay = rgb.copy()
    colors = {"shoes": (255, 0, 0), "shoe": (255, 140, 0), "pants": (0, 120, 255),
              "legs": (0, 255, 120), "bare feet": (255, 0, 255)}
    for prompt in PROMPTS:
        mask = masker.generate_mask(image, prompt, threshold=0.4)
        if mask is None:
            print(f"{prompt:11} sin máscara")
            continue
        arr = np.asarray(mask) > 127
        cov = float(arr.mean())
        if not arr.any():
            print(f"{prompt:11} cobertura 0.0%")
            continue
        ys, xs = np.nonzero(arr)
        box = (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max()))
        inside = rgb[arr]
        print(
            f"{prompt:11} cobertura={cov:6.2%} bbox={box} "
            f"piel_dentro={float(skin[arr].mean()):6.1%} "
            f"rgb_medio={inside.mean(axis=0).round(0)}"
        )
        overlay[arr] = (
            overlay[arr].astype(np.float32) * 0.45
            + np.array(colors.get(prompt, (255, 255, 0)), np.float32) * 0.55
        ).astype(np.uint8)

    small = Image.fromarray(overlay).resize(
        (image.width // 2, image.height // 2), Image.Resampling.LANCZOS,
    )
    out_path = os.path.join(OUT, "shoe_pants_masks_" + os.path.basename(path))
    small.save(out_path)
    print(f"solape guardado: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
