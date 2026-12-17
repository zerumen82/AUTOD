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


def _tail_text(path: str, max_lines: int = 1500, max_bytes: int = 300_000) -> str:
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


def _read_console():
    return _tail_text(_resolve_log_path())


def console_tab():
    with gr.Tab("Consola") as tab:
        gr.Markdown("Consola embebida (salida en vivo del proceso). Se limpia en cada ejecución.")
        console_box = gr.Textbox(
            label="Consola",
            value="",
            lines=30,
            max_lines=40,
            interactive=False,
            buttons=["copy"],
        )
        with gr.Row():
            refresh_btn = gr.Button("Actualizar", variant="primary")

        refresh_btn.click(fn=_read_console, outputs=[console_box], queue=False)
        tab.select(fn=_read_console, outputs=[console_box], queue=False)

        timer = gr.Timer(1.0)
        timer.tick(fn=_read_console, outputs=[console_box], queue=False)
