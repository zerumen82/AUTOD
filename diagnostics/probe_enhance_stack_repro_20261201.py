"""Reproduce preset stacking through the REAL wired Gradio handlers.

Simula lo que hace el navegador: click preset A -> lee los sliders que devuelve
-> click preset B pasando esos sliders como `current_vals`. Si el 2.º machaca en
vez de sumar, el bug está en el cableado (los sliders no vuelven como base).
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import gradio as gr  # noqa: E402

from ui.tabs.enhance import events as E  # noqa: E402
from ui.tabs.enhance.ui import build_enhance_ui  # noqa: E402

SAMPLE = ROOT / "diagnostics" / "out" / "office" / "window.png"


def _unwrap(update):
    """Devuelve el value de un gr.update o None si es no-op."""
    if isinstance(update, dict):
        return update.get("value")
    return getattr(update, "value", None)


def main():
    with gr.Blocks() as demo:
        comps = build_enhance_ui()
        E.wire_events(comps)

    # Localiza los handlers de los botones de preset por el nombre capturado.
    handlers = {}
    fns = demo.fns.values() if isinstance(demo.fns, dict) else demo.fns
    for entry in fns:
        f = getattr(entry, "fn", entry)
        if not callable(f):
            continue
        code = getattr(f, "__code__", None)
        if code is None:
            continue
        if code.co_name != "select_and_apply":
            continue
        closure = f.__closure__ or ()
        name = None
        for cell in closure:
            val = cell.cell_contents
            if isinstance(val, str) and val in E.load_presets():
                name = val
                break
        if name:
            handlers[name] = f

    print("handlers encontrados:", sorted(handlers)[:5], "...", len(handlers))
    assert "Retrato" in handlers and "Realista" in handlers, "faltan handlers de preset"

    slider_keys = [
        "denoise_slider", "sharpen_slider", "recover_slider", "upscale_factor",
        "exposure_slider", "shadow_slider", "highlight_slider", "temperature_slider",
        "grain_strength_slider", "grain_size_slider", "deband_slider", "vibrance_slider",
    ]
    face_model = comps["face_model"]

    # Valores iniciales de los sliders (defaults de fábrica).
    def slider_values():
        vals = []
        for k in slider_keys:
            v = comps[k].value
            vals.append(v)
        return vals

    base_inputs = [comps["input_files"], comps["input_folder"], comps["preview_photo"], comps["select_all"]]
    # Carga la foto de ejemplo en la cola.
    E._LAST_QUEUE_PATHS.clear()
    E._LAST_QUEUE_PATHS.append(str(SAMPLE))
    comps["preview_photo"].value = str(SAMPLE)

    def click(name):
        f = handlers[name]
        current = slider_values()
        args = [None, None, str(SAMPLE), False] + current + [face_model.value]
        outs = f(*args)
        # Aplica los updates a los sliders (feedback del navegador).
        for k, upd in zip(slider_keys, outs[: len(slider_keys)]):
            v = _unwrap(upd)
            if v is not None:
                comps[k].value = v
        return outs

    print("sliders iniciales:", slider_values())
    click("Retrato")
    print("tras Retrato  :", slider_values())
    click("Realista")
    print("tras Realista :", slider_values())
    click("Ultra realista")
    print("tras Ultra    :", slider_values())

    dn = comps["denoise_slider"].value
    sh = comps["sharpen_slider"].value
    print(f"\nRESULTADO denoise={dn} sharpen={sh}")
    if dn and sh and (dn > 16 or sh > 14):
        print("PASS: el 2.º/3.er preset SUMA sobre el anterior")
    else:
        print("FAIL: el preset machaca (no suma) -> bug de cableado")


if __name__ == "__main__":
    main()