import os
from collections import deque

import gradio as gr


def _resolve_log_path() -> str:
    path = os.environ.get("AUTOAUTO_UI_LOG_PATH", "").strip()
    if path and os.path.isfile(path):
        return path
    try:
        import roop.globals as rg
        path = str(getattr(rg, "ui_session_log_path", "") or "").strip()
        if path and os.path.isfile(path):
            return path
    except Exception:
        pass
    return ""


def _tail_text(path: str, max_lines: int = 1200, max_bytes: int = 200_000) -> str:
    if not path or not os.path.isfile(path):
        return ""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > max_bytes:
                f.seek(-max_bytes, os.SEEK_END)
            data = f.read()
        text = data.decode("utf-8", errors="replace")
        if size > max_bytes:
            nl = text.find("\n")
            if nl >= 0:
                text = text[nl + 1:]
        lines = deque(text.splitlines(), maxlen=max_lines)
        return "\n".join(lines)
    except Exception as e:
        return f"(no se pudo leer la consola: {e})"


def _read_console_force():
    return _tail_text(_resolve_log_path())


def console_tab():
    with gr.Tab("Consola") as tab:
        gr.Markdown("Consola embebida (salida en vivo del proceso). Se limpia en cada ejecución.")
        gr.HTML("""
<style>
#autoauto_console_box textarea,
#autoauto_console_box input {
  background: #000000 !important;
  color: #d4d4d4 !important;
  font-family: Consolas, "Cascadia Mono", "Courier New", monospace !important;
  font-size: 12px !important;
  line-height: 1.45 !important;
  border: 1px solid #3a3a3a !important;
  border-radius: 0 !important;
  caret-color: #00ff5a !important;
  box-shadow: none !important;
}
#autoauto_console_box label span {
  color: #00ff5a !important;
  font-family: Consolas, "Cascadia Mono", "Courier New", monospace !important;
  letter-spacing: 0.5px;
}
#autoauto_console_box .wrap, #autoauto_console_box .container {
  background: #000000 !important;
  border-radius: 0 !important;
}
#autoauto_console_box button { color: #00ff5a !important; }
</style>
""")
        console_box = gr.Textbox(
            label=">_ CONSOLA",
            value="",
            lines=32,
            max_lines=32,
            interactive=False,
            buttons=["copy"],
            elem_id="autoauto_console_box",
            autoscroll=True,
        )

        # Solo refresca al entrar en la pestaña (evita carga periódica sobre Gradio).
        tab.select(fn=_read_console_force, outputs=[console_box], queue=False, show_progress="hidden")
