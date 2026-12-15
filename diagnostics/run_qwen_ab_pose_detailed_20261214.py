"""Pose-only follow-up: detailed final-state description (official PE guidance) + free wrapper."""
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

PROMPT = ("The astronaut is raising her right arm high above her head in a friendly wave "
          "with an open palm, in a wide full-body studio photograph; her left hand rests "
          "on the black helmet beside her; she wears the orange flight suit; US flag and "
          "space shuttle model in the background; photorealistic")


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    out = ROOT / "logs/qwen_ab_v51570_20261214"
    out.mkdir(parents=True, exist_ok=True)
    torch.set_num_threads(4)
    from roop.comfy_workflows import get_comfyui_url
    from roop.img_editor import element_selection as es
    from roop.img_editor.edit_execution import begin_execution, end_execution
    from roop.img_editor.img_editor_manager import ImgEditorManager
    from ui.tabs import comfy_launcher

    base = get_comfyui_url()
    config_path = ROOT / "config/editor_selection.json"
    initial_hash = sha(config_path)
    settings = json.loads(config_path.read_text(encoding="utf-8"))
    settings["edit"]["qwen_version"] = "qwen21"
    isolated = out / "editor_selection.pose_detailed.json"
    isolated.write_text(json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8")

    source = Image.open(ROOT / "diagnostics/out/editor_camera_neutral_20261110/before.png").convert("RGB")
    original_compose = ImgEditorManager._compose_generation_prompt

    def patched(self, *args, **kwargs):
        engine = kwargs.get("engine", "")
        if len(args) > 2:
            engine = args[2]
        if engine == "qwen_edit":
            kwargs["magnitude"] = 0.85
            kwargs["pose_change"] = True
            kwargs["detected_age"] = None
        return original_compose(self, *args, **kwargs)

    started_comfy = False
    previous_path = es._SETTINGS_PATH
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
        queue = requests.get(f"{base}/queue", timeout=10).json()
        assert not queue.get("queue_running") and not queue.get("queue_pending"), "Queue occupied"
        es._SETTINGS_PATH = isolated
        ImgEditorManager._compose_generation_prompt = patched
        events = []
        execution, token = begin_execution("qwen_edit")
        started = time.monotonic()
        row = dict(category="pose", prompt=PROMPT, variant="detailed-state+free-wrapper")
        try:
            image, note, mask = ImgEditorManager().generate_intelligent(
                source, PROMPT, engine="qwen_edit", scope_hint="pose", seed=424242,
                use_semantic=False, use_rewriter=False, enhance_faces=False,
                auto_upscale=False, quality_mode=False, progress_callback=events.append)
            row.update(seconds=round(time.monotonic() - started, 2), note=note,
                       delivered=image is not None,
                       size=list(image.size) if image is not None else None,
                       models=[asdict(m) for m in execution.models],
                       progress_events=len(events))
            if image is not None:
                image.save(out / "pose__qwen_ab_detailed.png")
        finally:
            end_execution(token)
        row["config_unchanged"] = sha(config_path) == initial_hash
        (out / "pose_detailed_report.json").write_text(json.dumps(row, indent=2, ensure_ascii=False), encoding="utf-8")
        print("RESULT", json.dumps(row, ensure_ascii=False), flush=True)
    finally:
        ImgEditorManager._compose_generation_prompt = original_compose
        es._SETTINGS_PATH = previous_path
        if started_comfy:
            comfy_launcher.stop()
    print("POSE-DETAILED DONE", flush=True)


if __name__ == "__main__":
    main()
