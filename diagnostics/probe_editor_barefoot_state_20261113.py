#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Probe v5.1351 — estado «descalza»: zona de los pies y verificación por piel.

Sin GPU ni ComfyUI: el segmentador y el motor se sustituyen por stubs medidos
sobre una imagen sintética con persona, torso y calzado.
"""
import os
import sys
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np
from contextlib import ExitStack

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image, ImageDraw  # noqa: E402

from roop.img_editor import selected_region_edit as sre  # noqa: E402
from roop.img_editor.img_editor_manager import ImgEditorManager  # noqa: E402

W = H = 400
BLOCK_PERSON = (80, 40, 320, 380)
BLOCK_TORSO = (90, 100, 310, 300)
BLOCK_SHOES = (140, 330, 260, 380)
BLOCK_STOCKINGS = (140, 250, 260, 330)


def _rect(shape, box):
    mask = np.zeros(shape, dtype=bool)
    mask[box[1]:box[3], box[0]:box[2]] = True
    return mask


def build_image(shoes_color=(40, 30, 25)):
    img = Image.new("RGB", (W, H), (128, 128, 128))
    draw = ImageDraw.Draw(img)
    draw.rectangle(BLOCK_PERSON, fill=(200, 150, 130))
    draw.rectangle(BLOCK_TORSO, fill=(240, 240, 240))
    draw.rectangle(BLOCK_SHOES, fill=shoes_color)
    return img


class FakeMasker:
    def generate_mask(self, image, query):
        q = (query or "").lower()
        mask = Image.new("L", (W, H), 0)
        draw = ImageDraw.Draw(mask)
        if any(word in q for word in ("woman", "mujer", "subject")):
            draw.rectangle(BLOCK_PERSON, fill=255)
        elif any(word in q for word in ("barefoot", "descalza")):
            draw.rectangle(BLOCK_SHOES, fill=255)
        elif any(word in q for word in ("stocking", "medias", "tights")):
            draw.rectangle(BLOCK_STOCKINGS, fill=255)
        else:
            return None
        return mask


class FakeMaskerWholePhrase:
    """Real CLIPSeg shape from the 2026-12-10 log: the full sentence segments
    the woman (~39% of the person), the state scope segments the shoes."""

    def __init__(self):
        self.queries = []

    def generate_mask(self, image, query):
        self.queries.append(query)
        q = (query or "").lower()
        mask = Image.new("L", (W, H), 0)
        draw = ImageDraw.Draw(mask)
        # Subject-location queries ("a photo of ...") segment the person.
        if "a photo of" in q:
            draw.rectangle(BLOCK_PERSON, fill=255)
        # Scope queries first (no subject words): the state objective.
        elif "barefoot" in q and "woman" not in q:
            draw.rectangle(BLOCK_SHOES, fill=255)
        elif "descalza" in q and "mujer" not in q:
            draw.rectangle(BLOCK_SHOES, fill=255)
        # Full sentences segment the woman (~39% of the person).
        elif ("debe" in q or "must" in q) and (
                "descalza" in q or "barefoot" in q
                or "tanga" in q or "thong" in q):
            draw.rectangle((90, 100, 310, 245), fill=255)
        elif ("mujer" in q or "woman" in q or "chica" in q
              or "girl" in q or "subject" in q):
            draw.rectangle(BLOCK_PERSON, fill=255)
        elif "dress" in q or "vestido" in q:
            draw.rectangle((90, 100, 310, 245), fill=255)
        elif "stocking" in q or "medias" in q:
            draw.rectangle(BLOCK_STOCKINGS, fill=255)
        else:
            return None
        return mask


class _FloresMasker:
    """Subject queries segment the person; everything else is patched out."""

    def generate_mask(self, image, query, threshold=0.4):
        if not (query or "").strip():
            return None
        mask = Image.new("L", (W, H), 0)
        draw = ImageDraw.Draw(mask)
        draw.rectangle(BLOCK_PERSON, fill=255)
        return mask


class _JacketOnlyMasker:
    """Jacket exact query measures a torso block; barefoot queries nothing."""

    def generate_mask(self, image, query, threshold=0.4):
        q = (query or "").strip().lower()
        mask = Image.new("L", (W, H), 0)
        draw = ImageDraw.Draw(mask)
        if q in {"jacket", "chaqueta"}:
            draw.rectangle((100, 120, 300, 260), fill=255)
        elif "woman" in q or "mujer" in q or "subject" in q:
            draw.rectangle(BLOCK_PERSON, fill=255)
        else:
            return None
        return mask


class _JacketContainsMasker:
    """State clause measures the jacket; barefoot queries measure nothing."""

    def generate_mask(self, image, query, threshold=0.4):
        q = (query or "").lower()
        mask = Image.new("L", (W, H), 0)
        draw = ImageDraw.Draw(mask)
        if "jacket" in q or "chaqueta" in q:
            draw.rectangle((100, 120, 300, 260), fill=255)
        elif "woman" in q or "mujer" in q or "subject" in q:
            draw.rectangle(BLOCK_PERSON, fill=255)
        else:
            return None
        return mask


class _ShoesStockingsMasker:
    """Shoes/stockings measure; barefoot/woman semantics do not leak band."""

    def generate_mask(self, image, query, threshold=0.4):
        q = (query or "").lower()
        mask = Image.new("L", (W, H), 0)
        draw = ImageDraw.Draw(mask)
        if "stocking" in q or "medias" in q:
            draw.rectangle(BLOCK_STOCKINGS, fill=255)
        elif "shoes" in q or "zapatos" in q:
            draw.rectangle(BLOCK_SHOES, fill=255)
        elif "woman" in q or "mujer" in q or "subject" in q:
            draw.rectangle(BLOCK_PERSON, fill=255)
        else:
            return None
        return mask


class FakeClient:
    def __init__(self, result_image=None, solid_color=None):
        self.result_image = result_image
        self.solid_color = solid_color
        self.calls = []

    def load(self, **kwargs):
        self.calls.append(("load", kwargs))
        return True, "OK"

    def generate(self, **kwargs):
        self.calls.append(("generate", kwargs))
        if self.solid_color is not None:
            crop = kwargs.get("image")
            size = crop.size if crop is not None else (W, H)
            return SimpleNamespace(
                image=Image.new("RGB", size, self.solid_color)), "OK"
        return SimpleNamespace(image=self.result_image), "OK"


def noop(*args, **kwargs):
    return None


def run_described(manager, captured, raw_prompt="la mujer debe ir descalza",
                  translated="The woman must go barefoot", masker=None,
                  pass_note="ok", pass_budget=None, clothing_rect=None,
                  null_target_state=False, faces=None, engine="longcat", automatic=True):
    image = build_image()
    client = FakeClient()
    clothing = _rect((H, W), clothing_rect or BLOCK_TORSO)

    def fake_pass(mgr, cli, img, zone, support, prompt, *args, **kwargs):
        captured["zone"] = np.asarray(zone, dtype=bool).copy()
        captured["kwargs"] = kwargs
        captured["calls"] = captured.get("calls", 0) + 1
        if kwargs.get("write_recorder") is not None:
            kwargs["write_recorder"](np.asarray(zone, dtype=bool).copy())
        return img.copy(), pass_note

    _patches = [
        patch.object(manager, "_get_clipseg_masker", return_value=masker or FakeMasker()),
        patch.object(manager, "_release_local_gpu_before_comfy", noop),
        patch.object(manager, "_request_region_on_subject", return_value=None),
        patch("ui.tabs.comfy_launcher.is_comfyui_running", return_value=True),
        patch("roop.img_editor.selected_region_edit.allow_model",
              return_value=(True, "")),
        patch("roop.img_editor.selected_region_edit.permit_automatic_model", noop),
        patch("roop.img_editor.selected_region_edit._measured_clothing_zone",
              return_value=clothing),
        patch("roop.img_editor.selected_region_edit._vision_zone_pass",
              fake_pass),
        patch("roop.img_editor.flux_edit_comfy_client.get_flux_edit_comfy_client",
              return_value=client),
    ]
    if null_target_state:
        _patches += [
            patch("roop.img_editor.selected_region_edit._measured_target_zone",
                  return_value=None),
            patch("roop.img_editor.selected_region_edit._measured_state_zone",
                  return_value=(None, "", 0.0)),
            patch.object(manager, "measured_uncover_is_whole_person",
                         return_value=False),
        ]
    with ExitStack() as stack:
        for _p in _patches:
            stack.enter_context(_p)
        _out = sre.edit_described_subject(
            manager, image, raw_prompt, translated,
            faces or [SimpleNamespace(bbox=np.array([170, 50, 230, 110], dtype=float))],
            engine=engine, automatic=automatic, pass_budget=pass_budget,
        )
    if _out is None:
        captured["out_none"] = True
        return captured, None, None
    result, message, mask = _out
    return captured, result, message


def check_state_skin_verification(manager, shoes_result_color):
    image = build_image()
    client = FakeClient(solid_color=shoes_result_color)
    zone = _rect((H, W), BLOCK_SHOES)
    support = _rect((H, W), BLOCK_PERSON)
    settings = {
        "crop_context": 0.25, "crop_max_area": 1.0,
        "minimum_reference_side": 64, "maximum_reference_side": 768,
    }
    with patch.object(manager, "_release_local_gpu_before_comfy", noop), \
            patch.object(manager, "_covered_surface_view", return_value=None), \
            patch("roop.img_editor.selected_region_edit._harmonize_patch",
                  side_effect=lambda patch_img, *a, **k: patch_img), \
            patch("cv2.seamlessClone",
                  side_effect=cv2.error("skip")):
        composed, note = sre._vision_zone_pass(
            manager, client, image, zone, support, "barefoot skin",
            "", 424242, settings, noop, lambda: False,
            recipe={"steps": 4, "guidance": 3.5, "denoise": 1.0,
                    "no_kontext": True},
            label="probe", check_state_skin=True,
        )
    return composed, note


def main():
    manager = ImgEditorManager()
    ok = []

    def check(name, condition, detail=""):
        ok.append(bool(condition))
        print(f"{'PASS' if condition else 'FAIL'} {name}" + (f" — {detail}" if detail else ""))

    captured, result, message = run_described(manager, {})
    zone = captured.get("zone")
    check("descalza: la ruta llega al motor (no conserva la foto)", zone is not None,
          message)
    if zone is not None:
        shoes = _rect((H, W), BLOCK_SHOES)
        torso = _rect((H, W), BLOCK_TORSO)
        shoes_share = float((zone & shoes).sum()) / max(1, int(shoes.sum()))
        torso_share = float((zone & torso).sum()) / max(1, int(torso.sum()))
        check(
            "descalza: la zona es el calzado medido («go barefoot»), no todo el torso",
            shoes_share >= 0.60 and torso_share <= 0.10,
            f"calzado={shoes_share:.0%} torso={torso_share:.0%}",
        )
        check(
            "descalza: la verificación por piel queda activa",
            captured.get("kwargs", {}).get("check_state_skin") is True,
        )

    captured, result, message = run_described(
        manager, {},
        raw_prompt="la mujer debe ir descalza y sin medias",
        translated="the woman must go barefoot and without stockings",
    )
    zone = captured.get("zone")
    if zone is not None:
        stockings = _rect((H, W), BLOCK_STOCKINGS)
        shoes = _rect((H, W), BLOCK_SHOES)
        stockings_share = float((zone & stockings).sum()) / max(1, int(stockings.sum()))
        shoes_share = float((zone & shoes).sum()) / max(1, int(shoes.sum()))
        check(
            "sin medias: la zona es la prenda medida",
            stockings_share >= 0.60,
            f"medias={stockings_share:.0%}",
        )
        check(
            "sin medias: la zona une objetivo y estado (medias + pies)",
            shoes_share >= 0.60,
            f"calzado={shoes_share:.0%}",
        )
    check(
        "sin medias: una prenda puesta se verifica por piel (no por otra prenda)",
        captured.get("kwargs", {}).get("check_state_skin") is True,
        message[:90],
    )

    captured, result, message = run_described(
        manager, {},
        raw_prompt="la mujer debe ir descalza y con el pelo suelto",
        translated="the woman must go barefoot and with her hair loose",
    )
    zone = captured.get("zone")
    if zone is not None:
        shoes = _rect((H, W), BLOCK_SHOES)
        shoes_share = float((zone & shoes).sum()) / max(1, int(shoes.sum()))
        check(
            "estado compuesto: la cláusula medible da la zona (pies, no frase entera)",
            shoes_share >= 0.60,
            f"calzado={shoes_share:.0%}",
        )

    captured, result, message = run_described(
        manager, {}, masker=FakeMaskerWholePhrase(),
    )
    zone = captured.get("zone")
    check(
        "frase entera: la ruta llega al motor (no conserva la foto)",
        zone is not None,
        message,
    )
    if zone is not None:
        shoes = _rect((H, W), BLOCK_SHOES)
        person = _rect((H, W), BLOCK_PERSON)
        shoes_share = float((zone & shoes).sum()) / max(1, int(shoes.sum()))
        person_share = float(zone.sum()) / max(1, int(person.sum()))
        check(
            "frase entera no manda: zona del calzado, no el 39% de la persona",
            shoes_share >= 0.60 and person_share <= 0.35,
            f"calzado={shoes_share:.0%} persona={person_share:.0%}",
        )

    # v5.1513: tono iterativo — un shift único recortado a ±80 deja residual
    # >12 L cuando el parche llega mucho más claro que la piel original.
    skin_img = Image.new("RGB", (200, 200), (110, 82, 64))
    skin_patch = Image.new("RGB", (100, 100), (235, 195, 175))
    _full = np.ones((200, 200), dtype=bool)
    _write = np.ones((100, 100), dtype=bool)
    harmonized = sre._harmonize_patch(
        skin_patch, skin_img, (50, 50, 150, 150), _write, _full,
        person_mask=_full,
    )
    _ref_lab = cv2.cvtColor(np.asarray(skin_img), cv2.COLOR_RGB2LAB).astype(float)
    _out_lab = cv2.cvtColor(
        np.asarray(harmonized.convert("RGB")), cv2.COLOR_RGB2LAB).astype(float)
    _residual_l = abs(float(_out_lab[:, :, 0].mean()) - float(_ref_lab[:, :, 0].mean()))
    check(
        "tono iterativo: el residual entregado entra en el tope de 12 L",
        _residual_l <= 12.0,
        f"residual L={_residual_l:.1f}",
    )

    composed, note = check_state_skin_verification(manager, (20, 20, 120))
    check(
        "estado sin piel tras el render: no se declara cumplido",
        composed is not None and "no muestra piel" in (note or "").lower(),
        (note or "")[:110],
    )

    composed, note = check_state_skin_verification(manager, (205, 155, 135))
    check(
        "estado con piel descubierta tras el render: pasa",
        composed is not None and "no muestra piel" not in (note or ""),
        (note or "")[:110],
    )

    # v5.1516: un residual segmentado pequeño no veta un estado de piel que
    # cumple con claridad; sin piel, el residual sigue mandando.
    def _target_vs_skin(solid_color, residual_px, clothing=False):
        image = build_image()
        client = FakeClient(solid_color=solid_color)
        zone = _rect((H, W), BLOCK_SHOES)
        support = _rect((H, W), BLOCK_PERSON)
        settings = {
            "crop_context": 0.25, "crop_max_area": 1.0,
            "minimum_reference_side": 64, "maximum_reference_side": 768,
        }
        # La verificación de objetivo exige la política residual real.
        from roop.img_editor.element_selection import load_settings as _load_real
        _real_edit = _load_real()["edit"]
        for _key in (
            "residual_failure_fraction", "residual_retry_growth_fraction",
            "residual_retry_growth_fraction_2",
            "residual_retry_min_radius_pixels",
        ):
            settings[_key] = _real_edit[_key]

        class _ClothingStub:
            """Before: full shoes block. After: half of it (ratio 0.5)."""

            def __init__(self):
                self.calls = 0

            def is_available(self):
                return True

            def segment_clothing(self, img, threshold=0.45):
                self.calls += 1
                arr = np.zeros((img.height, img.width), np.uint8)
                if self.calls == 1:
                    arr[330:380, 140:260] = 255
                else:
                    arr[330:355, 140:260] = 255
                return Image.fromarray(arr, "L"), None

        patches = [
            patch.object(manager, "_release_local_gpu_before_comfy", noop),
            patch.object(manager, "_covered_surface_view", return_value=None),
            patch("roop.img_editor.selected_region_edit._harmonize_patch",
                  side_effect=lambda patch_img, *a, **k: patch_img),
            patch("roop.img_editor.selected_region_edit._measured_residual",
                  return_value=residual_px),
            patch("cv2.seamlessClone", side_effect=cv2.error("skip")),
        ]
        if clothing:
            patches.append(patch.object(
                manager, "_get_clothing_segmenter", return_value=_ClothingStub()))
        for _p in patches:
            _p.start()
        try:
            return sre._vision_zone_pass(
                manager, client, image, zone, support, "barefoot skin",
                "", 424242, settings, noop, lambda: False,
                recipe={"steps": 4, "guidance": 3.5, "denoise": 1.0,
                        "no_kontext": True},
                label="probe",
                target_query="" if clothing else "blouse",
                check_state_skin=True,
                check_clothing_residual=clothing,
            )
        finally:
            for _p in reversed(patches):
                _p.stop()

    _zone_px = int(_rect((H, W), BLOCK_SHOES).sum())
    _c, _n = _target_vs_skin((205, 155, 135), int(_zone_px * 0.12))
    check(
        "piel fuerte manda: residual segmentado 12% no veta el estado",
        _c is not None and sre.TARGET_RESIDUAL_FAIL not in (_n or ""),
        (_n or "")[:130],
    )
    _c, _n = _target_vs_skin((20, 20, 120), int(_zone_px * 0.50))
    check(
        "sin piel: el residual del objetivo sigue declarando fallo",
        _c is not None and sre.TARGET_RESIDUAL_FAIL in (_n or ""),
        (_n or "")[:130],
    )
    _c, _n = _target_vs_skin((205, 155, 135), 0, clothing=True)
    check(
        "ropa: residual 50% no veta cuando la piel cumple",
        _c is not None and sre.TARGET_RESIDUAL_FAIL not in (_n or ""),
        (_n or "")[:130],
    )
    _c, _n = _target_vs_skin((20, 20, 120), 0, clothing=True)
    check(
        "ropa: sin piel, el residual de ropa sigue declarando fallo",
        _c is not None and sre.TARGET_RESIDUAL_FAIL in (_n or ""),
        (_n or "")[:130],
    )

    # v5.1517 (delta): objetivo bajo medido + estado de pies sin medir →
    # la zona une la banda inferior de la persona (geometría).
    captured, _r, _m = run_described(
        manager, {},
        raw_prompt="la mujer debe ir sin chaqueta, debe ir descalza",
        translated="the woman must go without a jacket, she must go barefoot",
        masker=_JacketOnlyMasker(),
    )
    zone = captured.get("zone")
    if zone is not None:
        jacket_block = _rect((H, W), (100, 120, 300, 260))
        jacket_share = float((zone & jacket_block).sum()) / max(
            1, int(jacket_block.sum()))
        check(
            "banda inferior: objetivo bajo + estado sin medir une la banda",
            jacket_share >= 0.60 and bool(zone[300, 100]),
            f"chaqueta={jacket_share:.0%} banda(300,100)={bool(zone[300, 100])}",
        )
    else:
        check("banda inferior: la ruta llega al motor", False, _m)

    captured, _r, _m = run_described(
        manager, {},
        raw_prompt="la mujer debe ir sin chaqueta, debe ir descalza",
        translated="the woman must go without a jacket, she must go barefoot",
        masker=_JacketContainsMasker(),
    )
    zone = captured.get("zone")
    if zone is not None:
        jacket_block = _rect((H, W), (100, 120, 300, 260))
        jacket_share = float((zone & jacket_block).sum()) / max(
            1, int(jacket_block.sum()))
        check(
            "banda inferior (estado parcial): también une la banda",
            jacket_share >= 0.60 and bool(zone[300, 100]),
            f"chaqueta={jacket_share:.0%} banda(300,100)={bool(zone[300, 100])}",
        )
    else:
        check("banda inferior (estado parcial): la ruta llega al motor", False, _m)

    # v5.1517 (delta revisor): sin cláusula de estado real no hay banda,
    # aunque el objetivo sea bajo y la cobertura de banda sea parcial.
    captured, _r, _m = run_described(
        manager, {},
        raw_prompt="la mujer debe ir sin zapatos",
        translated="the woman must go without shoes",
        masker=_ShoesStockingsMasker(),
    )
    zone = captured.get("zone")
    if zone is not None:
        shoes = _rect((H, W), BLOCK_SHOES)
        shoes_share = float((zone & shoes).sum()) / max(1, int(shoes.sum()))
        check(
            "sin banda: «sin zapatos» solo no gana la banda inferior",
            shoes_share >= 0.60 and not bool(zone[300, 100]),
            f"zapatos={shoes_share:.0%} banda(300,100)={bool(zone[300, 100])}",
        )
    else:
        check("sin banda: «sin zapatos» llega al motor", False, _m)

    captured, _r, _m = run_described(
        manager, {},
        raw_prompt="la mujer debe ir sin zapatos, debe ir sin medias",
        translated="the woman must go without shoes, she must go without stockings",
        masker=_ShoesStockingsMasker(),
    )
    zone = captured.get("zone")
    if zone is not None:
        shoes = _rect((H, W), BLOCK_SHOES)
        stockings = _rect((H, W), BLOCK_STOCKINGS)
        shoes_share = float((zone & shoes).sum()) / max(1, int(shoes.sum()))
        stockings_share = float((zone & stockings).sum()) / max(
            1, int(stockings.sum()))
        check(
            "sin banda: objetivos sin estado no ganan la banda inferior",
            shoes_share >= 0.60 and stockings_share >= 0.60
            and not bool(zone[300, 100]),
            f"zapatos={shoes_share:.0%} medias={stockings_share:.0%} "
            f"banda(300,100)={bool(zone[300, 100])}",
        )
    else:
        check("sin banda: objetivos sin estado llegan al motor", False, _m)

    # v5.1520: la prenda nombrada que abarca a la persona ES el objetivo
    # («elimina vestido de flores»): la guarda de estado no debe conservar
    # la foto; manda la ropa medida.
    captured, _r, _m = run_described(
        manager, {},
        raw_prompt="elimina vestido de flores",
        translated="removes flower dress",
        masker=_FloresMasker(),
        null_target_state=True,
    )
    zone = captured.get("zone")
    if zone is not None:
        torso = _rect((H, W), BLOCK_TORSO)
        torso_share = float((zone & torso).sum()) / max(1, int(torso.sum()))
        check(
            "vestido entero: objetivo nombrado usa la ropa medida",
            torso_share >= 0.80,
            f"torso={torso_share:.0%}",
        )
        check(
            "vestido entero: la cabeza queda fuera de la zona",
            not bool(zone[105, 200]),
            f"cabeza(105,200)={bool(zone[105, 200])}",
        )
    else:
        check("vestido entero: la ruta llega al motor", False, _m)

    # v5.1520: estado con zona de frase >35% de la persona: la ropa
    # medida (menor) acota mejor («solo en tanga», log 2026-12-10).
    _tanga_masker = FakeMaskerWholePhrase()
    captured, _r, _m = run_described(
        manager, {},
        raw_prompt="las chicas del vestido deben ir solo en tanga",
        translated="the girls in the dress must go only in a thong",
        masker=_tanga_masker,
        clothing_rect=(120, 150, 290, 260),
    )
    zone = captured.get("zone")
    if zone is not None:
        _cloth = _rect((H, W), (120, 150, 290, 260)) & _rect(
            (H, W), BLOCK_PERSON)
        cloth_share = float((zone & _cloth).sum()) / max(1, int(_cloth.sum()))
        check(
            "estado grande: la ropa medida acota la zona de frase",
            cloth_share >= 0.90 and int(zone.sum()) <= int(_cloth.sum()) * 1.05,
            f"ropa={cloth_share:.0%} zona={int(zone.sum())} "
            f"ropa_px={int(_cloth.sum())}",
        )
        check(
            "estado grande: la verificación por piel sigue activa",
            captured.get("kwargs", {}).get("check_state_skin") is True,
            f"kwargs={captured.get('kwargs', {})}",
        )
    else:
        check(
            "estado grande: la ruta llega al motor", False,
            f"{_m} | queries={_tanga_masker.queries[:14]}",
        )

    # v5.1517: presupuesto de pasadas sin fugas + early-stop por empeoramiento.
    captured, _r, _m = run_described(
        manager, {},
        pass_note="el área medida no muestra piel descubierta: el motor no lo quitó",
    )
    check(
        "early-stop: piel insuficiente sin objetivo menor no reintenta",
        captured.get("calls") == 1,
        f"llamadas={captured.get('calls')}",
    )
    _budget = {"used": 0, "max": 1}
    captured, _r, _m = run_described(
        manager, {},
        pass_note=f"objetivo sigue medido: {sre.TARGET_RESIDUAL_FAIL}",
        pass_budget=_budget,
    )
    check(
        "presupuesto: la pasada principal descuenta y bloquea el reintento",
        captured.get("calls") == 1 and _budget["used"] == 1,
        f"llamadas={captured.get('calls')} used={_budget.get('used')}",
    )

    class _FakeGenClient:
        def __init__(self):
            self.calls = []

        def generate(self, **kwargs):
            self.calls.append(kwargs)
            return SimpleNamespace(image=Image.new("RGB", (100, 100))), "OK"

    manager._active_pass_budget = {"used": 3, "max": 3}
    _gen_client = _FakeGenClient()
    _edited = Image.new("RGB", (400, 400), (200, 30, 30))
    _orig = Image.new("RGB", (400, 400), (120, 120, 120))
    _zone_arr = np.zeros((400, 400), np.uint8)
    _zone_arr[100:300, 100:300] = 255
    _zone_img = Image.fromarray(_zone_arr, "L")
    _refined = manager._second_focused_pass(
        _gen_client, _edited, _orig, _zone_img, (100, 100, 300, 300), (100, 100),
        "prompt", "", 1, True, True, None, "", 0.0, {},
        None, lambda: False,
    )
    check(
        "refino focal: presupuesto agotado omite sin generar",
        _refined is None and _gen_client.calls == [],
        f"calls={len(_gen_client.calls)}",
    )
    manager._active_pass_budget = None

    # v5.1518: la expansión de zona no puede tardar minutos en foto grande
    # (kernel gigante); la transformada de distancia es lineal y conserva
    # el radio medido.
    import time as _time_mod

    _big_zone = np.zeros((1600, 1200), dtype=bool)
    _big_zone[600:1400, 300:900] = True
    _t0 = _time_mod.monotonic()
    _grown = sre._expand_zone_within_support(
        _big_zone, np.ones_like(_big_zone))
    _elapsed = _time_mod.monotonic() - _t0
    check(
        "expand zona grande: rápido (<2 s en 800 px de span)",
        _elapsed < 2.0 and bool(_grown[600 - 200, 600])
        and not bool(_grown[600 - 350, 600]),
        f"{_elapsed:.2f}s radio~280 dentro@200={bool(_grown[600 - 200, 600])} "
        f"fuera@350={bool(_grown[600 - 350, 600])}",
    )
    _single = np.zeros((1600, 1200), dtype=bool)
    _single[800, 600] = True
    _t0 = _time_mod.monotonic()
    _dilated = sre._dilate(_single, 400)
    _elapsed = _time_mod.monotonic() - _t0
    check(
        "dilate radio grande: rápido y con el radio correcto",
        _elapsed < 2.0 and bool(_dilated[800, 600 + 300])
        and not bool(_dilated[800, 600 + 500]),
        f"{_elapsed:.2f}s dentro@300={bool(_dilated[800, 600 + 300])} "
        f"fuera@500={bool(_dilated[800, 600 + 500])}",
    )

    # v5.1523: sujeto con dos caras dentro -> la ruta de un pase cede a la
    # ruta por sujetos (devuelve None sin llamar al motor).
    captured, _r, _m = run_described(
        manager, {},
        raw_prompt="las dos mujeres deben ir sin ropa",
        translated="the two women must go without clothes",
        faces=[
            SimpleNamespace(bbox=np.array([100, 50, 150, 100], dtype=float)),
            SimpleNamespace(bbox=np.array([220, 50, 270, 100], dtype=float)),
        ],
    )
    check(
        "multipersona: cede a la ruta por sujetos sin generar",
        captured.get("out_none") is True and not captured.get("calls"),
        f"out_none={captured.get('out_none')} calls={captured.get('calls')}",
    )
    _cloth_flag, _skin_flag = sre._uncover_verification_flags(
        "uncover", "persona medida menos la cabeza")
    check(
        "cuerpo entero: la verificación por piel queda activa",
        _skin_flag is True,
        f"ropa={_cloth_flag} piel={_skin_flag}",
    )

    # v5.1524: cláusula de estado sin zona medida en compuesto («ropa
    # interior» vacía a cuerpo entero lejano) une la ropa medida y avisa.
    captured, _r, _m = run_described(
        manager, {},
        raw_prompt="la mujer debe ir en ropa interior, debe ir descalza",
        translated="The woman must go in her underwear, she must go barefoot",
    )
    zone = captured.get("zone")
    if zone is not None:
        torso = _rect((H, W), BLOCK_TORSO)
        shoes = _rect((H, W), BLOCK_SHOES)
        torso_share = float((zone & torso).sum()) / max(1, int(torso.sum()))
        shoes_share = float((zone & shoes).sum()) / max(1, int(shoes.sum()))
        check(
            "ropa interior sin zona: la ropa medida entra en la zona",
            torso_share >= 0.60 and shoes_share >= 0.60,
            f"torso={torso_share:.0%} zapatos={shoes_share:.0%}",
        )
        check(
            "ropa interior sin zona: la nota final avisa",
            "sin zona medida para" in (_m or ""),
            (_m or "")[:160],
        )
    else:
        check("ropa interior sin zona: la ruta llega al motor", False, _m)

    passed = sum(ok)
    print(f"\n{passed}/{len(ok)} comprobaciones")
    return 0 if passed == len(ok) else 1


if __name__ == "__main__":
    raise SystemExit(main())
