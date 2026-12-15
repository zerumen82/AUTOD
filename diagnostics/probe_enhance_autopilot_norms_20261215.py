# -*- coding: utf-8 -*-
"""Normas de Enhance en config + análisis por imagen (v5.1585).

Revisión a fondo de presets y Autopilot (2026-12-15): las normas de
`autopilot_propose`, las exclusiones de `recommend_preset` y los
umbrales de `quality_gate_check` vivían como literales en el código.
Este probe exige: config completa con los valores medidos, los 16
presets dentro de límites/caps, propuesta por imagen aislada (una
foto oscura/ruidosa no contamina a la clara), lote real con una foto
corrupta (falla solo ella, con error reportado), clave de config
ausente = error visible (sin fallback silencioso) y gate gobernado
por config (subir el ratio de ruido permitido deja de revertir).
"""
import copy
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, ".")

import numpy as np
from PIL import Image

from ui.tabs.enhance import logic
from ui.tabs.enhance.logic import (
    autopilot_propose,
    load_enhance_config,
    process_batch,
    quality_gate_check,
    recommend_preset,
)
from ui.tabs.enhance.presets import load_presets

FAILURES = []


def check(label, ok, detail=""):
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILURES.append(label)


def synthetic(kind):
    rng = np.random.default_rng(7)
    h, w = 1000, 1400
    if kind == "dark_noisy":
        base = np.full((h, w), 45.0, np.float32)
        arr = base + rng.normal(0, 22, (h, w)).astype(np.float32)
    elif kind == "bright":
        arr = np.tile(np.linspace(215, 245, w, dtype=np.float32)[None, :], (h, 1))
    else:  # mid suave
        arr = np.tile(np.linspace(110, 145, w, dtype=np.float32)[None, :], (h, 1))
    arr = np.clip(arr, 0, 255).astype(np.uint8)
    return Image.fromarray(np.stack((arr,) * 3, axis=-1), "RGB")


