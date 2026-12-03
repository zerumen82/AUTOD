#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Main UI - Interfaz Gradio principal
"""

import os
import sys
import gradio as gr
import socket
import threading

from ui.tabs.img_editor_tab import create_img_editor_tab

INCOGNITO_HTML = """
<div id="incognito-wrap" style="display:inline-flex;align-items:center;gap:4px;white-space:nowrap;cursor:pointer;user-select:none;font-size:18px;line-height:1;padding:0 8px;" onclick="toggleIncognito()" title="Toggle incognito mode">
    <span id="incognito-icon">👁</span>
</div>
<style>
html.incognito img, html.incognito video, html.incognito canvas,
html.incognito [data-testid="image"], html.incognito [data-testid="image"] img,
html.incognito .gallery-container, html.incognito .gallery-container img,
html.incognito .output-image, html.incognito .output-image img,
html.incognito .preview, html.incognito .preview img,
html.incognito gr-gallery, html.incognito gr-image {
    visibility: hidden !important;
}
</style>
<script>
function toggleIncognito(){
    var h=document.documentElement,i=document.getElementById('incognito-icon');
    var a=h.classList.toggle('incognito');
    if(i)i.textContent=a?'🚫':'👁';
    try{localStorage.setItem('incognito',a?'1':'0')}catch(e){}
}
(function(){
    var i=document.getElementById('incognito-icon');
    try{if(localStorage.getItem('incognito')==='1'){document.documentElement.classList.add('incognito');if(i)i.textContent='🚫';}}catch(e){}
})();
</script>
"""

# Puerto base dinamico
GRADIO_BASE_PORT = int(os.environ.get('GRADIO_SERVER_PORT', '7861'))
COMFYUI_PORT = os.environ.get('COMFYUI_PORT', '8188')

# CSS para la interfaz (Gradio 6.0+ requiere pasarlo a launch(), no a Blocks)
UI_CSS = """
    .gradio-container { max-width: 100% !important; width: 100% !important; margin: 0 !important; padding: 0 !important; }
    .main-tabs { width: 100% !important; }
