import os
import re
import subprocess
import tempfile
import time
from PIL import Image
import numpy as np
import cv2
import roop.globals

from roop.utils import get_vram_gb
from roop.output_paths import get_animate_output_dir

def get_project_root():
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def get_models_dir():
    return os.path.join(get_project_root(), "ui", "tob", "ComfyUI", "models", "diffusion_models")

class AnimateManager:
    def __init__(self):
        self.face_swapper = None
        self.face_analyzer = None
        self._models_cache = {}  # cache for _check_models results
        self._models_cache_time = 0
        self._rewrite_cache = {}  # cache for rewrite_prompt results

    def _emit_progress(self, callback, message):
        if callback is None:
            return
        try:
            callback(message)
        except Exception as e:
            print(f"[AnimateManager] Progress callback error: {e}")

    def _check_models(self, engine):
        # Cache: avoid re-walking the filesystem on every call (CPU saturation).
        import time as _t
        now = _t.time()
        cache_key = engine
        if cache_key in self._models_cache and (now - self._models_cache_time) < 60:
            return self._models_cache[cache_key]
        available = []
        model_files = []
        models_dir = get_models_dir()
        if os.path.exists(models_dir):
            for root, dirs, files in os.walk(models_dir):
                available.extend(d.lower() for d in dirs)
                for f in files:
                    if f.endswith((".gguf", ".safetensors")):
                        available.append(f.lower())
                        model_files.append(os.path.join(root, f).lower())
        unet_dir = os.path.join(os.path.dirname(models_dir), "unet")
        if os.path.exists(unet_dir):
            for root, dirs, files in os.walk(unet_dir):
                for f in files:
                    if f.endswith(".gguf"):
                        available.append(f.lower())
                        model_files.append(os.path.join(root, f).lower())
        if engine == "framepack":
            needed = []
        elif engine == "wan_video":
            needed = ["wan2.2", "wan2_2", "wan2.1", "wan2_1"]
        elif engine == "svd_turbo":
            needed = ["svd", "stablevideo"]
        elif engine == "ltx2_audio":
            from roop.animate import ltx2_audio
            _res = [f"LTX-2: {name}" for name in ltx2_audio.missing_models()]
            self._models_cache[cache_key] = _res
            self._models_cache_time = now
            return _res
        elif engine == "ltx_video":
            needed = ["ltx"]
        else:
            needed = []
        if engine == "wan_video":
            # Una carpeta llamada Wan no es un modelo. Antes bastaba el nombre del
            # directorio vacío tras una descarga interrumpida y el UI lanzaba un
            # workflow condenado a fallar. Exigir pesos reales y VAE real.
            has_wan_weights = any(
                any(n in path for n in needed) for path in model_files
            )
            vae_dir = os.path.join(os.path.dirname(models_dir), "vae")
            has_wan_vae = False
            if os.path.isdir(vae_dir):
                has_wan_vae = any(
                    "wan" in name.lower() and name.lower().endswith(".safetensors")
                    for name in os.listdir(vae_dir)
                )
            missing = []
            if not has_wan_weights:
                missing.append("pesos Wan 2.2/2.1 (GGUF o safetensors)")
            if not has_wan_vae:
                missing.append("VAE Wan")
        elif engine == "framepack":
            missing = []
        else:
            missing = [n for n in needed if not any(n in a for a in available)]
        self._models_cache[cache_key] = missing
        self._models_cache_time = now
        return missing

    def resolve_params(self, engine, motion=127, frames=33, fps=16, magnitude=0.5, steps=None, cfg=None):
        base = {
            "engine": engine,
            "motion": int(64 + (magnitude * 192)),
            "frames": frames,
            "fps": fps,
            "steps": steps if steps is not None else int(15 + (magnitude * 10)),
            "cfg": cfg if cfg is not None else 3.5 + (magnitude * 2.0)
        }

        if engine == "framepack":
            if steps is None:
                base["steps"] = int(25 + (magnitude * 10))
            if cfg is None:
                base["cfg"] = 4.5 + (magnitude * 2.0)
        elif engine == "wan_video":
            if steps is None:
                base["steps"] = int(20 + (magnitude * 15))
            if cfg is None:
                base["cfg"] = 4.0 + (magnitude * 2.0)
        elif engine == "svd_turbo":
            if steps is None:
                base["steps"] = int(4 + (magnitude * 4))
            if cfg is None:
                base["cfg"] = 1.5 + (magnitude * 1.5)
        elif engine == "ltx2_audio":
            # Destilado: 8 pasos y CFG 1,0 medidos; 25 fps es la tasa nativa del
            # audio de LTX-2 y los fotogramas deben ser múltiplo de 8 más 1.
            # El grafo fija estos valores incluso si la UI genérica envía otros.
            # Mantener el informe de parámetros igual que la ejecución real.
            from roop.animate import ltx2_audio
            base["steps"] = ltx2_audio.DISTILLED_STEPS
            base["cfg"] = ltx2_audio.DISTILLED_CFG
            base["fps"] = ltx2_audio.DEFAULT_FPS
            base["frames"] = ltx2_audio.fit_frames(frames)

        vram_gb = get_vram_gb()
        if vram_gb > 0 and vram_gb <= 8:
            if engine == "wan_video":
                # Wan TI2V puede trabajar con offload, pero en una RTX de 8 GB
                # 81 frames/28 pasos provoca picos de VRAM, swaps y bloqueos.
                # La duración se obtiene por bloques AR, no agrandando un único
                # latente: mantiene el pico comparable a FramePack.
                if base["frames"] > 49:
                    base["frames"] = 49
                if base["steps"] > 20:
                    base["steps"] = 20
                if base["cfg"] > 4.5:
                    base["cfg"] = 4.5
            elif engine == "framepack":
                if base["frames"] > 49:
                    base["frames"] = 49
                if base["steps"] > 25:
                    base["steps"] = 25
            elif engine == "ltx2_audio":
                # 540p/97 fotogramas es la ruta medida en 8 GB; por encima de 8 GB
                # permite 720p (1280×704) que es la ruta natural y medido con
                # pagefile. No se recorta a 33 como los motores genéricos.
                if vram_gb > 8 and base["frames"] > 97:
                    base["frames"] = 97
            else:
                if base["frames"] > 33:
                    base["frames"] = 33
                if base["steps"] > 10:
                    base["steps"] = 10
            print(f"[AnimateManager] VRAM baja ({vram_gb}GB). Ajustando frames={base['frames']}, steps={base['steps']}.")

        print(f"[AnimateManager] Params: frames={base['frames']}, steps={base['steps']}, cfg={base['cfg']:.1f}")
        return base

    def _get_semantic_analyzer(self, full_ai: bool = False):
        if not hasattr(self, 'semantic_analyzer') or self.semantic_analyzer is None:
            from roop.img_editor.nlp.semantic_analyzer import get_semantic_analyzer
            self.semantic_analyzer = get_semantic_analyzer(full_ai=full_ai)
        return self.semantic_analyzer

    def rewrite_prompt(self, prompt, image_context=""):
        prompt = (prompt or "").strip()
        # Cache: avoid re-running NLP + translation for identical prompts (CPU).
        cache_key = (prompt, image_context)
        if cache_key in self._rewrite_cache:
            cached = self._rewrite_cache[cache_key]
            self._last_magnitude = cached.get("mag", 0.5)
            self._last_speech_intensity = cached.get("speech", 0.0)
            self._last_user_motion_prompt = cached["translated"]
            self._last_user_prompt_raw = prompt
            return cached.get("composed", "")
        from roop.img_editor.prompt_translator import translate_prompt
        translated = translate_prompt(prompt)

        mag = 0.5
        self._last_speech_intensity = 0.0
        try:
            nlp = self._get_semantic_analyzer()
            mag = nlp.get_magnitude(translated)
            if hasattr(nlp, "get_axis_scores"):
                axes = nlp.get_axis_scores(translated)
                pose_score = float(axes.get("pose", 0.0))
                if pose_score > 0.08:
                    mag = max(mag, 0.70 + pose_score * 0.15)
            self._last_magnitude = mag
            # v5.1141: get_speech_intensity NO existe en el analizador ligero (siempre 0.0 -> XTTS muerto).
            # Señal estructural: patrones de diálogo ya existentes en audio_pipeline (comillas /
            # que diga X / saying X). Sin voz detectada = 0.0, con diálogo = 1.0.
            try:
                from roop.animate.audio_pipeline import extract_speech_text
                speech = extract_speech_text(prompt) or extract_speech_text(translated)
                self._last_speech_intensity = 1.0 if speech else 0.0
            except Exception:
                self._last_speech_intensity = 0.0
            print(
                f"[AnimateManager] Semantic: Magnitude={mag:.2f}, "
                f"Speech={self._last_speech_intensity:.2f}"
            )
        except Exception as e:
            print(f"[AnimateManager] NLP Error: {e}. Fallback to 0.5")
            self._last_magnitude = 0.5

        composed = self._compose_motion_prompt(translated, mag=mag)
        print(f"[AnimateManager] Motion prompt: {composed[:120]}...")
        self._last_user_motion_prompt = translated
        self._last_user_prompt_raw = prompt
        # Cache the result to avoid re-running NLP + translation.
        self._rewrite_cache[cache_key] = {
            "mag": mag,
            "speech": self._last_speech_intensity,
            "composed": composed,
            "translated": translated,
        }
        # Limit cache size to avoid memory growth.
        if len(self._rewrite_cache) > 50:
            self._rewrite_cache.pop(next(iter(self._rewrite_cache)))
        return composed

    def _compose_motion_prompt(self, user_prompt: str, mag: float = 0.5) -> str:
        raw = (user_prompt or "natural motion").strip()
        # v5.1330: detectar intención de cámara medida e inyectar dirección explícita
        camera_direction = ""
        try:
            nlp = self._get_semantic_analyzer()
            if hasattr(nlp, "score_concepts"):
                scores = nlp.score_concepts(raw)
                camera_score = float(scores.get("camera_view", 0.0))
                if camera_score > 0.12:  # threshold similar to is_camera_view_request
                    # Extraer dirección de cámara del prompt traducido
                    if any(w in raw.lower() for w in ["left", "izquierda", "lado izquierdo"]):
                        camera_direction = "Camera moves from right to left (orbits left). "
                    elif any(w in raw.lower() for w in ["right", "derecha", "lado derecho"]):
                        camera_direction = "Camera moves from left to right (orbits right). "
                    elif any(w in raw.lower() for w in ["up", "arriba", "alto", "elevado", "high angle", "cenital"]):
                        camera_direction = "Camera moves upward to high angle (bird's eye). "
                    elif any(w in raw.lower() for w in ["down", "abajo", "bajo", "low angle", "contrapicado"]):
                        camera_direction = "Camera moves downward to low angle (worm's eye). "
                    elif any(w in raw.lower() for w in ["around", "alrededor", "orbit", "orbita"]):
                        camera_direction = "Camera orbits around the subject. "
                    elif any(w in raw.lower() for w in ["zoom", "acercar", "alejar", "dolly"]):
                        camera_direction = "Camera dollies in/out smoothly. "
                    else:
                        camera_direction = "Camera changes angle smoothly. "
        except Exception:
            pass

        if mag > 0.65:
            return (
                f"Instruction: Animate this exact photograph. "
                f"{camera_direction}"
                f"Follow this action and motion completely and obviously: {raw}. "
                f"Natural cinematic movement, obey the instruction as strongly as possible."
            )
        return (
            f"Instruction: Animate this exact photograph. "
            f"{camera_direction}"
            f"Apply this motion naturally: {raw}. "
            f"Smooth realistic movement while keeping the scene coherent."
        )

    def _split_motion_clauses(self, prompt):
        prompt = (prompt or "").strip()
        if not prompt:
            return []

        parts = re.split(
            r"\s*(?:,|;|\.|\band then\b|\bthen\b|\bafter that\b|\bluego\b|\by luego\b|\bdespues\b|\bdespués\b)\s*",
            prompt,
            flags=re.IGNORECASE
        )
        clauses = [p.strip() for p in parts if len(p.strip()) > 2]

        if len(clauses) <= 1 and re.search(r"\s+and\s+", prompt, flags=re.IGNORECASE):
            clauses = [p.strip() for p in re.split(r"\s+\band\b\s+", prompt, flags=re.IGNORECASE) if len(p.strip()) > 2]

        return clauses or [prompt]

    def _build_autoregressive_chunk_prompt(self, final_prompt, chunk_index, total_chunks):
        motion_prompt = getattr(self, "_last_user_motion_prompt", "") or final_prompt
        clauses = self._split_motion_clauses(motion_prompt)

        if len(clauses) >= total_chunks:
            start = int(chunk_index * len(clauses) / total_chunks)
            end = int((chunk_index + 1) * len(clauses) / total_chunks)
            end = max(start + 1, end)
            chunk_action = ", ".join(clauses[start:end])
        elif len(clauses) > 1:
            if chunk_index == 0:
                chunk_action = clauses[0]
            elif chunk_index == total_chunks - 1:
                chunk_action = f"continuing the motion, {clauses[-1]}"
            else:
                action_index = min(len(clauses) - 1, chunk_index)
                previous_action = clauses[max(0, action_index - 1)]
                chunk_action = f"{previous_action}, continuing with {clauses[action_index]}"
        elif total_chunks > 1:
            temporal_hints = [
                "",
                "continuing the natural flow,",
                "the scene unfolds further,",
                "progressing the moment,",
            ]
            hint = temporal_hints[min(chunk_index, len(temporal_hints) - 1)]
            chunk_action = f"{hint} {motion_prompt}".strip().lstrip(",").strip()
        else:
            chunk_action = motion_prompt

        return chunk_action.strip()

    def _extract_last_frame(self, video_path):
        cap = cv2.VideoCapture(video_path)
        last_frame = None
        while True:
            ret, frame = cap.read()
            if not ret:
                break
            last_frame = frame
        cap.release()
        if last_frame is None:
            return None
        rgb = cv2.cvtColor(last_frame, cv2.COLOR_BGR2RGB)
        return Image.fromarray(rgb)

    def _concat_video_chunks(self, chunk_paths, output_path, fps, preserve_audio=False):
        if not chunk_paths:
            return False

        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        if self._concat_video_chunks_ffmpeg(chunk_paths, output_path, fps, preserve_audio=preserve_audio):
            return True
        if preserve_audio:
            # Never report a silent OpenCV fallback as native audio success.
            return False

        first = cv2.VideoCapture(chunk_paths[0])
        width = int(first.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(first.get(cv2.CAP_PROP_FRAME_HEIGHT))
        first.release()
        if width <= 0 or height <= 0:
            return False

        writer = cv2.VideoWriter(output_path, cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height))
        if not writer.isOpened():
            print("[AnimateManager] OpenCV VideoWriter no disponible para concatenar MP4.")
            return False

        written = 0
        for chunk_index, chunk_path in enumerate(chunk_paths):
            cap = cv2.VideoCapture(chunk_path)
            frame_index = 0
            skip_first = chunk_index > 0
            while True:
                ret, frame = cap.read()
                if not ret:
                    break
                frame_index += 1
                if skip_first and frame_index == 1:
                    continue
                if frame.shape[1] != width or frame.shape[0] != height:
                    frame = cv2.resize(frame, (width, height), interpolation=cv2.INTER_AREA)
                writer.write(frame)
                written += 1
            cap.release()
        writer.release()

        valid = self._video_has_frames(output_path)
        print(f"[AnimateManager] Autoregressive concat: {len(chunk_paths)} chunks, {written} frames -> {output_path}")
        return written > 0 and valid

    def _concat_video_chunks_ffmpeg(self, chunk_paths, output_path, fps, preserve_audio=False):
        try:
            from roop.utils import get_ffmpeg_path
            ffmpeg = get_ffmpeg_path()

            cmd = [ffmpeg, "-hide_banner", "-y"]
            for chunk_path in chunk_paths:
                cmd.extend(["-i", chunk_path])

            filters = []
            labels = []
            for index in range(len(chunk_paths)):
                label = f"v{index}"
                if index == 0:
                    filters.append(f"[{index}:v]setpts=PTS-STARTPTS[{label}]")
                else:
                    filters.append(f"[{index}:v]trim=start_frame=1,setpts=PTS-STARTPTS[{label}]")
                labels.append(f"[{label}]")
                if preserve_audio:
                    cap = cv2.VideoCapture(chunk_paths[index])
                    try:
                        count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
                        rate = float(cap.get(cv2.CAP_PROP_FPS))
                    finally:
                        cap.release()
                    if count <= 1 or rate <= 0:
                        return False
                    start = 1.0 / rate if index else 0.0
                    filters.append(
                        f"[{index}:a]atrim=start={start:.9f}:end={count / rate:.9f},"
                        f"asetpts=PTS-STARTPTS[a{index}]"
                    )
                    labels.append(f"[a{index}]")
            outputs = "[outv][outa]" if preserve_audio else "[outv]"
            filter_complex = ";".join(filters) + ";" + "".join(labels) + (
                f"concat=n={len(chunk_paths)}:v=1:a={int(preserve_audio)}{outputs}"
            )

            cmd.extend([
                "-filter_complex", filter_complex,
                "-map", "[outv]",
                "-r", str(fps),
                "-c:v", "libx264",
                "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
                output_path
            ])

            if preserve_audio:
                cmd[-1:-1] = ["-map", "[outa]", "-c:a", "aac"]
            run_kwargs = {"capture_output": True, "text": True, "timeout": 600}
            if os.name == "nt":
                run_kwargs["creationflags"] = 0x08000000
                si = subprocess.STARTUPINFO(); si.dwFlags |= subprocess.STARTF_USESHOWWINDOW; si.wShowWindow = 0
                run_kwargs["startupinfo"] = si
            result = subprocess.run(cmd, **run_kwargs)
            if result.returncode != 0:
                print(f"[AnimateManager] FFmpeg concat failed: {result.stderr[-500:]}")
                return False

            if not self._video_has_frames(output_path):
                print("[AnimateManager] FFmpeg concat generó un vídeo ilegible.")
                return False

            print(f"[AnimateManager] Autoregressive concat via FFmpeg: {len(chunk_paths)} chunks -> {output_path}")
            return True
        except Exception as e:
            print(f"[AnimateManager] FFmpeg concat no disponible: {e}")
            return False

    def _video_has_frames(self, video_path):
        if not os.path.exists(video_path) or os.path.getsize(video_path) <= 0:
            return False
        cap = cv2.VideoCapture(video_path)
        try:
            return cap.isOpened() and int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) > 0
        finally:
            cap.release()

    def generate_video(self, image, prompt, engine="wan_video", motion_bucket=127, frames=33, fps=16,
                       face_stabilize=False, mask_image=None, mask_mode="global", mask_prompt="",
                       progress_callback=None, steps=None, cfg=None, autoregressive_chunks=1,
                       lora_name=None, lora_strength=1.0, add_mmaudio=False, audio_prompt="",
                       cancel_check=None):
        t0 = time.time()
        if image.mode != "RGB":
            image = image.convert("RGB")

        img_description = ""
        final_prompt = self.rewrite_prompt(prompt, image_context=img_description)
        magnitude = getattr(self, "_last_magnitude", 0.5)

        p = self.resolve_params(engine, motion_bucket, frames, fps, magnitude=magnitude, steps=steps, cfg=cfg)

        print(f"[AnimateManager] Engine={engine} Frames={p['frames']} FPS={p['fps']} Steps={p['steps']} CFG={p['cfg']} LoRA={lora_name}")

        missing = self._check_models(engine)
        if missing:
            return None, f"Faltan modelos para {engine}: {', '.join(missing)}"

        temp_dir = tempfile.gettempdir()
        img_path = os.path.join(temp_dir, f"anim_in_{int(t0)}.png")
        image.save(img_path)

        output_path = os.path.join(get_animate_output_dir(), f"video_{int(t0)}.mp4")

        if engine == "ltx2_audio":
            from roop.animate import ltx2_audio
            spec = ltx2_audio.resolve_generation(get_vram_gb(), p["frames"])
            chunks = max(1, int(autoregressive_chunks or 1))
            chunk_paths = []
            try:
                for index in range(chunks):
                    if cancel_check and cancel_check():
                        return None, "Animación cancelada"
                    # Keep global constraints and dialogue intact in every block.
                    # The last generated image supplies continuation context.
                    action = getattr(self, "_last_user_motion_prompt", "") or prompt
                    prompt_ltx = ltx2_audio.compose_prompt(action, audio_prompt)
                    print(f"[AnimateManager] LTX-2 prompt efectivo {index + 1}/{chunks}: {prompt_ltx}")
                    print(f"[AnimateManager] LTX-2: {spec['width']}x{spec['height']}, {p['frames']} frames, {spec['fps']} fps")
                    self._emit_progress(progress_callback, f"LTX-2: bloque {index + 1}/{chunks} (vídeo + audio nativo)...")
                    chunk_path = output_path if chunks == 1 else output_path.replace(".mp4", f"_chunk{index + 1:02d}.mp4")
                    path, message = ltx2_audio.generate(
                        img_path, prompt_ltx, chunk_path,
                        width=spec["width"], height=spec["height"],
                        frames=p["frames"], fps=spec["fps"],
                        progress=progress_callback, cancel_check=cancel_check,
                    )
                    if cancel_check and cancel_check():
                        return None, "Animación cancelada"
                    if not path or not self._video_has_frames(path):
                        return None, f"Bloque {index + 1}/{chunks}: {message}"
                    chunk_paths.append(path)
                    if index < chunks - 1:
                        last_frame = self._extract_last_frame(path)
                        if last_frame is None:
                            return None, f"No se pudo leer el último fotograma del bloque {index + 1}"
                        last_frame.save(img_path)
                if chunks > 1:
                    self._emit_progress(progress_callback, "Uniendo bloques LTX-2 con su audio...")
                    if not self._concat_video_chunks(chunk_paths, output_path, spec["fps"], preserve_audio=True):
                        return None, "No se pudieron unir los bloques con audio; se conservan los bloques generados"
                if cancel_check and cancel_check():
                    return None, "Animación cancelada"
                note = ""
                if face_stabilize:
                    self._emit_progress(progress_callback, "Estabilizando rostro...")
                    try:
                        stable = self.apply_face_stabilize(output_path, image, preserve_audio=True,
                                                           cancel_check=cancel_check)
                    except Exception as exc:
                        print(f"[Stabilize] Se conserva la animación original: {exc}")
                        stable = output_path
                    if cancel_check and cancel_check():
                        return None, "Animación cancelada"
                    note = ", rostro estabilizado" if stable != output_path else ", estabilización no aplicada"
                    output_path = stable
                return output_path, f"OK ({time.time() - t0:.0f}s, {chunks} bloque(s), vídeo + audio nativo LTX-2{note})"
            except Exception as exc:
                return None, f"Error LTX-2: {exc}"

        try:
            from animate_photo import AnimatePhoto
            animator = AnimatePhoto()
            autoregressive_chunks = max(1, int(autoregressive_chunks or 1))

            if engine in ("framepack", "wan_video") and autoregressive_chunks > 1:
                # FramePack también admite continuar desde el último frame. Antes
                # el control AR de su propia interfaz se ignoraba y siempre salía
                # un único bloque corto; ambos motores comparten ahora la misma
                # continuidad y concat segura.
                print(f"[AnimateManager] Autoregressive mode ({engine}): {autoregressive_chunks} chunks x {p['frames']} frames")
                chunk_paths = []
                current_image = image
                for chunk_index in range(autoregressive_chunks):
                    if cancel_check and cancel_check():
                        elapsed = time.time() - t0
                        return None, f"Cancelado tras {elapsed:.0f}s"
                    chunk_path = output_path.replace(".mp4", f"_chunk{chunk_index + 1:02d}.mp4")
                    chunk_prompt = self._build_autoregressive_chunk_prompt(
                        final_prompt, chunk_index, autoregressive_chunks
                    )
                    self._emit_progress(progress_callback, f"Generando bloque AR {chunk_index + 1}/{autoregressive_chunks}...")
                    ok = animator.animate_image(
                        image_pil=current_image, prompt=chunk_prompt,
                        output_path=chunk_path, model=engine,
                        frames=p["frames"], fps=p["fps"], steps=p["steps"], cfg=p["cfg"],
                        lora_name=lora_name, lora_strength=lora_strength,
                        progress_callback=progress_callback, cancel_check=cancel_check,
                    )
                    if cancel_check and cancel_check():
                        elapsed = time.time() - t0
                        return None, f"Cancelado tras {elapsed:.0f}s"
                    if not ok or not self._video_has_frames(chunk_path):
                        elapsed = time.time() - t0
                        return None, f"Error en chunk AR {chunk_index + 1}/{autoregressive_chunks} tras {elapsed:.0f}s"
                    chunk_paths.append(chunk_path)
                    if chunk_index < autoregressive_chunks - 1:
                        self._emit_progress(progress_callback, f"Preparando continuidad desde el bloque {chunk_index + 1}...")
                        current_image = self._extract_last_frame(chunk_path)
                        if current_image is None:
                            elapsed = time.time() - t0
                            return None, f"No se pudo extraer último frame del chunk {chunk_index + 1} tras {elapsed:.0f}s"
                self._emit_progress(progress_callback, "Uniendo bloques AR...")
                ok = self._concat_video_chunks(chunk_paths, output_path, p["fps"])
            elif engine == "framepack":
                self._emit_progress(progress_callback, "Generando animación con FramePack...")
                ok = animator.animate_image(
                    image_pil=image, prompt=final_prompt,
                    output_path=output_path, model="framepack",
                    frames=p["frames"], fps=p["fps"],
                    steps=p["steps"], cfg=p["cfg"],
                    progress_callback=progress_callback,
                    cancel_check=cancel_check,
                )
            else:
                self._emit_progress(progress_callback, "Generando animación...")
                ok = animator.animate_image(
                    image_pil=image, prompt=final_prompt,
                    output_path=output_path, model=engine,
                    frames=p["frames"], fps=p["fps"],
                    steps=p["steps"], cfg=p["cfg"],
                    lora_name=lora_name, lora_strength=lora_strength,
                    progress_callback=progress_callback,
                    cancel_check=cancel_check,
                )
            if ok and os.path.exists(output_path):
                if face_stabilize:
                    self._emit_progress(progress_callback, "Estabilizando rostro...")
                    output_path = self.apply_face_stabilize(output_path, image)
                audio_note = ""
                if add_mmaudio:
                    from roop.animate.audio_pipeline import apply_animate_audio
                    speech_i = getattr(self, "_last_speech_intensity", 0.0)
                    user_raw = getattr(self, "_last_user_prompt_raw", prompt)
                    output_path, audio_msg = apply_animate_audio(
                        output_path,
                        user_prompt=audio_prompt or user_raw,
                        motion_prompt=final_prompt,
                        speech_intensity=speech_i,
                        progress_callback=progress_callback,
                    )
                    if audio_msg:
                        audio_note = f" | {audio_msg}"
                elapsed = time.time() - t0
                return output_path, f"OK ({elapsed:.0f}s){audio_note}"
            elapsed = time.time() - t0
            return None, f"Error en generación tras {elapsed:.0f}s"
        except Exception as e:
            return None, f"Error: {str(e)}"

    def _init_face_tools(self):
        if self.face_analyzer is not None and self.face_swapper is not None and self.face_swapper.model is not None:
            return True
        try:
            from roop.face_util import get_face_analyser
            from roop.processors.FaceSwap import FaceSwap
            import torch
            self.face_analyzer = get_face_analyser()
            self.face_swapper = FaceSwap()
            self.face_swapper.Initialize({'devicename': 'cuda' if torch.cuda.is_available() else 'cpu'})
            return self.face_analyzer is not None and self.face_swapper.model is not None
        except Exception as e:
            print(f"[AnimateManager] Face init: {e}")
            return False

    def apply_face_stabilize(self, video_path, original_image, preserve_audio=False, cancel_check=None):
        from roop.faceswap_config import get_faceswap_config
        from roop.utils import get_ffmpeg_path

        if not self._init_face_tools():
            return video_path
        source_faces = self.face_analyzer.get(cv2.cvtColor(np.array(original_image), cv2.COLOR_RGB2BGR))
        if not source_faces:
            return video_path
        source = max(source_faces, key=lambda f: (f.bbox[2]-f.bbox[0])*(f.bbox[3]-f.bbox[1]))
        threshold = float(get_faceswap_config()["source_identity_similarity_threshold"])
        with tempfile.TemporaryDirectory(dir=os.path.dirname(os.path.abspath(video_path))) as work:
            silent = os.path.join(work, "frames.mp4")
            cap = cv2.VideoCapture(video_path)
            writer = None
            changed = 0
            written = 0
            try:
                if not cap.isOpened():
                    return video_path
                total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
                fps = cap.get(cv2.CAP_PROP_FPS)
                size = tuple(int(cap.get(prop)) for prop in (cv2.CAP_PROP_FRAME_WIDTH, cv2.CAP_PROP_FRAME_HEIGHT))
                writer = cv2.VideoWriter(silent, cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
                if not writer.isOpened():
                    return video_path
                while not (cancel_check and cancel_check()):
                    ok, frame = cap.read()
                    if not ok:
                        break
                    faces = self.face_analyzer.get(frame)
                    if faces:
                        scores = [float(np.dot(source.normed_embedding, face.normed_embedding)) for face in faces]
                        best = int(np.argmax(scores))
                        if scores[best] >= threshold:
                            swapped = self.face_swapper.Run(source, faces[best], frame, paste_back=True)
                            if swapped is not None and not np.array_equal(swapped, frame):
                                frame = swapped
                                changed += 1
                    writer.write(frame)
                    written += 1
            finally:
                cap.release()
                if writer is not None:
                    writer.release()
            if not changed or (total > 0 and written != total) or (cancel_check and cancel_check()):
                return video_path
            muxed = os.path.join(work, "result.mp4")
            cmd = [get_ffmpeg_path(), "-hide_banner", "-y", "-i", silent, "-i", video_path,
                   "-map", "0:v:0", "-map", "1:a:0" if preserve_audio else "1:a:0?",
                   "-c:a", "copy", "-c:v", "libx264", "-preset", "fast", "-crf", "18",
                   "-pix_fmt", "yuv420p", "-movflags", "+faststart", muxed]
            try:
                subprocess.run(cmd, check=True, capture_output=True, timeout=600,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except (OSError, subprocess.SubprocessError) as exc:
                print(f"[Stabilize] Falló la exportación: {exc}")
                return video_path
            output = os.path.splitext(video_path)[0] + "_stab_h264.mp4"
            os.replace(muxed, output)
            print(f"[Stabilize] Rostro estabilizado en {changed}/{written} fotogramas")
            return output


_manager = None


def get_animate_manager() -> AnimateManager:
    global _manager
    if _manager is None:
        _manager = AnimateManager()
    return _manager
