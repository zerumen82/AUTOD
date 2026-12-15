"Contact sheets: one row per category (source | Auto/LongCat | Qwen21)."""
from pathlib import Path

from PIL import Image, ImageDraw

BASE = Path(__file__).parent
CATS = ["pose", "clothing", "body", "features", "background", "camera", "add", "remove", "people"]
CELL, LABEL_H = 512, 28


def sheet(cats, out):
    rows = len(cats)
    img = Image.new("RGB", (CELL * 3, (CELL + LABEL_H) * rows), (30, 30, 30))
    d = ImageDraw.Draw(img)
    heads = ["SOURCE", "AUTO (LongCat)", "QWEN 2.1"]
    for r, cat in enumerate(cats):
        y = r * (CELL + LABEL_H)
        for c, name in enumerate(["source.png", f"{cat}__auto.png", f"{cat}__qwen.png"]):
            p = BASE / name
            cell = Image.open(p).convert("RGB").resize((CELL, CELL)) if p.exists() else Image.new("RGB", (CELL, CELL), (80, 0, 0))
            img.paste(cell, (c * CELL, y + LABEL_H))
            d.text((c * CELL + 8, y + 6), f"{cat} | {heads[c]}", fill=(255, 255, 120))
    img.save(BASE / out)
    print(out, img.size)


sheet(CATS[0:3], "sheet1_pose_clothing_body.png")
sheet(CATS[3:6], "sheet2_features_background_camera.png")
sheet(CATS[6:9], "sheet3_add_remove_people.png")
print("done")
