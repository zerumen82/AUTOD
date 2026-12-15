"""Perfil de L a traves del borde de la mascara entregada (halo o escalon).

Para cada pixel del contorno interior de la mascara entregada se mide la
media de L a varias distancias a ambos lados del borde. Un maximo local
JUSTO en el borde (mas claro que ambos lados) indica halo del pegado
(Poisson/dilatacion), no diferencia de tono entre superficies.
"""
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

NEW = Path("logs/editor_zone_fix_20261214/v51566/latest.png")
OLD = Path("diagnostics/out/editor_zone_fix_20261214/verified_final/latest.png")
MASK = Path("logs/editor_zone_fix_20261214/v51566/latest_mask.png")
DISTANCES = [-20, -16, -12, -8, -5, -3, -2, -1, 0, 1, 2, 3, 5, 8, 12, 16, 20]


def profile(img_path):
    img = np.asarray(Image.open(img_path).convert("RGB"))
    mask = np.asarray(Image.open(MASK).convert("L"))
    binary = (mask > 127).astype(np.uint8)
    if binary.shape != img.shape[:2]:
        return None
    lab = cv2.cvtColor(img, cv2.COLOR_RGB2LAB).astype(float)
    # Distancia con signo al borde: positiva dentro, negativa fuera.
    d_in = cv2.distanceTransform(binary, cv2.DIST_L2, 5)
    d_out = cv2.distanceTransform(1 - binary, cv2.DIST_L2, 5)
    signed = d_in - d_out
    band = np.abs(signed) <= 21.0
    ring = (signed >= 8.0) & (signed <= 10.0)  # referencia, 8-10 px dentro
    ref = float(np.median(lab[:, :, 0][ring])) if ring.any() else float("nan")
    out = {}
    for d in DISTANCES:
        sel = band & (np.abs(signed - d) <= 0.5)
        if sel.sum() < 20:
            out[d] = float("nan")
            continue
        out[d] = float(np.median(lab[:, :, 0][sel]) - ref)
    return ref, out


def main():
    for name, path in (("v5.1565", OLD), ("v5.1566", NEW)):
        res = profile(path)
        if res is None:
            print(name, "mascara de otro tamano")
            continue
        ref, prof = res
        txt = " ".join(f"{d:+d}:{prof[d]:+.1f}" for d in DISTANCES)
        print(f"{name} L referencia (8-9 px dentro)={ref:.1f} | ΔL respecto a ella: {txt}")


if __name__ == "__main__":
    main()
