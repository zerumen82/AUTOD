"""Pose levers after v5.1571: detailed state without camera words, 1536 canvas, regional person.

Real inference, isolated settings, production config untouched.
"""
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

DETAILED = ("The astronaut waves with her right arm raised high above her head and an open "
            "palm; her left hand holds the black helmet. Everything else stays as it is.")
SHORT = "Raise the astronaut's right arm"
CURRENT = {"bigcanvas": False}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    out = ROOT / "logs/pose_levers_v51571_20261214"
    out.mkdir(parents=True, exist_ok=True)
    torch.set_num_threads(4)
    from roop.comfy_workflows import get_comfyui_url
    from roop.img_editor import element_selection as es
    from roop.img_editor import qwen_edit_comfy_client as qwen_client
    from roop.img_editor.edit_execution import begin_execution, end_execution
    from roop.img_editor.img_editor_manager import ImgEditorManager
    from ui.tabs import comfy_launcher

    base = get_comfyui_url()
    config_path = ROOT / "config/editor_selection.json"
    initial_hash = sha(config_path)
    settings = json.loads(config_path.read_text(encoding="utf-8"))
    settings["edit"]["qwen_version"] = "qwen21"
    isolated = out / "editor_selection.qwen21.json"
    isolated.write_text(json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8")
    source = Image.open(ROOT / "diagnostics/out/editor_camera_neutral_20261110/before.png").convert("RGB")
    report = dict(cases=[])
    started_comfy = False
    previous = es._SETTINGS_PATH
    original_config = qwen_client.get_qwen_edit_model_config

    def patched_config(version):
        config = original_config(version)
        if CURRENT["bigcanvas"]:
            config = json.loads(json.dumps(config))
            config["reference_canvas"]["max_side"] = 1536
        return config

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
        qwen_client.get_qwen_edit_model_config = patched_config
        es._SETTINGS_PATH = isolated
        manager = ImgEditorManager()
        analysis = es.analyze_elements(source)
        person = [r for r in analysis.regions if r.kind == "object" and "spacesuit" in (r.label or "")]
        assert len(person) == 1, [(r.id, r.label) for r in analysis.regions]
        cases = [
            ("detailed_no_camera", DETAILED, dict(), False),
            ("detailed_1536", DETAILED, dict(), True),
            ("regional_person", SHORT, dict(selection_analysis=analysis,
                                           selected_region_ids=[person[0].id]), False),
        ]
        for name, prompt, options, bigcanvas in cases:
            CURRENT["bigcanvas"] = bigcanvas
            queue = requests.get(f"{base}/queue", timeout=10).json()
            assert not queue.get("queue_running") and not queue.get("queue_pending"), "Queue occupied"
            events = []
            execution, token = begin_execution("qwen_edit")
            started = time.monotonic()
            row = dict(case=name, prompt=prompt, bigcanvas=bigcanvas, entrance=("regional" if options else "global"))
            try:
                image, note, mask = manager.generate_intelligent(
                    source, prompt, engine="qwen_edit", scope_hint="pose", seed=424242,
                    use_rewriter=False, enhance_faces=False, auto_upscale=False,
                    quality_mode=False, progress_callback=events.append, **options)
                row.update(seconds=round(time.monotonic() - started, 2), note=note,
                           compliant=(manager._last_instruction_compliance or {}).get("compliant"),
                           delivered=image is not None,
                           models=[asdict(m) for m in execution.models],
                           progress_events=len(events))
                if image is not None:
                    image.save(out / f"{name}.png")
            except Exception as error:  # noqa: BLE001
                row.update(seconds=round(time.monotonic() - started, 2), delivered=False,
                           error=f"{type(error).__name__}: {error}")
            finally:
                end_execution(token)
                CURRENT["bigcanvas"] = False
            report["cases"].append(row)
            report["config_unchanged"] = sha(config_path) == initial_hash
            (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
            print("RESULT", json.dumps(row, ensure_ascii=False), flush=True)
    finally:
        qwen_client.get_qwen_edit_model_config = original_config
        es._SETTINGS_PATH = previous
        if started_comfy:
            comfy_launcher.stop()
    print("POSE LEVERS DONE config_unchanged=", sha(config_path) == initial_hash, flush=True)


if __name__ == "__main__":
    main()
