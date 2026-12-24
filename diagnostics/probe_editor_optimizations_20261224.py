#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Probe v5.1630 - optimizaciones de lentitud del Image Editor.

Casos directos, sin GPU ni ComfyUI:
1. cámara: "mostrar el pene"/"show the penis" no son cámara; "improve the
   angle", "from behind" y "change the camera angle" sí.
2. `_added_face_mask`: un bbox desproporcionado (948x583 sobre caras de
   ~160 px) no se marca como cara nueva; una cara lejana con bbox normal
   sí (contrato del probe 2026-10-17).
3. `events.OBJECTIVE_FAILURE_SOURCES`: solo las fuentes objetivo medido
   justifican el reintento; el veredicto aislado del VLM no.
4. `_apply_prompt_rewriter` con `allow_load=False` no carga el rewriter.
"""
import os
import sys
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from roop.img_editor.img_editor_manager import ImgEditorManager
from roop.img_editor.nlp.semantic_analyzer import is_camera_view_request
from ui.tabs.img_editor import events


results = []


def check(name, condition, detail=""):
    ok = bool(condition)
    results.append(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""), flush=True)


# ---------------------------------------------------------------- cámara
CAM_CASES = [
    ("mostrar el pene", False),
    ("show the penis", False),
    ("improve the angle", True),
    ("from behind", True),
    ("change the camera angle", True),
]
for prompt, expected in CAM_CASES:
    got = is_camera_view_request(prompt)
    check(f"cámara {prompt!r} -> {expected}", got == expected, f"got={got}")


# ------------------------------------------- OBJECTIVE_FAILURE_SOURCES
expected_sources = {
    "measured_request", "described_subject", "measured_removal",
    "hair_mask", "visual_change", "compound_clauses", "unmeasured_clauses",
}
check("OBJECTIVE_FAILURE_SOURCES contiene las fuentes objetivo",
      expected_sources.issubset(set(events.OBJECTIVE_FAILURE_SOURCES)),
      str(sorted(events.OBJECTIVE_FAILURE_SOURCES)))


# ------------------------------------------- _added_face_mask geometría
def _photo(width=400, height=600, seed=7):
    rng = np.random.default_rng(seed)
    base = np.full((height, width, 3), 120.0)
    base += rng.normal(0, 34, (height, width, 3))
    base[:, : width // 2] += 38.0
    return Image.fromarray(np.clip(base, 0, 255).astype(np.uint8))


def _face(x1, y1, x2, y2, score=0.93):
    return SimpleNamespace(bbox=[x1, y1, x2, y2], det_score=score)


def _detect_with_extra(extra):
    source = _photo()
    reference = [_face(120, 180, 240, 340), _face(260, 380, 360, 500)]
    edited = source.copy()

    def detect(image):
        if image is source:
            return reference
        return reference + extra

    return source, edited, reference, detect


# bbox normal (110x130) lejos de toda referencia -> máscara
source, edited, reference, detect = _detect_with_extra([_face(140, 60, 250, 190)])
manager = ImgEditorManager()
with patch.object(ImgEditorManager, "_detect_edit_faces", side_effect=detect):
    mask = manager._added_face_mask(source, edited, reference)
check("cara lejana con bbox normal sí marca máscara", mask is not None)

# bbox desproporcionado (948x583) -> rechazada (None)
source, edited, reference, detect = _detect_with_extra([_face(0, 0, 948, 583)])
manager = ImgEditorManager()
with patch.object(ImgEditorManager, "_detect_edit_faces", side_effect=detect):
    mask = manager._added_face_mask(source, edited, reference)
check("cara con bbox desproporcionado se rechaza", mask is None)


# ------------------------------------------- _apply_prompt_rewriter sin load
manager = ImgEditorManager()
with patch(
    "roop.img_editor.prompt_rewriter.get_prompt_rewriter",
    side_effect=AssertionError("no debe cargar el rewriter"),
):
    out = manager._apply_prompt_rewriter(
        "Quita el pelo", magnitude=0.5, body_transform=False, allow_load=False,
    )
check("rewriter sin load devuelve valores por defecto", out == (
    "Quita el pelo", 0.5, "subject", True, False, False, [], "",
), str(out))


# ------------------------------------------- events: veredicto VLM aislado
class VLMOnlyFakeManager:
    def __init__(self, reply):
        self.reply = reply
        self.calls = 0

    def generate_intelligent(self, **kwargs):
        self.calls += 1
        image, message, _score = self.reply
        self._last_instruction_compliance = {
            "compliant": False,
            "reason": "FAIL",
        }
        return image, message, None

    def _release_local_gpu_before_comfy(self):
        pass


red = Image.new("RGB", (8, 8), "red")
manager = VLMOnlyFakeManager((red, "Verificación visual: no confirmada", None))
with (
    patch.object(events, "get_img_editor_manager", return_value=manager),
    patch.object(events, "_cleanup_vram"),
    patch.object(events, "get_img_editor_output_dir", return_value="diagnostics"),
    patch.object(Image.Image, "save"),
):
    result, message, _ = events.on_generate(
        Image.new("RGB", (8, 8)), "make the man bald",
        "longcat", 0.0, False, 3, False, "hd",
    )
check("veredicto VLM aislado no reintenta", manager.calls == 1,
      f"calls={manager.calls}")


passed = sum(1 for ok in results if ok)
print(f"\n{passed}/{len(results)} comprobaciones")
sys.exit(0 if passed == len(results) else 1)
