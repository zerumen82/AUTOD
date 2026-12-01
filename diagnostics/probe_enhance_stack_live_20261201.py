"""Live probe: ¿los sliders se actualizan entre clicks de preset en la UI real?

Lanza el Blocks real en un puerto aislado y llama a los handlers de los botones
de preset con fn_index, devolviendo los sliders como haría el navegador.
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import gradio as gr  # noqa: E402
from gradio_client import Client  # noqa: E402

from ui.tabs.enhance import events as E  # noqa: E402
from ui.tabs.enhance.ui import build_enhance_ui  # noqa: E402

PORT = 7871
SAMPLE = ROOT / "diagnostics" / "out" / "office" / "window.png"
SLIDER_KEYS = [
    "denoise_slider", "sharpen_slider", "recover_slider", "upscale_factor",
    "exposure_slider", "shadow_slider", "highlight_slider", "temperature_slider",
    "grain_strength_slider", "grain_size_slider", "deband_slider", "vibrance_slider",
]


def find_handlers(demo):
    out = {}
    fns = demo.fns.values() if isinstance(demo.fns, dict) else demo.fns
    for idx, entry in enumerate(fns):
        f = getattr(entry, "fn", entry)
        code = getattr(f, "__code__", None)
        if code is None or code.co_name != "select_and_apply":
            continue
        for cell in (f.__closure__ or ()):
            val = cell.cell_contents
            if isinstance(val, str) and val in E.load_presets():
                out[val] = idx
                break
    return out


def main():
    with gr.Blocks() as demo:
        comps = build_enhance_ui()
        E.wire_events(comps)
    handlers = find_handlers(demo)
    print("fn_index presets:", handlers)
    assert "Retrato" in handlers and "Realista" in handlers

    E._LAST_QUEUE_PATHS.clear()
    E._LAST_QUEUE_PATHS.append(str(SAMPLE))

    demo.launch(server_name="127.0.0.1", server_port=PORT, prevent_thread_lock=True, quiet=True)
    time.sleep(2.0)
    client = Client(f"http://127.0.0.1:{PORT}", verbose=False)

    defaults = [comps[k].value for k in SLIDER_KEYS]
    face = comps["face_model"].value
    print("defaults:", defaults)

    def _val(u):
        if isinstance(u, dict):
            return u.get("value")
        return getattr(u, "value", u)

    def click(name, sliders):
        args = [None, None, str(SAMPLE), False] + list(sliders) + [face]
        res = client.predict(*args, fn_index=handlers[name])
        new = [_val(x) for x in res[: len(SLIDER_KEYS)]]
        return new, res

    s1, _ = click("Retrato", defaults)
    print("tras Retrato :", s1)
    s2, _ = click("Realista", s1)
    print("tras Realista:", s2)

    dn, sh = s2[0], s2[1]
    print(f"\nRESULTADO denoise={dn} sharpen={sh}")
    print("PASS: suma" if (dn and sh and (dn > 16 or sh > 14)) else "FAIL: reemplaza")
    demo.close()


if __name__ == "__main__":
    main()