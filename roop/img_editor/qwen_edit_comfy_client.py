"""Local Qwen editing adapter with reversible geometry and shared job handling."""
from dataclasses import dataclass
import io
import math
from pathlib import Path
import time
import uuid
from typing import Optional, Tuple

from PIL import Image
import requests

from roop.comfy_workflows import get_comfyui_url
from roop.img_editor.comfy_progress import (
    new_client_id, stop_comfy_prompt, wait_for_comfy_image,
)
from roop.img_editor.edit_execution import allow_model, record_execution
from roop.img_editor.gen_prompt_config import get_qwen_edit_model_config
from roop.img_editor.reference_canvas import prepare_reference_canvas


@dataclass
class GenResult:
    image: Image.Image
    time_taken: float = 0.0


def get_project_root():
    return str(Path(__file__).resolve().parents[2])


class QwenEditComfyClient:
    def __init__(self):
        self._loaded = False
        self._model_paths = {}

    def is_available(self):
        try:
            settings = get_qwen_edit_model_config(getattr(self, "_qwen_version", "q3"))
            return requests.get(
                f"{get_comfyui_url()}/system_stats",
                timeout=float(settings["availability_timeout_seconds"]),
            ).status_code == 200
        except (OSError, ValueError, KeyError, requests.RequestException):
            return False

    def get_model_paths(self, qwen_version: str = "q3") -> dict:
        settings = get_qwen_edit_model_config(qwen_version)
        base = Path(get_project_root()) / settings["models_dir"]
        model = settings["model"]
        return {
            "qwen_image": str(base / model["model_file"]),
            "qwen_clip": str(base / model["clip_file"]),
            "vae": str(base / model["vae_file"]),
            "qwen_version": qwen_version,
        }

    def check_models(self, qwen_version: str = "q3") -> Tuple[bool, str]:
        paths = self.get_model_paths(qwen_version)
        missing = [f"{name}: {path}" for name, path in paths.items()
                   if name != "qwen_version" and not Path(path).is_file()]
        if missing:
            return False, "Modelos faltantes:\n" + "\n".join(missing)
        self._model_paths = paths
        self._qwen_version = qwen_version
        return True, "Modelos OK"

    def load(self, progress_callback=None, qwen_version: str = "q3") -> Tuple[bool, str]:
        self._loaded = False
        try:
            ok, note = self.check_models(qwen_version)
            if not ok:
                return False, note
            if not self.is_available():
                return False, f"ComfyUI no disponible en {get_comfyui_url()}"
        except (OSError, ValueError, KeyError, TypeError) as error:
            return False, f"Configuración Qwen no válida: {error}"
        self._loaded = True
        return True, f"Qwen Image Edit ({qwen_version}) listo"

    def generate(
        self,
        image: Image.Image,
        prompt: str,
        num_inference_steps: Optional[int] = None,
        guidance_scale: Optional[float] = None,
        seed: Optional[int] = None,
        denoise: Optional[float] = None,
        progress_callback=None,
        cancel_check=None,
        **kwargs,
    ) -> Tuple[Optional[GenResult], str]:
        if not self._loaded:
            return None, "No cargado - llama a load() primero"

        started = time.monotonic()
        prompt_id = None
        prompt_done = False
        settings = None
        base_url = None
        try:
            # Snapshot the selected variant, not the mutable upload name.
            paths = dict(self._model_paths)
            version = paths["qwen_version"]
            settings = get_qwen_edit_model_config(version)
            model = settings["model"]
            names = {key: "/".join(Path(model[key]).parts[1:])
                     for key in ("model_file", "clip_file", "vae_file")}
            allowed, note = allow_model(names["model_file"])
            if not allowed:
                return None, note
            deadline = started + float(settings["generation_timeout_seconds"])

            def check_request():
                if cancel_check and cancel_check():
                    raise InterruptedError("Cancelado")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Timeout de generación Qwen")
                return remaining

            def request(method, endpoint, **arguments):
                remaining = check_request()
                result = getattr(requests, method)(
                    f"{base_url}/{endpoint}",
                    timeout=min(float(settings["request_timeout_seconds"]), remaining),
                    **arguments,
                )
                result.raise_for_status()
                return result

            check_request()
            steps = model["steps"] if model["fixed_sampling"] or num_inference_steps is None else num_inference_steps
            cfg = model["cfg"] if model["fixed_sampling"] or guidance_scale is None else guidance_scale
            strength = model["denoise"] if model["fixed_sampling"] or denoise is None else denoise
            if (type(steps) is not int or steps < 1
                    or not math.isfinite(float(cfg)) or float(cfg) <= 0
                    or not math.isfinite(float(strength)) or not 0 <= float(strength) <= 1):
                raise ValueError("Parámetros Qwen no válidos")
            actual_seed = seed if seed is not None else int(time.time()) % 1000000
            reference, mapping = prepare_reference_canvas(image, **settings["reference_canvas"])
            base_url = get_comfyui_url()
            client_id = new_client_id()
            input_name = f"{settings['upload_prefix']}_{client_id}.png"
            buffer = io.BytesIO()
            reference.save(buffer, "PNG")
            buffer.seek(0)
            uploaded = request(
                "post", "upload/image", files={"image": (input_name, buffer, "image/png")},
            ).json()
            name, subfolder = uploaded.get("name"), uploaded.get("subfolder") or ""
            if not isinstance(name, str) or not name or not isinstance(subfolder, str):
                raise ValueError("ComfyUI devolvió un nombre de upload inválido")
            input_name = "/".join(part for part in (subfolder.replace("\\", "/").strip("/"), name) if part)
            workflow = self._build_workflow(
                version, input_name, names, model, prompt, actual_seed,
                steps, float(cfg), float(strength), settings["output_prefix"],
            )
            check_request()
            requested_id = str(uuid.uuid4())
            try:
                queued = request(
                    "post", "prompt", json={"prompt": workflow, "client_id": client_id,
                                            "prompt_id": requested_id},
                ).json()
                prompt_id = queued.get("prompt_id") if isinstance(queued, dict) else None
                if not isinstance(prompt_id, str) or not prompt_id:
                    raise ValueError("ComfyUI no devolvió prompt_id")
            except (requests.RequestException, ValueError) as error:
                response = getattr(error, "response", None)
                if response is not None and 400 <= response.status_code < 500:
                    raise
                prompt_id = self._find_submitted_prompt(base_url, client_id, requested_id, settings)
                if not prompt_id:
                    raise RuntimeError(f"{error}; no se pudo confirmar la tarea client_id={client_id}") from error
                print(f"[QwenEdit] Acuse recuperado; continúa la tarea {prompt_id}", flush=True)
            print(f"[QwenEdit] {version}: {steps} pasos, CFG {cfg}; prompt={prompt_id}", flush=True)
            metadata, note = wait_for_comfy_image(
                base_url, prompt_id,
                timeout=check_request(),
                poll_interval=float(settings["poll_interval_seconds"]),
                steps_hint=steps,
                progress_callback=progress_callback,
                cancel_check=cancel_check,
                node_names={key: node["class_type"] for key, node in workflow.items()},
                client_id=client_id,
            )
            if metadata is None:
                raise RuntimeError(note)
            prompt_done = True
            response = request("get", "view", params={
                "filename": metadata["filename"],
                "subfolder": metadata.get("subfolder", ""),
                "type": metadata.get("type", "output"),
            })
            with Image.open(io.BytesIO(response.content)) as decoded:
                output = decoded.convert("RGB")
            # Qwen 2.1 chooses its own pixel budget; undo that scaling before padding.
            if output.size != mapping.canvas_size:
                output = output.resize(mapping.canvas_size, Image.Resampling.LANCZOS)
            output = mapping.restore(output)
            check_request()
            elapsed = time.monotonic() - started
            record_execution(f"Qwen Image Edit ({version})", names["model_file"])
            return GenResult(output, elapsed), f"OK ({elapsed:.1f}s)"
        except Exception as error:
            note = str(error)
            if prompt_id and not prompt_done:
                try:
                    stopped = stop_comfy_prompt(
                        base_url, prompt_id, timeout=float(settings["stop_timeout_seconds"]),
                    )
                    if not stopped:
                        note += "; ComfyUI sigue ocupado por esta tarea"
                except Exception as cleanup_error:
                    note += f"; no se pudo liberar esta tarea: {cleanup_error}"
            print(f"[QwenEdit] {note}", flush=True)
            return None, note

    @staticmethod
    def _find_submitted_prompt(base_url, client_id, requested_id, settings):
        """An accepted POST may lose its reply; search only our unique client_id."""
        deadline = time.monotonic() + float(settings["stop_timeout_seconds"])
        while time.monotonic() < deadline:
            try:
                response = requests.get(
                    f"{base_url}/queue",
                    timeout=min(float(settings["request_timeout_seconds"]), deadline - time.monotonic()),
                )
                response.raise_for_status()
                queue = response.json()
                for item in queue.get("queue_running", []) + queue.get("queue_pending", []):
                    if len(item) > 3 and isinstance(item[3], dict) and item[3].get("client_id") == client_id:
                        return item[1]
                remaining = deadline - time.monotonic()
                if remaining > 0:
                    history = requests.get(
                        f"{base_url}/history/{requested_id}",
                        timeout=min(float(settings["request_timeout_seconds"]), remaining),
                    )
                    history.raise_for_status()
                    if requested_id in history.json():
                        return requested_id
            except (requests.RequestException, ValueError, TypeError) as error:
                print(f"[QwenEdit] Recuperación del acuse: {error}", flush=True)
            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(min(float(settings["poll_interval_seconds"]), remaining))
        return None

    @staticmethod
    def _build_workflow(version, input_name, names, model, prompt, seed,
                        steps, cfg, denoise, output_prefix):
        graph = {
            "1": {"class_type": "LoadImage", "inputs": {"image": input_name, "upload": "image"}},
            "2": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": names["model_file"], "device": "default"}},
            "3": {"class_type": "CLIPLoader", "inputs": {"clip_name": names["clip_file"], "type": "qwen_image"}},
            "4": {"class_type": "VAELoader" if version == "qwen21" else "QwenVAELoader",
                  "inputs": {"vae_name": names["vae_file"]}},
        }
        if version == "qwen21":
            graph.update({
                "5": {"class_type": "TextEncodeQwenImage21", "inputs": {
                    "clip": ["3", 0], "prompt": prompt,
                    "negative_prompt": model["negative_prompt"], "vae": ["4", 0],
                    "resolution": model["resolution"], "images.image_1": ["1", 0],
                }},
                "6": {"class_type": "KSampler", "inputs": {
                    "model": ["2", 0], "positive": ["5", 0], "negative": ["5", 1],
                    "latent_image": ["5", 2], "seed": seed, "steps": steps, "cfg": cfg,
                    "sampler_name": model["sampler"], "scheduler": model["scheduler"], "denoise": denoise,
                }},
                "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["4", 0]}},
                "8": {"class_type": "SaveImage", "inputs": {"images": ["7", 0], "filename_prefix": output_prefix}},
            })
        else:
            graph.update({
                "5": {"class_type": "VAEEncode", "inputs": {"pixels": ["1", 0], "vae": ["4", 0]}},
                "6": {"class_type": "TextEncodeQwenImageEdit", "inputs": {
                    "clip": ["3", 0], "prompt": prompt, "vae": ["4", 0], "image": ["1", 0],
                }},
                "7": {"class_type": "TextEncodeQwenImageEdit", "inputs": {
                    "clip": ["3", 0], "prompt": model["negative_prompt"], "vae": ["4", 0], "image": None,
                }},
                "8": {"class_type": "KSampler", "inputs": {
                    "model": ["2", 0], "positive": ["6", 0], "negative": ["7", 0],
                    "latent_image": ["5", 0], "seed": seed, "steps": steps, "cfg": cfg,
                    "sampler_name": model["sampler"], "scheduler": model["scheduler"], "denoise": denoise,
                }},
                "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["4", 0]}},
                "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": output_prefix}},
            })
        return graph

    def unload(self):
        self._loaded = False


_client = None


def get_qwen_edit_comfy_client() -> QwenEditComfyClient:
    global _client
    if _client is None:
        _client = QwenEditComfyClient()
    return _client


def is_qwen_edit_available() -> bool:
    return get_qwen_edit_comfy_client().is_available()
