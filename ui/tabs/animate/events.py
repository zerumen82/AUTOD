import gradio as gr
import queue
import threading
import ui.tabs.animate.logic as logic
import ui.tabs.animate.state as state
from animate_photo import AnimatePhoto
from ui.job_cancel import (
    SCOPE_ANIMATE,
    btn_idle,
    btn_running,
    cancel_status_html,
    clear as clear_cancel,
    is_cancelled,
    request as request_cancel,
)


def _status(message):
    return f"<div style='text-align:center; color:#8b5cf6; padding:10px; font-weight:bold;'>{message}</div>"


def on_cancel_animate():
    # is_animating no se limpia aquí: el worker es dueño de la bandera y
    # liberarla con el hilo vivo dejaría la animación corriendo en silencio.
    request_cancel(SCOPE_ANIMATE, interrupt_comfy=True)
    return _status("Cancelando animación…"), *btn_idle()


def _on_prompt_hints_animate(text):
    """Chips en vivo (contexto animate: las personas están en la foto)."""
    try:
        from roop.img_editor.img_editor_manager import get_img_editor_manager
        from ui.tabs.img_editor.events import _render_prompt_hints

        chips = get_img_editor_manager().analyze_prompt_structure(
            text or "", context="animate")
    except Exception:
        chips = []
    return _render_prompt_hints(chips)


def wire_animate_events(ui):
    def on_animate_click(img_data, p, engine, l_name, l_strength, stabilize_face, ar_chunks, add_audio,
                         frames, steps, audio_prompt):
        # El guard va ANTES de clear_cancel: mientras un worker cancelado
        # todavía frena, limpiar primero reviviría su bandera de cancelación.
        if state.is_animating:
            yield None, _status("Ya hay una animación en proceso"), *btn_idle()
            return

        clear_cancel(SCOPE_ANIMATE)

        p = (p or "").strip()
        if img_data is None:
            yield None, _status("Sube una imagen primero"), *btn_idle()
            return

        if not AnimatePhoto().check_comfyui_status():
            yield None, _status("ComfyUI no está activo. Inicia ComfyUI primero."), *btn_idle()
            return
        if isinstance(img_data, dict):
            img = img_data.get("background") or img_data.get("image")
            if img is None and img_data.get("path"):
                try:
                    from PIL import Image as _PILImage
                    img = _PILImage.open(img_data["path"])
                except Exception:
                    img = None
        else:
            img = img_data
        if img is None:
            yield None, _status("Imagen no válida"), *btn_idle()
            return

        state.is_animating = True
        updates = queue.Queue()
        result = {"video": None, "msg": "Error desconocido"}

        def progress_callback(message):
            updates.put(message)

        def worker():
            try:
                video, msg = logic.generate_grok_animation(
                    img, p,
                    engine=engine,
                    stabilize=stabilize_face,
                    progress_callback=progress_callback,
                    lora_name=l_name,
                    lora_strength=l_strength,
                    add_mmaudio=add_audio,
                    autoregressive_chunks=ar_chunks,
                    audio_prompt=audio_prompt or "",
                    frames=frames,
                    steps=steps,
                    cancel_check=lambda: is_cancelled(SCOPE_ANIMATE),
                )
                result["video"] = video
                result["msg"] = msg
            except Exception as e:
                result["msg"] = f"Excepción: {str(e)}"
            finally:
                # El worker es dueño de las banderas del ámbito animate.
                clear_cancel(SCOPE_ANIMATE)
                state.is_animating = False
                updates.put(None)

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()

        # La cancelación la limpia el worker en su propio finally: hacerlo
        # aquí con el hilo vivo reviviría el trabajo cancelado.
        yield None, _status("Generando animación autoregresiva con audio..."), *btn_running()
        while True:
            if is_cancelled(SCOPE_ANIMATE):
                break
            try:
                message = updates.get(timeout=0.35)
            except queue.Empty:
                yield gr.skip(), gr.skip(), gr.skip(), gr.skip()
                continue
            if message is None:
                break
            yield None, _status(message), gr.skip(), gr.skip()

        if is_cancelled(SCOPE_ANIMATE):
            yield None, cancel_status_html(), *btn_idle()
            return

        yield result["video"], _status(result["msg"]), *btn_idle()

    # AN-4 corregido (v5.1331): un lambda no puede vivir en `inputs` — Gradio
    # serializa componentes y al generar el config del Blocks crashea con
    # 'function' object has no attribute '_id'. El bug era latente: esta pestaña
    # nunca llegó a cablearse porque el import en ui/main.py estaba roto. El
    # valor de steps no afecta a ltx2_audio (resolve_params fija 8 pasos), así
    # que se pasa el slider real y el efecto visual va en el evento de abajo.
    animate_event = ui["btn_animate"].click(
        fn=on_animate_click,
        inputs=[
            ui["input_img"],
            ui["prompt"],
            ui["engine"],
            ui["lora_name"],
            ui["lora_strength"],
            ui["face_stabilize"],
            ui["autoregressive_chunks"],
            ui["add_audio"],
            ui["frames"],
            ui["steps"],
            ui["audio_prompt"],
        ],
        outputs=[ui["video_output"], ui["progress_html"], ui["btn_animate"], ui["btn_cancel"]],
    )

    if "prompt_hints" in ui:
        ui["prompt"].change(
            fn=_on_prompt_hints_animate,
            inputs=[ui["prompt"]],
            outputs=[ui["prompt_hints"]],
            queue=False, api_name=False,
        )

    ui["engine"].change(
        fn=lambda eng: gr.Slider(interactive=(eng != "ltx2_audio")),
        inputs=ui["engine"],
        outputs=ui["steps"],
        queue=False,
    )

    ui["btn_cancel"].click(
        fn=on_cancel_animate,
        outputs=[ui["progress_html"], ui["btn_animate"], ui["btn_cancel"]],
        queue=False,
    )
    ui["btn_cancel"].click(fn=None, cancels=[animate_event], queue=False)