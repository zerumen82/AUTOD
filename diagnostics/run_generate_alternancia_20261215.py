"""Alternancia real (plan Codex): un render Generate con Comfy 0.48.2.

Usa el launcher actual (sin --normalvram) y el cliente real de Generate
con el motor por defecto de config. Sin NSFW, sin rewriter, semilla fija.
No toca config de producción; para ComfyUI propio al terminar.
"""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", NO_ALBUMENTATIONS_UPDATE="1")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import requests  # noqa: E402
import torch  # noqa: E402

PROMPT = "a red lighthouse on a rocky shore at sunset, photorealistic, detailed"
SEED = 424242


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    out = ROOT / "logs/alternancia_v51571_20261215"
    out.mkdir(parents=True, exist_ok=True)
    torch.set_num_threads(4)
    from roop.comfy_workflows import get_comfyui_url
    from roop.img_editor.flux_gen_comfy_client import (
        get_default_generation_engine,
        get_flux_gen_client,
    )
    from ui.tabs import comfy_launcher

    base = get_comfyui_url()
    config_path = ROOT / "config/editor_selection.json"
    initial_hash = sha(config_path)
    engine = get_default_generation_engine()
    report = dict(engine=engine, prompt=PROMPT, seed=SEED, started_comfy=False)
    started_comfy = False
    started = time.monotonic()
    try:
        if not comfy_launcher.is_port_in_use(8188):
            ok, msg, _port = comfy_launcher.start(directly_run=True)
            assert ok, msg
            started_comfy = True
            report["started_comfy"] = True
            deadline = time.monotonic() + 240
            while time.monotonic() < deadline:
                try:
                    requests.get(f"{base}/queue", timeout=10)
                    break
                except requests.RequestException:
                    time.sleep(3)
        queue = requests.get(f"{base}/queue", timeout=10).json()
        assert not queue.get("queue_running") and not queue.get("queue_pending"), "Queue occupied"
        client = get_flux_gen_client()
        ok, msg = client.load(engine)
        report["load"] = [bool(ok), str(msg)]
        assert ok, msg
        result, gmsg = client.generate_ai(
            prompt=PROMPT,
            width=768,
            height=768,
            prompt_modifiers={
                "image_type": "photoreal",
                "lighting": "natural",
                "framing": "auto",
                "skin_finish": "detailed",
                "color_grade": "auto",
                "use_rewriter": False,
            },
            enhance_quality=False,
            seed=SEED,
            inject_nsfw=False,
            enhance_tier="hd",
        )
        report["seconds"] = round(time.monotonic() - started, 2)
        report["message"] = str(gmsg)
        report["delivered"] = result is not None
        if result is not None:
            path = out / "generate_lighthouse.png"
            result.image.save(path)
            report["file"] = str(path.relative_to(ROOT))
            report["sha256"] = sha(path)
            report["size"] = list(result.image.size)
        queue = requests.get(f"{base}/queue", timeout=10).json()
        report["queue_clean_after"] = not queue.get("queue_running") and not queue.get("queue_pending")
    except Exception as error:  # noqa: BLE001
        report["seconds"] = round(time.monotonic() - started, 2)
        report["delivered"] = False
        report["error"] = f"{type(error).__name__}: {error}"
    finally:
        report["config_unchanged"] = sha(config_path) == initial_hash
        (out / "report.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print("RESULT", json.dumps(report, ensure_ascii=False), flush=True)
        if started_comfy:
            comfy_launcher.stop()
    print("ALTERNANCIA DONE", flush=True)


if __name__ == "__main__":
    main()
