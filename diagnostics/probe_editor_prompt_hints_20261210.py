#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Probe v5.1527 — avisos en vivo del prompt (mismos hechos que enrutan).

Sin GPU ni ComfyUI: se mide `analyze_prompt_structure` del manager sobre
prompts representativos y la completitud de `prompt_help` en config.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from roop.img_editor.img_editor_manager import ImgEditorManager  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
results = []


def check(name, condition):
    results.append((name, bool(condition)))
    print(f"[{'PASS' if condition else 'FAIL'}] {name}", flush=True)


def texts(chips):
    return " | ".join(chip["text"] for chip in chips)


def levels(chips):
    return {chip["level"] for chip in chips}


manager = ImgEditorManager()

# Config completa: guía, etiquetas de eje y mensajes que usa el método.
with open(os.path.join(ROOT, "config", "editor_selection.json"),
          encoding="utf-8") as stream:
    help_cfg = json.load(stream)["prompt_help"]
check("config: guía presente", bool(help_cfg.get("guide")))
check("config: etiquetas de eje", {
    "pose", "body", "local_appearance", "local_region",
    "surface_recolor", "structural_add", "structural_remove", "scenario",
} <= set(help_cfg.get("axis_labels", {})))
check("config: mensajes completos", {
    "empty", "subject_ok", "no_subject", "plural_pronoun",
    "singular_pronoun", "axis_measured", "no_axis", "multi_clause",
} <= set(help_cfg.get("messages", {})))

# Vacío: un solo aviso informativo.
chips = manager.analyze_prompt_structure("")
check("vacío avisa de la estructura", len(chips) == 1 and chips[0]["level"] == "info")

# Sujeto concreto + estado medido.
chips = manager.analyze_prompt_structure("la mujer debe ir descalza")
check("sujeto+estado: sujeto detectado", "la mujer" in texts(chips))
# El eje se mide sin traducción: «vestido rojo» mide región+recolor en ES.
chips = manager.analyze_prompt_structure("el vestido debe ser rojo")
check("sujeto+estado: eje medido", "Medido:" in texts(chips))

# Pronombre plural sin sujeto nombrado.
chips = manager.analyze_prompt_structure("They masturbate")
check("plural: aviso de personas medidas",
      "Pronombre plural" in texts(chips))

# Pronombre singular sin referente.
chips = manager.analyze_prompt_structure("She must go barefoot")
check("singular: aviso de referente", "Pronombre sin referente" in texts(chips))

# Bare instruction sin sujeto.
chips = manager.analyze_prompt_structure("be bald")
check("sin sujeto: aviso", "Sin sujeto concreto" in texts(chips))

# Imperativo con objeto nombrado: no debe acusar falta de sujeto.
chips = manager.analyze_prompt_structure("pon una playa")
check("objeto nombrado: sin aviso de sujeto",
      "Sin sujeto concreto" not in texts(chips))

# Frase de cualidad sin sujeto ni eje claro.
chips = manager.analyze_prompt_structure("más saturado y nítido")
check("cualidad a secas: avisa", "warn" in levels(chips))

# Varias cláusulas.
chips = manager.analyze_prompt_structure(
    "la mujer debe ir descalza, el hombre debe llevar sombrero")
check("multicláusula: aviso de cláusulas",
      "Varias cláusulas" in texts(chips))

# Contextos Generate/Animate: mismos hechos, textos sin foto en generate.
contexts_cfg = help_cfg.get("contexts", {})
check("config: contextos generate/animate",
      {"generate", "animate"} <= set(contexts_cfg)
      and all(bool(contexts_cfg[name].get("guide"))
              for name in ("generate", "animate")))
chips = manager.analyze_prompt_structure("They dance", context="generate")
check("generate: plural nombra personas, no foto",
      "nombra a las personas" in texts(chips)
      and "medidas de la foto" not in texts(chips))
chips = manager.analyze_prompt_structure("They dance", context="animate")
check("animate: plural usa las personas de la foto",
      "se animará a las personas de la foto" in texts(chips))
chips = manager.analyze_prompt_structure("They dance")
check("editor (defecto): plural usa medidas de la foto",
      "personas medidas de la foto" in texts(chips))

passed = sum(1 for _name, ok in results if ok)
print(f"\n{passed}/{len(results)}")
sys.exit(0 if passed == len(results) else 1)
