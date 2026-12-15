"""Superpone el borde de la mascara entregada al zoom del tobillo (3x).

Objetivo: decidir si la banda clara del tobillo esta EN el borde de la zona
(seria nuestra costura) o dentro de la zona (seria del motor).
"""
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

NEW = Path("logs/editor_zone_fix_20261214/v51566/latest.png")
MASK = Path("logs/editor_zone_fix_20261214/v51566/latest_mask.png")
OUT = Path("logs/editor_zone_fix_20261214/v51566/zoom_ankles_mask.png")
BOX = (330, 830, 530, 1000)


def main():
    img = np.asarray(Image.open(NEW).convert("RGB")).copy()
    mask = np.asarray(Image.open(MASK).convert("L"))
    binary = (mask > 127).astype(np.uint8)
    contours, _ = cv2.findContours(binary, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(img, contours, -1, (0, 255, 0), 1)
    crop = Image.fromarray(img).crop(BOX)
    w, h = crop.size
    sheet = crop.resize((w * 3, h * 3), Image.Resampling.NEAREST)
    sheet.save(OUT)
    print("hoja:", OUT, sheet.size)


if __name__ == "__main__":
    main()
