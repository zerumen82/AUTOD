"""Real and synthetic checks for the severe artifact preset."""

from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ui.tabs.enhance.logic import (  # noqa: E402
    apply_deband_cv2,
    measure_extreme_artifacts,
    load_enhance_config,
    recommend_preset,
)
from ui.tabs.enhance.presets import load_presets, icon_for_preset  # noqa: E402
from ui.tabs.enhance.events import _merge_settings  # noqa: E402


def main() -> None:
    cfg = load_enhance_config()
    reco = cfg["preset_recommendation"]
    presets = load_presets()
    extreme = presets[reco["extreme_preset"]]
    assert len(presets) == len(cfg["preset_order"])
    assert icon_for_preset(extreme).is_file()
    assert extreme["sliders"]["deband_strength"] >= cfg["extreme_repair"]["activation_deband_strength"]
    mild = dict(presets["Retrato"]["sliders"], accumulated_presets=["Retrato"])
    severe = dict(extreme["sliders"], accumulated_presets=[reco["extreme_preset"]])
    for base, add in ((mild, severe), (severe, mild)):
        stacked = _merge_settings(base, add)
        assert stacked["deband_strength"] >= cfg["extreme_repair"]["activation_deband_strength"]
        assert reco["extreme_preset"] in stacked["accumulated_presets"]

    height, width = 256, 384
    ramp = np.tile(np.linspace(45, 180, width, dtype=np.float32), (height, 1))
    clean = np.stack((ramp, ramp, ramp), axis=-1).astype(np.uint8)
    poster = clean // 16 * 16
    stripe = np.clip(clean.astype(np.float32) + ((np.arange(width) // 8) % 2 * 12 - 6)[None, :, None], 0, 255).astype(np.uint8)
    clean_metrics, _ = measure_extreme_artifacts(Image.fromarray(clean))
    poster_before, _ = measure_extreme_artifacts(Image.fromarray(poster))
    stripe_before, _ = measure_extreme_artifacts(Image.fromarray(stripe))
    poster_after, _ = measure_extreme_artifacts(apply_deband_cv2(Image.fromarray(poster), 90, 42))
    stripe_after, _ = measure_extreme_artifacts(apply_deband_cv2(Image.fromarray(stripe), 90, 42))
    assert clean_metrics["posterization"] < reco["extreme_posterization_min"]
    assert clean_metrics["stripes"] < reco["extreme_stripes_min"]
    assert poster_before["posterization"] >= reco["extreme_posterization_min"]
    assert stripe_before["stripes"] >= reco["extreme_stripes_min"]
    assert poster_after["posterization"] < poster_before["posterization"]
    assert stripe_after["stripes"] < stripe_before["stripes"]
    # A real vertical edge inside a striped image must not gain a halo.
    edge_errors = []
    for contrast in (30, 40, 93):
        door = np.full((height, width), 128, dtype=np.uint8)
        door[:, :100] = 128 - contrast
        striped_door = np.clip(
            door.astype(np.int16) + ((np.arange(width) // 8) % 2 * 12 - 6)[None, :],
            0, 255,
        ).astype(np.uint8)
        door_rgb = np.stack((striped_door,) * 3, axis=-1)
        door_after = np.asarray(apply_deband_cv2(Image.fromarray(door_rgb), 90, 42))
        edge = np.s_[:, 85:115]
        before_error = float(np.abs(striped_door[edge].astype(np.float32) - door[edge]).mean())
        after_error = float(np.abs(door_after[edge][..., 0].astype(np.float32) - door[edge]).mean())
        assert after_error <= before_error, f"halo junto a borde de contraste {contrast}: {before_error:.2f} -> {after_error:.2f}"
        edge_errors.append(f"{contrast}:{before_error:.2f}->{after_error:.2f}")
    assert recommend_preset(Image.fromarray(poster))["preset"] == reco["extreme_preset"]
    assert recommend_preset(Image.fromarray(stripe))["preset"] == reco["extreme_preset"]
    assert recommend_preset(Image.fromarray(clean))["preset"] != reco["extreme_preset"]

    photo_dir = Path(r"D:\PROJECTS\uee\tlk\IA\CARETU")
    stripe_photo = photo_dir / "grok_image_1771263061991.jpg"
    plain_photo = photo_dir / "grok_image_1770056838848.jpg"
    if stripe_photo.is_file() and plain_photo.is_file():
        with Image.open(stripe_photo) as raw:
            image = ImageOps.exif_transpose(raw).convert("RGB")
        real_before, bias_before = measure_extreme_artifacts(image)
        processed = apply_deband_cv2(image, extreme["sliders"]["deband_strength"], 42)
        real_after, bias_after = measure_extreme_artifacts(processed)
        # v5.1584: el sesgo por columna residual (p75) debe bajar tras la
        # corrección; con una sola pasada quedaba en 6,07 (>5,29 inicial
        # por la interpolación del medidor) y la segunda lo deja en 3,53.
        assert float(np.percentile(np.abs(bias_after), 75)) < float(
            np.percentile(np.abs(bias_before), 75)), (
            float(np.percentile(np.abs(bias_before), 75)),
            float(np.percentile(np.abs(bias_after), 75)))
        with Image.open(plain_photo) as raw:
            plain, _ = measure_extreme_artifacts(ImageOps.exif_transpose(raw))
        assert real_before["stripes"] >= reco["extreme_stripes_min"]
        assert real_after["stripes"] < real_before["stripes"]
        assert plain["stripes"] < reco["extreme_stripes_min"]
        # v5.1589: «Sin bandas» debe quitar bandas de verdad (su deband
        # 65 activa la supresión con activation=60; antes, con 80, la
        # foto real solo bajaba 0,898->0,638). La limpia no se toca.
        sin_bandas = load_presets()["Sin bandas"]["sliders"]
        bands_after = apply_deband_cv2(
            image, sin_bandas["deband_strength"], 42)
        bands_metrics, _ = measure_extreme_artifacts(bands_after)
        assert bands_metrics["stripes"] < reco["extreme_stripes_min"], bands_metrics
        with Image.open(plain_photo) as raw:
            plain_img = ImageOps.exif_transpose(raw).convert("RGB")
        plain_after = apply_deband_cv2(
            plain_img, sin_bandas["deband_strength"], 42)
        plain_after_metrics, _ = measure_extreme_artifacts(plain_after)
        assert plain_after_metrics["stripes"] < reco["extreme_stripes_min"], plain_after_metrics
        assert recommend_preset(image)["preset"] == reco["extreme_preset"]
        with Image.open(plain_photo) as raw:
            assert recommend_preset(ImageOps.exif_transpose(raw))["preset"] != reco["extreme_preset"]
        print(f"REAL stripe {real_before['stripes']:.3f} -> {real_after['stripes']:.3f}; plain {plain['stripes']:.3f}")
    print(f"PASS: {len(presets)} presets; poster {poster_before['posterization']:.3f}->{poster_after['posterization']:.3f}; stripes {stripe_before['stripes']:.3f}->{stripe_after['stripes']:.3f}; edge errors {', '.join(edge_errors)}")


if __name__ == "__main__":
    main()
