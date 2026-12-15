"""Zoom 3x del tobillo en las dos entregas y en la foto (inspeccion)."""
from pathlib import Path

from PIL import Image

OLD = Path("diagnostics/out/editor_zone_fix_20261214/verified_final/latest.png")
NEW = Path("logs/editor_zone_fix_20261214/v51566/latest.png")
SRC = Path("logs/editor_zone_fix_20261214/v51566/latest_source.png")
OUT = Path("logs/editor_zone_fix_20261214/v51566/zoom_ankles_3x.png")

BOX = (330, 830, 530, 1000)


def main():
    ims = [Image.open(p).convert("RGB").crop(BOX) for p in (SRC, OLD, NEW)]
    w, h = ims[0].size
    scale = 3
    sheet = Image.new("RGB", (w * scale * 3 + 20, h * scale), (0, 0, 0))
    for i, im in enumerate(ims):
        sheet.paste(im.resize((w * scale, h * scale), Image.Resampling.LANCZOS),
                    (i * (w * scale + 10), 0))
    sheet.save(OUT)
    print("hoja:", OUT, sheet.size)


if __name__ == "__main__":
    main()
