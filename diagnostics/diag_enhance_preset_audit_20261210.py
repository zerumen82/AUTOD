# -*- coding: utf-8 -*-
"""Preset values audit: recommended vs extreme on real photos (metrics only)."""
import sys
from pathlib import Path

sys.path.insert(0, r"D:\PROJECTS\AUTOAUTO")

from PIL import Image, ImageOps  # noqa: E402

from ui.tabs.enhance.logic import (  # noqa: E402
    autopilot_propose,
    load_enhance_config,
    measure_extreme_artifacts,
    measure_noise_laplacian,
    measure_sharpness_laplacian,
    process_single_image,
    recommend_preset,
)
from ui.tabs.enhance.presets import load_presets  # noqa: E402

ROOT = Path(r"D:\PROJECTS\AUTOAUTO")
CANDIDATES = [
    Path(r"D:\PROJECTS\uee\FACES\MARETA\P1010496.JPG"),
    Path(r"D:\PROJECTS\uee\tlk\IA\CARETU\grok_image_1771263061991.jpg"),
    ROOT / "img_editor" / "edit_1796854105.png",
    ROOT / "testdata" / "test_face.webp",
    ROOT / "venv" / "Lib" / "site-packages" / "matplotlib" / "mpl-data" / "sample_data" / "grace_hopper.jpg",
    ROOT / "venv" / "Lib" / "site-packages" / "skimage" / "data" / "astronaut.png",
]
TMP = Path(r"C:\Users\INdaHouse\AppData\Local\Temp\opencode\preset_audit")
TMP.mkdir(parents=True, exist_ok=True)
MAX_SIDE = 1024


def metrics_of(img):
    art, _ = measure_extreme_artifacts(img)
    return {
        "poster": float(art.get("posterization", 0.0)),
        "stripes": float(art.get("stripes", 0.0)),
        "noise": float(measure_noise_laplacian(img)),
        "sharp": float(measure_sharpness_laplacian(img)),
    }


def fmt(m):
    return (f"poster={m['poster']:.3f} stripes={m['stripes']:.3f} "
            f"noise={m['noise']:.1f} sharp={m['sharp']:.1f}")


def main():
    catalog = load_presets()
    cfg = load_enhance_config()
    rec_cfg = cfg["preset_recommendation"]
    extreme = catalog[rec_cfg["extreme_preset"]]
    rec_grain = float(cfg["autopilot"]["recommended_grain_strength"])
    paths = [p for p in CANDIDATES if p.exists()]
    print(f"images: {len(paths)}")
    for path in paths:
        with Image.open(path) as _img:
            img = ImageOps.exif_transpose(_img).convert("RGB")
        img.thumbnail((MAX_SIDE, MAX_SIDE))
        tmp = TMP / f"{path.stem}.png"
        img.save(tmp)
        proposal = autopilot_propose(img)
        rec = recommend_preset(img, catalog)
        base = metrics_of(img)
        print(f"\n== {path.name} size={img.size} faces={proposal['metrics']['faces']} "
              f"noise={proposal['metrics']['noise']:.3f} sharp={proposal['metrics']['sharpness']:.1f}")
        print(f"  BEFORE      {fmt(base)}")
        print(f"  RECOMMEND   preset={rec['preset']!r} "
              f"dn={rec['settings']['denoise_strength']:g} db={rec['settings']['deband_strength']:g} "
              f"sh={rec['settings']['sharpen_strength']:g} rf={rec['settings']['recover_faces_strength']:g} "
              f"up={rec['settings']['upscale_factor']:g} gr={rec['settings']['grain_strength']:g}")
        print(f"  EXTREME-TRIGGER post>={rec_cfg['extreme_posterization_min']} "
              f"stripes>={rec_cfg['extreme_stripes_min']} -> "
              f"{base['poster'] >= rec_cfg['extreme_posterization_min'] or base['stripes'] >= rec_cfg['extreme_stripes_min']}")
        extreme_settings = dict(
            extreme["sliders"],
            grain_strength=rec_grain,
            upscale_factor=int(proposal["upscale_factor"]),
        )
        rec_out, rec_notes, _ = process_single_image(tmp, dict(rec["settings"]))
        ext_out, ext_notes, _ = process_single_image(tmp, extreme_settings)
        print(f"  AFTER-REC   {fmt(metrics_of(rec_out))}  notes={rec_notes}")
        print(f"  AFTER-EXT   {fmt(metrics_of(ext_out))}  notes={ext_notes}")


if __name__ == "__main__":
    main()
