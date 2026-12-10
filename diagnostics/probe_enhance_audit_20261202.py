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
    with patch.object(logic, "get_upscale_processor", side_effect=RuntimeError("modelo ausente")):
        try:
            logic.apply_upscale_onnx(Image.new("RGB", (16, 16)), 2)
        except RuntimeError as exc:
            assert "Real-ESRGAN 2x falló" in str(exc)
        else:
            raise AssertionError("Upscale sustituyó el modelo silenciosamente")
    assert "vista rápida 1x" in events._status_line("foto.png", defaults)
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

    normal = {
        "denoise_strength": 15,
        "sharpen_strength": 18,
        "recover_faces_strength": 0.0,
        "upscale_factor": 1,
        "exposure": 1.0,
        "shadow": 1.0,
        "highlight": 1.0,
        "temperature": 50,
        "grain_strength": 6,
        "grain_size": 2,
        "deband_strength": 12,
        "vibrance": 103,
        "face_model": "GFPGAN",
        "metrics": {"noise": 0.10, "sharpness": 25.0, "faces": 0, "face_ratio": 0.0,
                    "brightness": 0.50, "size": [1600, 900]},
        "reasons": [],
    }
    close_portrait = dict(normal)
    close_portrait["recover_faces_strength"] = 0.55
    close_portrait["metrics"] = dict(normal["metrics"], faces=1, face_ratio=0.12)
    small_faces = dict(normal)
    small_faces["recover_faces_strength"] = 0.25
    small_faces["metrics"] = dict(normal["metrics"], faces=3, face_ratio=0.018)

    recommendation_image = Image.new("RGB", (256, 256), (128, 128, 128))
    with patch.object(logic, "autopilot_propose", return_value=normal):
        no_face = logic.recommend_preset(recommendation_image, catalog)
        assert no_face["preset"] not in {"Retrato", "Selfie", "Ultra realista", "Realista"}
        assert no_face["preset"] not in logic.load_enhance_config()["preset_recommendation"]["manual_only_presets"]
        assert no_face["settings"]["grain_strength"] == 0
    with patch.object(logic, "autopilot_propose", return_value=close_portrait):
        close = logic.recommend_preset(recommendation_image, catalog)
        assert close["preset"] in {"Retrato", "Selfie", "Ultra realista"}
        assert close["settings"]["grain_strength"] == 0
    small_photo = dict(normal, upscale_factor=2,
                       metrics=dict(normal["metrics"], size=[640, 480]))
    with patch.object(logic, "autopilot_propose", return_value=small_photo):
        small_recommendation = logic.recommend_preset(recommendation_image, catalog)
        assert small_recommendation["settings"]["upscale_factor"] == 2
    with patch.object(logic, "autopilot_propose", return_value=small_faces):
        distant = logic.recommend_preset(recommendation_image, catalog)
        assert distant["preset"] not in {"Retrato", "Selfie", "Ultra realista"}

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
        recommendation_calls = []

        def capture(path, settings):
            seen.append((Path(path), dict(settings)))
            return Image.new("RGB", (256, 256)), "contract interception", {}

        def recommend(image, preset_catalog=None):
            recommendation_calls.append(image.size)
            return recommendation

        events._PER_IMAGE_SETTINGS.clear()
        events._RECOMMENDATION_CACHE.clear()
        with patch.object(events, "process_single_image", side_effect=capture), patch.object(logic, "recommend_preset", side_effect=recommend):
            args = [[str(path)], None, str(path), *values, True]
            fast = handlers["make_pair"](*args)
            assert fast[1] is not None, fast[2]
            assert "Mejor preset recomendado para esta foto" in fast[2]
            assert seen[-1][1]["sharpen_strength"] == 26
            assert seen[-1][1]["recover_faces_strength"] == 0
            assert seen[-1][1]["upscale_factor"] == 1
            assert "Vista rápida" in fast[2]
            calls_before_selection = len(recommendation_calls)
            selected_again = handlers["make_pair_for_selection"](*args)
            assert selected_again[1] is not None, selected_again[2]
            assert len(recommendation_calls) == calls_before_selection + 1
            full = handlers["make_full_pair"](*args)
            assert full[1] is not None, full[2]
            assert seen[-1][0] == path
            assert seen[-1][1] == recommendation["settings"]
            assert "Comprobación completa" in full[2]
            assert events._PER_IMAGE_SETTINGS[str(path)]["sharpen_strength"] == defaults["sharpen_strength"]
            no_autopilot = handlers["make_full_pair"](*args[:-1], False)
            assert seen[-1][1] == recommendation["settings"]
            assert "Preset auto-aplicado" in no_autopilot[2]
            assert no_autopilot[6]["value"] == recommendation["settings"]["denoise_strength"]
            events._PER_IMAGE_SETTINGS[str(path)] = dict(
                events._neutral_settings(), denoise_strength=28,
            )
            manual_preview = handlers["make_pair"](*args[:-1], False)
            assert seen[-1][1]["denoise_strength"] == 28
            assert "se aplicará la receta guardada del preset, incluidos su grano y escala" in manual_preview[2]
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
            assert imported[6]["value"] == recommendation["settings"]["denoise_strength"]

            batch_paths = [Path(temp) / "batch_a.png", Path(temp) / "batch_b.png"]
            for batch_path in batch_paths:
                clean_image.save(batch_path)
            batch_recommendations = iter([
                {"settings": dict(catalog["Retrato"]["sliders"]), "preset": "Retrato"},
                {"settings": dict(catalog["Archivo"]["sliders"]), "preset": "Archivo"},
            ])
            batch_applied = []

            def capture_batch(path, img_settings, *args, **kwargs):
                batch_applied.append((Path(path).name, dict(img_settings)))
                return Image.open(path).copy(), "probe", {}

            with patch.object(
                logic, "recommend_preset",
                side_effect=lambda image, preset_catalog=None: next(batch_recommendations),
            ), patch.object(logic, "process_single_image", side_effect=capture_batch), patch.object(
                logic, "save_persisted_output_dir"
            ):
                batch_chunks = list(
                    handlers["do_batch"](
                        [str(path) for path in batch_paths], None, None, *values,
                        "png", True, True, str(Path(temp) / "batch_out"),
                    )
                )
            batch_summary = batch_chunks[-1][1]
            assert "**Autopilot — preset base recomendado por foto" in batch_summary
            assert "batch_a.png: Retrato" in batch_summary
            assert "batch_b.png: Archivo" in batch_summary
            assert batch_applied[0][1] == catalog["Retrato"]["sliders"]
            assert batch_applied[1][1] == catalog["Archivo"]["sliders"]

            fallback_recommendations = iter([
                {"settings": dict(catalog["Realista"]["sliders"]), "preset": "Realista"},
                {"settings": dict(catalog["Paisaje"]["sliders"]), "preset": "Paisaje"},
            ])
            fallback_applied = []

            def capture_fallback(path, img_settings, *args, **kwargs):
                fallback_applied.append((Path(path).name, dict(img_settings)))
                return Image.open(path).copy(), "probe", {}

            with patch.object(
                logic, "recommend_preset",
                side_effect=lambda image, preset_catalog=None: next(fallback_recommendations),
            ), patch.object(logic, "process_single_image", side_effect=capture_fallback), patch.object(
                logic, "save_persisted_output_dir"
            ):
                fallback_chunks = list(
                    handlers["do_batch"](
                        [str(path) for path in batch_paths], None, None, *values,
                        "png", True, False, str(Path(temp) / "batch_fallback_out"),
                    )
                )
            fallback_summary = fallback_chunks[-1][1]
            assert "**Preset recomendado aplicado automáticamente" in fallback_summary
            assert "batch_a.png: Realista" in fallback_summary
            assert "batch_b.png: Paisaje" in fallback_summary
            assert fallback_applied[0][1] == catalog["Realista"]["sliders"]
            assert fallback_applied[1][1] == catalog["Paisaje"]["sliders"]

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

    # Autopilot must open and decide every file independently.
    with tempfile.TemporaryDirectory() as temp:
        temp_dir = Path(temp)
        photo_a = temp_dir / "a.png"
        photo_b = temp_dir / "b.png"
        Image.new("RGB", (256, 256), (40, 40, 40)).save(photo_a)
        Image.new("RGB", (256, 256), (210, 210, 210)).save(photo_b)
        recommendations = iter([
            {"preset": "Retrato", "settings": dict(catalog["Retrato"]["sliders"]), "reasons": []},
            {"preset": "Archivo", "settings": dict(catalog["Archivo"]["sliders"]), "reasons": []},
        ])
        seen_settings = []

        def render(path, img_settings, *args, **kwargs):
            seen_settings.append(dict(img_settings))
            if Path(path).name == "b.png":
                raise RuntimeError("simulated processing failure")
            return Image.open(path).copy(), "probe", {}

        results = []
        autopilot_progress = []
        with patch.object(logic, "recommend_preset", side_effect=lambda image, preset_catalog=None: next(recommendations)), patch.object(logic, "process_single_image", side_effect=render):
            results = logic.process_batch(
                [photo_a, photo_b],
                dict(catalog["Realista"]["sliders"]),
                temp_dir / "out",
                "png",
                True,
                True,
                progress_cb=autopilot_progress.append,
                autopilot=True,
            )
        results_by_name = {Path(res["input"]).name: res for res in results}
        assert results_by_name["a.png"]["preset"] == "Retrato"
        assert results_by_name["b.png"]["preset"] == "Archivo"
        assert results_by_name["b.png"]["success"] is False
        suggestions = [item["detail"] for item in autopilot_progress if item.get("phase") == "autopilot"]
        assert suggestions == ["a.png: preset «Retrato»", "b.png: preset «Archivo»"]
        assert seen_settings[0]["denoise_strength"] == catalog["Retrato"]["sliders"]["denoise_strength"]
        assert seen_settings[1]["denoise_strength"] == catalog["Archivo"]["sliders"]["denoise_strength"]

        # Without Autopilot, untouched defaults must also apply a per-photo
        # recommendation; explicitly selected presets and edited sliders win.
        defaults = events._neutral_settings()
        recommendations = iter([
            {"preset": "Retrato", "settings": dict(catalog["Retrato"]["sliders"])},
            {"preset": "Archivo", "settings": dict(catalog["Archivo"]["sliders"])},
        ])
        manual_seen = []

        def capture_manual(path, img_settings, *args, **kwargs):
            manual_seen.append((Path(path).name, dict(img_settings)))
            return Image.open(path).copy(), "probe", {}

        with patch.object(
            logic, "recommend_preset",
            side_effect=lambda image, preset_catalog=None: next(recommendations),
        ), patch.object(logic, "process_single_image", side_effect=capture_manual):
            automatic_defaults = logic.process_batch(
                [photo_a, photo_b],
                defaults,
                temp_dir / "out-defaults",
                "png",
                True,
                True,
                settings_by_path={str(photo_a): defaults, str(photo_b): defaults},
            )
        defaults_by_name = {
            Path(result["input"]).name: result for result in automatic_defaults
        }
        assert defaults_by_name["a.png"]["preset"] == "Retrato"
        assert defaults_by_name["b.png"]["preset"] == "Archivo"
        assert manual_seen[0][1] == catalog["Retrato"]["sliders"]
        assert manual_seen[1][1] == catalog["Archivo"]["sliders"]

        for manual_settings in (
            dict(catalog["Paisaje"]["sliders"], accumulated_presets=["Paisaje"]),
            dict(defaults, denoise_strength=28),
        ):
            manual_seen.clear()
            with patch.object(
                logic, "recommend_preset",
                side_effect=AssertionError("a manual choice must not auto-recommend"),
            ), patch.object(logic, "process_single_image", side_effect=capture_manual):
                manual_result = logic.process_batch(
                    [photo_a],
                    manual_settings,
                    temp_dir / f"manual-{len(manual_seen)}",
                    "png",
                    True,
                    True,
                    settings_by_path={str(photo_a): manual_settings},
                )
            assert manual_result[0]["preset"] is None
            assert manual_seen[0][1] == manual_settings

    print("PASS: 16 recipes, cumulative stack, explicit GFPGAN, deband/noise, per-image Autopilot, auto-recommendation without a selection, manual overrides, wired preview/export")


if __name__ == "__main__":
    main()
