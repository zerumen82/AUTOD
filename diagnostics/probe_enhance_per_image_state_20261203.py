"""CPU regression for navigation, effective controls and per-photo export.

Uses real Gradio handlers and temporary PNG files. Only recommendation/model
execution is intercepted to make the applied settings observable; this is not
a visual-quality test.
"""

import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import gradio as gr
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ui.tabs.enhance import events, logic  # noqa: E402
from ui.tabs.enhance.presets import load_presets  # noqa: E402
from ui.tabs.enhance.ui import build_enhance_ui  # noqa: E402


def main():
    with gr.Blocks() as demo:
        components = build_enhance_ui()
        events.wire_events(components)
    handlers = {item.fn.__name__: item.fn for item in demo.fns.values() if item.fn}
    control_keys = (
        "denoise_slider", "sharpen_slider", "recover_slider", "upscale_factor",
        "exposure_slider", "shadow_slider", "highlight_slider", "temperature_slider",
        "grain_strength_slider", "grain_size_slider", "deband_slider",
        "vibrance_slider", "face_model",
    )
    initial = [components[key].value for key in control_keys]
    defaults = events._neutral_settings()
    catalog = load_presets()
    applied = []
    failures = []

    def check(label, condition):
        print(("PASS " if condition else "FAIL ") + label)
        if not condition:
            failures.append(label)

    def controls(result, previous):
        return [update.get("value", old) for update, old in zip(result[6:], previous)]

    def recommend(image, preset_catalog=None):
        name = "Ultra realista" if image.getpixel((0, 0))[0] < 128 else "Archivo"
        return {"preset": name, "settings": dict(catalog[name]["sliders"]),
                "description": "", "reasons": []}

    def render(path, settings, *args, **kwargs):
        applied.append((Path(path).name, dict(settings)))
        with Image.open(path) as opened:
            return opened.copy(), "CPU dispatch observation", {}

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        paths = [root / name for name in ("a.png", "b.png", "c.png", "d.png")]
        for index, path in enumerate(paths):
            Image.new("RGB", (32, 32), (40 if index == 0 else 210,) * 3).save(path)
        queue = [str(path) for path in paths]
        events._PER_IMAGE_SETTINGS.clear()
        events._RECOMMENDATION_CACHE.clear()
        handlers["refresh_queue"](queue, None)

        with patch.object(events, "process_single_image", side_effect=render), \
             patch.object(logic, "process_single_image", side_effect=render), \
             patch.object(logic, "recommend_preset", side_effect=recommend), \
             patch.object(logic, "save_persisted_output_dir"):
            def preview(index, values, automatic=False):
                result = handlers["make_full_pair"](queue, None, queue[index], *values, automatic)
                assert result[1] is not None, result[2]
                return result, controls(result, values)

            result_a, shown_a = preview(0, initial)
            check("default recommendation is reflected in every control",
                  all(events._settings(*shown_a)[key] == value
                      for key, value in catalog["Ultra realista"]["sliders"].items()))
            check("showing a recommendation does not save it as manual",
                  events._PER_IMAGE_SETTINGS[queue[0]] == defaults)

            edited = list(shown_a)
            edited[0] = 71
            changed = handlers["make_after"](queue, None, queue[0], *edited, False)
            assert changed[0] is not None, changed[1]
            expected_manual = dict(events._settings(*shown_a), denoise_strength=71)
            check("editing one control preserves all the other displayed values",
                  events._PER_IMAGE_SETTINGS[queue[0]] == expected_manual)
            check("one-control edit starts from the actual recommended recipe",
                  events._PER_IMAGE_SETTINGS[queue[0]]["sharpen_strength"]
                  == catalog["Ultra realista"]["sliders"]["sharpen_strength"])

            result_b, shown_b = preview(1, edited)
            check("new photo does not inherit the previous photo's manual controls",
                  events._PER_IMAGE_SETTINGS[queue[1]] == defaults)
            check("new photo uses its own recommended recipe",
                  applied[-1][1] == catalog["Archivo"]["sliders"])

            _, auto_a = preview(0, shown_b, True)
            check("Autopilot leaves the saved manual recipe intact",
                  events._PER_IMAGE_SETTINGS[queue[0]] == expected_manual)
            _, auto_c = preview(2, auto_a, True)
            check("new photo does not save another photo's Autopilot controls",
                  events._PER_IMAGE_SETTINGS[queue[2]] == defaults)
            off_c, _ = preview(2, auto_c, False)
            check("disabling Autopilot on untouched photo still uses its recommendation",
                  "Preset auto-aplicado" in off_c[2]
                  and applied[-1][1] == catalog["Archivo"]["sliders"])
            _, restored_a = preview(0, auto_c, False)
            check("disabling Autopilot restores each photo's manual controls",
                  events._settings(*restored_a) == expected_manual)

            applied.clear()
            chunks = list(handlers["do_batch"](
                queue, None, None, *restored_a, "png", True, False,
                str(root / "export"),
            ))
            exported = dict(applied)
            check("batch respects the saved manual photo", exported["a.png"] == expected_manual)
            check("batch gives an unvisited photo its own recommendation",
                  exported["d.png"] == catalog["Archivo"]["sliders"])
            assert chunks[-1][1], "missing batch summary"

            count = logic.load_enhance_config()["large_batch"]["auto_preview_max_files"] + 1
            # Distinct filenames exercise the import branch, with no inference.
            large_paths = []
            for index in range(count):
                path = root / f"large_{index}.png"
                Image.new("RGB", (8, 8), (210,) * 3).save(path)
                large_paths.append(str(path))
            handlers["refresh_queue"](large_paths, None)
            imported = handlers["make_pair_on_import"](large_paths[0], *edited, False)
            check("large import also synchronizes effective controls",
                  all(events._settings(*controls(imported, edited))[key] == value
                      for key, value in catalog["Archivo"]["sliders"].items()))

    events._PER_IMAGE_SETTINGS.clear()
    events._RECOMMENDATION_CACHE.clear()
    events._LAST_QUEUE_PATHS = []
    assert not failures, "Failed: " + "; ".join(failures)
    print("PASS per-photo state, controls, Autopilot transitions and export")


if __name__ == "__main__":
    main()
