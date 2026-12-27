"""Retirada parcial de una prenda nombrada y medida (v5.1635).

El modo quita la mayor parte de la prenda y deja una porcion visible. La
verificacion acepta una banda de reduccion/residual: ni la retirada completa
ni la ausencia total. No hay listas de prendas: el objetivo lo mide el
pipeline y este modulo solo lee la config y la banda.
"""

from __future__ import annotations

import math

DEFAULT_POLICY = {
    "enabled": False,
    "min_reduction_fraction": 0.45,
    "min_residual_fraction": 0.12,
    "max_residual_fraction": 0.70,
    "denoise": 0.88,
    "steps": 8,
    "leave_fraction": 0.35,
    "prompt_template": (
        "Remove most of the {object} but leave a visible portion of the fabric "
        "(about {leave_fraction} of the original area), natural and coherent "
        "with the scene and the rest of the person. Do not remove every bit "
        "of it."
    ),
}


def _fraction(value, name):
    try:
        value = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"edit.partial_removal.{name} debe ser un numero") from error
    if not math.isfinite(value) or not 0.0 <= value <= 1.0:
        raise ValueError(f"edit.partial_removal.{name} debe ser una fraccion 0-1")
    return value


def load_policy(settings=None) -> dict:
    """Read and validate the partial-removal policy from config."""
    from roop.img_editor import element_selection as selection

    if settings is None:
        settings = selection.load_settings()["edit"]
    partial = settings.get("partial_removal")
    if not isinstance(partial, dict):
        raise ValueError("edit.partial_removal missing or invalid")

    policy = dict(DEFAULT_POLICY)
    policy.update(partial)
    policy["min_reduction_fraction"] = _fraction(
        partial.get("min_reduction_fraction", 0.45),
        "min_reduction_fraction",
    )
    policy["min_residual_fraction"] = _fraction(
        partial.get("min_residual_fraction", 0.12),
        "min_residual_fraction",
    )
    policy["max_residual_fraction"] = _fraction(
        partial.get("max_residual_fraction", 0.70),
        "max_residual_fraction",
    )
    if policy["min_residual_fraction"] > policy["max_residual_fraction"]:
        raise ValueError(
            "edit.partial_removal.min_residual_fraction debe ser <= max_residual_fraction"
        )
    policy["denoise"] = _fraction(partial.get("denoise", 0.88), "denoise")
    policy["leave_fraction"] = _fraction(
        partial.get("leave_fraction", 0.35), "leave_fraction"
    )
    try:
        policy["steps"] = int(partial.get("steps", 8))
    except (TypeError, ValueError) as error:
        raise ValueError("edit.partial_removal.steps debe ser un entero") from error
    if policy["steps"] < 1:
        raise ValueError("edit.partial_removal.steps debe ser >= 1")
    policy["enabled"] = bool(partial.get("enabled", False))
    template = partial.get("prompt_template")
    if not isinstance(template, str) or not template.strip():
        raise ValueError("edit.partial_removal.prompt_template must be a string")
    policy["prompt_template"] = template
    return policy


def is_requested(
    raw_prompt: str,
    translated_prompt: str,
    target: str,
    full_body: bool = False,
    policy: dict | None = None,
) -> bool:
    """True when this removal request asks for a partial result."""
    if policy is None:
        try:
            policy = load_policy()
        except Exception:
            return False
    if not target or full_body:
        return False
    return policy["enabled"]


def accepts(before_px, after_px, policy: dict | None = None) -> dict | None:
    """Measure a partial-removal result against the configured band.

    Returns None when there is no measurable target (before == 0 or a failed
    measurement), otherwise a dict with ok/before_px/after_px/ratio/reduction.
    """
    if policy is None:
        try:
            policy = load_policy()
        except Exception:
            return None
    if before_px is None or after_px is None:
        return None
    before_px = int(before_px)
    after_px = int(after_px)
    if before_px <= 0:
        return None
    ratio = after_px / float(before_px)
    reduction = 1.0 - ratio
    ok = (
        reduction >= policy["min_reduction_fraction"]
        and policy["min_residual_fraction"] <= ratio <= policy["max_residual_fraction"]
    )
    return {
        "ok": bool(ok),
        "before_px": before_px,
        "after_px": after_px,
        "ratio": ratio,
        "reduction": reduction,
    }