def main():
    cfg = load_enhance_config()
    auto = cfg["autopilot"]
    # 1) Config completa con los valores medidos vigentes.
    expected_auto = {
        "denoise_high": 45, "denoise_low": 15, "sharpen_high": 35,
        "sharpen_low": 18, "recover_no_faces": 0, "dark_brightness_max": 0.35,
        "bright_brightness_min": 0.75, "exposure_dark": 1.3,
        "exposure_bright": 0.9, "deband_high": 55, "deband_low": 20,
        "vibrance_mid": 103, "temperature": 50, "grain_size": 2,
    }
    check("autopilot en config con valores medidos",
          all(auto.get(k) == v for k, v in expected_auto.items()),
          str({k: auto.get(k) for k in expected_auto}))
    check("recover_tiers en config",
          [t["strength"] for t in auto["recover_tiers"]] == [55, 40, 25])
    gate = cfg["quality_gate"]
    check("quality_gate en config",
          gate["clip_limits"] == {"default": 0.008, "lighting_color": 0.025,
                                  "upscale": 0.04}
          and gate["noise_max_gain_ratio"] == 0.15
          and gate["sharp_guard_steps"] == ["sharpen", "recover_faces", "lighting_color"])
    reco = cfg["preset_recommendation"]
    check("exclusiones de recomendación en config",
          reco["small_face_ratio_max"] == 0.025
          and reco["dominant_single_face_excluded_preset"] == "Realista"
          and reco["dominant_single_face_min_ratio"] == 0.08)

    # 2) Los 16 presets dentro de límites y caps.
    catalog = load_presets()
    limits = cfg["control_limits"]
    caps = cfg["stack_caps"]
    problems = []
    for name, preset in catalog.items():
        for key, value in preset["sliders"].items():
            rule = limits.get(key, {})
            if "choices" in rule:
                if value not in rule["choices"]:
                    problems.append(f"{name}.{key}={value} fuera de choices")
            elif "minimum" in rule:
                v = float(value)
                if key == "recover_faces_strength" and v > 1.0:
                    v = v / 100.0
                if not rule["minimum"] - 1e-9 <= v <= rule["maximum"] + 1e-9:
                    problems.append(f"{name}.{key}={value} fuera de [{rule['minimum']},{rule['maximum']}]")
            cap_key = key
            if cap_key in caps and key != "deband_strength":
                if float(value) > float(caps[cap_key]) + 1e-9:
                    problems.append(f"{name}.{key}={value} sobre cap {caps[cap_key]}")
    check("presets dentro de límites y caps", not problems, "; ".join(problems[:4]))
    check("catálogo == preset_order e incluye Hiperrealista",
          len(catalog) == len(cfg["preset_order"]) and "Hiperrealista" in catalog,
          f"catalog={len(catalog)} order={len(cfg['preset_order'])}")

    # 3) Análisis por imagen: propuesta aislada según la foto.
    dark = synthetic("dark_noisy")
    bright = synthetic("bright")
    mid = synthetic("mid")
    p_dark = autopilot_propose(dark)
    p_bright = autopilot_propose(bright)
    p_mid = autopilot_propose(mid)
    check("oscura/ruidosa: denoise alto y exposición configurada",
          p_dark["denoise_strength"] == auto["denoise_high"]
          and p_dark["exposure"] == auto["exposure_dark"],
          f"dn={p_dark['denoise_strength']} exp={p_dark['exposure']}")
    check("clara: exposición configurada baja",
          p_bright["exposure"] == auto["exposure_bright"],
          f"exp={p_bright['exposure']}")
    check("suave: denoise bajo de config",
          p_mid["denoise_strength"] == auto["denoise_low"],
          f"dn={p_mid['denoise_strength']}")

    # 4) Recomendación por imagen sin contaminar el catálogo ni entre fotos.
    snapshot = copy.deepcopy(catalog)
    r_dark = recommend_preset(dark, catalog)
    r_bright = recommend_preset(bright, catalog)
    check("recomendación por imagen devuelve preset y settings",
          r_dark["preset"] in catalog and r_bright["preset"] in catalog,
          f"dark={r_dark['preset']} bright={r_bright['preset']}")
    r_dark["settings"]["denoise_strength"] = 999
    check("catálogo intacto tras mutar el resultado",
          catalog == snapshot
          and r_bright["settings"]["denoise_strength"] != 999)

    # 5) Clave ausente = error visible (sin fallback silencioso).
    broken = copy.deepcopy(cfg)
    del broken["autopilot"]["denoise_high"]
    try:
        with patch.object(logic, "load_enhance_config", return_value=broken):
            autopilot_propose(mid)
        check("sin clave de autopilot: error visible", False, "no lanzó")
    except (KeyError, ValueError) as exc:
        check("sin clave de autopilot: error visible", True, str(exc)[:60])

    # 6) Gate gobernado por config.
    rng = np.random.default_rng(3)
    # Base con ruido leve medible (la guardia exige n_before > mínimo):
    # el "después" multiplica el ruido y debe revertir con la config real.
    base_arr = np.clip(128 + rng.normal(0, 8, (200, 200, 1)), 0, 255).astype(np.uint8)
    before = Image.fromarray(np.repeat(base_arr, 3, axis=2), "RGB")
    noisy = np.clip(128 + rng.normal(0, 35, (200, 200, 1)), 0, 255).astype(np.uint8)
    after = Image.fromarray(np.repeat(noisy, 3, axis=2), "RGB")
    _, note_real = quality_gate_check(before, after, "denoise")
    relaxed = copy.deepcopy(cfg)
    relaxed["quality_gate"]["noise_max_gain_ratio"] = 100.0
    with patch.object(logic, "load_enhance_config", return_value=relaxed):
        _, note_relaxed = quality_gate_check(before, after, "denoise")
    check("gate revierte con config real y no con el ratio relajado",
          "revertido" in note_real and note_relaxed == "",
          f"real={note_real!r} relajado={note_relaxed!r}")

    # 7) Lote real: cada imagen analizada; la corrupta falla sola.
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        for name, img in (("dark.png", dark), ("bright.png", bright), ("mid.png", mid)):
            img.save(tmp_path / name)
        (tmp_path / "bad.jpg").write_bytes(b"esto no es una imagen")
        out_dir = tmp_path / "out"
        results = process_batch(
            file_paths=[tmp_path / n for n in ("dark.png", "bright.png", "mid.png", "bad.jpg")],
            settings=dict(cfg["default_slider_values"]),
            output_dir=out_dir,
            export_format="png",
            apply_filters_to_filename=False,
            allow_overwrite=True,
            autopilot=True,
        )
        by_name = {Path(r["input"]).name: r for r in results}
        ok = all(by_name[n]["success"] and by_name[n].get("preset")
                 and Path(by_name[n]["output"]).is_file()
                 for n in ("dark.png", "bright.png", "mid.png"))
        check("lote autopilot: 3 fotos procesadas con preset por foto", ok,
              str({n: (r.get("success"), r.get("preset")) for n, r in by_name.items()}))
        bad = by_name.get("bad.jpg", {})
        check("lote autopilot: la corrupta falla sola y reporta error",
              bad.get("success") is False and bool(bad.get("error")),
              str(bad.get("error"))[:80])

    print(f"\nRESULTADO: {'PASS' if not FAILURES else 'FAIL'} ({len(FAILURES)} fallos)")
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    raise SystemExit(main())
