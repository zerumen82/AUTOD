"""Comprueba recomendaciones y selección individual de preset en Autopilot."""

import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ui.tabs.enhance import logic  # noqa: E402
from ui.tabs.enhance.presets import load_presets  # noqa: E402


def main():
    catalog = load_presets()
    candidates = list(catalog.items())
    selected_pair = None

    for first_name, first in candidates:
        with patch.object(
            logic,
            "autopilot_propose",
            return_value={**first["sliders"], "metrics": {}, "reasons": []},
        ):
            first_recommendation = logic.recommend_preset(Image.new("RGB", (4, 4)))
        for second_name, second in candidates:
            if first_name == second_name:
                continue
            with patch.object(
                logic,
                "autopilot_propose",
                return_value={**second["sliders"], "metrics": {}, "reasons": []},
            ):
                second_recommendation = logic.recommend_preset(Image.new("RGB", (4, 4)))
            if first_recommendation["preset"] != second_recommendation["preset"]:
                selected_pair = (
                    first["sliders"],
                    first_recommendation["preset"],
                    second["sliders"],
                    second_recommendation["preset"],
                )
                break
        if selected_pair:
            break
    assert selected_pair, "No se encontraron dos recetas recomendadas distintas."

    first_settings, first_name, second_settings, second_name = selected_pair
    expected_by_color = {32: (first_settings, first_name), 224: (second_settings, second_name)}

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        input_paths = []
        for color in expected_by_color:
            path = root / f"photo_{color}.png"
            Image.new("RGB", (8, 8), (color, color, color)).save(path)
            input_paths.append(path)

        applied = {}

        def fake_analysis(image):
            color = image.getpixel((0, 0))[0]
            settings, _ = expected_by_color[32 if color < 128 else 224]
            return {**settings, "metrics": {}, "reasons": ["medición sintética"]}

        def fake_process(path, settings, progress_cb=None, cancel_check=None):
            applied[path.name] = dict(settings)
            with Image.open(path) as source:
                return source.copy(), "probe", {}

        with patch.object(logic, "autopilot_propose", side_effect=fake_analysis), patch.object(
            logic, "process_single_image", side_effect=fake_process
        ):
            results = logic.process_batch(
                file_paths=input_paths,
                settings={},
                output_dir=root / "output",
                export_format="png",
                apply_filters_to_filename=False,
                allow_overwrite=True,
                autopilot=True,
            )

    results_by_name = {Path(result["input"]).name: result for result in results}
    for color, (measurement, expected_preset) in expected_by_color.items():
        result = results_by_name[f"photo_{color}.png"]
        assert result["success"], result
        assert result["preset"] == expected_preset, result
        # A measurement seeded from one recipe need not recommend that same
        # recipe: measured face coverage also filters the eligible catalog.
        effective = dict(
            catalog[expected_preset]["sliders"],
            grain_strength=logic.load_enhance_config()["autopilot"]["recommended_grain_strength"],
            upscale_factor=measurement["upscale_factor"],
        )
        caps = logic.load_enhance_config()["preset_recommendation"]["max_technical_applied_ratio"]
        for key, ratio in caps.items():
            effective[key] = min(float(effective[key]), float(measurement[key]) * float(ratio))
        assert applied[f"photo_{color}.png"] == effective

    print(
        "PASS — Autopilot aplicó presets distintos por imagen: "
        f"{first_name}, {second_name}"
    )


if __name__ == "__main__":
    main()
