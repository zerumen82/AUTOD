"""Qwen regional redo for local categories (Codex v5.1570 entrances).

features/clothing: detected selection of the measured region.
remove: described named-target removal (barefoot-style entrance).
Exterior verified against the delivered effective mask; production config untouched.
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

import numpy as np  # noqa: E402
import requests  # noqa: E402
import torch  # noqa: E402
from PIL import Image  # noqa: E402


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    out = ROOT / "logs/visual_matrix_v51570_20261214/regional_qwen"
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
    isolated = out / "editor_selection.qwen21.json"
    isolated.write_text(json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8")

    source_path = ROOT / "diagnostics/out/editor_camera_neutral_20261110/before.png"
    source = Image.open(source_path).convert("RGB")
    report = dict(source=str(source_path), source_sha256=sha(source_path), cases=[])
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
        queue = requests.get(f"{base}/queue", timeout=10).json()
        assert not queue.get("queue_running") and not queue.get("queue_pending"), "Queue occupied"

        previous = es._SETTINGS_PATH
        es._SETTINGS_PATH = isolated
        try:
            t0 = time.monotonic()
            analysis = es.analyze_elements(source)
            heads = [r for r in analysis.regions if r.kind == "head"]
            suits = [r for r in analysis.regions if "spacesuit" in (r.label or "")]
            assert len(heads) == 1 and len(suits) == 1, [(r.id, r.kind, r.label) for r in analysis.regions]
            print("ANALYSIS", analysis.message, round(time.monotonic() - t0, 1), flush=True)
            cases = [
                ("features", "Change the astronaut's hair to black",
                 dict(selection_analysis=analysis, selected_region_ids=[heads[0].id])),
                ("clothing", "Change the astronaut suit to blue",
                 dict(selection_analysis=analysis, selected_region_ids=[suits[0].id])),
                ("remove", "el casco negro debe desaparecer de la foto",
                 dict(scope_hint="clothing")),
            ]
            manager = ImgEditorManager()
            for category, prompt, options in cases:
                queue = requests.get(f"{base}/queue", timeout=10).json()
                assert not queue.get("queue_running") and not queue.get("queue_pending"), "Queue occupied"
                events = []
                execution, token = begin_execution("qwen_edit")
                started = time.monotonic()
                row = dict(category=category, prompt=prompt, seed=424242,
                           entrance="detected" if "selection_analysis" in options else "described-target")
                try:
                    image, note, mask = manager.generate_intelligent(
                        source, prompt, engine="qwen_edit", seed=424242,
                        use_semantic=False, use_rewriter=False, enhance_faces=False,
                        auto_upscale=False, quality_mode=False,
                        progress_callback=events.append, **options)
                    row.update(seconds=round(time.monotonic() - started, 2), note=note,
                               compliant=(manager._last_instruction_compliance or {}).get("compliant"),
                               delivered=image is not None,
                               size=list(image.size) if image is not None else None,
                               models=[asdict(m) for m in execution.models],
                               progress_events=len(events))
                    if image is not None:
                        image.save(out / f"{category}__qwen_regional.png")
                    if mask is not None:
                        mask.save(out / f"{category}__qwen_regional_mask.png")
                        if image is not None and image.size == source.size:
                            inside = np.asarray(mask.convert("L")) > 0
                            changed = np.any(np.asarray(image) != np.asarray(source), axis=2)
                            row["changed_inside"] = int((changed & inside).sum())
                            row["changed_outside"] = int((changed & ~inside).sum())
                except Exception as error:  # noqa: BLE001
                    row.update(seconds=round(time.monotonic() - started, 2), delivered=False,
                               error=f"{type(error).__name__}: {error}",
                               models=[asdict(m) for m in execution.models])
                finally:
                    end_execution(token)
                report["cases"].append(row)
                report["config_unchanged"] = sha(config_path) == initial_hash
                (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
                print("RESULT", json.dumps(row, ensure_ascii=False), flush=True)
        finally:
            es._SETTINGS_PATH = previous
    finally:
        if started_comfy:
            comfy_launcher.stop()
    print("REGIONAL DONE config_unchanged=", sha(config_path) == initial_hash, flush=True)


if __name__ == "__main__":
    main()
