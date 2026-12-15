"""A/B diagnostic for Qwen prompt composition (approved 14/12, no downloads).

Variants vs the 14/12 matrix baseline, real inference, isolated settings:
- pose/body: compose patched (free-framing wrapper + enforcement, no age hint)
  via explicit kwargs in the diagnostic only; product code untouched.
- remove: barefoot-style described prompt to test regional engagement.
- background: reference_canvas max_side 1536 vs the 1024 baseline.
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

CURRENT = {"patch": False, "bigcanvas": False}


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
    from roop.img_editor import qwen_edit_comfy_client as qwen_client
    from ui.tabs import comfy_launcher

    base = get_comfyui_url()
    config_path = ROOT / "config/editor_selection.json"
    initial_hash = sha(config_path)

    def isolated(name):
        settings = json.loads(config_path.read_text(encoding="utf-8"))
        settings["edit"]["qwen_version"] = "qwen21"
        path = out / f"editor_selection.{name}.json"
        path.write_text(json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8")
        return path

    source = Image.open(ROOT / "diagnostics/out/editor_camera_neutral_20261110/before.png").convert("RGB")
    cases = [
        ("pose", "Raise the astronaut's right arm", "pose", True, isolated("base")),
        ("body", "Make the astronaut taller", "body", True, isolated("base")),
        ("remove", "la mujer debe ir sin el casco negro en la mano", "clothing", False, isolated("base")),
        ("background", "Change the background to a forest", "background", False, isolated("base")),
    ]
    report = dict(cases=[])
    started_comfy = False
    previous_path = es._SETTINGS_PATH
    original_compose = ImgEditorManager._compose_generation_prompt

    def patched(self, *args, **kwargs):
        if CURRENT["patch"]:
            engine = kwargs.get("engine", "")
            if len(args) > 2:
                engine = args[2]
            if engine == "qwen_edit":
                kwargs["magnitude"] = 0.85
                kwargs["pose_change"] = True
                kwargs["detected_age"] = None
                print("[AB] compose variant: free-framing + enforcement, no age hint", flush=True)
        return original_compose(self, *args, **kwargs)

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
        queue = requests.get(f"{base}/queue", timeout=10).json()
        assert not queue.get("queue_running") and not queue.get("queue_pending"), "Queue occupied"
        ImgEditorManager._compose_generation_prompt = patched
        original_qwen_config = qwen_client.get_qwen_edit_model_config

        def patched_qwen_config(version):
            config = original_qwen_config(version)
            if CURRENT["bigcanvas"]:
                config = json.loads(json.dumps(config))
                config["reference_canvas"]["max_side"] = 1536
                print("[AB] reference_canvas max_side=1536", flush=True)
            return config

        qwen_client.get_qwen_edit_model_config = patched_qwen_config
        manager = ImgEditorManager()
        for category, prompt, scope, patch, settings_path in cases:
            es._SETTINGS_PATH = settings_path
            CURRENT["patch"] = patch
            CURRENT["bigcanvas"] = category == "background"
            queue = requests.get(f"{base}/queue", timeout=10).json()
            assert not queue.get("queue_running") and not queue.get("queue_pending"), "Queue occupied"
            events = []
            execution, token = begin_execution("qwen_edit")
            started = time.monotonic()
            row = dict(category=category, prompt=prompt, scope_hint=scope,
                       variant="prompt-patch" if patch else ("barefoot-style" if category == "remove" else "max_side1536"))
            try:
                image, note, mask = manager.generate_intelligent(
                    source, prompt, engine="qwen_edit", scope_hint=scope, seed=424242,
                    use_semantic=False, use_rewriter=False, enhance_faces=False,
                    auto_upscale=False, quality_mode=False, progress_callback=events.append)
                row.update(seconds=round(time.monotonic() - started, 2), note=note,
                           compliant=(manager._last_instruction_compliance or {}).get("compliant"),
                           delivered=image is not None,
                           size=list(image.size) if image is not None else None,
                           models=[asdict(m) for m in execution.models],
                           progress_events=len(events))
                if image is not None:
                    image.save(out / f"{category}__qwen_ab.png")
                if mask is not None:
                    mask.save(out / f"{category}__qwen_ab_mask.png")
            except Exception as error:  # noqa: BLE001
                row.update(seconds=round(time.monotonic() - started, 2), delivered=False,
                           error=f"{type(error).__name__}: {error}",
                           models=[asdict(m) for m in execution.models])
            finally:
                end_execution(token)
                CURRENT["patch"] = False
                CURRENT["bigcanvas"] = False
            report["cases"].append(row)
            report["config_unchanged"] = sha(config_path) == initial_hash
            (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
            print("RESULT", json.dumps(row, ensure_ascii=False), flush=True)
    finally:
        ImgEditorManager._compose_generation_prompt = original_compose
        try:
            qwen_client.get_qwen_edit_model_config = original_qwen_config
        except NameError:
            pass
        es._SETTINGS_PATH = previous_path
        if started_comfy:
            comfy_launcher.stop()
    print("AB DONE config_unchanged=", sha(config_path) == initial_hash, flush=True)


if __name__ == "__main__":
    main()
