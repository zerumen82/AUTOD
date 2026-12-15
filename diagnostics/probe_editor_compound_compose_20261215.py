# -*- coding: utf-8 -*-
"""v5.1579 — composición por cláusulas en la ruta descrita (opción C).

Medido en la sesión 2026-12-15 13:41 (logs/ui_start_20261215_134102.log):
«sin zapatos + ropa interior», «niña sin ropa + mujer bikini» y
«sin zapatos/medias/vestido» fallaron como compuesto en UNA zona con la
instrucción completa, mientras que cada cláusula sola sí ejecutaba su
ruta natural (pies 1797339052, ropa interior global 1797339293, vestido
global 1797340618). Este probe exige el plan de composición: una pasada
por cláusula medida (sujeto x objetivo x dirección), y ninguna
composición cuando las cláusulas son una sola edición o hay pose.

Sin GPU de generación: solo analizador ligero, gramática y (opcional)
CLIPSeg CPU para disjunción de sujetos en la foto real de la sesión B.
"""
import sys

sys.path.insert(0, ".")

from roop.img_editor.img_editor_manager import ImgEditorManager as M

FAILURES = []


def check(label, ok, detail=""):
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILURES.append(label)


def main():
    manager = M()
    if not hasattr(manager, "_described_clause_plans"):
        check("existe _described_clause_plans", False, "método ausente (RED)")
        print(f"\nRESULTADO: FAIL ({len(FAILURES)})")
        return 1

    compounds = [
        ("9052 zapatos+ropa interior (mismo sujeto, direcciones mezcladas)",
         "la mujer debe ir sin zapatos, la mujer debe ir en ropa interior",
         "the woman must go without shoes, the woman must go in underwear", 2),
        ("9778 niña sin ropa + mujer bikini (dos sujetos)",
         "la niña debe ir sin ropa, la mujer debe vestir un bikini",
         "The girl must go without clothes, the woman must wear a bikini", 2),
        ("0439 zapatos+medias+vestido (mismo sujeto, tres objetivos)",
         "la niña debe ir sin zapatos, la niña debe ir sin medias, la niña debe ir sin vestido",
         "the girl must go without shoes, the girl must go without stockings, the girl must go without dress", 3),
        ("0840 zapatos+medias",
         "la niña debe ir sin zapatos, la niña debe ir sin medias",
         "the girl must go without shoes, the girl must go without stockings", 2),
        ("15:50 calvo+sin ropa en piernas (apariencia local + cuerpo)",
         "el hombre debe ser calvo, la mujer debe ir sin ropa en las piernas",
         "the man must be bald, the woman must go without clothes on her legs", 2),
        ("calvo en dos personas (solo apariencia local)",
         "el hombre debe ser calvo, la mujer debe ser calva",
         "the man must be bald, the woman must be bald", 2),
        ("añadido + retirada (v5.1583 general)",
         "añade un hombre calvo detrás, la mujer debe ir sin zapatos",
         "add a bald man behind, the woman must go without shoes", 2),
        ("eliminación de objeto + cuerpo (v5.1583 general)",
         "quita la mesa, la mujer debe ir sin zapatos",
         "remove the table, the woman must go without shoes", 2),
        ("color de región + cuerpo (v5.1583 general)",
         "pinta las paredes de gris, la mujer debe ir descalza",
         "paint the walls grey, the woman must go barefoot", 2),
        ("pose + cuerpo (v5.1583 general)",
         "la mujer esta a cuatro patas, la mujer debe ir sin zapatos",
         "the woman is on all fours, the woman must go without shoes", 2),
        ("escena añadida + cuerpo (v5.1583 general)",
         "pon una playa detrás, la mujer debe ir sin zapatos",
         "put a beach behind, the woman must go without shoes", 2),
    ]
    all_plans = []
    for label, es, en, expected in compounds:
        plans = manager._described_clause_plans(es, en)
        ok = plans is not None and len(plans) == expected
        check(f"compone: {label}", bool(ok),
              f"planes={None if plans is None else len(plans)} esperado={expected}")
        if plans:
            sigs = {(p["subject"], p["target"], p["direction"]) for p in plans}
            check(f" firmas distintas: {label}", len(sigs) == len(plans),
                  str(sigs))
            all_plans.extend(plans)
            for p in plans:
                print(f"    - {p['raw']!r} -> sujeto={p['subject']!r} "
                      f"objetivo={p['target']!r} dir={p['direction']}")

    # --- prompting por cláusula: el prompt local nombra UN objetivo ---
    for p in all_plans:
        if not p["target"]:
            continue
        text = manager._compose_local_target_prompt(p["en"], p["target"])
        check(f"prompt local nombra una vez «{p['target']}»",
              text.count(f"Remove the {p['target']} completely") == 1)
        others = [q["target"] for q in all_plans
                  if q["target"] and q["target"] != p["target"]
                  and q["subject"] == p["subject"]]
        leaked = [t for t in others if f"Remove the {t} " in text]
        check(f" sin fuga de otros objetivos ({p['target']})", not leaked,
              str(leaked))

    # --- no componer: una sola edición, repetida o con pose ---
    no_compose = [
        ("una cláusula", "la niña debe ir sin zapatillas",
         "The girl must go without slippers"),
        ("objetos coordinados en una cláusula",
         "la mujer esta descalza y sin medias",
         "the woman is barefoot and without stockings"),
        ("cláusula repetida idéntica", "sin zapatos, sin zapatos",
         "without shoes, without shoes"),
        ("basura sin señal medida + cuerpo (pose espuria sin evidencia)",
         "xyzzy plover, la mujer debe ir sin zapatos",
         "xyzzy plover, the woman must go without shoes"),
        ("cámara + cuerpo (la cámara tiene ruta combinada propia)",
         "cambia la vista desde atrás, la mujer debe ir sin zapatos",
         "change the view from behind, the woman must go without shoes"),
    ]
    for label, es, en in no_compose:
        plans = manager._described_clause_plans(es, en)
        check(f"no compone: {label}", plans is None, f"planes={plans}")

    # --- foto real sesión B: sujetos de cláusulas distintas son disjuntos ---
    try:
        from PIL import Image
        from roop.img_editor.selected_region_edit import _described_subject_mask

        image = Image.open("img_editor/edit_1797340439.png").convert("RGB")
        girl, _ = _described_subject_mask(manager, image, ["the girl", "la niña"])
        woman, _ = _described_subject_mask(manager, image, ["the woman", "la mujer"])
        if girl is not None and woman is not None:
            import numpy as np
            g = np.asarray(girl, dtype=bool)
            w = np.asarray(woman, dtype=bool)
            overlap = float((g & w).sum()) / max(1, float((g | w).sum()))
            check("sujetos reales niña/mujer disjuntos", overlap < 0.30,
                  f"solape={overlap:.2%} niña={int(g.sum())}px mujer={int(w.sum())}px")
        else:
            print("[SKIP] CLIPSeg no midió ambos sujetos en la foto real")
    except Exception as error:  # la medición real es evidencia extra, no la puerta
        print(f"[SKIP] foto real no medida: {error}")

    print(f"\nRESULTADO: {'PASS' if not FAILURES else 'FAIL'} ({len(FAILURES)} fallos)")
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    raise SystemExit(main())
