import os
import sys
import time
import gc
import traceback
import numpy as np
from PIL import Image, ImageFilter

import gradio as gr

from roop.img_editor.img_editor_manager import get_img_editor_manager
from roop.img_editor.edit_execution import begin_execution, end_execution, format_execution_status
from roop.output_paths import get_img_editor_output_dir
from . import state
from .ui import CATEGORY_CHOICES
from .selection_events import (
    normalize_image, on_analyze, on_new_image, on_point_select, on_select,
    use_result_as_input as _use_result_as_input,
)

RETRY_ATTEMPTS = 2
# Fallos objetivo medido (no el veredicto aislado del VLM): solo estos
# fuentes justifican el reintento con una nueva muestra.
OBJECTIVE_FAILURE_SOURCES = frozenset((
    "measured_request",
    "described_subject",
    "measured_removal",
    "hair_mask",
    "visual_change",
    "compound_clauses",
    "unmeasured_clauses",
))
NOT_APPLIED_PREFIXES = (
    "Omitida:",
    "POV no aplicado:",
    "Edición combinada no aplicada:",
)


def _engine_uses_fixed_sampling(engine_name) -> bool:
    """Devuelve True cuando el motor bloquea el denoise (muestreo fijo)."""
    if engine_name != "qwen_edit":
        return False
    try:
        from roop.img_editor import element_selection as _selection
        from roop.img_editor.gen_prompt_config import get_qwen_edit_model_config
        version = _selection.load_settings().get("edit", {}).get("qwen_version", "q2")
        return bool(get_qwen_edit_model_config(version).get("model", {}).get("fixed_sampling", False))
    except Exception:
        return False


def _extract_painted_mask(editor_value, background):
    """Extract an optional alpha selection painted in Gradio's ImageEditor."""
    if not isinstance(editor_value, dict) or background is None:
        return None
    layers = editor_value.get("layers") or []
    if not layers:
        return None
    if not isinstance(layers, (list, tuple)):
        raise TypeError("Las capas de la máscara manual no tienen un formato válido")
    width, height = background.size
    combined = np.zeros((height, width), dtype=np.uint8)
    for layer in layers:
        if not isinstance(layer, Image.Image):
            raise TypeError("Una capa de la máscara manual no es una imagen")
        rgba = layer.convert("RGBA")
        if rgba.size != (width, height):
            rgba = rgba.resize((width, height), Image.Resampling.NEAREST)
        combined = np.maximum(combined, np.asarray(rgba, dtype=np.uint8)[:, :, 3])
    coverage = float((combined > 0).mean()) if combined.size else 0.0
    if coverage <= 0.0001:
        return None
    print(f"[ImgEditor] Selección manual recibida (cobertura={coverage:.1%})", flush=True)
    return Image.fromarray(combined).convert("L")


def _canvas_mismatch_reason(photo, canvas, painted_mask):
    """Why the painted canvas cannot belong to the current photo, or None.

    Gradio's ImageEditor may return the composite (photo + strokes) as its
    background, so a pixel difference *under the painted layer* is not
    evidence of a stale photo. Only the pixels the user did not paint can
    prove that the canvas shows another photo.

    A canvas with the same aspect ratio but a different size is the editor's
    own rescale: the painted layers are resampled to the photo in
    ``_extract_painted_mask``, so that is not a mismatch either.
    """
    if canvas is None:
        return "el lienzo no devolvió la foto de entrada"
    width, height = photo.size
    if canvas.size != (width, height):
        if canvas.size[0] * height == canvas.size[1] * width:
            print(
                f"[ImgEditor] Lienzo manual {canvas.size[0]}x{canvas.size[1]} "
                f"reescalado por el editor; la máscara se ajusta a {width}x{height}",
                flush=True,
            )
            return None
        return (
            f"el lienzo mide {canvas.size[0]}x{canvas.size[1]} y la foto "
            f"{width}x{height}; son fotos distintas"
        )
    base = np.asarray(photo.convert("RGB"), dtype=np.int16)
    drawn = np.asarray(canvas.convert("RGB"), dtype=np.int16)
    ignore = np.zeros(base.shape[:2], dtype=bool)
    if painted_mask is not None:
        # The paint itself is expected to differ from the photo. A 3px halo
        # absorbs the stroke edge, including the composite of the same photo.
        ignore = np.asarray(
            painted_mask.convert("L").filter(ImageFilter.MaxFilter(7))
        ) >= 128
    changed = (np.abs(base - drawn).max(axis=2) > 12) & ~ignore
    ratio = float(changed.mean()) if changed.size else 0.0
    if ratio > 0.01:
        return f"la foto del lienzo difiere en {ratio:.1%} de la imagen sin pintar"
    return None


def _sync_manual_mask_editor(image):
    normalized = normalize_image(image)
    return normalized.convert("RGBA") if normalized is not None else None


