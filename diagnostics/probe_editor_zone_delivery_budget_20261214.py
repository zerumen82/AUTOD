#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Probe v5.1562 — entrega de zona sin borde binario y presupuesto con division.

Reproduce sin GPU ni ComfyUI, sobre `_vision_zone_pass` y
`edit_described_subject`, los tres hechos del log real 2026-12-14
00:35 («sin zapatos», imagen entregada con pies fantasma):

1. Con objetivo nombrado, el compuesto final reimponia la mascara
   binaria de escritura y descartaba el feather hacia fuera que el
   propio pegado habia aplicado: el pixel a 8 px de la zona medida
   (dentro del feather configurado) volvia intacto de la foto.
2. Con la zona dividida en 2 componentes y max_passes=2, las dos
   pasadas iniciales agotaban el presupuesto compartido y no quedaba
   reintento ni ruta directa, aunque un componente hubiera fallado.
3. Control: sin objetivo nombrado la entrega sigue siendo el recorte
   exacto a la zona medida (contrato v5.1352 intacto).

v5.1563 (re-prueba v5.1562, «mal»): la reconciliación por piel aceptó
un residual del 97% con la piel entregada MENOR que la de partida
(75% -> 56%) porque la zona ya era «piel» antes de editar. El
override debe exigir mejora sobre la partida, no solo mayoría. Y el
contexto de recorte de una zona alargada debe salir del lado mayor
en ambos ejes: con pad por eje, una zona vertical de 52x160 dejaba
un recorte de 95x272 donde el motor repintaba el objetivo.
"""
import os
import sys
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image  # noqa: E402

from roop.img_editor import selected_region_edit as sre  # noqa: E402
from roop.img_editor.img_editor_manager import ImgEditorManager  # noqa: E402

W = H = 400
ZONE = (140, 300, 260, 360)  # x1,y1,x2,y2 del rectangulo objetivo
SKIN = (205, 155, 135)
DARK = (25, 25, 120)
FLOOR = (170, 170, 170)

results = []


def check(name, condition, detail=""):
    results.append((name, bool(condition)))
    print(f"[{'PASS' if condition else 'FAIL'}] {name}"
          + (f" — {detail}" if detail else ""), flush=True)


def _rect(shape, box):
    m = np.zeros(shape, dtype=bool)
    m[box[1]:box[3], box[0]:box[2]] = True
    return m


def build_image():
    img = Image.new("RGB", (W, H), FLOOR)
    arr = np.asarray(img).copy()
    arr[40:390, 80:320] = (200, 150, 130)  # persona
    arr[ZONE[1]:ZONE[3], ZONE[0]:ZONE[2]] = DARK  # objetivo medido
    return Image.fromarray(arr)


class FakeClient:
    def __init__(self, solid_color=SKIN):
        self.solid_color = solid_color
        self.calls = []

    def load(self, **kwargs):
        self.calls.append(("load", kwargs))
        return True, "OK"

    def generate(self, **kwargs):
        self.calls.append(kwargs)
        crop = kwargs.get("image")
        size = crop.size if crop is not None else (W, H)
        return SimpleNamespace(
            image=Image.new("RGB", size, self.solid_color)), "OK"


def noop(*args, **kwargs):
    return None


class ZoneMasker:
    def generate_mask(self, image, query):
        mask = Image.new("L", (image.width, image.height), 0)
        arr = np.asarray(mask).copy()
        arr[ZONE[1]:ZONE[3], ZONE[0]:ZONE[2]] = 255
        return Image.fromarray(arr)


def run_pass(manager, target_query):
    image = build_image()
    zone = _rect((H, W), ZONE)
    support = _rect((H, W), (80, 40, 320, 390))
    settings = {
        "crop_context_fraction": 0.35, "crop_max_area": 1.0,
        "minimum_reference_side": 64, "maximum_reference_side": 768,
        "target_write_margin_fraction": 0.08,
        "residual_failure_fraction": 0.05,
        "residual_retry_growth_fraction": 0.35,
        "residual_retry_growth_fraction_2": 0.7,
        "residual_retry_min_radius_pixels": 8,
    }
    with patch.object(manager, "_release_local_gpu_before_comfy", noop), \
            patch.object(manager, "_get_clipseg_masker",
                         return_value=ZoneMasker()), \
            patch("roop.img_editor.selected_region_edit._harmonize_patch",
                  side_effect=lambda patch_img, *a, **k: patch_img), \
            patch.object(sre, "_measured_residual", return_value=0), \
            patch("cv2.seamlessClone", side_effect=cv2.error("skip")):
        composed, note = sre._vision_zone_pass(
            manager, FakeClient(), image, zone, support, "remove target",
            "", 424242, settings, noop, lambda: False,
            recipe={"steps": 4, "guidance": 3.5, "denoise": 1.0,
                    "no_kontext": True},
            label="probe", target_query=target_query, auto_cover=False,
        )
    return image, composed, note


def px(img, x, y):
    return tuple(int(v) for v in np.asarray(img)[y, x])


def diff(a, b):
    return max(abs(int(a[i]) - int(b[i])) for i in range(3))


def main():
    manager = ImgEditorManager.__new__(ImgEditorManager)
    manager._release_local_gpu_before_comfy = noop

    # --- 1. Entrega con objetivo nombrado: feather aplicado, no binario.
    image, composed, _note = run_pass(manager, "target_object")
    check("objetivo: la pasada produce imagen", composed is not None)
    if composed is not None:
        inside = px(composed, 200, 330)
        check("objetivo: dentro de la zona manda el parche",
              diff(inside, SKIN) <= 2, f"inside={inside}")
        # Anillo de escritura: round(0.08*sqrt(7200)) = 7 px; el feather
        # de esta pasada lleva radio 4 sobre ese anillo, asi que el
        # blend parcial se mide a 10 px fuera de la zona (3 px fuera
        # del anillo, alpha=0.5) y a 8 px ya manda el parche.
        near = px(composed, ZONE[0] - 10, 330)
        orig_near = px(image, ZONE[0] - 10, 330)
        check("objetivo: en el feather el pixel mezcla (no corte binario)",
              0 < diff(near, orig_near) < diff(SKIN, orig_near),
              f"near={near} orig={orig_near}")
        far_x = ZONE[0] - 40
        far = px(composed, far_x, 330)
        check("objetivo: lejos de la zona la foto queda intacta",
              far == px(image, far_x, 330), f"far={far}")

    # --- 3. Control sin objetivo: recorte exacto, cero sangrado.
    image2, composed2, _note2 = run_pass(manager, "")
    check("sin objetivo: la pasada produce imagen", composed2 is not None)
    if composed2 is not None:
        near2 = px(composed2, ZONE[0] - 8, 330)
        check("sin objetivo: a 8 px fuera la foto queda intacta",
              near2 == px(image2, ZONE[0] - 8, 330), f"near={near2}")

    # --- 2. Presupuesto: zona dividida en 2 con max=2 deja 1 reintento.
    # Mismo andamiaje que run_described en probe_editor_barefoot_state.
    from PIL import ImageDraw

    class BarefootMasker:
        def generate_mask(self, image, query):
            q = (query or "").lower()
            mask = Image.new("L", (W, H), 0)
            draw = ImageDraw.Draw(mask)
            if any(w in q for w in ("woman", "mujer", "subject")):
                draw.rectangle((80, 40, 320, 380), fill=255)
            elif any(w in q for w in ("barefoot", "descalza")):
                draw.rectangle((140, 330, 260, 380), fill=255)
            else:
                return None
            return mask

    manager2 = ImgEditorManager()
    captured = {"calls": 0}

    def fake_pass(mgr, cli, img, zone, support, prompt, *args, **kwargs):
        captured["calls"] += 1
        return img.copy(), f"objetivo sigue medido: {sre.TARGET_RESIDUAL_FAIL}"

    comp_a = _rect((H, W), (140, 330, 200, 380))
    comp_b = _rect((H, W), (200, 330, 260, 380))
    budget = {"used": 0, "max": 2}
    from contextlib import ExitStack
    patches = [
        patch.object(manager2, "_get_clipseg_masker",
                     return_value=BarefootMasker()),
        patch.object(manager2, "_release_local_gpu_before_comfy", noop),
        patch.object(manager2, "_request_region_on_subject", return_value=None),
        patch("ui.tabs.comfy_launcher.is_comfyui_running", return_value=True),
        patch("roop.img_editor.selected_region_edit.allow_model",
              return_value=(True, "")),
        patch("roop.img_editor.selected_region_edit.permit_automatic_model", noop),
        patch("roop.img_editor.selected_region_edit._measured_clothing_zone",
              return_value=_rect((H, W), (90, 100, 310, 300))),
        patch("roop.img_editor.selected_region_edit._split_zone_components",
              return_value=[comp_a, comp_b]),
        patch("roop.img_editor.selected_region_edit._vision_zone_pass",
              fake_pass),
        patch("roop.img_editor.flux_edit_comfy_client.get_flux_edit_comfy_client",
              return_value=FakeClient()),
    ]
    with ExitStack() as stack:
        for p in patches:
            stack.enter_context(p)
        out = sre.edit_described_subject(
            manager2, build_image(), "la mujer debe ir descalza",
            "The woman must go barefoot",
            [SimpleNamespace(bbox=np.array([170, 50, 230, 110], dtype=float))],
            engine="longcat", automatic=True, pass_budget=budget,
        )
    check("dividida: ruta descrita ejecutada", out is not None)
    check("dividida con max=2: 2 componentes + 1 reintento del peor",
          captured["calls"] == 3 and budget["used"] == 3,
          f"calls={captured['calls']} used={budget['used']}")

    # --- 4. Override por piel: sin mejora sobre la partida no veta.
    def run_skin_override(zone_color):
        img = Image.new("RGB", (W, H), FLOOR)
        arr = np.asarray(img).copy()
        arr[40:390, 80:320] = (200, 150, 130)
        arr[ZONE[1]:ZONE[3], ZONE[0]:ZONE[2]] = zone_color
        image = Image.fromarray(arr)
        zone = _rect((H, W), ZONE)
        support = _rect((H, W), (80, 40, 320, 390))
        settings = {
            "crop_context_fraction": 0.35, "crop_max_area": 1.0,
            "minimum_reference_side": 64, "maximum_reference_side": 768,
            "target_write_margin_fraction": 0.08,
            "residual_failure_fraction": 0.05,
            "residual_retry_growth_fraction": 0.35,
            "residual_retry_growth_fraction_2": 0.7,
            "residual_retry_min_radius_pixels": 8,
        }
        with patch.object(manager, "_release_local_gpu_before_comfy", noop), \
                patch.object(manager, "_get_clipseg_masker",
                             return_value=ZoneMasker()), \
                patch("roop.img_editor.selected_region_edit._harmonize_patch",
                      side_effect=lambda patch_img, *a, **k: patch_img), \
                patch.object(sre, "_measured_residual", return_value=3600), \
                patch("cv2.seamlessClone", side_effect=cv2.error("skip")):
            return sre._vision_zone_pass(
                manager, FakeClient(), image, zone, support, "remove target",
                "", 424242, settings, noop, lambda: False,
                recipe={"steps": 4, "guidance": 3.5, "denoise": 1.0,
                        "no_kontext": True},
                label="probe", target_query="target_object",
                auto_cover=False,
            )

    _c, _n = run_skin_override(SKIN)
    check("piel sin mejora: residual alto no queda aceptado",
          _c is not None and sre.TARGET_RESIDUAL_FAIL in (_n or ""),
          (_n or "")[:120])
    _c, _n = run_skin_override(DARK)
    check("piel con mejora: residual alto queda aceptado por piel",
          _c is not None and sre.TARGET_RESIDUAL_FAIL not in (_n or ""),
          (_n or "")[:120])

    # --- 5. Contexto de recorte simetrico desde el lado mayor.
    helper = getattr(sre, "_zone_crop_box", None)
    check("existe helper de recorte de zona", helper is not None)
    if helper is not None:
        box_v = helper(400, 900, 452, 1060, 832, 1232, 0.35)
        check("zona vertical: ancho con contexto del lado mayor",
              box_v == (344, 844, 508, 1116), f"box={box_v}")
        box_h = helper(100, 100, 300, 150, 832, 1232, 0.35)
        check("zona horizontal: alto con contexto del lado mayor",
              box_h == (30, 30, 370, 220), f"box={box_h}")
        box_s = helper(100, 100, 200, 200, 832, 1232, 0.35)
        check("zona cuadrada: igual que el pad por eje",
              box_s == (65, 65, 235, 235), f"box={box_s}")
        box_e = helper(0, 0, 52, 160, 832, 1232, 0.35)
        check("zona en el borde: recorte limitado a la foto",
              box_e == (0, 0, 108, 216), f"box={box_e}")

    # --- 6. Armonizacion: la referencia de piel es la persona expuesta,
    # no el anillo (suelo calido clasificado como piel tiraba el tono
    # L~102 frente a la piel real L~141, log 2026-12-14 v5.1563).
    def run_harmonize_real():
        arr = np.full((H, W, 3), (120, 105, 92), dtype=np.uint8)
        arr[40:260, 80:320] = (210, 165, 140)  # persona, piel clara
        arr[240:330, 140:260] = (30, 30, 30)  # objetivo casi sobre el suelo
        image = Image.fromarray(arr)
        zone = _rect((H, W), (140, 240, 260, 330))
        support = _rect((H, W), (80, 40, 320, 260))
        settings = {
            "crop_context_fraction": 0.35, "crop_max_area": 1.0,
            "minimum_reference_side": 64, "maximum_reference_side": 768,
            "target_write_margin_fraction": 0.08,
            "residual_failure_fraction": 0.05,
            "residual_retry_growth_fraction": 0.35,
            "residual_retry_growth_fraction_2": 0.7,
            "residual_retry_min_radius_pixels": 8,
        }
        with patch.object(manager, "_release_local_gpu_before_comfy", noop), \
                patch.object(manager, "_get_clipseg_masker",
                             return_value=ZoneMasker()), \
                patch.object(sre, "_measured_residual", return_value=0), \
                patch("cv2.seamlessClone", side_effect=cv2.error("skip")):
            composed, _note = sre._vision_zone_pass(
                manager, FakeClient(), image, zone, support, "remove target",
                "", 424242, settings, noop, lambda: False,
                recipe={"steps": 4, "guidance": 3.5, "denoise": 1.0,
                        "no_kontext": True},
                label="probe", target_query="target_object",
                auto_cover=False,
            )
        return composed

    def _lab_l(img, x, y):
        import cv2 as _cv2
        px = np.asarray(img)[y, x].reshape(1, 1, 3).astype(np.uint8)
        return float(_cv2.cvtColor(px, _cv2.COLOR_RGB2LAB)[0, 0, 0])

    _comp = run_harmonize_real()
    check("armonizacion real: la pasada produce imagen",
          _comp is not None)
    if _comp is not None:
        _l_feet = _lab_l(_comp, 200, 300)
        _l_person = _lab_l(_comp, 200, 100)
        # v5.1566 — el objetivo de convergencia de tono ya no es el umbral de
        # aviso (12 L): el bucle corrige hasta tone_converge_l. Medido en este
        # mismo caso sintetico: antes 8,0 L de escalon (174 frente a 182),
        # ahora 5,0 L. El tope del contrato baja de 15 a 7 para que una vuelta
        # al umbral de aviso lo vuelva a romper.
        check("armonizacion: el parche queda al tono de la persona",
              abs(_l_feet - _l_person) <= 7.0,
              f"parche L={_l_feet:.1f} persona L={_l_person:.1f}")

    # --- 7. Tono de borde (v5.1566): la piel entregada se cierra contra la
    # piel de la foto que toca el borde, no contra el tono medio de la
    # persona, y el ajuste queda acotado por configuración.
    def edge_case(leg_rgb, patch_rgb):
        arr = np.full((200, 200, 3), FLOOR, dtype=np.uint8)
        arr[40:200, 40:160] = leg_rgb      # persona/pierna en la foto
        photo = Image.fromarray(arr)
        comp = arr.copy()
        comp[110:180, 60:140] = patch_rgb  # zona entregada, mas clara
        zone = _rect((200, 200), (60, 110, 140, 180))
        out = sre._match_edge_skin_tone(photo, Image.fromarray(comp), zone)
        return photo, out

    def _l_rgb(rgb):
        px = np.array(rgb, dtype=np.uint8).reshape(1, 1, 3)
        return float(cv2.cvtColor(px, cv2.COLOR_RGB2LAB)[0, 0, 0])

    leg = (150, 105, 90)          # piel en sombra, fuera de la zona
    light = (162, 122, 102)       # piel generada, algo mas clara
    _photo, _out = edge_case(leg, light)
    _l_edge = _lab_l(_out, 100, 114)   # 4 px dentro del borde
    _l_leg = _lab_l(_photo, 100, 100)  # pierna de la foto, fuera
    check("tono de borde: la piel entregada se acerca a la pierna de la foto",
          abs(_l_edge - _l_leg) <= 10.0,
          f"borde L={_l_edge:.1f} pierna L={_l_leg:.1f}")
    check("tono de borde: fuera de la zona la foto queda intacta",
          abs(_lab_l(_out, 100, 20) - _lab_l(_photo, 100, 20)) <= 2.0,
          f"fuera de zona L={_lab_l(_out, 100, 20):.1f} foto="
          f"{_lab_l(_photo, 100, 20):.1f}")
    _l_deep = _lab_l(_out, 100, 145)   # centro de la zona: la caida ya es 0
    check("tono de borde: la correccion decae hacia el interior de la zona",
          abs(_l_deep - _l_rgb(light)) <= 1.5,
          f"interior L={_l_deep:.1f} generado L={_l_rgb(light):.1f}")
    # Tope: una pierna muy oscura (pero piel medida) no puede arrastrar
    # la zona entera: el ajuste queda en el limite de configuracion.
    _photo_b, _out_b = edge_case((110, 78, 62), light)
    _moved = _l_rgb(light) - _lab_l(_out_b, 100, 114)
    check("tono de borde: el ajuste no supera el tope de configuracion",
          1.0 <= _moved <= 14.5,
          f"borde movido {-_moved:.1f} L de {_l_rgb(light):.1f}")

    passed = sum(1 for _n, ok in results if ok)
    print(f"\n{passed}/{len(results)}")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
