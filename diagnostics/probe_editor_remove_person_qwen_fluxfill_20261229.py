"""v5.1648 — quitar personas/objetos no se enruta como cambio corporal y usa Flux Fill.

Caso real (log `logs/ui_start_20261229_170609.log`): «ELIMINALAS SOMBRAS DEL
CHICO» y «elimina al chico» con motor qwen_edit. El verbo inglés «remove»
activaba attribute_body/uncover (BodyTransform 0.25) y la cláusula terminaba
en «Cambio corporal sin selección: el marco no se reinterpreta» sin editar; y
aunque el log anunciaba «Structural remove → Flux Fill inpaint», Qwen no está
en la lista de motores Flux Fill y la retirada se hacía con Qwen + pegado por
máscara (residual 22-23 %).
"""
import os
import sys
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from roop.img_editor.img_editor_manager import ImgEditorManager  # noqa: E402
from roop.img_editor.nlp.semantic_analyzer import (  # noqa: E402
    LightLocalIntentAnalyzer,
)


def main() -> int:
    failures = []

    def check(name, ok):
        print(f"[{'PASS' if ok else 'FAIL'}] {name}", flush=True)
        if not ok:
            failures.append(name)

    analyzer = LightLocalIntentAnalyzer()
    for prompt in (
        "remove the boy's shadows",
        "remove the boy",
        "remove the man from the photo",
        "remove the spoon beside the cup",
        "quita al hombre de la foto",
        "elimina al chico",
        "remove the dog",
    ):
        check(
            f"retirada sin cuerpo: {prompt!r} "
            f"(body={analyzer.get_body_transform_intensity(prompt):.3f})",
            analyzer.get_body_transform_intensity(prompt) == 0.0
            and analyzer.get_structural_bias(prompt) == "remove",
        )
    for prompt in (
        "la chica de su lado debe ir sin blusa",
        "la mujer debe ir sin zapatos",
        "la mujer debe ir sin medias en las piernas",
    ):
        check(
            f"cambio corporal sigue medido: {prompt!r}",
            analyzer.get_body_transform_intensity(prompt) > 0.08
            and analyzer.get_body_direction(prompt) == "uncover",
        )

    # El objetivo compuesto «boy's shadows» no tiene máscara CLIPSeg propia:
    # se mide por su componente «boy» y la oclusión usa la misma consulta.
    source = Image.new("RGB", (240, 160), (100, 120, 140))
    mask_arr = np.zeros((160, 240), np.uint8)
    mask_arr[40:120, 40:100] = 255
    target = Image.fromarray(mask_arr)
    queries = []

    def generate_mask(_image, query):
        queries.append(query)
        return target if query == "boy" else None

    manager = ImgEditorManager()
    with patch.object(
        manager, "_get_clipseg_masker",
        return_value=SimpleNamespace(generate_mask=generate_mask),
    ):
        measured = manager._build_object_removal_mask(
            source, target="boy's shadows", faces=(),
        )
    check("objetivo posesivo cae a su componente medido",
          measured is not None and queries[:3] == ["boy's shadows", "shadows", "boy"])
    check("máscara del componente conservada",
          measured is not None
          and int(np.asarray(measured.convert("L")).astype(bool).sum()) == 4800)

    # Con engine qwen_edit, una retirada medida va a Flux Fill (máscara), no a
    # Qwen Image Edit con pegado por máscara.
    calls = []

    class FluxClient:
        def load(self, *_args, **_kwargs):
            return True, "ok"

    flux_client = FluxClient()
    qwen_used = []

    def fake_generate(cli, **kwargs):
        calls.append((cli, kwargs))
        arr = np.asarray(source).copy()
        arr[40:120, 40:100] = (150, 150, 150)
        return SimpleNamespace(image=Image.fromarray(arr)), "ok"

    manager = ImgEditorManager()
    manager._generate_after_gpu_release = fake_generate
    manager._release_local_gpu_before_comfy = lambda: None
    with patch("ui.tabs.comfy_launcher.is_comfyui_running", return_value=True), \
         patch("ui.tabs.comfy_launcher.start",
               side_effect=AssertionError("no backend en probe")), \
         patch("roop.face_util.get_face_analyser", return_value=None), \
         patch("roop.face_util.get_face_analyser_cpu", return_value=None), \
         patch.object(manager, "_get_clipseg_masker",
                      return_value=SimpleNamespace(generate_mask=generate_mask)), \
         patch.object(manager, "_validate_visual_edit",
                      return_value=(True, "ok")), \
         patch.object(manager, "_measure_requested_change", return_value=""), \
         patch("roop.img_editor.prompt_translator.translate_prompt",
               side_effect=lambda text, *_a, **_k: text), \
         patch("roop.img_editor.icedit_comfy_client.ICEditComfyClient._resolve_flux_fill",
               return_value=os.path.abspath(__file__)), \
         patch("roop.img_editor.flux_edit_comfy_client.get_flux_edit_comfy_client",
               return_value=flux_client), \
         patch("roop.img_editor.qwen_edit_comfy_client.get_qwen_edit_comfy_client",
               side_effect=lambda: qwen_used.append(1)):
        output, message, _ = manager.generate_intelligent(
            source, "remove the boy", engine="qwen_edit",
            use_rewriter=False, enhance_faces=False,
        )
    check("retirada produjo imagen", output is not None)
    check("Qwen no ejecuta la retirada", not qwen_used)
    check("Flux Fill recibe la máscara medida",
          bool(calls) and calls[0][0] is flux_client
          and calls[0][1].get("mask_image") is not None
          and calls[0][1].get("grow_mask_by") == 48)
    check("prompt de retirada completo",
          bool(calls)
          and "Remove the boy completely" in calls[0][1].get("prompt", ""))

    print(f"\n{len(failures)} fallos")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
