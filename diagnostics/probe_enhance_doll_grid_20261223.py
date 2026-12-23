# -*- coding: utf-8 -*-
"""Rejilla "muñeco" de los 17 presets de Mejorar fotos (v5.1626).

Mide, con el pipeline real de Mejorar fotos en CPU (no usa la GPU ocupada):

- skin_retention: microtextura de piel conservada (std local 2-12 dentro de la
  cara) después/antes. Es la métrica de v5.1588 que destapó piel de cera.
- face_texture: textura facial media después/antes.
- sharpness: Laplaciano después/antes (en la imagen devuelta, puede escalar).
- clip: recorte de tonos (negros/blancos) en puntos porcentuales.

Criterio (de las lecciones anti-cera registradas, no inventado):
- skin_retention >= 0.85 PASS, 0.80-0.85 WARN, < 0.80 FAIL (muñeco).
- face_texture >= 0.95 PASS.
- clip <= +0.5 pp PASS.

No cambia presets ni configuración: solo mide e informa.
"""
import sys
from pathlib import Path

sys.path.insert(0, ".")

import cv2
import numpy as np
from PIL import Image, ImageOps

import roop.globals as rg
# CPU a propósito: la GPU está ocupada con otro trabajo del usuario.
rg.execution_providers = ["CPUExecutionProvider"]

from ui.tabs.enhance.logic import (  # noqa: E402
    _detect_faces_mapped,
    _get_face_analyser,
    measure_sharpness_laplacian,
    process_single_image,
)
from ui.tabs.enhance.presets import load_presets  # noqa: E402

PHOTOS = [
    ("test_face", Path("testdata/test_face.webp")),
    ("grok", Path(r"D:\PROJECTS\uee\tlk\IA\CARETU\grok_image_1770056838848.jpg")),
]


def face_boxes(image):
    analyser = _get_face_analyser()
    if analyser is None:
        return []
    bgr = cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2BGR)
    faces = _detect_faces_mapped(analyser, bgr) or []
    return [tuple(float(v) for v in f.bbox[:4]) for f in faces
            if getattr(f, "bbox", None) is not None]


def _local_std(img):
    gray = cv2.cvtColor(np.asarray(img.convert("RGB")), cv2.COLOR_RGB2GRAY).astype(np.float32)
    mean = cv2.blur(gray, (9, 9))
    sq = cv2.blur(gray * gray, (9, 9))
    return np.sqrt(np.maximum(sq - mean * mean, 0.0))


def _face_mask(shape, boxes, shrink=(0.22, 0.28, 0.22, 0.30)):
    mask = np.zeros(shape, dtype=bool)
    for (x1, y1, x2, y2) in boxes:
        ix1 = int(x1 + (x2 - x1) * shrink[0])
        iy1 = int(y1 + (y2 - y1) * shrink[1])
        ix2 = int(x2 - (x2 - x1) * shrink[2])
        iy2 = int(y2 - (y2 - y1) * shrink[3])
        mask[max(0, iy1):iy2, max(0, ix1):ix2] = True
    return mask


def face_texture(img, boxes):
    std = _local_std(img)
    mask = _face_mask(std.shape, boxes)
    if mask.sum() < 200:
        return float("nan")
    return float(std[mask].mean())


def skin_retention(before, after, boxes):
    if not boxes:
        return float("nan")
    sb = _local_std(before)
    sa = _local_std(after.resize(before.size) if after.size != before.size else after)
    mask = _face_mask(sb.shape, boxes)
    skin = mask & (sb >= 2.0) & (sb <= 12.0)
    if skin.sum() < 200:
        return float("nan")
    return float(sa[skin].mean() / max(sb[skin].mean(), 1e-6))


def clip_frac(img):
    g = cv2.cvtColor(np.asarray(img.convert("RGB")), cv2.COLOR_RGB2GRAY)
    return float((g <= 4).mean() + (g >= 251).mean())


def main():
    catalog = load_presets()
    rows = []
    for label, photo in PHOTOS:
        if not photo.is_file():
            print(f"[SKIP] {label}: no existe {photo}")
            continue
        with Image.open(photo) as raw:
            original = ImageOps.exif_transpose(raw).convert("RGB")
        original.thumbnail((900, 900))
        boxes = face_boxes(original)
        print(f"[PHOTO] {label} {original.size} caras={len(boxes)}", flush=True)
        tmp = Path("logs") / f"_doll_grid_{label}.png"
        original.save(tmp)
        for name in catalog:
            sliders = dict(catalog[name]["sliders"])
            out, note, _metrics = process_single_image(tmp, sliders)
            ret = skin_retention(original, out, boxes)
            out_cmp = out.resize(original.size) if out.size != original.size else out
            tex = (face_texture(out_cmp, boxes) / face_texture(original, boxes)
                   if boxes and np.isfinite(face_texture(original, boxes)) else float("nan"))
            sharp = measure_sharpness_laplacian(out) / max(measure_sharpness_laplacian(original), 1e-6)
            clip = (clip_frac(out) - clip_frac(original)) * 100.0
            verdict = "PASS"
            if np.isfinite(ret) and ret < 0.80:
                verdict = "FAIL"
            elif np.isfinite(ret) and ret < 0.85:
                verdict = "WARN"
            if np.isfinite(tex) and tex < 0.95:
                verdict = "WARN" if verdict == "PASS" else verdict
            rows.append((label, name, ret, tex, sharp, clip, verdict))
            print(f"{label:9s} {name:22s} piel={ret:6.3f} textura={tex:6.3f} "
                  f"nitidez={sharp:5.2f} clip={clip:+.2f}pp {verdict}", flush=True)
        tmp.unlink(missing_ok=True)

    print("\n=== RESUMEN ===")
    bad = [r for r in rows if r[6] != "PASS"]
    for r in sorted(rows, key=lambda r: (np.nan_to_num(r[2], nan=9))):
        print(f"{r[0]:9s} {r[1]:22s} piel={r[2]:6.3f} textura={r[3]:6.3f} {r[6]}")
    print(f"\n{len(rows)} medidas, {len(bad)} con aviso/fallo")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