def open_output_folder():
    try:
        path = get_img_editor_output_dir()
        if not os.path.exists(path):
            os.makedirs(path, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(path)
        else:
            import subprocess
            subprocess.Popen(["explorer", path])
    except Exception as e:
        print(f"[ImgEditor] Error al abrir carpeta: {e}")


def _cleanup_vram():
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            torch.cuda.synchronize()
    except Exception:
        pass
    gc.collect()


def on_free_memory():
    """v5.1137 — botón LIBERAR MEMORIA: purga a FULL.
    1) Caches ONNX del proceso principal (CodeFormer/ESRGAN/rewriter/CLIPSeg).
    2) Unload SINCRONO del modelo residente en ComfyUI (el cache de reutilización
       se sacrifica voluntariamente — esto es una purga manual, no automática).
    Devuelve un HTML de status con la VRAM libre antes/después para feedback visual."""
    def _vram_mb():
        try:
            import requests
            from roop.comfy_workflows import get_comfyui_url
            r = requests.get(f"{get_comfyui_url()}/system_stats", timeout=5).json()
            d = r.get("devices", [{}])[0]
            return int(d.get("vram_free", 0)) / (1024 * 1024), int(d.get("vram_total", 0)) / (1024 * 1024)
        except Exception:
            return None, None

    _before, _total = _vram_mb()

    # 1) Proceso principal (idempotente: recrea bajo demanda en el próximo uso)
    try:
        get_img_editor_manager()._release_local_gpu_before_comfy()
    except Exception as e:
        print(f"[ImgEditor] FreeMemory: release local falló: {e}", flush=True)

    # 2) ComfyUI: unload sincrono del modelo residente
    _unloaded = False
    try:
        import requests
        from roop.comfy_workflows import get_comfyui_url
        r = requests.post(f"{get_comfyui_url()}/autoauto/unload", json={}, timeout=60)
        if r.status_code == 200 and r.json().get("ok"):
            _unloaded = True
    except Exception as e:
        print(f"[ImgEditor] FreeMemory: unload ComfyUI falló: {e}", flush=True)

    _cleanup_vram()
    _after, _total = _vram_mb()

    if _after is not None:
        _msg = (
            f"Memoria liberada{' (modelo ComfyUI descargado)' if _unloaded else ''} — "
            f"VRAM: {_after:.0f}MB libres de {_total:.0f}MB"
            + (f" (antes: {_before:.0f}MB)" if _before is not None else "")
        )
    else:
        _msg = "Memoria liberada (VRAM del servidor no disponible)"
    print(f"[ImgEditor] FreeMemory: {_msg}", flush=True)
    return f"<div style='text-align:center; color:#22d3ee; padding:10px;'>{_msg}</div>"


def on_cancel():
    """Solicita cancelar la edición en curso de forma segura entre hilos."""
    with state._generation_lock:
        if state.is_generating:
            state.cancel_requested = True
            print("[ImgEditor] Cancelación solicitada por el usuario", flush=True)
            return "Cancelación solicitada..."
        return "No hay ninguna transformación activa"


def on_generate(img_data, p_text, engine_val, denoise_val,
                autoregressive, auto_iterations, quality_mode, enhance_tier,
                quality_preserve_faces=True,
                quality_deposter=True, quality_upscale=True,
                quality_color=True, quality_realism=True,
                progress=gr.Progress(), source="?", selection_state=None,
                manual_editor_value=None, quality_only_finish=False,
                scope_hint="auto"):
    scope_hint = (scope_hint or "auto").strip().lower()
    if scope_hint != "auto" and engine_val != "qwen_edit":
        # La categoría fija el modelo; la ruta sigue siendo Auto para no perder
        # las rutas medidas (sujeto descrito, apariencia, cámara).
        engine_val = "auto"
    with state._generation_lock:
        if state.is_generating:
            _txt = "Ya hay una transformacion en proceso"
            if state.generation_started_at:
                _txt += f" (lleva {int(time.time() - state.generation_started_at)} s)"
            print(f"[ImgEditor] Clic rechazado: {_txt}", flush=True)
            return None, _txt, None
        state.is_generating = True
        state.cancel_requested = False
        state.generation_started_at = time.time()

    def _end_generation():
        with state._generation_lock:
            state.is_generating = False
            state.cancel_requested = False
            state.generation_started_at = None

    # Las validaciones tempranas también viven dentro de try: una excepción
    # aquí (p.ej. Image.open de una ruta temporal borrada) dejaba
    # is_generating clavado en True y cada edicion posterior moria en
    # silencio con "ya hay una transformacion".
    try:
        p_text = (p_text or "").strip()
        # Primer print del handler: si la consola no muestra esta línea, el
        # clic no llegó a Python (cola/conexión de Gradio) y el problema es
        # de despacho, no del pipeline.
        print(
            f"[ImgEditor] Solicitud recibida prompt={p_text[:60]!r} "
            f"engine={engine_val} calidad={bool(quality_mode)} "
            f"acabado={bool(quality_only_finish)} "
            f"categoria={scope_hint} origen={source}",
            flush=True,
        )
        progress(0, desc="Preparando")
        if not p_text and not quality_mode:
            _end_generation()
            return None, "Escribe un prompt", None
        if img_data is None:
            _end_generation()
            return None, "Sube una imagen", None

        original_name = None
        try:
            src = img_data
            if isinstance(src, dict):
                src = src.get("background") or src.get("image") or src.get("path")
            if isinstance(src, str) and src:
                original_name = os.path.basename(src)
            elif isinstance(src, Image.Image):
                src_path = getattr(src, "filename", "") or getattr(src, "name", "")
                if src_path:
                    original_name = os.path.basename(str(src_path))
        except Exception:
            original_name = None

        if isinstance(img_data, dict):
            img = img_data.get("background")
        elif isinstance(img_data, str):
            img = Image.open(img_data).convert("RGB")
        else:
            img = img_data
        if original_name is None and isinstance(img, Image.Image):
            src_path = getattr(img, "filename", "") or getattr(img, "name", "")
            if src_path:
                original_name = os.path.basename(str(src_path))
        if original_name:
            state.last_input_name = original_name
        elif state.last_input_name:
            original_name = state.last_input_name

        if img is None:
            _end_generation()
            return None, "Imagen invalida", None
        if not isinstance(img, Image.Image):
            _end_generation()
            return None, "Formato de imagen no soportado", None

        manual_canvas = normalize_image(manual_editor_value)
        manual_mask = _extract_painted_mask(manual_editor_value, img)
        if manual_mask is not None:
            mismatch = _canvas_mismatch_reason(img, manual_canvas, manual_mask)
            if mismatch:
                # Sin este print la petición moría en silencio: el usuario
                # reintentaba y volvía a fallar sin ninguna traza en el log.
                print(f"[ImgEditor] Lienzo manual rechazado: {mismatch}", flush=True)
                _end_generation()
                return None, (
                    "La foto del lienzo manual cambió (" + mismatch
                    + "); vuelve a cargarla y pinta de nuevo"
                ), None
        # ImageEditor entrega un fondo RGBA. El gestor y FaceAnalysis reciben RGB;
        # conservar alpha aquí haría que el detector omitiera las caras antes del
        # preflight, aunque la selección manual fuese válida.
        if img.mode != "RGB":
            img = img.convert("RGB")
        img = img.copy()

        # Selección visual explícita (H-EDIT-SELECT): gana a la inferencia
        # textual. Sin selección, el flujo automático se conserva intacto.
        selection_analysis = None
        selected_region_ids = None
        if isinstance(selection_state, state.SelectionSession):
            selection_analysis, selected_region_ids = selection_state.snapshot()
        selection_kwargs = {}
        if manual_mask is not None and selected_region_ids:
            _end_generation()
            return None, "Usa la máscara pintada o las zonas detectadas, no ambas a la vez", None
        if selected_region_ids:
            from roop.img_editor.element_selection import validate_selection
            valid, reason = validate_selection(img, selection_analysis, selected_region_ids)
            if not valid:
                _end_generation()
                return None, f"Selección inválida: {reason}", None
            selection_kwargs = {"selection_analysis": selection_analysis,
                                "selected_region_ids": selected_region_ids}
    except Exception as e:
        traceback.print_exc()
        _end_generation()
        return None, f"Error: {str(e)}", None

    def cancel_check():
        return (not state.is_generating) or bool(state.cancel_requested)

    # Barra de progreso en la propia UI: sin esto, la fase local y la espera
    # de ComfyUI no pintan NADA hasta el final y "arrancó pero trabaja en
    # silencio" es indistinguible de "no arrancó". Acepta los dicts del
    # manager (phase/progress/detail) y los de ComfyUI (phase/step/total).
    # Un fallo aquí jamás debe romper la edición.
    def _ui_progress(prog):
        try:
            frac = max(0.0, min(1.0, float(prog.get("progress") or 0.0)))
            desc = str(prog.get("phase") or "")
            detail = prog.get("detail")
            if detail and str(detail) not in desc:
                desc = f"{desc}: {detail}" if desc else str(detail)
            step = int(prog.get("step") or 0)
            total = int(prog.get("total") or 0)
            if step and total:
                desc = f"{desc} (paso {step}/{total})".strip()
            progress(frac, desc=desc or "Trabajando")
        except Exception:
            pass

    execution_token = None
    try:
        execution, execution_token = begin_execution(engine_val)
        manager = get_img_editor_manager()
        try:
            iterations = max(1, min(int(auto_iterations), 20)) if autoregressive else 1
        except (ValueError, TypeError):
            iterations = 1
        if selected_region_ids:
            iterations = 1
        current_img = img
        final_mask = None
        last_msg = ""

        for i in range(iterations):
            if cancel_check():
                return None, "Cancelado por el usuario", final_mask

            print(f"[ImgEditor] Iteracion autoregresiva {i+1}/{iterations}")

            best_compound_candidate = None
            best_hair_candidate = None
            attempts = 1 if selected_region_ids else RETRY_ATTEMPTS
            retry_denoise = denoise_val if denoise_val and denoise_val > 0 else None
            for attempt in range(attempts):
                manager._last_instruction_compliance = None
                res_img, msg, mask_img = manager.generate_intelligent(
                    image=current_img, prompt=p_text,
                    engine=engine_val,
                    mask_image=manual_mask,
                    mask_mode="manual" if manual_mask is not None else "global",
                    enhance_faces=True,
                    quality_mode=quality_mode,
                    enhance_tier=enhance_tier,
                    quality_enhance_style=(
                        "solo_mejora"
                        if (quality_mode and quality_only_finish) else "auto"
                    ),
                    quality_preserve_faces=quality_preserve_faces,
                    quality_steps=(
                        {
                            "deposter": bool(quality_deposter),
                            "upscale": bool(quality_upscale),
                            "color": bool(quality_color),
                            "realism": bool(quality_realism),
                            "only_finish": bool(quality_only_finish),
                        }
                        if quality_mode else None
                    ),
                    scope_hint=scope_hint,
                    # Rewriter real: el manager lo activa solo si mag/pose/structural/recolor
                    # lo piden (sin hardcode de intención). use_rewriter=True = permitir.
                    use_rewriter=True,
                    lora_name=None,
                    lora_strength=1.0,
                    denoise=retry_denoise,
                    auto_upscale=False,
                    cancel_check=cancel_check,
                    progress_callback=_ui_progress,
                    **selection_kwargs,
                )
                if cancel_check() or msg == "Cancelado":
                    return None, "Cancelado por el usuario", final_mask
                if execution.rejection:
                    return None, execution.rejection, final_mask
                compliance = getattr(manager, "_last_instruction_compliance", None) or {}
                if res_img is not None and compliance.get("source") == "compound_clauses":
                    rank = (compliance["confirmed_clauses"], compliance["applied_clauses"])
                    if best_compound_candidate is None or rank >= best_compound_candidate[0]:
                        best_compound_candidate = (rank, res_img, msg, mask_img, compliance)
                    else:
                        _, res_img, msg, mask_img, compliance = best_compound_candidate
                        manager._last_instruction_compliance = compliance
                elif res_img is None and best_compound_candidate is not None and not cancel_check():
                    _, res_img, msg, mask_img, compliance = best_compound_candidate
                    manager._last_instruction_compliance = compliance
                hair_unmet = (res_img is not None
                              and compliance.get("source") == "hair_mask"
                              and compliance.get("compliant") is False)
                if hair_unmet:
                    score = float(compliance.get("hair_after", 1.0))
                    before = float(compliance.get("hair_before", 1.0))
                    # Solo una muestra que bajó el pelo de la cabeza pedida es
                    # una mejora. Un intento que acaba con más pelo (p. ej.
                    # porque el modelo editó a la otra persona) no se encadena
                    # ni se elige como «menos residual».
                    improved = score < before
                    if improved and (best_hair_candidate is None
                                     or score < best_hair_candidate[4]):
                        best_hair_candidate = (res_img, msg, mask_img, compliance, score)
                    if attempt + 1 < attempts:
                        if improved and best_hair_candidate is not None:
                            # La receta anclada conserva el pelo que el modelo
                            # todavía ve, así que remuestrear la misma foto solo
                            # afeita otro parche. La siguiente muestra parte del
                            # resultado medido: con menos pelo visible la
                            # eliminación se acumula, y el pegado sigue midiendo
                            # el cambio sobre esa nueva fuente.
                            print(
                                "[ImgEditor] Pelo residual medido; la siguiente "
                                "muestra completa la eliminación sobre el resultado",
                                flush=True,
                            )
                            current_img = best_hair_candidate[0]
                        else:
                            print(
                                "[ImgEditor] Pelo residual no bajó; el reintento "
                                "vuelve a partir de la foto de entrada",
                                flush=True,
                            )
                        continue
                if (res_img is not None and compliance.get("compliant") is False
                        and not hair_unmet):
                    # Antes se abandonaba siempre (misma receta). Eso dejaba
                    # fallos evitables sin segundo intento. Si quedan intentos,
                    # probamos una vez más con denoise algo mayor (misma
                    # instrucción, muestra más fuerte). Solo un fallo
                    # objetivo medido reintenta: el veredicto aislado
                    # del VLM no es evidencia de que la muestra no
                    # obedezca la petición.
                    if compliance.get("source") not in OBJECTIVE_FAILURE_SOURCES:
                        print(
                            "[ImgEditor] Verificación visual aislada no confirmada; "
                            "se conserva el candidato (sin reintento)",
                            flush=True,
                        )
                    elif attempt + 1 < attempts:
                        if _engine_uses_fixed_sampling(engine_val):
                            print(
                                "[ImgEditor] Verificación objetivo medido; "
                                "reintento con una nueva muestra "
                                "(muestreo fijo del motor; varía la semilla).",
                                flush=True,
                            )
                        else:
                            if retry_denoise is None:
                                retry_denoise = 0.72
                            else:
                                retry_denoise = min(0.92, float(retry_denoise) + 0.08)
                            print(
                                "[ImgEditor] Verificación objetivo medido; "
                                f"reintento con una nueva muestra (denoise={retry_denoise:.2f}).",
                                flush=True,
                            )
                        continue
                    else:
                        print(
                            "[ImgEditor] Verificación objetivo medido; "
                            "se conserva el candidato (sin más intentos).",
                            flush=True,
                        )
                if res_img is not None:
                    break
                if "no se reintenta" in str(msg).lower() and best_hair_candidate is None:
                    return None, msg, final_mask
                # v5.1548 — con el presupuesto agotado, repetir la misma
                # petición solo repite el ciclo entero sin pasadas nuevas
                # (log 2026-12-11 21:05: dos ciclos completos y nada).
                if ("presupuesto de pasadas agotado" in str(msg).lower()
                        and best_hair_candidate is None):
                    return None, msg, final_mask
                if attempt == 0:
                    print(f"[ImgEditor] Reintentando iteracion {i+1}...")

            if best_hair_candidate is not None and (
                    res_img is None or (
                        compliance.get("source") == "hair_mask"
                        and compliance.get("compliant") is False
                        and best_hair_candidate[4] < float(compliance.get("hair_after", 1.0))
                    )):
                res_img, msg, mask_img, best_compliance, _ = best_hair_candidate
                manager._last_instruction_compliance = best_compliance
                print("[ImgEditor] Se conserva la muestra con menos pelo residual", flush=True)

            if res_img is None:
                return None, f"Error iteracion {i+1}: {msg}", final_mask

            if mask_img is not None:
                final_mask = mask_img
            last_msg = msg
            current_img = res_img

            # v5.1327: una iteración sin un solo píxel cambiado no es una
            # edición. Antes se guardaba una copia idéntica y el usuario veía
            # «guardado» sin cambio (log 2026-11-10 01:01: CLIPSeg devolvió
            # máscara vacía y se guardó la foto original). Se mide aquí, antes
            # de gastar otra iteración o de escribir el archivo.
            try:
                from roop.img_editor.instruction_verifier import measure_change
                _iter_change = measure_change(img, current_img, final_mask)
            except Exception as _measure_error:
                _iter_change = {"available": False}
                print(f"[ImgEditor] Medición de cambio omitida: {_measure_error}", flush=True)
            if _iter_change.get("available") and _iter_change.get("changed_px") == 0:
                print(
                    "[ImgEditor] Sin cambios medidos; no se guarda una copia idéntica",
                    flush=True,
                )
                note = last_msg or "la petición no produjo cambios"
                return current_img, f"Edición sin cambios: {note} (no se guardó copia)", final_mask

            _cleanup_vram()
            if str(msg).startswith(NOT_APPLIED_PREFIXES):
                # La imagen sin cambios es una advertencia, no una edición
                # terminada. Tampoco repitas una localización imposible en las
                # iteraciones autorregresivas ni guardes un falso resultado.
                try:
                    manager._release_local_gpu_before_comfy()
                except Exception:
                    pass
                return current_img, msg, final_mask

        output_dir = get_img_editor_output_dir()
        ts = int(time.time())
        if original_name:
            safe_name = os.path.basename(str(original_name).strip())
            base, ext = os.path.splitext(safe_name)
            if not base:
                safe_name = f"edit_{ts}.png"
                ext = ".png"
            ext = ext.lower()
            supported = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
            if ext not in supported:
                # Keep original name but ensure a saveable image extension.
                safe_name = base + ".png"
                ext = ".png"
            out_path = os.path.join(output_dir, safe_name)
        else:
            out_path = os.path.join(output_dir, f"edit_{ts}.png")
            ext = ".png"
        save_kwargs = {}
        if ext in (".jpg", ".jpeg"):
            save_kwargs = {"quality": 95, "subsampling": 0}
            if current_img.mode not in ("RGB", "L"):
                current_img = current_img.convert("RGB")
        elif ext == ".png":
            save_kwargs = {"compress_level": 3}
        elif ext == ".webp":
            save_kwargs = {"quality": 95, "method": 6}
        current_img.save(out_path, **save_kwargs)

        state.last_result_image = current_img
        print(f"[ImgEditor] Imagen guardada: {out_path}")

        # v5.1136 — liberación POST-petición: CodeFormer/ESRGAN/rewriter del
        # proceso principal quedaban residentes entre edits y el pool de VRAM
        # menguaba run a run (4987MB → 1624MB libres en el log 07:17) → la 2ª/3ª
        # edición pagaba offload dance al cargar ComfyUI. Liberando al FINAL, cada
        # petición nueva arranca con el pool máximo y el modelo ComfyUI residente
        # (que SÍ conservamos para reutilización rápida) tiene holgura.
        try:
            manager._release_local_gpu_before_comfy()
        except Exception as _e:
            print(f"[ImgEditor] Release post-petición omitido: {_e}", flush=True)

        label = f"{last_msg}"
        if _iter_change.get("available"):
            label += (
                f" | Cambio: {_iter_change['changed_ratio']:.1%}"
                f" ({_iter_change['changed_px']} px)"
            )
        execution_status = format_execution_status(
            execution, getattr(manager, "_last_instruction_compliance", None),
            has_instruction=bool(p_text),
        )
        if execution_status:
            label += f" | {execution_status}"
        if iterations > 1:
            label += f" ({iterations} iteraciones autoregresivas)"
        label += f" - Guardado en {output_dir}"

        return current_img, label, final_mask

    except Exception as e:
        traceback.print_exc()
        return None, f"Error: {str(e)}", None
    finally:
        if execution_token is not None:
            end_execution(execution_token)
        _end_generation()


def _show_quality_options(enabled):
    return gr.update(visible=bool(enabled))


CATEGORY_LABELS = dict(
    (value, label) for label, value in CATEGORY_CHOICES
)

# Solo ayuda en la caja: ninguna categoría escribe el prompt del usuario.
CATEGORY_EXAMPLES = {
    "pose": "«ponla de pie», «sentada en el suelo», «de espaldas»",
    "clothing": "«sin zapatos», «vestido rojo», «en topless»",
    "body": "«más delgada», «más musculosa»",
    "features": "«calvo», «10 años mayor», «piel más suave»",
    "background": "«fondo de playa al atardecer»",
    "camera": "«vista desde arriba», «primer plano», «gran angular»",
    "add": "«añade un sombrero rojo»",
    "remove": "«quita el coche del fondo»",
    "people": "«añade otra persona», «quita la del fondo»",
}


def on_category_change(category):
    """Fija el motor de la categoría y muestra ejemplos sin tocar la caja."""
    from roop.img_editor.img_editor_manager import _PINNED_ENGINE_BY_HINT

    category = (category or "auto").strip().lower()
    pinned = _PINNED_ENGINE_BY_HINT.get(category)
    examples = CATEGORY_EXAMPLES.get(category)
    label = CATEGORY_LABELS.get(category, category)
    if examples:
        text = f"**{label}** — ejemplos: {examples}"
    elif category == "auto":
        text = (
            "**♻️ Auto** — decide lo que el prompt mide. El motor se elige "
            "con el desplegable de Opciones."
        )
    else:
        text = f"**{label}**"
    if pinned:
        return gr.update(interactive=False, value=pinned), text
    from roop.img_editor.gen_prompt_config import get_editor_ui_config

    default_engine = get_editor_ui_config().get("default_engine") or "auto"
    return gr.update(interactive=True, value=default_engine), text


def _render_prompt_hints(chips):
    """HTML de los chips de aviso (compartido con Generate y Animate)."""
    import html as _html
    if not chips:
        return ""
    # Discreto a propósito (pedido del usuario): fondo casi transparente,
    # solo un filete de color a la izquierda y texto pequeño apagado.
    accents = {
        "ok": "#4ade80",
        "warn": "#fbbf24",
        "info": "#60a5fa",
    }
    rendered = []
    for chip in chips:
        accent = accents.get(chip.get("level", "info"), accents["info"])
        rendered.append(
            f'<span style="display:inline-block;background:rgba(148,163,184,0.10);'
            f'color:#cbd5e1;border-left:3px solid {accent};border-radius:4px;'
            f'padding:1px 8px;margin:2px 6px 2px 0;font-size:11px;line-height:1.5;">'
            f'{_html.escape(str(chip.get("text", "")))}</span>'
        )
    return "".join(rendered)


def _on_prompt_hints(text):
    """Chips en vivo bajo la caja: lo medido y lo que falta, sin tocar el texto."""
    try:
        chips = get_img_editor_manager().analyze_prompt_structure(text or "")
    except Exception:
        chips = []
    return _render_prompt_hints(chips)


def _on_generate_desktop(*args, **kwargs):
    """Botón ✨ TRANSFORMAR del escritorio; el origen va al log."""
    if len(args) == 17:
        kwargs["scope_hint"] = args[-1]
        kwargs["selection_state"] = args[-3]
        kwargs["manual_editor_value"] = args[-2]
        kwargs["quality_only_finish"] = args[-4]
        args = args[:-4]
    elif len(args) == 15:
        kwargs["selection_state"] = args[-2]
        kwargs["manual_editor_value"] = args[-1]
        args = args[:-2]
    elif len(args) == 14:
        kwargs["selection_state"] = args[-1]
        args = args[:-1]
    kwargs.setdefault("source", "desktop")
    return on_generate(*args, **kwargs)


def _on_generate_api_select(*args, **kwargs):
    """Endpoint /edit_select conservado para clientes de 13 controles."""
    kwargs.setdefault("source", "api/edit_select")
    return on_generate(*args, **kwargs)


def _on_generate_api_region(*args, **kwargs):
    """Endpoint /edit_region retained without the desktop-only paint canvas."""
    if len(args) == 14:
        kwargs["selection_state"] = args[-1]
        args = args[:-1]
    kwargs.setdefault("source", "api/edit_region")
    return on_generate(*args, **kwargs)


def _on_generate_api_options(*args, **kwargs):
    """Endpoint /edit_options (app Android)."""
    kwargs.setdefault("source", "api/edit_options")
    return on_generate(*args, **kwargs)


def _on_generate_api_legacy(*args, **kwargs):
    """Endpoint /edit (apps antiguas instaladas)."""
    kwargs.setdefault("source", "api/edit")
    return on_generate(*args, **kwargs)


def on_quality_estimate(image, tier):
    """Resolución efectiva que puede alcanzar el Modo Calidad, sin ejecutarlo."""
    try:
        if image is None:
            return "⏳ Cargando imagen…"
        img = normalize_image(image)
        if img is None:
            return ""
        from roop.img_editor.image_quality_pipeline import limit_quality_tier

        effective, note = limit_quality_tier(img, (tier or "hd").lower())
        target = {"hd": "HD 1920", "4k": "4K 3840", "8k": "8K 7680"}[effective]
        # Calcular factor de escala
        max_side = max(img.size)
        scale_factor = None
        if effective == "hd":
            scale_factor = 1920 / max_side if max_side > 1920 else 1.0
        elif effective == "4k":
            scale_factor = 3840 / max_side if max_side > 3840 else 1.0
        elif effective == "8k":
            scale_factor = 7680 / max_side if max_side > 7680 else 1.0
        scale_text = ""
        if scale_factor and scale_factor > 1.0:
            scale_text = f"×{scale_factor:.1f} escala"
        text = (
            f"📊 **Resultado máximo previsto: {target} px** (lado mayor)  \n"
            f"📷 Fuente: {img.size[0]}×{img.size[1]} px  \n"
            f"🔧 Escalado: {scale_text}" if scale_text else f"📷 Fuente: {img.size[0]}×{img.size[1]} px"
        )
        if note:
            text += f"  \n⚠️ Tope aplicado: {note}"
        text += "  \n⚡ Ampliar no inventa detalle."
        return text
    except Exception as exc:
        print(f"[ImgEditor] Estimación de calidad no disponible: {exc}", flush=True)
        return ""


def wire_events(ui_comp):
    desktop_inputs = [
        ui_comp["input_img"], ui_comp["prompt"],
        ui_comp["engine"], ui_comp["denoise"],
        ui_comp["autoregressive"], ui_comp["auto_iterations"],
        ui_comp["quality_mode"], ui_comp["enhance_tier"],
        ui_comp["quality_preserve_faces"],
        ui_comp["quality_deposter"], ui_comp["quality_upscale"],
        ui_comp["quality_color"], ui_comp["quality_realism"],
    ]
    outputs = [ui_comp["output_img"], ui_comp["status"], ui_comp["mask_preview"]]

    # Concurrencia ilimitada en TODOS los listeners de on_generate. Medido
    # 2026-10-16 (gradio 6.13.0): con la concurrencia por defecto (1) un
    # segundo envío mientras corre quedaba ENCOLADO y se ejecutaba tras el
    # primero sin rechazo — el «procesado dos veces» de 18:56/19:00 (dos
    # pasadas de ~3 min para un solo pedido). Con None el envío en caliente
    # corre en paralelo y la guarda de on_generate lo rechaza en voz alta
    # («Ya hay una transformacion en proceso»). Los listeners de API del
    # móvil se comportan igual: un envío mientras corre responde, no cola.
    def _bind_generate(btn, inputs, fn, api_name):
        try:
            return btn.click(
                fn, inputs, outputs,
                api_name=api_name, concurrency_limit=None,
            )
        except TypeError:
            # Gradio 3.x no acepta concurrency_limit y pasarlo rompe el
            # cableado de toda la pestaña; ahí la guarda del handler es la
            # única protección.
            return btn.click(fn, inputs, outputs, api_name=api_name)

    if "selection_state" in ui_comp:
        desktop_full = desktop_inputs + [
            ui_comp["quality_only_finish"], ui_comp["selection_state"],
            ui_comp["manual_mask_editor"], ui_comp["category"],
        ]
        _bind_generate(
            ui_comp["gen_btn"],
            desktop_full,
            _on_generate_desktop, "edit_manual_region",
        )
        _bind_generate(
            ui_comp["legacy_region_btn"],
            desktop_inputs + [ui_comp["selection_state"]],
            _on_generate_api_region, "edit_region",
        )
        _bind_generate(
            ui_comp["legacy_select_btn"], desktop_inputs,
            _on_generate_api_select, "edit_select",
        )
    else:
        _bind_generate(
            ui_comp["gen_btn"], desktop_inputs, _on_generate_desktop, "edit_select",
        )
    # Nine arguments, ending in Restaurar caras. The phone app posts this list.
    # The four step checkboxes stay off this endpoint so that call still works;
    # missing steps mean every finish step stays on.
    _bind_generate(
        ui_comp["legacy_options_btn"], desktop_inputs[:9],
        _on_generate_api_options, "edit_options",
    )
    # Eight arguments, without Restaurar caras. Older installed apps use this.
    _bind_generate(
        ui_comp["legacy_api_btn"], desktop_inputs[:8],
        _on_generate_api_legacy, "edit",
    )
    ui_comp["quality_mode"].change(
        fn=_show_quality_options,
        inputs=[ui_comp["quality_mode"]],
        outputs=[ui_comp["quality_options"]],
    )
    if "prompt_hints" in ui_comp:
        ui_comp["prompt"].change(
            fn=_on_prompt_hints,
            inputs=[ui_comp["prompt"]],
            outputs=[ui_comp["prompt_hints"]],
            queue=False, api_name=False,
        )
    if "category" in ui_comp and "category_help" in ui_comp:
        ui_comp["category"].change(
            fn=on_category_change,
            inputs=[ui_comp["category"]],
            outputs=[ui_comp["engine"], ui_comp["category_help"]],
            queue=False, api_name=False,
        )
    if "quality_estimate" in ui_comp:
        for _trigger in (
            ui_comp["quality_mode"], ui_comp["enhance_tier"], ui_comp["input_img"],
        ):
            _trigger.change(
                fn=on_quality_estimate,
                inputs=[ui_comp["input_img"], ui_comp["enhance_tier"]],
                outputs=[ui_comp["quality_estimate"]],
                queue=False, api_name=False,
            )

    _use_outputs = [ui_comp["input_img"]]
    if "overlay_img" in ui_comp:
        _use_outputs += [
            ui_comp["overlay_img"], ui_comp["region_choices"],
            ui_comp["selection_state"], ui_comp["status"],
        ]
        ui_comp["bt_use_as_input"].click(
            fn=_use_result_as_input,
            inputs=[ui_comp["output_img"], ui_comp["selection_state"]],
            outputs=_use_outputs,
            queue=False, api_name="reuse_editor_result",
        )
    else:
        ui_comp["bt_use_as_input"].click(
            fn=lambda x: x,
            inputs=[ui_comp["output_img"]],
            outputs=_use_outputs,
        )

    # --- Selector visual (H-EDIT-SELECT) ---------------------------------
    # Analizar corre en CPU (no toca la GPU); la selección es múltiple y se
    # aplica como una sola región focal en la generación. Se cablea solo si la
    # UI incluye los componentes nuevos (las pruebas antiguas no los pasan).
    if "analyze_btn" in ui_comp and "overlay_img" in ui_comp and "region_choices" in ui_comp:
        try:
            ui_comp["analyze_btn"].click(
                fn=on_analyze,
                inputs=[ui_comp["input_img"], ui_comp["selection_state"]],
                outputs=[
                    ui_comp["overlay_img"], ui_comp["region_choices"],
                    ui_comp["selection_state"], ui_comp["status"],
                ],
                concurrency_limit=None, api_name="analyze_regions",
            )
        except TypeError:
            ui_comp["analyze_btn"].click(
                fn=on_analyze,
                inputs=[ui_comp["input_img"], ui_comp["selection_state"]],
                outputs=[
                    ui_comp["overlay_img"], ui_comp["region_choices"],
                    ui_comp["selection_state"], ui_comp["status"],
                ],
                api_name="analyze_regions",
            )
        ui_comp["region_choices"].change(
            fn=on_select,
            inputs=[ui_comp["region_choices"], ui_comp["input_img"], ui_comp["selection_state"]],
            outputs=[ui_comp["overlay_img"], ui_comp["selection_state"], ui_comp["status"]],
            queue=False, api_name="select_regions",
        )
        ui_comp["overlay_img"].select(
            fn=on_point_select,
            inputs=[ui_comp["input_img"], ui_comp["selection_state"]],
            outputs=[ui_comp["overlay_img"], ui_comp["region_choices"],
                     ui_comp["selection_state"], ui_comp["status"]],
            queue=False, api_name=False,
        )
        ui_comp["input_img"].change(
            fn=on_new_image,
            inputs=[ui_comp["input_img"], ui_comp["selection_state"]],
            outputs=[
                ui_comp["overlay_img"], ui_comp["region_choices"],
                ui_comp["selection_state"], ui_comp["status"],
            ],
            queue=False, api_name="reset_regions",
        )
    if "manual_mask_editor" in ui_comp:
        ui_comp["input_img"].change(
            fn=_sync_manual_mask_editor,
            inputs=[ui_comp["input_img"]],
            outputs=[ui_comp["manual_mask_editor"]],
            queue=False, api_name=False,
        )

    if "cancel_btn" in ui_comp:
        ui_comp["cancel_btn"].click(
            fn=on_cancel,
            inputs=[],
            outputs=[ui_comp["status"]],
            queue=False,
        )

    ui_comp["bt_open_folder"].click(
        fn=open_output_folder,
        inputs=[],
        outputs=[],
    )

    # La UI restaurada no muestra la purga manual. Mantener el handler opcional
    # permite abrir tanto esa versión como la variante que sí incluía el botón.
    free_memory_button = ui_comp.get("bt_free_memory")
    if free_memory_button is not None:
        free_memory_button.click(
            fn=on_free_memory,
            inputs=[],
            outputs=[ui_comp["status"]],
        )

    print("[ImgEditor] Eventos conectados (versátil: color/pose/add-remove, rewriter mag-driven)")
