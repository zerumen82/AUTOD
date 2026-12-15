"""Compare a real editor engine with process-local settings, never writing production JSON."""
import argparse
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import sys
import time

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ["NO_ALBUMENTATIONS_UPDATE"] = "1"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402
import requests  # noqa: E402

SOURCE = ROOT / "diagnostics/out/editor_zone_real_20261214/v51564/source.png"
PROMPT = "la mujer debe ir sin zapatos"
SCOPE = "clothing"
SEED = 424242


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", required=True)
    parser.add_argument("--qwen-version")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--source", default=str(SOURCE), type=Path)
    args = parser.parse_args()
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=False)
    config_path = ROOT / "config/editor_selection.json"
    initial_hash = digest(config_path)
    settings = json.loads(config_path.read_text(encoding="utf-8"))
    if args.qwen_version:
        settings["edit"]["qwen_version"] = args.qwen_version
    isolated = args.output / "editor_selection.isolated.json"
    isolated.write_text(json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8")

    from roop.img_editor import element_selection
    from roop.img_editor.edit_execution import begin_execution, end_execution
    from roop.img_editor.img_editor_manager import ImgEditorManager
    from roop.comfy_workflows import get_comfyui_url
    from roop.core import APP_VERSION

    queue = requests.get(f"{get_comfyui_url()}/queue", timeout=10).json()
    if queue.get("queue_running") or queue.get("queue_pending"):
        raise RuntimeError("Cola ocupada: no se lanza el diagnóstico")
    previous_path = element_selection._SETTINGS_PATH
    element_selection._SETTINGS_PATH = isolated
    events = []
    source = Image.open(args.source).convert("RGB")
    source.save(args.output / "source.png")
    row = {
        "version": APP_VERSION, "engine": args.engine, "qwen_version": args.qwen_version,
        "source": str(args.source.resolve()), "source_sha256": digest(args.source),
        "prompt": PROMPT, "seed": SEED, "queue_before": queue,
        "code_snapshot": {name: digest(ROOT / name) for name in (
            "roop/img_editor/qwen_edit_comfy_client.py",
            "roop/img_editor/img_editor_manager.py", "roop/img_editor/gen_prompt_config.py",
            "roop/img_editor/selected_region_edit.py", "ui/tabs/img_editor/ui.py",
            "config/model_configs.json")},
    }
    execution, token = begin_execution(args.engine)
    started = time.monotonic()
    try:
        manager = ImgEditorManager()
        result, note, mask = manager.generate_intelligent(
            source, PROMPT, engine=args.engine, scope_hint=SCOPE, seed=SEED,
            use_semantic=False, use_rewriter=False, enhance_faces=False,
            auto_upscale=False, quality_mode=False, progress_callback=events.append)
        row.update(
            seconds=round(time.monotonic() - started, 2), note=note,
            compliant=(manager._last_instruction_compliance or {}).get("compliant"),
            delivered=result is not None, size=list(result.size) if result is not None else None,
            execution_models=[asdict(model) for model in execution.models],
            active_pass_budget=getattr(manager, "_active_pass_budget", None))
        if result is not None:
            result.save(args.output / "latest.png")
        if mask is not None:
            mask.save(args.output / "latest_mask.png")
        print("RESULT", json.dumps(row, ensure_ascii=False), flush=True)
        return 0 if result is not None else 1
    finally:
        end_execution(token)
        element_selection._SETTINGS_PATH = previous_path
        row.update(config_sha256_before=initial_hash, config_sha256_after=digest(config_path),
                   config_unchanged=digest(config_path) == initial_hash,
                   progress_events=len(events))
        (args.output / "report.json").write_text(json.dumps(row, indent=2, ensure_ascii=False), encoding="utf-8")
        (args.output / "progress.json").write_text(json.dumps(events, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
