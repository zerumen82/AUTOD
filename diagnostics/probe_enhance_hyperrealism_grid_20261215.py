# -*- coding: utf-8 -*-
"""Hiperrealista medido contra la rejilla (v5.1587).

La receta de Hiperrealista (v5.1585/v5.1586) se eligió de las lecciones
anti-cera, no de una medición propia. Esta rejilla la fijó con datos
(2026-12-15, pipeline completo de Mejorar fotos, criterio previo:
textura conservada, nitidez no menor, recorte contenido):

- Textura facial (std local en la cara): actual 1,011/1,047 frente a
  sin-recuperar 1,012/1,045 y recuperar0.5 1,011/1,049 (recuperar es
  neutro a estos tamaños), sin-denoise 1,031/1,068 pero con el ruido
  ×1,41/×1,34, denoise16 1,003/1,037. Ultra: 1,031/1,043 a tamaño
  original, pero su nitidez nativa cae (×0,76/×0,93 por el 2x).
- Rejilla global: actual textura ≥1,0 en las 3 fotos, nitidez
  ×1,62/×1,50/×1,18, clip ≤+0,33 pp — frontera de las variantes.

Este probe bloquea esas propiedades de la receta vigente; si una
medición futura las rompe, la receta se re-deriva, no se retoca a ojo.
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, ".")

import cv2
import numpy as np
from PIL import Image, ImageOps

from ui.tabs.enhance.logic import (
    _detect_faces_mapped,
    _get_face_analyser,
    measure_sharpness_laplacian,
    process_single_image,
)
from ui.tabs.enhance.presets import load_presets

FAILURES = []


def check(label, ok, detail=""):
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILURES.append(label)


def face_boxes(image):
    analyser = _get_face_analyser()
    if analyser is None:
        return []
    bgr = cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2BGR)
    faces = _detect_faces_mapped(analyser, bgr) or []
    return [tuple(float(v) for v in f.bbox[:4]) for f in faces
            if getattr(f, "bbox", None) is not None]


def face_texture(img, boxes):
    gray = cv2.cvtColor(np.asarray(img.convert("RGB")), cv2.COLOR_RGB2GRAY).astype(np.float32)
    mean = cv2.blur(gray, (9, 9))
    sq = cv2.blur(gray * gray, (9, 9))
    std = np.sqrt(np.maximum(sq - mean * mean, 0.0))
    vals = []
    for (x1, y1, x2, y2) in boxes:
        ix1, iy1 = int(x1 + (x2 - x1) * 0.25), int(y1 + (y2 - y1) * 0.30)
        ix2, iy2 = int(x2 - (x2 - x1) * 0.25), int(y2 - (y2 - y1) * 0.35)
        patch = std[max(0, iy1):iy2, max(0, ix1):ix2]
        if patch.size:
            vals.append(float(patch.mean()))
    return float(np.mean(vals)) if vals else float("nan")


def skin_retention(before, after, boxes):
    """Retención de microtextura solo en piel (std local 2–12 en la cara).

    v5.1588 — la métrica que destapó a las nocturnas: la curva de luz
    dura comprimía el contraste local de la piel (retención medida
    0,50–0,68) aunque denoise/bajarlo apenas movía el número.
    """
    def local_std(img):
        gray = cv2.cvtColor(np.asarray(img.convert("RGB")), cv2.COLOR_RGB2GRAY).astype(np.float32)
        mean = cv2.blur(gray, (9, 9))
        sq = cv2.blur(gray * gray, (9, 9))
        return np.sqrt(np.maximum(sq - mean * mean, 0.0))

    sb = local_std(before)
    sa = local_std(after.resize(before.size) if after.size != before.size else after)
    mask = np.zeros_like(sb, dtype=bool)
    for (x1, y1, x2, y2) in boxes:
        ix1, iy1 = int(x1 + (x2 - x1) * 0.22), int(y1 + (y2 - y1) * 0.28)
        ix2, iy2 = int(x2 - (x2 - x1) * 0.22), int(y2 - (y2 - y1) * 0.30)
        mask[max(0, iy1):iy2, max(0, ix1):ix2] = True
    skin = mask & (sb >= 2.0) & (sb <= 12.0)
    if skin.sum() < 200:
        return float("nan")
    return float(sa[skin].mean() / max(sb[skin].mean(), 1e-6))


def clip_frac(img):
    g = cv2.cvtColor(np.asarray(img.convert("RGB")), cv2.COLOR_RGB2GRAY)
    return float((g <= 4).mean() + (g >= 251).mean())


def main():
    catalog = load_presets()
    check("preset Hiperrealista en catálogo", "Hiperrealista" in catalog)
    if "Hiperrealista" not in catalog:
        print(f"\nRESULTADO: FAIL ({len(FAILURES)})")
        return 1
    hiper = dict(catalog["Hiperrealista"]["sliders"])
    ultra = dict(catalog["Ultra realista"]["sliders"])

    cases = [
        ("test_face", Path("testdata/test_face.webp"), 1.00, 1.40),
        ("grok", Path(r"D:\PROJECTS\uee\tlk\IA\CARETU\grok_image_1770056838848.jpg"), 1.03, 1.40),
        ("grace_hopper", Path("venv/Lib/site-packages/matplotlib/mpl-data/sample_data/grace_hopper.jpg"), None, 1.10),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for label, photo, min_face_tex, min_sharp in cases:
            if not photo.is_file():
                print(f"[SKIP] {label}: no existe {photo}")
                continue
            with Image.open(photo) as raw:
                original = ImageOps.exif_transpose(raw).convert("RGB")
            original.thumbnail((1100, 1100))
            src = tmp / f"{label}.png"
            original.save(src)
            boxes = face_boxes(original)
            out, _, _ = process_single_image(src, dict(hiper))
            tex = face_texture(out, boxes) / face_texture(original, boxes) if boxes else float("nan")
            sharp_r = measure_sharpness_laplacian(out) / max(measure_sharpness_laplacian(original), 1e-6)
            clip_d = (clip_frac(out) - clip_frac(original)) * 100.0
            if min_face_tex is not None:
                check(f"{label}: textura facial conservada (≥{min_face_tex})",
                      tex >= min_face_tex, f"{tex:.3f}")
            check(f"{label}: nitidez no menor (≥{min_sharp})",
                  sharp_r >= min_sharp, f"{sharp_r:.2f}")
            check(f"{label}: recorte contenido (≤+0,5 pp)", clip_d <= 0.5, f"{clip_d:+.2f} pp")
            if label == "test_face":
                out_ultra, _, _ = process_single_image(src, dict(ultra))
                sharp_ultra = measure_sharpness_laplacian(out_ultra) / max(
                    measure_sharpness_laplacian(original), 1e-6)
                check("Ultra realista rinde menos nitidez nativa que Hiperrealista",
                      sharp_ultra < sharp_r, f"ultra={sharp_ultra:.2f} hiper={sharp_r:.2f}")

    # v5.1588 — las nocturnas, retuneadas por medición (curva suave),
    # no deben volver a lavar la piel.
    night_thresholds = {
        "Nocturna": (0.85, 0.75),
        "Noche clara": (0.88, 0.80),
    }
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for label, photo in (
            ("test_face", Path("testdata/test_face.webp")),
            ("grok", Path(r"D:\PROJECTS\uee\tlk\IA\CARETU\grok_image_1770056838848.jpg")),
        ):
            if not photo.is_file():
                continue
            with Image.open(photo) as raw:
                original = ImageOps.exif_transpose(raw).convert("RGB")
            original.thumbnail((900, 900))
            src = tmp / f"night_{label}.png"
            original.save(src)
            boxes = face_boxes(original)
            for preset_name, thresholds in night_thresholds.items():
                minimum = thresholds[0] if label == "test_face" else thresholds[1]
                out, _, _ = process_single_image(
                    src, dict(catalog[preset_name]["sliders"]))
                ret = skin_retention(original, out, boxes)
                check(f"{preset_name} en {label}: piel ≥{minimum}",
                      ret >= minimum, f"{ret:.3f}")

    print(f"\nRESULTADO: {'PASS' if not FAILURES else 'FAIL'} ({len(FAILURES)} fallos)")
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    raise SystemExit(main())
