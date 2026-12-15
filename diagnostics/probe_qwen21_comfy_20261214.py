"""Prueba directa del grafo Qwen-Image-2.1 Turbo en ComfyUI (formato API).

No toca el manager: manda un recorte real y la instruccion, y guarda lo que
devuelve el motor. Sirve para validar nodos y nombres de entrada antes de
integrarlo en el Image Editor.

Uso:
    venv/Scripts/python.exe -u diagnostics/probe_qwen21_comfy_20261214.py
"""
import io
import json
import time
from pathlib import Path

import requests
from PIL import Image

COMFY = "http://127.0.0.1:8188"
SOURCE = Path("diagnostics/out/editor_zone_real_20261214/v51564/source.png")
OUT = Path("logs/editor_zone_fix_20261214/qwen21")
PROMPT = "la mujer debe ir sin zapatos"
SEED = 424242
CROP = (300, 760, 620, 1060)


def post_prompt(workflow):
    r = requests.post(f"{COMFY}/prompt", json={"prompt": workflow}, timeout=60)
    if r.status_code != 200:
        raise SystemExit(f"Queue failed: {r.status_code} {r.text[:1500]}")
    return r.json()["prompt_id"]


def wait(pid, timeout=1200):
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(2)
        data = requests.get(f"{COMFY}/history/{pid}", timeout=30).json()
        if pid not in data:
            continue
        entry = data[pid]
        status = entry.get("status", {})
        if status.get("status_str") == "error":
            raise SystemExit(f"ComfyUI error: {json.dumps(status.get('messages'))[:2000]}")
        for node in entry.get("outputs", {}).values():
            for im in node.get("images", []):
                vr = requests.get(f"{COMFY}/view", params={
                    "filename": im["filename"],
                    "subfolder": im.get("subfolder", ""),
                    "type": im.get("type", "output"),
                }, timeout=60)
                return Image.open(io.BytesIO(vr.content)), round(time.time() - t0, 2)
    raise SystemExit("Timeout esperando la imagen")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    source = Image.open(SOURCE).convert("RGB")
    patch = source.crop(CROP)
    patch.save(OUT / "patch_in.png")
    buf = io.BytesIO()
    patch.save(buf, "PNG")
    buf.seek(0)
    requests.post(f"{COMFY}/upload/image",
                  files={"image": ("qwen21_probe.png", buf, "image/png")}, timeout=60)

    workflow = {
        "1": {"class_type": "LoadImage",
              "inputs": {"image": "qwen21_probe.png", "upload": "image"}},
        "2": {"class_type": "UnetLoaderGGUF",
              "inputs": {"unet_name": "qwen-image-2.1-turbo-Q4_K_M.gguf",
                         "device": "default"}},
        "3": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": "qwen3vl_8b_w4a8.safetensors",
                         "type": "qwen_image"}},
        "4": {"class_type": "VAELoader",
              "inputs": {"vae_name": "qwen_image_2.1_vae_bf16.safetensors"}},
        "5": {"class_type": "TextEncodeQwenImage21",
              "inputs": {"clip": ["3", 0], "prompt": PROMPT, "negative_prompt": "",
                         "vae": ["4", 0], "resolution": 1024,
                         "images.image_1": ["1", 0]}},
        "6": {"class_type": "KSampler",
              "inputs": {"model": ["2", 0], "positive": ["5", 0],
                         "negative": ["5", 1], "latent_image": ["5", 2],
                         "seed": SEED, "steps": 8, "cfg": 1.0,
                         "sampler_name": "euler", "scheduler": "simple",
                         "denoise": 1.0}},
        "7": {"class_type": "VAEDecode",
              "inputs": {"samples": ["6", 0], "vae": ["4", 0]}},
        "8": {"class_type": "SaveImage",
              "inputs": {"images": ["7", 0], "filename_prefix": "Qwen21_probe"}},
    }

    pid = post_prompt(workflow)
    print("queued", pid, flush=True)
    image, seconds = wait(pid)
    image.save(OUT / "patch_out.png")
    print(json.dumps({"seconds": seconds, "size": list(image.size)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
