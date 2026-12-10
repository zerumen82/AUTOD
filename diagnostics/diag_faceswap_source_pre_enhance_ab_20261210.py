# -*- coding: utf-8 -*-
"""A/B measurement: source pre-enhancement variants vs identity drift.

For each real fixture face: aligned 256 crop -> variants (original, GFPGAN,
CodeFormer, denoise+unsharp) -> ArcFace embedding drift vs the original
embedding, plus a degraded copy (small/blurry bank face simulation) enhanced
the same way. No production code touched; informational decision data.
"""
import os
import sys

sys.path.insert(0, r"D:\PROJECTS\AUTOAUTO")
os.environ.setdefault("CUDA_VISIBLE_DEVICES", "")

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from insightface.app import FaceAnalysis  # noqa: E402
from insightface.utils import face_align  # noqa: E402

import roop.globals  # noqa: E402
from roop.types import FaceSet  # noqa: E402

FIXTURES = [
    r"D:\PROJECTS\uee\FACES\MARETA\P1010496.JPG",
    os.path.join(r"D:\PROJECTS\AUTOAUTO", "testdata", "test_face.webp"),
    os.path.join(r"D:\PROJECTS\AUTOAUTO", "venv", "Lib", "site-packages", "skimage", "data", "astronaut.png"),
    os.path.join(r"D:\PROJECTS\AUTOAUTO", "venv", "Lib", "site-packages", "matplotlib", "mpl-data", "sample_data", "grace_hopper.jpg"),
]


def embed(recognition, crop_bgr):
    img112 = cv2.resize(crop_bgr, (112, 112), interpolation=cv2.INTER_LINEAR)
    emb = recognition.get_feat(img112)
    emb = np.asarray(emb, dtype=np.float32).reshape(-1)
    n = np.linalg.norm(emb)
    return emb / n if n > 0 else emb


def cos(a, b):
    return float(np.dot(a, b))


def grain(crop_bgr):
    gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    hp = gray - cv2.GaussianBlur(gray, (0, 0), 1.0)
    # lowest-gradient 60% approx: use lower half by local gradient magnitude
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    grad = cv2.magnitude(gx, gy)
    thr = np.quantile(grad, 0.6)
    flat = grad <= thr
    return float(hp[flat].std()) if flat.sum() >= 64 else float(hp.std())


def denoise_sharpen(crop):
    den = cv2.fastNlMeansDenoisingColored(crop, None, 8, 8, 7, 21)
    blur = cv2.GaussianBlur(den, (0, 0), 0.8)
    return np.clip(cv2.addWeighted(den, 1.25, blur, -0.25, 0), 0, 255).astype(np.uint8)


def main():
    app = FaceAnalysis(name="buffalo_l", root=r"D:\PROJECTS\AUTOAUTO",
                       providers=["CPUExecutionProvider"])
    app.prepare(ctx_id=-1, det_size=(1024, 1024), det_thresh=0.1)
    recognition = app.models["recognition"]

    from roop.processors.Enhance_GFPGAN import Enhance_GFPGAN
    from roop.processors.Enhance_CodeFormer import Enhance_CodeFormer

    roop.globals.execution_providers = ["CPUExecutionProvider"]
    gfpgan = Enhance_GFPGAN()
    gfpgan.Initialize({"devicename": "cpu"})
    codeformer = Enhance_CodeFormer()
    codeformer.Initialize({"devicename": "cpu"})
    mock = FaceSet(faces=[])

    def run_gfpgan(crop):
        out = gfpgan.Run(mock, None, crop.copy())
        if isinstance(out, tuple):
            out = out[0]
        return cv2.resize(out, (256, 256), interpolation=cv2.INTER_AREA)

    def run_codeformer(crop):
        out = codeformer.Run(mock, None, crop.copy())
        if isinstance(out, tuple):
            out = out[0]
        return cv2.resize(out, (256, 256), interpolation=cv2.INTER_AREA)

    variants = {
        "original": lambda c: c,
        "gfpgan": run_gfpgan,
        "codeformer85": run_codeformer,
        "denoise_sharpen": denoise_sharpen,
    }

    for path in FIXTURES:
        if not os.path.exists(path):
            print(f"MISSING {path}")
            continue
        img = cv2.imread(path)
        if img is None:
            print(f"UNREADABLE {path}")
            continue
        faces = app.get(img)
        if not faces:
            print(f"NO FACE {path}")
            continue
        face = max(faces, key=lambda f: (f.bbox[2]-f.bbox[0])*(f.bbox[3]-f.bbox[1]))
        crop256 = face_align.norm_crop(img, face.kps, 256)
        emb0 = embed(recognition, crop256)
        print(f"\n== {os.path.basename(path)} emb_dim={emb0.size} grain0={grain(crop256):.2f}")
        # degraded bank face: downscale to 80px face then back up (small source)
        small = cv2.resize(crop256, (80, 80), interpolation=cv2.INTER_AREA)
        degraded = cv2.resize(small, (256, 256), interpolation=cv2.INTER_LINEAR)
        emb_deg = embed(recognition, degraded)
        print(f"  degraded(80px up) drift vs clean = {cos(emb0, emb_deg):.4f} grain={grain(degraded):.2f}")
        for name, fn in variants.items():
            try:
                enh = fn(crop256.copy())
                emb_clean = embed(recognition, enh)
                enh_deg = fn(degraded.copy())
                emb_deg_enh = embed(recognition, enh_deg)
                print(
                    f"  {name:<16} clean drift={cos(emb0, emb_clean):.4f} grain={grain(enh):.2f} | "
                    f"degraded drift={cos(emb0, emb_deg_enh):.4f} grain={grain(enh_deg):.2f}"
                )
            except Exception as exc:  # noqa: BLE001
                print(f"  {name:<16} ERROR {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    main()
