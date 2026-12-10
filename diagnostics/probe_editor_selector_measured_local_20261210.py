"""A measured local axis survives a category of another axis; no inference."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["CUDA_VISIBLE_DEVICES"] = ""
os.environ["NO_ALBUMENTATIONS_UPDATE"] = "1"

from roop.img_editor.img_editor_manager import (  # noqa: E402
    ImgEditorManager, _SCOPE_HINT, _SCOPE_HINT_APPLIED,
)

FACT_KEYS = (
    "pose", "body", "scenario", "local_appearance", "local_region",
    "region_ambiguous", "surface_recolor", "structural_add",
    "structural_add_present", "structural_remove",
)


def check(condition: bool, label: str) -> None:
    if not condition:
        raise AssertionError(label)
    print("OK", label)


def facts(**overrides) -> dict:
    data = {key: False for key in FACT_KEYS}
    data.update(
        body_intensity=0.0,
        body_direction="change",
        scenario_strength=0.0,
        authority=False,
    )
    data.update(overrides)
    return data


def manager(measured: dict) -> ImgEditorManager:
    """Manager with the measured facts frozen; the analyzer is not loaded."""
    m = ImgEditorManager.__new__(ImgEditorManager)
    m.clip_masker = None
    m.semantic_analyzer = None
    m._explicit_viewpoint_request = lambda *args: False
    m._prompt_authority_facts = lambda *args, **kwargs: measured
    return m


def hint(data: dict, category: str) -> dict:
    return manager(data)._apply_scope_hint(data, category, "prompt", "prompt")


def clothing_keeps_measured_recolor() -> None:
    data = facts(local_region=True, surface_recolor=True)
    out = hint(data, "clothing")
    check(out == data, "ropa no borra un recolor medido")
    check(out["body"] is False, "ropa no reinterpreta la prenda con recolor medido")


def features_keeps_measured_recolor() -> None:
    data = facts(local_region=True, surface_recolor=True)
    check(hint(data, "features") == data, "rasgos no borra un recolor medido")


def features_keeps_measured_appearance() -> None:
    data = facts(local_appearance=True)
    check(hint(data, "features") == data, "rasgos conserva la apariencia medida")


def wrong_categories_keep_measured_appearance() -> None:
    data = facts(local_appearance=True)
    for category in ("pose", "clothing", "background", "people", "camera"):
        out = hint(data, category)
        check(out == data, f"{category} no borra la apariencia medida")


def people_keeps_measured_recolor() -> None:
    data = facts(local_region=True, surface_recolor=True)
    out = hint(data, "people")
    check(out["scenario"] is False, "personas no inventa escenario con recolor medido")
    check(out["surface_recolor"] is True, "personas conserva el recolor medido")


def camera_does_not_erase_measured_recolor() -> None:
    data = facts(local_region=True, surface_recolor=True)
    check(hint(data, "camera") == data, "cámara no borra un recolor medido")


def category_still_commands_without_measurement() -> None:
    out = hint(facts(), "clothing")
    check(out["body"] is True, "ropa manda cuando el prompt no midió nada")
    check(out["body_intensity"] >= 0.45, "ropa eleva la intensidad base")


def body_commands_on_ambiguous_only() -> None:
    data = facts(region_ambiguous=True, structural_add=True)
    out = hint(data, "body")
    check(out["body"] is True, "cuerpo manda con región ambigua (musculoso)")
    check(out["local_region"] is False, "cuerpo no se convierte en región")


def background_keeps_measured_recolor() -> None:
    data = facts(local_region=True, surface_recolor=True)
    check(hint(data, "background") == data, "fondo conserva el recolor medido")


def background_still_routes_new_scene() -> None:
    data = facts(scenario=True, scenario_strength=0.87)
    out = hint(data, "background")
    check(out["scenario"] is True, "fondo con escena nueva sigue en scenario")


def structural_categories_keep_their_measured_operation() -> None:
    data = facts(structural_add=True)
    out = hint(data, "add")
    check(out["structural_add"] is True, "añadir conserva structural_add")
    people = hint(data, "people")
    check(people["structural_add"] is True, "personas conserva structural_add")
    check(people["scenario"] is False, "personas no inventa escenario al añadir")
    remove = hint(facts(structural_remove=True), "remove")
    check(remove["structural_remove"] is True, "quitar conserva structural_remove")


def structural_category_with_local_descriptor() -> None:
    """«añade una persona con pelo rojo»: el verbo medido manda sobre el pelo."""
    data = facts(
        local_region=True, surface_recolor=True, structural_add_present=True,
    )
    out = hint(data, "add")
    check(out["structural_add"] is True, "añadir conserva su operación pese al descriptor")
    check(out["local_region"] is False, "añadir no se convierte en recolor")
    people = hint(data, "people")
    check(people["scenario"] is True, "personas conserva su operación estructural")
    check(people["local_region"] is False, "personas no se convierte en recolor")
    removal = hint(
        facts(local_region=True, surface_recolor=True, structural_remove=True),
        "remove",
    )
    check(removal["structural_remove"] is True, "quitar conserva su operación")


def add_without_structural_verb_keeps_recolor() -> None:
    data = facts(local_region=True, surface_recolor=True)
    check(hint(data, "add") == data, "añadir sin verbo medido deja mandar al recolor")


def strong_body_still_wins_over_category() -> None:
    data = facts(body=True, body_intensity=0.70)
    out = hint(data, "clothing")
    check(out["body"] is True, "cuerpo medido fuerte sigue mandando")
    check(out["body_intensity"] >= 0.70, "el selector no rebaja la intensidad medida")


def applied_flag_tracks_the_category() -> None:
    ignored = facts(local_region=True, surface_recolor=True)
    m = manager(ignored)
    token = _SCOPE_HINT_APPLIED.set(None)
    try:
        m._apply_scope_hint(ignored, "clothing", "x", "x")
        check(_SCOPE_HINT_APPLIED.get() is False, "categoría ignorada deja applied=False")
        m._apply_scope_hint(facts(), "clothing", "x", "x")
        check(_SCOPE_HINT_APPLIED.get() is True, "categoría aplicada deja applied=True")
    finally:
        _SCOPE_HINT_APPLIED.reset(token)


def verifier_manager(measured: dict, applied: bool) -> ImgEditorManager:
    """Manager for the verifier: the facts stub also records the hint outcome."""
    m = ImgEditorManager.__new__(ImgEditorManager)
    m.clip_masker = None
    m.semantic_analyzer = None

    def measured_facts(*args, **kwargs):
        _SCOPE_HINT_APPLIED.set(applied)
        return measured

    m._prompt_authority_facts = measured_facts
    return m


def verification_respects_ignored_category() -> None:
    data = facts(local_appearance=True)
    m = verifier_manager(data, applied=False)
    called: list = []
    m._detect_edit_faces = lambda *args: called.append(1) or []
    hint_token = _SCOPE_HINT.set("people")
    try:
        result = m._measure_requested_change(
            Image.new("RGB", (8, 8)), Image.new("RGB", (8, 8)), "calvo", "bald",
        )
    finally:
        _SCOPE_HINT.reset(hint_token)
    check(not called, "categoría ignorada no exige caras nuevas")
    check(result is not None and result["ok"] is True,
          "verificación no inventa un añadido incumplido")


def verification_still_checks_applied_addition() -> None:
    m = verifier_manager(facts(), applied=True)
    called: list = []
    m._detect_edit_faces = lambda *args: called.append(1) or []
    m._extract_addition_target = lambda *args: ""
    hint_token = _SCOPE_HINT.set("people")
    try:
        result = m._measure_requested_change(
            Image.new("RGB", (8, 8)), Image.new("RGB", (8, 8)), "x", "x",
        )
    finally:
        _SCOPE_HINT.reset(hint_token)
    check(bool(called), "categoría aplicada sí comprueba el añadido")
    check(result is not None and result["ok"] is False,
          "añadido no evidenciado se marca")


def verification_skips_addition_for_measured_removal() -> None:
    # v5.1520: «elimina al chico» con categoría people aplicada no debe
    # exigir evidencia de añadido (caras nuevas) — lo medido es eliminar.
    data = facts(structural_remove=True)
    m = verifier_manager(data, applied=True)
    called: list = []
    m._detect_edit_faces = lambda *args: called.append(1) or []
    hint_token = _SCOPE_HINT.set("people")
    try:
        result = m._measure_requested_change(
            Image.new("RGB", (8, 8)), Image.new("RGB", (8, 8)), "x", "x",
        )
    finally:
        _SCOPE_HINT.reset(hint_token)
    check(not called, "eliminación medida no exige caras nuevas")
    check(result is None, "eliminación medida no marca añadido incumplido")


def real_analyzer_premise() -> None:
    m = ImgEditorManager.__new__(ImgEditorManager)
    m.clip_masker = None
    m.semantic_analyzer = None
    check(
        m._prompt_authority_facts("calvo", "calvo")["local_appearance"] is True,
        "analizador real: «calvo» mide apariencia",
    )
    check(
        m._prompt_authority_facts(
            "ponle el pelo rojo", "ponle el pelo rojo",
        )["local_region"] is True,
        "analizador real: «pelo rojo» mide región",
    )


if __name__ == "__main__":
    clothing_keeps_measured_recolor()
    features_keeps_measured_recolor()
    features_keeps_measured_appearance()
    wrong_categories_keep_measured_appearance()
    people_keeps_measured_recolor()
    camera_does_not_erase_measured_recolor()
    category_still_commands_without_measurement()
    body_commands_on_ambiguous_only()
    background_keeps_measured_recolor()
    background_still_routes_new_scene()
    structural_categories_keep_their_measured_operation()
    structural_category_with_local_descriptor()
    add_without_structural_verb_keeps_recolor()
    strong_body_still_wins_over_category()
    applied_flag_tracks_the_category()
    verification_respects_ignored_category()
    verification_still_checks_applied_addition()
    verification_skips_addition_for_measured_removal()
    real_analyzer_premise()
    print("PASS — selector keeps measured local axes")
