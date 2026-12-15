# -*- coding: utf-8 -*-
"""Guarda de zona de respaldo diminuta para objetivo nombrado (v5.1590).

Medido 2026-12-15 21:43 (sesión de grupo foto 800×533, mujer pequeña):
los «zapatos» medidos eran de los hombres y se descartaron enteros por
persona equivocada; el respaldo de ropa medía 492 px (2,4 % de la
sujeto) y el editor quemó tres pasadas regenerando ese micro-recorte
sin quitar el objeto (piel 39 %→1 % en la zona). En foto normal la
cuota de ropa medida es 33 %. La guarda exige la cuota mínima de
config o conserva la foto sin gastar pasadas.
"""
import sys

sys.path.insert(0, ".")

import numpy as np
from PIL import Image

from roop.img_editor.img_editor_manager import ImgEditorManager as M
from roop.img_editor.selected_region_edit import (
    _described_subject_mask,
    _fallback_clothing_viable,
    _measured_clothing_zone,
)

FAILURES = []


def check(label, ok, detail=""):
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILURES.append(label)


def main():
    manager = M()
    from roop.img_editor.selected_region_edit import selection

    settings = selection.load_settings()["edit"]["local_target_refinement"]
    check("config local_fallback_min_subject_share=0.05",
          settings.get("local_fallback_min_subject_share") == 0.05,
          str(settings.get("local_fallback_min_subject_share")))

    # Unidades sintéticas.
    subject = np.zeros((100, 100), dtype=bool)
    subject[10:90, 10:90] = True  # 6400 px
    tiny = np.zeros((100, 100), dtype=bool)
    tiny[10:22, 10:22] = True     # 144 px = 2,25 %
    big = np.zeros((100, 100), dtype=bool)
    big[10:60, 10:60] = True      # 2500 px = 39 %
    check("respaldo del 2,25 % no viable", _fallback_clothing_viable(tiny, subject) is False)
    check("respaldo del 39 % viable", _fallback_clothing_viable(big, subject) is True)
    check("sin zona no viable", _fallback_clothing_viable(None, subject) is False)
    try:
        _fallback_clothing_viable(big, subject, {})
        check("sin clave en config: error visible", False, "no lanzó")
    except (KeyError, ValueError) as exc:
        check("sin clave en config: error visible", True, str(exc)[:60])

    # Foto real del fallo (salida de la sesión 21:43; la sujeto sigue pequeña).
    group = Image.open("img_editor/edit_1797368093.png").convert("RGB")
    g_subject, _ = _described_subject_mask(manager, group, ["The woman", "la mujer"])
    g_clothing = _measured_clothing_zone(manager, group, g_subject, None) if g_subject is not None else None
    g_viable = _fallback_clothing_viable(g_clothing, g_subject)
    g_share = (int(np.asarray(g_clothing, dtype=bool).sum())
               / max(1, int(np.asarray(g_subject, dtype=bool).sum()))) if g_subject is not None else -1
    check("foto de grupo 21:43: respaldo no viable (conserva sin gastar pasadas)",
          g_viable is False, f"cuota={g_share:.3f}")

    # Control en foto normal (mujer a cuerpo entero).
    control = Image.open("img_editor/edit_1797345944.png").convert("RGB")
    c_subject, _ = _described_subject_mask(manager, control, ["The woman", "la mujer"])
    c_clothing = _measured_clothing_zone(manager, control, c_subject, None) if c_subject is not None else None
    c_viable = _fallback_clothing_viable(c_clothing, c_subject)
    c_share = (int(np.asarray(c_clothing, dtype=bool).sum())
               / max(1, int(np.asarray(c_subject, dtype=bool).sum()))) if c_subject is not None else -1
    check("foto normal: respaldo viable (cuota medida 33 %)",
          c_viable is True, f"cuota={c_share:.3f}")

    print(f"\nRESULTADO: {'PASS' if not FAILURES else 'FAIL'} ({len(FAILURES)} fallos)")
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    raise SystemExit(main())
