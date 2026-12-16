# -*- coding: utf-8 -*-
"""v5.1591 — tres correcciones medidas en los logs del 2026-12-15/16.

1. Mejorar fotos: con Autopilot marcado, seleccionar un preset a mano era
   ignorado (salían recetas de «Archivo» en UPSCALED). La elección manual
   explícita manda sobre Autopilot y se aplica su receta exacta.
2. FaceSwap: 24 detecciones reales (det 0,73-0,92) se descartaban por un
   landmark fuera del bbox incluso del margen relajado. Con det>=0,50 se
   expande el bbox a la unión con los landmarks finitos en vez de
   descartar; det<0,50 y kps no finitos siguen descartando.
3. Image Editor: un fragmento tras la conjunción sin sujeto propio
   («SIN MEDIAS EN LAS PIERNAS») medía sujeto-basura y su pasada recibía
   el fragmento pelado. Hereda el sujeto de la cláusula anterior; una
   cláusula con sujeto propio nunca hereda.

Sin GPU de generación: despacho, filtro de detección y gramática.
"""
import sys

sys.path.insert(0, ".")

import numpy as np

FAILURES = []


def check(label, ok, detail=""):
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILURES.append(label)


class FakeFace:
    def __init__(self, bbox, kps, det):
        self.bbox = np.asarray(bbox, dtype=np.float32)
        self.kps = np.asarray(kps, dtype=np.float32)
        self.det_score = float(det)


def test_enhance():
    from ui.tabs.enhance.logic import should_use_recommended_preset
    from ui.tabs.enhance.presets import load_presets

    check("manual + Autopilot: NO se usa recomendación",
          should_use_recommended_preset(
              {"accumulated_presets": ["Hiperrealista"]}, autopilot=True) is False)
    check("manual sin Autopilot: NO se usa recomendación",
          should_use_recommended_preset(
              {"accumulated_presets": ["Hiperrealista"]}, autopilot=False) is False)
    check("sin manual + Autopilot: SÍ se usa recomendación",
          should_use_recommended_preset({}, autopilot=True) is True)
    catalog = load_presets()
    hiper = catalog.get("Hiperrealista", {}).get("sliders", {})
    check("receta Hiperrealista exacta (grano 12, sin upscale)",
          hiper.get("grain_strength") == 12 and hiper.get("upscale_factor") == 1,
          f"grain={hiper.get('grain_strength')} upscale={hiper.get('upscale_factor')}")


def test_faceswap():
    from roop.face_util_rotation import _filter_false_positive_faces
    from roop.faceswap_config import landmarks_fit_bbox

    inside = [[120, 130], [180, 130], [150, 150], [130, 180], [170, 180]]
    outside_far = [[120, 130], [180, 130], [215, 150], [130, 180], [170, 180]]

    face = FakeFace([100, 100, 200, 200], outside_far, 0.88)
    kept = _filter_false_positive_faces([face])
    check("det 0,88 con landmark fuera del margen relajado: conservada",
          len(kept) == 1, f"kept={len(kept)}")
    if kept:
        check("bbox expandido contiene los landmarks (estricto)",
              landmarks_fit_bbox(face.kps, face.bbox),
              f"bbox={face.bbox.tolist()}")
        check("kps intactos tras expandir (sin deformar la geometría)",
              bool(np.allclose(face.kps, np.asarray(outside_far, dtype=np.float32))))

    low = FakeFace([100, 100, 200, 200], outside_far, 0.30)
    kept_low = _filter_false_positive_faces([low])
    check("det 0,30 con landmark fuera: sigue descartada (falso positivo)",
          len(kept_low) == 0, f"kept={len(kept_low)}")

    nan_kps = [row[:] for row in inside]
    nan_kps[2][0] = float("nan")
    nan_face = FakeFace([100, 100, 200, 200], nan_kps, 0.88)
    kept_nan = _filter_false_positive_faces([nan_face])
    check("det 0,88 con kps NaN: descartada (nunca expandir a NaN)",
          len(kept_nan) == 0, f"kept={len(kept_nan)}")

    ok_face = FakeFace([100, 100, 200, 200], inside, 0.97)
    kept_ok = _filter_false_positive_faces([ok_face])
    check("det 0,97 dentro del bbox: conservada sin tocar el bbox",
          len(kept_ok) == 1 and bool(np.allclose(ok_face.bbox, [100, 100, 200, 200])),
          f"kept={len(kept_ok)} bbox={ok_face.bbox.tolist()}")


def test_editor():
    from roop.img_editor.img_editor_manager import ImgEditorManager as M

    manager = M()
    plans = manager._described_clause_plans(
        "LA MUJER DEBE IR SIN ZAPATOS Y SIN MEDIAS EN LAS PIERNAS",
        "The woman must go without shoes and without stockings in her legs")
    check("compuesto medido 22:42 compone en 2 cláusulas",
          plans is not None and len(plans) == 2,
          f"planes={None if plans is None else len(plans)}")
    if plans and len(plans) == 2:
        check("fragmento sin sujeto propio hereda «the woman» (no basura)",
              plans[1]["subject"] == "the woman",
              f"sujeto2={plans[1]['subject']!r}")
        check("pasada anidada del fragmento lleva la persona adjunta",
              "mujer" in plans[1]["raw"].casefold()
              and "medias" in plans[1]["raw"].casefold()
              and " must " not in plans[1]["raw"],
              f"raw2={plans[1]['raw']!r}")
        check("objetivo del fragmento intacto",
              plans[1]["target"] == "stockings in her legs",
              f"target2={plans[1]['target']!r}")

    own = manager._described_clause_plans(
        "la mujer debe ir sin zapatos y el hombre debe ir sin camisa",
        "the woman must go without shoes and the man must go without shirt")
    check("cláusula con sujeto propio NO hereda (hombre sigue siendo hombre)",
          own is not None and len(own) == 2 and own[1]["subject"] == "the man",
          f"planes={own}")


def main():
    test_enhance()
    test_faceswap()
    test_editor()
    if FAILURES:
        print(f"\nRESULTADO: FAIL ({len(FAILURES)})")
        return 1
    print("\nRESULTADO: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
