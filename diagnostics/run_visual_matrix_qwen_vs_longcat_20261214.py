"""Visual matrix Qwen21 vs Auto(LongCat): same photo/prompt/seed, fresh renders per side.

Successful execution is NOT visual acceptance; the user judges the contact sheets.
Own ComfyUI lifecycle; production editor_selection.json is never written.
"""
import argparse
import hashlib
import json
import os
import sys
import time
from dataclasses import asdict
from pathlib import Path

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", NO_ALBUMENTATIONS_UPDATE="1")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import requests  # noqa: E402
import torch  # noqa: E402
from PIL import Image  # noqa: E402

CASES = (
    ("pose", "Raise the astronaut's right arm"),
    ("clothing", "Change the astronaut suit to blue"),
    ("body", "Make the astronaut taller"),
    ("features", "Change the astronaut's hair to black"),
    ("background", "Change the background to a forest"),
    ("camera", "Show the astronaut from a high camera angle"),
    ("add", "Add a small flag beside the astronaut"),
    ("remove", "Remove the black helmet from the photo"),
    ("people", "Add another astronaut beside the first one"),
)
ENGINES = ("auto", "qwen")


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--categories", default="all")
    parser.add_argument("--engines", default="auto,qwen")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    torch.set_num_threads(4)

    from roop.comfy_workflows import get_comfyui_url
    from roop.img_editor import element_selection
    from roop.img_editor.edit_execution import begin_execution, end_execution
    from roop.img_editor.img_editor_manager import ImgEditorManager
    from ui.tabs import comfy_launcher

    base = get_comfyui_url()
    config_path = ROOT / "config/editor_selection.json"
    initial_hash = sha(config_path)
    production_settings = json.loads(config_path.read_text(encoding="utf-8"))

    def isolated_settings(engine_key):
        settings = json.loads(json.dumps(production_settings))
        if engine_key == "qwen":
            settings["edit"]["qwen_version"] = "qwen21"
        path = args.output / f"editor_selection.{engine_key}.json"
        path.write_text(json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8")
        return path

    isolated = {key: isolated_settings(key) for key in ENGINES}
    source_path = ROOT / "diagnostics/out/editor_camera_neutral_20261110/before.png"
    source = Image.open(source_path).convert("RGB")
    source.save(args.output / "source.png")

    wanted = None if args.categories == "all" else set(args.categories.split(","))
    engines = [e.strip() for e in args.engines.split(",") if e.strip()]
    report_path = args.output / "report.json"
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else {
        "source": str(source_path), "source_sha256": sha(source_path), "cases": []}
    done = {(r["category"], r["engine_key"]) for r in report["cases"] if r.get("delivered")}

    started_comfy = False
    try:
        if not comfy_launcher.is_port_in_use(8188):
            ok, msg, _port = comfy_launcher.start(directly_run=True)
            assert ok, msg
            started_comfy = True
            deadline = time.monotonic() + 240
            while time.monotonic() < deadline:
                try:
                    requests.get(f"{base}/queue", timeout=10)
                    break
                except requests.RequestException:
                    time.sleep(3)
            else:
                raise RuntimeError("ComfyUI never responded")
        manager = ImgEditorManager()
        previous_settings_path = element_selection._SETTINGS_PATH
        try:
            for category, prompt in CASES:
                if wanted and category not in wanted:
                    continue
                for engine_key in engines:
                    if (category, engine_key) in done:
                        print(f"SKIP done {category}/{engine_key}", flush=True)
                        continue
                    engine = "qwen_edit" if engine_key == "qwen" else "auto"
                    element_selection._SETTINGS_PATH = isolated[engine_key]
                    queue = requests.get(f"{base}/queue", timeout=10).json()
                    assert not queue.get("queue_running") and not queue.get("queue_pending"), \
                        f"Queue occupied before {category}/{engine_key}"
                    events = []
                    execution, token = begin_execution(engine)
                    started = time.monotonic()
                    row = dict(category=category, engine_key=engine_key, engine=engine,
                               prompt=prompt, seed=424242)
                    try:
                        image, note, mask = manager.generate_intelligent(
                            source, prompt, engine=engine, scope_hint=category, seed=424242,
                            use_semantic=False, use_rewriter=False, enhance_faces=False,
                            auto_upscale=False, quality_mode=False,
                            progress_callback=events.append)
                        row.update(seconds=round(time.monotonic() - started, 2), note=note,
                                   compliant=(manager._last_instruction_compliance or {}).get("compliant"),
                                   delivered=image is not None,
                                   size=list(image.size) if image is not None else None,
                                   models=[asdict(m) for m in execution.models],
                                   progress_events=len(events))
                        if image is not None:
                            image.save(args.output / f"{category}__{engine_key}.png")
                        if mask is not None:
                            mask.save(args.output / f"{category}__{engine_key}_mask.png")
                    except Exception as error:  # noqa: BLE001 - matrix must continue per case
                        row.update(seconds=round(time.monotonic() - started, 2),
                                   delivered=False, error=f"{type(error).__name__}: {error}",
                                   models=[asdict(m) for m in execution.models],
                                   progress_events=len(events))
                    finally:
                        end_execution(token)
                    report["cases"] = [r for r in report["cases"]
                                       if (r["category"], r["engine_key"]) != (category, engine_key)]
                    report["cases"].append(row)
                    report["config_unchanged"] = sha(config_path) == initial_hash
                    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
                    print("RESULT", json.dumps(row, ensure_ascii=False), flush=True)
        finally:
            element_selection._SETTINGS_PATH = previous_settings_path
    finally:
        if started_comfy:
            comfy_launcher.stop()
    print("MATRIX DONE config_unchanged=", sha(config_path) == initial_hash, flush=True)


if __name__ == "__main__":
    main()