"""


def prepare_environment():
    """
    Prepara el entorno de ejecución configurando rutas y variables globales.
    """
    import roop.globals
    import time
    
    # Configurar ruta de salida
    if not hasattr(roop.globals, 'output_path') or roop.globals.output_path is None:
        roop.globals.output_path = os.path.join(os.getcwd(), 'output')
    
    # Asegurar que el directorio de salida existe
    os.makedirs(roop.globals.output_path, exist_ok=True)
    
    # Configurar variables globales por defecto si no están establecidas
    if not hasattr(roop.globals, 'processing'):
        roop.globals.processing = True
    
    if not hasattr(roop.globals, 'execution_threads'):
        roop.globals.execution_threads = getattr(roop.globals.CFG, 'max_threads', 4) if hasattr(roop.globals, 'CFG') else 4
    
    if not hasattr(roop.globals, 'execution_providers'):
        roop.globals.execution_providers = suggest_execution_providers()
    
    # Configurar timestamp para nombres de archivo
    if not hasattr(roop.globals, 'start_time'):
        roop.globals.start_time = time.time()
    
    print(f"[ENV] output_path: {roop.globals.output_path}")
    print(f"[ENV] execution_threads: {roop.globals.execution_threads}")
    print(f"[ENV] execution_providers: {roop.globals.execution_providers}")


def suggest_execution_providers():
    """
    Sugiere los proveedores de ejecución disponibles (CUDA, CPU, etc.)
    """
    try:
        import onnxruntime as ort
        providers = ort.get_available_providers()
        # Priorizar CUDA sobre CPU
        if "CUDAExecutionProvider" in providers:
            return ["CUDAExecutionProvider", "CPUExecutionProvider"]
        return ["CPUExecutionProvider"]
    except ImportError:
        return ["CPUExecutionProvider"]


def show_msg(msg: str):
    """Muestra un mensaje al usuario."""
    print(f"[MSG] {msg}")


def find_available_port(start_port: int = 7861, max_attempts: int = 10) -> int:
    for port in range(start_port, start_port + max_attempts):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(('', port))
                return port
        except OSError:
            continue
    raise OSError(f"No hay puerto libre")


# Alias for backward compatibility
find_free_port = find_available_port


def cleanup_comfyui():
    """Keep the shared backend alive when a UI process closes."""
    print("[CLEANUP] ComfyUI compartido conservado al cerrar esta interfaz")


def check_comfy_status():
    from ui.tabs.comfy_launcher import is_comfyui_running
    if is_comfyui_running():
        return "🟢 running"
    return "🔴 stopped"


_comfy_start_lock = threading.Lock()
_comfy_start_running = False


def start_comfyui():
    """Arranca ComfyUI en segundo plano — no bloquea la UI (antes esperaba hasta 5 min)."""
    global _comfy_start_running
    if check_comfy_status() == "🟢 running":
        return "🟢 running"
    with _comfy_start_lock:
        if _comfy_start_running:
            return "🟡 iniciando… (pulsa ↻ para actualizar)"
        _comfy_start_running = True

    def _worker():
        global _comfy_start_running
        try:
            from ui.tabs.comfy_launcher import start
            start(directly_run=True)
        except Exception as e:
            print(f"[ComfyUI] Error arranque en background: {e}")
        finally:
            with _comfy_start_lock:
                _comfy_start_running = False

    threading.Thread(target=_worker, daemon=True).start()
    return "🟡 iniciando… (pulsa ↻ en ~30–90s)"


def stop_comfyui():
    from ui.tabs.comfy_launcher import stop
    stop()
    return check_comfy_status()


# ============== SD Launcher Functions ==============

def check_sd_status():
    """Verifica si SD WebUI está corriendo"""
    from ui.tabs.sd_launcher import get_last_url
    import socket
    
    # Verificar puertos comunes de SD
    for port in [9871, 9872, 9873, 9874, 9875]:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(1)
                if s.connect_ex(('127.0.0.1', port)) == 0:
                    return f"🟢 running (port {port})"
        except:
            pass
    
    url = get_last_url()
    if url:
        return f"🟡 {url}"
    return "🔴 stopped"


def start_sd():
    """Inicia SD WebUI"""
    from ui.tabs.sd_launcher import start as sd_start
    sd_start()
    return check_sd_status()


def stop_sd():
    """Detiene SD WebUI"""
    from ui.tabs.sd_launcher import stop as sd_stop
    sd_stop()
    return check_sd_status()


def open_sd_webview():
    """Abre SD en navegador/webview"""
    from ui.tabs.sd_launcher import get_last_url
    import webbrowser
    
    url = get_last_url()
    if url:
        webbrowser.open(url)
        return f"Abriendo: {url}"
    
    # Intentar puertos comunes
    for port in [9871, 9872, 9873]:
        url = f"http://127.0.0.1:{port}"
        try:
            import urllib.request
            urllib.request.urlopen(url, timeout=2)
            webbrowser.open(url)
            return f"Abriendo: {url}"
        except:
            pass
    
    return "SD no está disponible"


def create_ui():
    
    with gr.Blocks(title="AutoAuto - AI Editor v5.1484") as demo:
        # Header simple
        gr.Markdown("# AutoAuto")
        
        # Controles ComfyUI - compacto, mitad del ancho
        with gr.Row(elem_id="comfy-controls", variant="compact"):
            # Incognito toggle
            gr.HTML(INCOGNITO_HTML, elem_id="incognito-toggle")
            # Status pequeno a la izquierda
            comfy_status = gr.Text(
                value=check_comfy_status(),
                interactive=False,
                elem_id="comfy-status",
                show_label=False,
                min_width=100
            )
            # Botones pegados a la derecha
            with gr.Group(elem_id="comfy-buttons"):
                btn_refresh = gr.Button("↻", size="xs", variant="secondary")
                btn_start = gr.Button("▶", size="xs", variant="primary")
                btn_stop = gr.Button("⏹", size="xs", variant="stop")
        
        gr.Markdown("---")
        
        # Tabs
        with gr.Tabs() as tabs:
            # Tab 1: Generation
            gen_components = None
            with gr.Tab("🚀 Generate"):
                try:
                    from ui.tabs.gen.gen_tab import create_gen_tab
                    gen_components = create_gen_tab()
                except Exception as e:
                    gr.Markdown(f"Error: {e}")
                
                with gr.Accordion("🔌 Server Controls", open=False):
                    with gr.Row():
                        sd_status = gr.Text(
                            value=check_sd_status(),
                            label="Estado del Servidor",
                            interactive=False,
                            scale=2
                        )
                        sd_btn_refresh = gr.Button("↻", size="sm", variant="secondary", scale=1)
                    
                    with gr.Row():
                        sd_btn_start = gr.Button("▶ Iniciar Servidor", variant="primary", scale=1)
                        sd_btn_stop = gr.Button("⏹ Detener Servidor", variant="stop", scale=1)
                        sd_btn_open = gr.Button("🌐 Abrir WebUI Completa", variant="secondary", scale=1)
                    
                    sd_msg = gr.Textbox(label="Mensaje", interactive=False, visible=False)
            
            # Tab 2: Image Editor
            with gr.Tab("🎨 Image Editor"):
                try:
                    editor_components = create_img_editor_tab()
                    if gen_components:
                        from ui.tabs.gen.events import wire_editor_bridge
                        wire_editor_bridge(gen_components, editor_components)
                except Exception as e:
                    gr.Markdown(f"Error: {e}")
            
            # Tab 3: Face Swap
            with gr.Tab("Face Swap"):
                try:
                    from ui.tabs.faceswap_tab import faceswap_tab
                    faceswap_tab()
                except Exception as e:
                    gr.Markdown(f"Error: {e}")
            
            # Tab 4: Animate Image
            with gr.Tab("Animate Image"):
                try:
                    from ui.tabs.animate.ui import build_animate_ui
                    from ui.tabs.animate.events import wire_animate_events
                    animate_components = build_animate_ui()
                    wire_animate_events(animate_components)
                except Exception as e:
                    gr.Markdown(f"Error: {e}")

            # Tab 5: Mejorar fotos (Topaz-style)
            with gr.Tab("Mejorar fotos"):
                try:
                    from ui.tabs.enhance.tab import create_enhance_tab
                    create_enhance_tab()
                except Exception as e:
                    gr.Markdown(f"Error: {e}")

            # Tab 6: Settings
            with gr.Tab("Settings"):
                try:
                    from ui.tabs.settings_tab import settings_tab
                    settings_tab()
                except Exception as e:
                    gr.Markdown(f"Error: {e}")
        


def stop_comfyui():
    from ui.tabs.comfy_launcher import stop
    stop()
    return check_comfy_status()


# ============== SD Launcher Functions ==============

def check_sd_status():
    """Verifica si SD WebUI está corriendo"""
    from ui.tabs.sd_launcher import get_last_url
    import socket
    
    # Verificar puertos comunes de SD
    for port in [9871, 9872, 9873, 9874, 9875]:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(1)
                if s.connect_ex(('127.0.0.1', port)) == 0:
                    return f"🟢 running (port {port})"
        except:
            pass
    
    url = get_last_url()
    if url:
        return f"🟡 {url}"
    return "🔴 stopped"


def start_sd():
    """Inicia SD WebUI"""
    from ui.tabs.sd_launcher import start as sd_start
    sd_start()
    return check_sd_status()


def stop_sd():
    """Detiene SD WebUI"""
    from ui.tabs.sd_launcher import stop as sd_stop
    sd_stop()
    return check_sd_status()


def open_sd_webview():
    """Abre SD en navegador/webview"""
    from ui.tabs.sd_launcher import get_last_url
    import webbrowser
    
    url = get_last_url()
    if url:
        webbrowser.open(url)
        return f"Abriendo: {url}"
    
    # Intentar puertos comunes
    for port in [9871, 9872, 9873]:
        url = f"http://127.0.0.1:{port}"
        try:
            import urllib.request
            urllib.request.urlopen(url, timeout=2)
            webbrowser.open(url)
            return f"Abriendo: {url}"
        except:
            pass
    
    return "SD no está disponible"


def create_ui():
    
    with gr.Blocks(title="AutoAuto - AI Editor v5.1484") as demo:
        # Header simple
        gr.Markdown("# AutoAuto")
        
        # Controles ComfyUI - compacto, mitad del ancho
        with gr.Row(elem_id="comfy-controls", variant="compact"):
            # Incognito toggle
            gr.HTML(INCOGNITO_HTML, elem_id="incognito-toggle")
            # Status pequeno a la izquierda
            comfy_status = gr.Text(
                value=check_comfy_status(),
                interactive=False,
                elem_id="comfy-status",
                show_label=False,
                min_width=100
            )
            # Botones pegados a la derecha
            with gr.Group(elem_id="comfy-buttons"):
                btn_refresh = gr.Button("↻", size="xs", variant="secondary")
                btn_start = gr.Button("▶", size="xs", variant="primary")
                btn_stop = gr.Button("⏹", size="xs", variant="stop")
        
        gr.Markdown("---")
        
        # Tabs
        with gr.Tabs() as tabs:
            # Tab 1: Generation
            gen_components = None
            with gr.Tab("🚀 Generate"):
                try:
                    from ui.tabs.gen.gen_tab import create_gen_tab
                    gen_components = create_gen_tab()
                except Exception as e:
                    gr.Markdown(f"Error: {e}")
                
                with gr.Accordion("🔌 Server Controls", open=False):
                    with gr.Row():
                        sd_status = gr.Text(
                            value=check_sd_status(),
                            label="Estado del Servidor",
                            interactive=False,
                            scale=2
                        )
                        sd_btn_refresh = gr.Button("↻", size="sm", variant="secondary", scale=1)
                    
                    with gr.Row():
                        sd_btn_start = gr.Button("▶ Iniciar Servidor", variant="primary", scale=1)
                        sd_btn_stop = gr.Button("⏹ Detener Servidor", variant="stop", scale=1)
                        sd_btn_open = gr.Button("🌐 Abrir WebUI Completa", variant="secondary", scale=1)
                    
                    sd_msg = gr.Textbox(label="Mensaje", interactive=False, visible=False)
            
            # Tab 2: Image Editor
            with gr.Tab("🎨 Image Editor"):
                try:
                    editor_components = create_img_editor_tab()
                    if gen_components:
                        from ui.tabs.gen.events import wire_editor_bridge
                        wire_editor_bridge(gen_components, editor_components)
                except Exception as e:
                    gr.Markdown(f"Error: {e}")
            
            # Tab 3: Face Swap
            with gr.Tab("Face Swap"):
                try:
                    from ui.tabs.faceswap_tab import faceswap_tab
                    faceswap_tab()
                except Exception as e:
                    gr.Markdown(f"Error: {e}")
            
            # Tab 4: Animate Image
            with gr.Tab("Animate Image"):
                try:
                    from ui.tabs.animate.ui import build_animate_ui
                    from ui.tabs.animate.events import wire_animate_events
                    animate_components = build_animate_ui()
                    wire_animate_events(animate_components)
                except Exception as e:
                    gr.Markdown(f"Error: {e}")

            # Tab 5: Mejorar fotos (Topaz-style)
            with gr.Tab("Mejorar fotos"):
                try:
                    from ui.tabs.enhance.tab import create_enhance_tab
                    create_enhance_tab()
                except Exception as e:
                    gr.Markdown(f"Error: {e}")

            # Tab 6: Settings
            with gr.Tab("Settings"):
                try:
                    from ui.tabs.settings_tab import settings_tab
                    settings_tab()
                except Exception as e:
                    gr.Markdown(f"Error: {e}")
        
        # Eventos de ComfyUI
        btn_refresh.click(fn=check_comfy_status, outputs=[comfy_status], queue=False)
        btn_start.click(fn=start_comfyui, outputs=[comfy_status], queue=False)
        btn_stop.click(fn=stop_comfyui, outputs=[comfy_status], queue=False)
        
        # Eventos de SD Launcher
        sd_btn_refresh.click(fn=check_sd_status, outputs=[sd_status])
        sd_btn_start.click(fn=start_sd, outputs=[sd_status])
        sd_btn_stop.click(fn=stop_sd, outputs=[sd_status])
        
        sd_btn_open.click(fn=open_sd_webview, outputs=[sd_msg])

    return demo


def main():
    # Start capturing prints for console export
    from ui.globals import start_capturing_prints
    start_capturing_prints()

# Silenciar excepciones inofensivas de uvicorn/starlette en streaming SSE (desconexión de clientes/APK)
    import logging
    class _SuppressSSEStreamFilter(logging.Filter):
        def filter(self, record: logging.LogRecord) -> bool:
            msg = record.getMessage()
            return "Caught handled exception, but response already started" not in msg and "fastapi.exceptions.HTTPException: 404" not in msg

    logging.getLogger("uvicorn.error").addFilter(_SuppressSSEStreamFilter())
    logging.getLogger("starlette.error").addFilter(_SuppressSSEStreamFilter())
    
    import roop.globals
    server_name = getattr(roop.globals.CFG, "server_name", "") or "0.0.0.0"
    server_port = getattr(roop.globals.CFG, "server_port", 7861) or 7861
    server_share = getattr(roop.globals.CFG, "server_share", False)

    available_port = find_available_port(server_port)
    demo = create_ui()
    demo.queue()
    
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    autodeep_temp = os.path.join(project_root, ".autodeep_temp")
    allowed = [
        autodeep_temp,
        os.path.abspath(".autodeep_temp"),
        project_root,
    ]
    try:
        print(f"[UI] Iniciando servidor en {server_name}:{available_port} (share={server_share})...")
        demo.launch(
            server_name=server_name,
            server_port=available_port,
            share=server_share,
            show_error=True,
            quiet=False,
            allowed_paths=allowed,
            css=UI_CSS,
        )
    except OSError as e:
        if "Cannot find empty port" in str(e):
            print(f"[WARNING] Puerto {available_port} ocupado, buscando otro...")
            available_port = find_available_port(7870, 20)
            print(f"[INFO] Usando puerto alternativo: {available_port}")
            demo.launch(
                server_name=server_name,
                server_port=available_port,
                share=server_share,
                show_error=True,
                quiet=False,
                allowed_paths=allowed,
                css=UI_CSS,
            )
        else:
            raise


def run():
    """Alias for main()"""
    import logging
    logging.getLogger("uvicorn.error").addFilter(
        lambda record: "Caught handled exception, but response already started" not in record.getMessage()
    )
    main()


if __name__ == "__main__":
    main()
