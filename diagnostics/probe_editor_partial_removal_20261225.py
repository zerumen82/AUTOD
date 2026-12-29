"""Probe v5.1635: retirada parcial de una prenda medida (sin GPU).

Comprueba la config, la activación por texto, la banda de aceptación y el
prompt parcial. No ejecuta generación: la validación visual real es un render
separado con la misma foto y objetivo.
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import numpy as np

from roop.img_editor import partial_removal
from roop.img_editor import selected_region_edit as sre
from roop.img_editor.img_editor_manager import ImgEditorManager

FAILS = []


def check(name, condition, detail=""):
    if condition:
        print(f"  OK  {name}")
    else:
        print(f"  FAIL  {name} {detail}")
        FAILS.append(name)


def main():
    with open(os.path.join(ROOT, "config", "editor_selection.json"),
              encoding="utf-8") as handle:
        cfg = json.load(handle)
    edit_cfg = cfg["edit"]
    check("config partial_removal block", isinstance(edit_cfg.get("partial_removal"), dict))
    check("config measured_sampling.partial_removal",
          isinstance(edit_cfg.get("measured_sampling", {}).get("partial_removal"), dict))

    policy = partial_removal.load_policy()
    enabled_policy = dict(policy)
    enabled_policy["enabled"] = True
    disabled_policy = dict(policy)
    disabled_policy["enabled"] = False
    check("policy default disabled", partial_removal.DEFAULT_POLICY["enabled"] is False)
    check("policy band ordered",
          0.0 <= policy["min_reduction_fraction"] <= 1.0
          and 0.0 < policy["min_residual_fraction"] <= policy["max_residual_fraction"] < 1.0)
    check("policy leave fraction", 0.0 < policy["leave_fraction"] <= 1.0)

    check("text alone does not enable (disabled policy)",
          not partial_removal.is_requested(
              "la mujer debe ir sin blusa dejando parte de la tela",
              "the woman should be without a blouse, leaving part of the fabric",
              "blouse", policy=disabled_policy,
          ))
    check("enabled policy activates on measured target",
          partial_removal.is_requested(
              "la mujer debe ir sin blusa", "the woman without a blouse",
              "blouse", policy=enabled_policy,
          ))
    check("no target excluded",
          not partial_removal.is_requested("quitar algo parcial", "remove something partially", "",
                                          policy=enabled_policy))
    check("full body excluded",
          not partial_removal.is_requested(
              "la mujer debe desnudarse dejando parte",
              "the woman must be mostly naked leaving some fabric",
              "naked",
              full_body=True,
          ))
    check("empty target excluded",
          not partial_removal.is_requested("quitar algo parcial", "remove something partially", ""))

    ok_low = partial_removal.accepts(1000, 900)
    check("band: too little removal rejected", ok_low is not None and ok_low["ok"] is False)
    ok_mid = partial_removal.accepts(1000, 400)
    check("band: inside accepted", ok_mid is not None and ok_mid["ok"] is True)
    ok_high = partial_removal.accepts(1000, 50)
    check("band: too complete rejected", ok_high is not None and ok_high["ok"] is False)
    check("band: no target returns None", partial_removal.accepts(0, 0) is None)

    dummy = object.__new__(ImgEditorManager)
    partial_prompt = dummy._compose_local_target_prompt(
        "sin blusa dejando parte", "blouse", partial_removal=True,
    )
    check("local partial prompt names the object", "blouse" in partial_prompt)
    check("local partial prompt asks to leave fabric", "visible portion" in partial_prompt)
    check("local partial prompt has no complete-removal clause",
          "nothing of it may remain" not in partial_prompt
          and "Remove the blouse completely" not in partial_prompt)
    check("local partial prompt keeps enforcement", "mostly removed" in partial_prompt)

    class DummyBody:
        def _body_scope_policy(self):
            return {"body_state_min_intensity": 0.3}

        def _has_cover_clause(self, raw):
            return False

        _body_state_clause = ImgEditorManager._body_state_clause
    body = DummyBody()
    suffix = body._body_state_clause(
        "la mujer debe ir sin blusa dejando parte", "uncover", 0.9,
        partial_removal=True,
    )
    check("body partial suffix used", "mostly removed" in suffix)
    check("body partial suffix has no full-removal clause",
          "must not remain" not in suffix and "fully nude" not in suffix)

    support = np.zeros((4, 4), dtype=bool)
    support[1, 1] = True
    original_accept = sre._partial_removal_accepts
    try:
        sre._partial_removal_accepts = lambda *args, **kwargs: (True, 1000, 400, 0.4, 0.6)
        check("global partial accepts inside band",
              sre._target_globally_remains(None, None, None, support, "blouse", {},
                                           partial_removal=True) is False)
        sre._partial_removal_accepts = lambda *args, **kwargs: (False, 1000, 900, 0.9, 0.1)
        check("global partial rejects outside band",
              sre._target_globally_remains(None, None, None, support, "blouse", {},
                                           partial_removal=True) is True)
    finally:
        sre._partial_removal_accepts = original_accept

    print()
    if FAILS:
        print(f"RESULTADO: FAIL ({len(FAILS)} fallos): {', '.join(FAILS)}")
        return 1
    print("RESULTADO: PASS (0 fallos)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())