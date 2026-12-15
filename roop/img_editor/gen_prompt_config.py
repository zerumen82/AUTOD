#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Carga configuración de prompts GENERAR (sin strings hardcodeados en código)."""

import json
import math
import os
from typing import Any, Dict, List

_CACHE: Dict[str, Any] = {}


class SubjectPromptConfigError(ValueError):
    """The subject template cannot preserve the full visual query."""


def _project_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def get_generation_prompt_config() -> Dict[str, Any]:
    if _CACHE:
        return _CACHE
    path = os.path.join(_project_root(), "config", "generation_prompt.json")
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as f:
            _CACHE.update(json.load(f))
    return _CACHE


def get_prompt_extras() -> Dict[str, str]:
    return dict(get_generation_prompt_config().get("prompt_extras") or {})


def get_gen_thresholds() -> Dict[str, float]:
    raw = get_generation_prompt_config().get("thresholds") or {}
    return {k: float(v) for k, v in raw.items()}


def get_lora_catalog() -> List[Dict[str, Any]]:
    return list(get_generation_prompt_config().get("lora_catalog") or [])


def get_route_editor_config() -> Dict[str, Any]:
    raw = get_generation_prompt_config().get("route_editor") or {}
    return {
        "default_engine": str(raw.get("default_engine") or "kontext"),
        "engines": dict(raw.get("engines") or {}),
    }


def get_kontext_model_config() -> Dict[str, Any]:
    """Read the Editor's configured Kontext model and native sampling recipe."""
    path = os.path.join(_project_root(), "config", "model_configs.json")
    with open(path, encoding="utf-8") as stream:
        model = json.load(stream)["kontext"]
    model_file = model["model_file"]
    steps = int(model["steps"])
    cfg = float(model["cfg"])
    if (
        not isinstance(model_file, str) or not model_file.strip()
        or "kontext" not in model_file.casefold()
        or steps < 1 or not math.isfinite(cfg) or cfg <= 0
    ):
        raise ValueError("Invalid Kontext model configuration")
    return {**model, "steps": steps, "cfg": cfg}


def get_generate_ui_config() -> Dict[str, Any]:
    return dict(get_generation_prompt_config().get("generate_ui") or {})


def get_editor_ui_config() -> Dict[str, Any]:
    return dict(get_generation_prompt_config().get("editor_ui") or {})


def get_rewriter_config() -> Dict[str, Any]:
    return dict(get_generation_prompt_config().get("rewriter") or {})


def get_style_gate_config() -> Dict[str, Any]:
    """Gate de estilo: decide si el prompt pide un estilo NO fotorreal.

    Concepts (descripciones EN/ES) + threshold viven en
    config/generation_prompt.json — sin palabras de usuario hardcodeadas.
    """
    raw = get_generation_prompt_config().get("style_gate") or {}
    return {
        "concepts": list(raw.get("concepts") or []),
        "threshold": float(raw.get("threshold", 0.25)),
    }


def get_adult_gate_config() -> Dict[str, Any]:
    """Gate adulto: decide si el PROMPT pide contenido adulto.

    El checkbox «Contenido NSFW» es solo permiso; sin esta señal medida el
    prefijo adulto, el anti-censor y las LoRAs adultas automáticas NUNCA se
    inyectan — el prompt manda siempre (v5.1210, «CASTILLO CON UNICORNIOS»
    salía mujer desnuda por el prefijo de 08/10).

    Concepts (descripciones EN/ES) + threshold calibrado con16 escenas
    neutrales y9 adultas (FP=0, FN=0; neutro máx 0,095 / adulto mín 0,152).
    """
    raw = get_generation_prompt_config().get("adult_gate") or {}
    return {
        "concepts": list(raw.get("concepts") or []),
        "threshold": float(raw.get("threshold", 0.13)),
    }


def get_longcat_model_config() -> Dict[str, Any]:
    """Read the Editor's configured LongCat model and native sampling recipe."""
    path = os.path.join(_project_root(), "config", "model_configs.json")
    with open(path, encoding="utf-8") as stream:
        model = json.load(stream)["longcat"]
    model_file = model.get("model_file")
    if not model_file:
        raise ValueError("longcat configuration has no model_file")
    return {**model, "model_file": model_file}


def get_longcat_full_model_config() -> Dict[str, Any]:
    """Read the Editor's configured LongCat Full model and native sampling recipe."""
    path = os.path.join(_project_root(), "config", "model_configs.json")
    with open(path, encoding="utf-8") as stream:
        model = json.load(stream)["longcat_full"]
    model_file = model.get("model_file")
    if not model_file:
        raise ValueError("longcat_full configuration has no model_file")
    return {**model, "model_file": model_file}


def get_qwen_edit_model_config(version: str) -> Dict[str, Any]:
    """Read the selected Qwen recipe and its bounded local transport settings."""
    path = os.path.join(_project_root(), "config", "model_configs.json")
    with open(path, encoding="utf-8") as stream:
        raw = json.load(stream)["qwen_edit"]
    if version not in raw["variants"]:
        raise ValueError(f"Unknown Qwen variant: {version}")
    model = {**raw["recipe"], **raw["variants"][version]}
    for key in ("models_dir", "upload_prefix", "output_prefix"):
        if not isinstance(raw[key], str) or not raw[key].strip():
            raise ValueError(f"Invalid Qwen setting: {key}")
    for key in ("model_file", "clip_file", "vae_file", "sampler", "scheduler"):
        if not isinstance(model[key], str) or not model[key].strip():
            raise ValueError(f"Invalid Qwen model setting: {key}")
    for key in ("model_file", "clip_file", "vae_file"):
        parts = model[key].replace("\\", "/").split("/")
        if os.path.isabs(model[key]) or len(parts) < 2 or any(part in ("", ".", "..") for part in parts):
            raise ValueError(f"Qwen model path must be relative to its model collection: {key}")
    for key in ("request_timeout_seconds", "generation_timeout_seconds",
                "poll_interval_seconds", "stop_timeout_seconds", "availability_timeout_seconds"):
        value = raw[key]
        if isinstance(value, bool) or not math.isfinite(float(value)) or float(value) <= 0:
            raise ValueError(f"Invalid Qwen timing: {key}")
    if (type(model["steps"]) is not int or model["steps"] < 1
            or not math.isfinite(float(model["cfg"])) or float(model["cfg"]) <= 0
            or not math.isfinite(float(model["denoise"])) or not 0 <= float(model["denoise"]) <= 1
            or type(model["fixed_sampling"]) is not bool
            or not isinstance(model["negative_prompt"], str)):
        raise ValueError("Invalid Qwen sampling recipe")
    canvas = raw["reference_canvas"]
    if model["regional_reference"] not in ("source", "crop") or model["regional_finish"] not in ("native", "harmonize"):
        raise ValueError("Invalid Qwen regional recipe")
    if (type(canvas["max_side"]) is not int or type(canvas["multiple"]) is not int
            or canvas["multiple"] < 1 or canvas["max_side"] < canvas["multiple"]
            or canvas["max_side"] % canvas["multiple"]):
        raise ValueError("Invalid Qwen reference canvas")
    if version == "qwen21" and (type(model["resolution"]) is not int or model["resolution"] < 0):
        raise ValueError("Invalid Qwen 2.1 resolution")
    return {**raw, "model": model}
