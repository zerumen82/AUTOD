"""Real selector + Qwen regional edits; all masks/IDs come from the actual selector."""
import argparse
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import sys
import time

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", NO_ALBUMENTATIONS_UPDATE="1")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402
import requests  # noqa: E402
from roop.comfy_workflows import get_comfyui_url  # noqa: E402
from roop.img_editor import element_selection as es  # noqa: E402
from roop.img_editor.edit_execution import begin_execution, end_execution  # noqa: E402
from roop.img_editor.img_editor_manager import ImgEditorManager  # noqa: E402


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    queue_url = get_comfyui_url() + "/queue"
    initial = requests.get(queue_url, timeout=10).json()
    assert not initial.get("queue_running") and not initial.get("queue_pending"), "Queue occupied"
    source_path = ROOT / "diagnostics/out/editor_camera_neutral_20261110/before.png"
    source = Image.open(source_path).convert("RGB")
    source.save(args.output / "source.png")
    started = time.monotonic()
    analysis = es.analyze_elements(source)
    heads = [region for region in analysis.regions if region.kind == "head"]
    assert len(heads) == 1, f"Expected one measured head, got {len(heads)}"
    target = heads[0]
    target.mask.save(args.output / "measured_head.png")
    config_path = ROOT / "config/editor_selection.json"
    before_hash = sha(config_path)
    report = dict(source=str(source_path), source_sha256=sha(source_path),
        analysis_message=analysis.message, analysis_seconds=time.monotonic() - started,
        measured_id=target.id, measured_box=target.bbox, cases=[],
        code_snapshot={name: sha(ROOT / name) for name in (
            "roop/img_editor/selected_region_edit.py", "roop/img_editor/img_editor_manager.py",
            "roop/img_editor/qwen_edit_comfy_client.py", "roop/img_editor/gen_prompt_config.py",
            "config/model_configs.json", "config/editor_selection.json", "ui/tabs/img_editor/ui.py",
            "ui/tabs/img_editor/events.py")})
    manager = ImgEditorManager()
    for mode in ("painted", "detected"):
        queue = requests.get(queue_url, timeout=10).json()
        assert not queue.get("queue_running") and not queue.get("queue_pending"), "Queue occupied"
        options = dict(mask_image=target.mask, mask_mode="manual") if mode == "painted" else dict(
            selection_analysis=analysis, selected_region_ids=[target.id])
        events = []
        execution, token = begin_execution("qwen_edit")
        started = time.monotonic()
        try:
            output, note, effective = manager.generate_intelligent(
                source, "Change the astronaut's hair to black", engine="qwen_edit", seed=424242,
                quality_mode=False, auto_upscale=False, enhance_faces=False, use_rewriter=False,
                progress_callback=events.append, **options)
            assert output is not None and effective is not None, note
            output.save(args.output / f"{mode}.png")
            effective.save(args.output / f"{mode}_mask.png")
            allowed = np.asarray(effective.convert("L")) > 0
            changed = np.any(np.asarray(output) != np.asarray(source), axis=2)
            row = dict(mode=mode, seconds=time.monotonic() - started, note=note,
                       size=list(output.size), changed_inside=int((changed & allowed).sum()),
                       changed_outside=int((changed & ~allowed).sum()),
                       models=[asdict(model) for model in execution.models], progress_events=len(events))
            report["cases"].append(row)
            assert output.size == source.size and row["changed_inside"] > 0
            assert row["changed_outside"] == 0, row
            assert row["models"] and "qwen21" in row["models"][0]["engine"]
            print(json.dumps(row, ensure_ascii=False), flush=True)
        finally:
            end_execution(token)
            report.update(config_unchanged=sha(config_path) == before_hash,
                          config_sha256_before=before_hash, config_sha256_after=sha(config_path))
            (args.output / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
