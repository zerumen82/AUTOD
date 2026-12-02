"""CPU regression checks for preset recipes and fast/full preview dispatch.

Model execution is intercepted only in preview dispatch checks. The final
CPU check runs the real photo processing pipeline and compares its pixels.
"""

import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import gradio as gr
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ui.tabs.enhance import events, logic  # noqa: E402
from ui.tabs.enhance.presets import load_presets  # noqa: E402
from ui.tabs.enhance.ui import build_enhance_ui  # noqa: E402


def main():
    catalog = load_presets()
    defaults = events._neutral_settings()
    for name, preset in catalog.items():
        recipe = dict(preset["sliders"], accumulated_presets=[name])
        first = events._merge_settings(defaults, recipe)
        for key, value in preset["sliders"].items():
            assert first[key] == value, (name, key, first[key], value)

    first = events._merge_settings(defaults, dict(catalog["Retrato"]["sliders"], accumulated_presets=["Retrato"]))
    second = events._merge_settings(first, dict(catalog["Realista"]["sliders"], accumulated_presets=["Realista"]))
    assert second["denoise_strength"] == 30
    assert second["sharpen_strength"] == 26
    assert abs(second["recover_faces_strength"] - 0.7) < 1e-8
    assert second["accumulated_presets"] == ["Retrato", "Realista"]
    caps = logic.load_enhance_config()["stack_caps"]
    capped = events._merge_settings(
        dict(catalog["Ultra realista"]["sliders"], accumulated_presets=["Ultra realista"]),
        dict(catalog["Ultra realista"]["sliders"], accumulated_presets=["Ultra realista"]),
    )
    assert capped["denoise_strength"] <= caps["denoise_strength"]
    assert capped["sharpen_strength"] <= caps["sharpen_strength"]
    assert capped["deband_strength"] <= caps["deband_strength"]
    assert capped["grain_strength"] <= caps["grain_strength"]
    assert capped["recover_faces_strength"] <= caps["recover_faces_strength"]
    first["face_model"] = "CodeFormer"
    assert events._merge_settings(first, catalog["Realista"]["sliders"])["face_model"] == "GFPGAN"
    bands = events._merge_settings(defaults, dict(catalog["Sin bandas"]["sliders"], accumulated_presets=["Sin bandas"]))
    assert bands["deband_strength"] == 65
    assert events._merge_settings(bands, catalog["Realista"]["sliders"])["deband_strength"] == 60

    # High contrast edges are sharp, but must not be interpreted as image noise.
    clean = np.full((256, 256), 80, np.uint8)
    clean[:, 128:] = 180
    noisy = np.clip(clean.astype(float) + np.random.default_rng(42).normal(0, 12, clean.shape), 0, 255).astype(np.uint8)
    clean_image, noisy_image = Image.fromarray(clean), Image.fromarray(noisy)
    assert logic.measure_sharpness_laplacian(clean_image) > 38.25
    assert logic.measure_noise_laplacian(clean_image) < logic.load_enhance_config()["autopilot"]["noise_threshold"]
    assert logic.measure_noise_laplacian(noisy_image) > logic.load_enhance_config()["autopilot"]["noise_threshold"]

    with gr.Blocks() as demo:
        components = build_enhance_ui()
        events.wire_events(components)
    handlers = {entry.fn.__name__: entry.fn for entry in demo.fns.values() if entry.fn}
    slider_keys = ["denoise_slider", "sharpen_slider", "recover_slider", "upscale_factor", "exposure_slider", "shadow_slider", "highlight_slider", "temperature_slider", "grain_strength_slider", "grain_size_slider", "deband_slider", "vibrance_slider", "face_model"]
    values = [components[key].value for key in slider_keys]
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "input.png"
        clean_image.convert("RGB").save(path)
        recommendation = {"settings": catalog["Ultra realista"]["sliders"], "preset": "Ultra realista", "description": "", "reasons": []}
        seen = []

        def capture(path, settings):
            seen.append((Path(path), dict(settings)))
            return Image.new("RGB", (256, 256)), "contract interception", {}

        events._PER_IMAGE_SETTINGS.clear()
        events._RECOMMENDATION_CACHE.clear()
        with patch.object(events, "process_single_image", side_effect=capture), patch.object(logic, "recommend_preset", return_value=recommendation):
            args = [[str(path)], None, str(path), *values, True]
            fast = handlers["make_pair"](*args)
            assert fast[1] is not None, fast[2]
            assert seen[-1][1]["sharpen_strength"] == 26
            assert seen[-1][1]["recover_faces_strength"] == 0
            assert seen[-1][1]["upscale_factor"] == 1
            assert "Vista rápida" in fast[2]
            full = handlers["make_full_pair"](*args)
            assert full[1] is not None, full[2]
            assert seen[-1][0] == path
            assert seen[-1][1] == recommendation["settings"]
            assert "Comprobación completa" in full[2]
            assert events._PER_IMAGE_SETTINGS[str(path)]["sharpen_strength"] == defaults["sharpen_strength"]
            handlers["make_full_pair"](*args[:-1], False)
            assert seen[-1][1]["sharpen_strength"] == defaults["sharpen_strength"]
            count = logic.load_enhance_config()["large_batch"]["auto_preview_max_files"] + 1
            many_paths = []
            for index in range(count):
                photo = Path(temp) / f"queue_{index}.png"
                Image.new("RGB", (8, 8), (index, index, index)).save(photo)
                many_paths.append(str(photo))
            handlers["refresh_queue"](many_paths, None)
            previous_calls = len(seen)
            imported = handlers["make_pair_on_import"](many_paths[0], *values, True)
            assert len(seen) == previous_calls + 1
            assert f"1 / {count}" in imported[3], imported[3]
            assert "Vista previa de la primera" in imported[2]
            assert all("value" not in update for update in imported[6:])

        # A real local image and CPU recipe: complete preview must equal export
        # processing on the original, not processing on the 1024px thumbnail.
        sample = ROOT / "diagnostics/out/office/window.png"
        assert sample.is_file(), sample
        settings = dict(catalog["Sin bandas"]["sliders"], recover_faces_strength=0, upscale_factor=1)
        before = events._load_before(sample)
        actual = events._render_after(before, settings, source_path=sample)
        expected, _, _ = logic.process_single_image(sample, settings)
        expected = events._cap_size(expected, events._PREVIEW_AFTER_MAX)
        assert np.array_equal(np.asarray(actual), np.asarray(expected))

    print("PASS: 15 first recipes exact, cumulative stack, explicit GFPGAN, deband, noise/edges, wired Autopilot/full preview, real CPU preview/export pixels")


if __name__ == "__main__":
    main()
