"""Localized scenery recolor routing under the background category; no inference."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["CUDA_VISIBLE_DEVICES"] = ""
os.environ["NO_ALBUMENTATIONS_UPDATE"] = "1"

from roop.img_editor.img_editor_manager import ImgEditorManager, _SCOPE_HINT  # noqa: E402


def check(condition: bool, label: str) -> None:
    if not condition:
        raise AssertionError(label)
    print("OK", label)


def manager() -> ImgEditorManager:
    m = ImgEditorManager.__new__(ImgEditorManager)
    m.clip_masker = None
    m.semantic_analyzer = None
    m._strong_prompt_axis = lambda *args: ""
    return m


def background_keeps_measured_localized_recolor() -> None:
    facts = {
        "pose": False,
        "body": False,
        "scenario": False,
        "local_appearance": False,
        "local_region": True,
        "region_ambiguous": False,
        "surface_recolor": True,
        "structural_add": False,
        "structural_remove": False,
    }
    out = manager()._apply_scope_hint(
        facts, "background", "the walls must be grey", "the walls must be grey",
    )
    check(out["local_region"] is True, "background conserva local_region")
    check(out["surface_recolor"] is True, "background conserva surface_recolor")
    check(out["scenario"] is False, "recolor localizado no fuerza scenario")


def background_still_routes_new_scene() -> None:
    facts = {"scenario": True, "surface_recolor": False, "local_region": False}
    out = manager()._apply_scope_hint(facts, "background", "a beach", "a beach")
    check(out["scenario"] is True, "escena nueva sigue en scenario")
    check(out["surface_recolor"] is False, "escena nueva no inventa recolor local")


def localized_candidate(**overrides) -> dict:
    facts = {
        "pose": False,
        "body": False,
        "scenario": False,
        "local_appearance": False,
        "local_region": True,
        "region_ambiguous": False,
        "surface_recolor": True,
        "structural_add": False,
        "structural_remove": False,
        "scenario_strength": 0.0,
    }
    facts.update(overrides)
    return facts


def strong_scenario_wins_over_localized_recolor() -> None:
    m = manager()
    m._strong_prompt_axis = lambda *args: "scenario"
    facts = localized_candidate(scenario_strength=0.8)
    out = m._apply_scope_hint(facts, "background", "walls", "walls")
    check(out["scenario"] is True, "señal fuerte scenario selecciona scenario")
    check(out["local_region"] is False, "scenario limpia recolor localizado")
    check(out["surface_recolor"] is False, "scenario limpia surface_recolor")


def explicit_scenario_wins_over_localized_recolor() -> None:
    facts = localized_candidate(scenario=True)
    m = manager()
    m._strong_prompt_axis = lambda *args: "scenario"
    out = m._apply_scope_hint(facts, "background", "walls + new room", "walls + new room")
    check(out["scenario"] is True, "scenario medido conserva scenario")
    check(out["surface_recolor"] is False, "scenario medido no usa recolor localizado")


def other_strong_axes_still_win() -> None:
    for strong_axis in ("pose", "body", "camera", "local_appearance"):
        m = manager()
        m._strong_prompt_axis = lambda *args, value=strong_axis: value
        facts = localized_candidate()
        out = m._apply_scope_hint(facts, "background", "walls", "walls")
        check(out == facts, f"señal fuerte {strong_axis} conserva facts")
        check(out["local_region"] is True, f"{strong_axis} no reescribe recolor localizado")
        check(out["scenario"] is False, f"{strong_axis} no inventa scenario")


def real_prompt_measures_localized_recolor() -> None:
    token = _SCOPE_HINT.set("background")
    try:
        out = manager()._prompt_authority_facts(
            "LAS PAREDES DEBEN SER DE COLOR GRIS",
            "the walls must be grey",
        )
    finally:
        _SCOPE_HINT.reset(token)
    check(out["local_region"] is True, "petición real mide región")
    check(out["surface_recolor"] is True, "petición real mide recolor")
    check(out["scenario"] is False, "petición real no es escena nueva")


class FakeMasker:
    def __init__(self) -> None:
        self.queries: list[str] = []

    def generate_mask(self, image: Image.Image, query: str):
        self.queries.append(query)
        mask = np.zeros((image.height, image.width), dtype=np.uint8)
        if query == "wall":
            # Four columns = measured wall coverage.
            mask[:, :4] = 255
        return Image.fromarray(mask, "L")


def article_stripped_singular_query_is_measured() -> None:
    m = manager()
    fake = FakeMasker()
    m._get_clipseg_masker = lambda: fake
    m._request_region_on_subject = lambda *args: None
    m._region_contains_a_face = lambda *args: False
    def _fake_grow(image, seed, faces, masker):
        return Image.fromarray(seed, "L")
    m._grow_recolor_surface = _fake_grow
    image = Image.new("RGB", (100, 100), (180, 180, 180))
    passes = m._measured_region_passes(
        image, "the walls must be grey", "the walls must be grey",
        surface_recolor=True, faces=[],
    )
    check(bool(passes), "variante singular sin artículo produce zona")
    check("wall" in fake.queries, "CLIPSeg recibe consulta 'wall'")
    check("the wall" in fake.queries, "CLIPSeg recibe consulta 'the wall'")
    check("walls" in fake.queries or "wall" in fake.queries, "variante singular consultada")
    check(abs(float((np.asarray(passes[0]["mask"]) > 128).mean()) - 0.04) < 0.01,
          "mejor cobertura medida se conserva")


if __name__ == "__main__":
    background_keeps_measured_localized_recolor()
    background_still_routes_new_scene()
    strong_scenario_wins_over_localized_recolor()
    explicit_scenario_wins_over_localized_recolor()
    other_strong_axes_still_win()
    real_prompt_measures_localized_recolor()
    article_stripped_singular_query_is_measured()
    print("PASS — background localized recolor routing")
