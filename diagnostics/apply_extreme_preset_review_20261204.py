"""Apply the complete «Restauración extrema» preset to real photos.

Produces before/after PNGs and 1:1 crops so the result can be inspected
visually. Metrics are supporting evidence only.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from PIL import Image, ImageOps  # noqa: E402

from ui.tabs.enhance.logic import (  # noqa: E402
    load_enhance_config,
    measure_extreme_artifacts,
    process_single_image,
    recommend_preset,
)
from ui.tabs.enhance.presets import load_presets  # noqa: E402

PHOTO_DIR = Path(r"D:\PROJECTS\uee\tlk\IA\CARETU")
PHOTOS = [
    PHOTO_DIR / "grok_image_1771263061991.jpg",  # severe real stripes
    PHOTO_DIR / "grok_image_1770056838848.jpg",  # real control, no stripes
]
OUT_DIR = ROOT / "diagnostics" / "enhance_review_20261204_v1495_edge12"
CROP_BOX = (80, 80, 1180, 1180)


def main():
    cfg = load_enhance_config()
    reco = cfg["preset_recommendation"]
    extreme = load_presets()[reco["extreme_preset"]]
    settings = dict(extreme["sliders"])
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report = {"preset": extreme["name"], "sliders": settings, "photos": []}
    for photo in PHOTOS:
        if not photo.is_file():
            raise SystemExit(f"missing photo: {photo}")
        before = ImageOps.exif_transpose(Image.open(photo)).convert("RGB")
        before_metrics, _ = measure_extreme_artifacts(before)
        rec = recommend_preset(before)
        print(f"[EXTREME] {photo.name} {before.size} reco={rec['preset']}", flush=True)
        after, notes, metrics = process_single_image(photo, settings)
        after_metrics, _ = measure_extreme_artifacts(after)
        stem = photo.stem
        after.save(OUT_DIR / f"{stem}_extreme.png")
        before.save(OUT_DIR / f"{stem}_before.png")

        # Contact sheet at readable size: original | result.
        width = 900
        ratio = width / before.width
        size = (width, int(round(before.height * ratio)))
        left = before.resize(size, Image.LANCZOS)
        right = after.resize(size, Image.LANCZOS)
        sheet = Image.new("RGB", (width * 2 + 8, size[1]), (24, 24, 24))
        sheet.paste(left, (0, 0))
        sheet.paste(right, (width + 8, 0))
        sheet.save(OUT_DIR / f"{stem}_compare.png")

        # Pixel-level crop of a striped area, before and after side by side.
        box = CROP_BOX
        bc = before.crop(box)
        ac = after.crop(box)
        crop = Image.new("RGB", (bc.width * 2 + 8, bc.height), (24, 24, 24))
        crop.paste(bc, (0, 0))
        crop.paste(ac, (bc.width + 8, 0))
        crop.save(OUT_DIR / f"{stem}_crop_compare.png")

        entry = {
            "file": str(photo),
            "recommendation": rec,
            "notes": notes,
            "before": before_metrics,
            "after": after_metrics,
            "sharpness_before": metrics.get("sharpness_before"),
            "sharpness_after": metrics.get("sharpness_after"),
            "noise_before": metrics.get("noise_before"),
            "noise_after": metrics.get("noise_after"),
            "elapsed": metrics.get("elapsed"),
        }
        report["photos"].append(entry)
        print(f"[EXTREME] stripes {before_metrics['stripes']:.3f} -> "
              f"{after_metrics['stripes']:.3f}; poster "
              f"{before_metrics['posterization']:.3f} -> "
              f"{after_metrics['posterization']:.3f}; {notes}", flush=True)

    (OUT_DIR / "report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[EXTREME] review: {OUT_DIR}", flush=True)


if __name__ == "__main__":
    main()
