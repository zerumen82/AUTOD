"""Diagnostico 2026-12-14 (v5.1566): escalon de tono en el tobillo.

Compara la entrega v5.1565 (residual aceptado +9,1 L) con la entrega
v5.1566 (bucle de tono hasta tone_converge_l) sobre la misma foto, misma
semilla: recorte de tobillos y perfil de L a traves del borde de la zona.
"""
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

OLD = Path("diagnostics/out/editor_zone_fix_20261214/verified_final/latest.png")
NEW = Path("logs/editor_zone_fix_20261214/v51566/latest.png")
SRC = Path("logs/editor_zone_fix_20261214/v51566/latest_source.png")
OUT = Path("logs/editor_zone_fix_20261214/v51566/zoom_ankles.png")


def l_of(img, box):
    arr = np.asarray(img.crop(box).convert("RGB"))
    lab = cv2.cvtColor(arr, cv2.COLOR_RGB2LAB).astype(float)
    return lab[:, :, 0]


def main():
    old = Image.open(OLD).convert("RGB")
    new = Image.open(NEW).convert("RGB")
    src = Image.open(SRC).convert("RGB")
    assert old.size == new.size, (old.size, new.size)
    box = (300, 810, 570, 1060)
    box = (max(0, box[0]), max(0, box[1]),
           min(new.size[0], box[2]), min(new.size[1], box[3]))
    w = box[2] - box[0]
    h = box[3] - box[1]
    sheet = Image.new("RGB", (w * 3 + 20, h), (0, 0, 0))
    sheet.paste(src.crop(box), (0, 0))
    sheet.paste(old.crop(box), (w + 10, 0))
    sheet.paste(new.crop(box), (w * 2 + 20, 0))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(OUT)
    print("hoja:", OUT, sheet.size)

    # Perfil de L en la columna central del tobillo, de arriba a abajo.
    x0, x1 = box[0] + w // 3, box[0] + 2 * w // 3
    for name, img in (("v5.1565", old), ("v5.1566", new)):
        light = l_of(img, box)
        col = light[:, x0 - box[0]:x1 - box[0]].mean(axis=1)
        # escalon maximo entre filas consecutivas dentro del recorte
        step = np.abs(np.diff(col))
        top = float(np.percentile(step, 95))
        print(f"{name}: L medio {col.mean():.1f} | escalon p95 {top:.2f} "
              f"| escalon max {float(step.max()):.2f} en y={int(box[1] + step.argmax())}")


if __name__ == "__main__":
    sys.exit(main())
