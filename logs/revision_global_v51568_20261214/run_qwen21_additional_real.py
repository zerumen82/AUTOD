"""Muestras reales del cliente Qwen 2.1; no prueban el manager ni el default Auto."""
import hashlib
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                  HF_HUB_DISABLE_TELEMETRY="1", DO_NOT_TRACK="1")

from PIL import Image
import requests
from roop.img_editor.qwen_edit_comfy_client import QwenEditComfyClient

OUT = Path(__file__).parent / "qwen21_additional_real"
SOURCE = ROOT / "diagnostics/out/editor_camera_neutral_20261110/before.png"
CASES = (
    ("features", "Change the astronaut's hair to black"),
    ("material", "Change the astronaut suit to blue velvet"),
    ("remove", "Remove the black helmet from the photo"),
)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    OUT.mkdir(exist_ok=False)
    config = ROOT / "config/editor_selection.json"
    config_hash = sha(config)
    source = Image.open(SOURCE).convert("RGB")
    source.save(OUT / "source.png")
    client = QwenEditComfyClient()
    ok, note = client.load(qwen_version="qwen21")
    if not ok:
        raise RuntimeError(note)
    manifest = {
        "scope": "real direct client inference; no editor integration or user visual PASS",
        "source": str(SOURCE), "source_sha256": sha(SOURCE),
        "client_sha256": sha(ROOT / "roop/img_editor/qwen_edit_comfy_client.py"),
        "config_sha256_before": config_hash,
        "model_files": client.get_model_paths("qwen21"),
        "system_stats": requests.get("http://127.0.0.1:8188/system_stats", timeout=10).json(),
        "cases": [],
    }
    try:
        for name, prompt in CASES:
            queue = requests.get("http://127.0.0.1:8188/queue", timeout=10).json()
            if queue.get("queue_running") or queue.get("queue_pending"):
                raise RuntimeError("Cola ocupada: se detiene el diagnóstico sin interrumpir trabajos")
            started = time.monotonic()
            result, note = client.generate(source.copy(), prompt, seed=424242,
                                           num_inference_steps=8)
            row = {"case": name, "prompt": prompt, "seed": 424242,
                   "seconds": round(time.monotonic() - started, 2), "note": note,
                   "queue_before": queue, "delivered": result is not None}
            if result is not None:
                path = OUT / f"{name}.png"
                result.image.save(path)
                row.update(output=str(path), size=list(result.image.size), sha256=sha(path))
            manifest["cases"].append(row)
            (OUT / "report.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
            print(json.dumps(row, ensure_ascii=False), flush=True)
            if result is None:
                raise RuntimeError(note)
    finally:
        manifest["config_sha256_after"] = sha(config)
        manifest["config_unchanged"] = sha(config) == config_hash
        (OUT / "report.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
