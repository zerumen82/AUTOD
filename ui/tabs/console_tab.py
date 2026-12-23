import os
import gradio as gr


def _session_log_path() -> str:
    path = (os.environ.get("AUTOAUTO_UI_LOG_PATH") or "").strip()
    if path and os.path.exists(path):
        return path
    try:
        import roop.globals as rg
        path = str(getattr(rg, "ui_session_log_path", "") or "").strip()
        if path and os.path.exists(path):
            return path
    except Exception:
        pass
    return ""


def _read_console_tail(max_chars: int = 60000) -> str:
    path = _session_log_path()
    if not path:
        return "[consola] Sin log de sesion activo."
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max_chars))
            data = f.read()
        text = data.decode("utf-8", errors="replace")
        if size > max_chars:
            text = "[... inicio recortado ...]\n" + text
        return text or ""
    except Exception as e:
        return f"[consola] No se pudo leer el log: {e}"


def mount_console_route(demo):
    return False


def console_tab():
    initial = _read_console_tail()
    with gr.Tab("Consola"):
        gr.HTML("""
<style>
#autoauto_console_box textarea {
  background:#0c0c0c !important;
  color:#f2f2f2 !important;
  font-family:Consolas,'Cascadia Mono','Courier New',monospace !important;
  font-size:12px !important;
  line-height:1.45 !important;
  border:1px solid #2a2a2a !important;
  scrollbar-width:none !important;
}
#autoauto_console_box textarea::-webkit-scrollbar{width:0!important;height:0!important;display:none!important;}
#autoauto_console_box label span { color:#f2f2f2 !important; font-family:Consolas,'Cascadia Mono','Courier New',monospace !important; }
</style>
""")
        reload_btn = gr.Button("↻", size="sm")
        console_box = gr.Textbox(
            label=">_ CONSOLA",
            value=initial,
            lines=28,
            max_lines=28,
            interactive=False,
            buttons=[reload_btn, "copy"],
            elem_id="autoauto_console_box",
            autoscroll=True,
        )
        reload_btn.click(
            fn=_read_console_tail,
            inputs=None,
            outputs=[console_box],
            queue=False,
            show_progress="hidden",
        )
