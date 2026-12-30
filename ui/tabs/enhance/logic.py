"""Lógica de la pestaña «✨ Mejorar fotos» (local, 100 % local, GPU-first).

Optimización para RTX 3060 Ti 8 GB:
- Los modelos pesados (Real-ESRGAN, GFPGAN) corren en ONNX Runtime + CUDA EP
  con io_binding y tiles (ya lo hacen los procesadores de roop).
- Singletons por modelo: no se recarga la sesión entre imágenes.
- Procesamiento secuencial (1 hilo) para no saturar la VRAM de 8 GB.
- Liberación de caché entre imágenes.
- Gate de calidad por paso: si una mejora empeora la métrica, se revierte.
"""

import json
import os
import tempfile
import re
import time
import threading
import zlib
import warnings
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image, ImageOps

try:
    from PIL import ImageCms
except ImportError:  # littlecms no disponible: se guarda el PPP igualmente
    ImageCms = None

import roop.globals
from roop.processors.Frame_Upscale import Frame_Upscale
from roop.processors.Enhance_GFPGAN import Enhance_GFPGAN

Image.MAX_IMAGE_PIXELS = None

# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------
_ENHANCE_CONFIG: Optional[Dict[str, Any]] = None
_CONFIG_LOCK = threading.Lock()

# Cancelación cooperativa: el botón «Cancelar» pone la bandera y
# process_batch deja de empezar imágenes nuevas.
_CANCEL_EVENT = threading.Event()


def request_cancel() -> None:
    _CANCEL_EVENT.set()


def clear_cancel() -> None:
    _CANCEL_EVENT.clear()


def is_cancel_requested() -> bool:
    return _CANCEL_EVENT.is_set()


def load_enhance_config() -> Dict[str, Any]:
    """Carga config/enhance/enhance.json (con caché)."""
    global _ENHANCE_CONFIG
    if _ENHANCE_CONFIG is not None:
        return _ENHANCE_CONFIG
    with _CONFIG_LOCK:
        if _ENHANCE_CONFIG is not None:
            return _ENHANCE_CONFIG
        path = Path(__file__).resolve().parents[3] / "config" / "enhance" / "enhance.json"
        try:
            with open(path, "r", encoding="utf-8") as f:
                _ENHANCE_CONFIG = json.load(f)
        except Exception as e:
            print(f"[Enhance] No se pudo cargar config: {e}")
            _ENHANCE_CONFIG = {}
    return _ENHANCE_CONFIG


def _cfg_number(section: Dict[str, Any], key: str) -> float:
    """Lee un número de config con validación (sin fallback silencioso)."""
    value = section[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"config enhance: {key} debe ser numérico")
    return float(value)


# ---------------------------------------------------------------------------
# Exportación: perfil de color y resolución desde configuración (no hardcode)
# ---------------------------------------------------------------------------
@lru_cache(maxsize=1)
def _srgb_icc_profile() -> bytes:
    """Perfil ICC sRGB creado en local (sin ficheros externos ni red)."""
    if ImageCms is None:
        return b""
    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def _export_save_kwargs(fmt: str) -> Dict[str, Any]:
    """Opciones de guardado del lote: sRGB + PPP y compresión por formato."""
    cfg = load_enhance_config()["export"]
    dpi = int(cfg["dpi"])
    kwargs: Dict[str, Any] = {"dpi": (dpi, dpi)}
    profile = str(cfg["color_profile"]).strip().casefold()
    if profile == "srgb":
        try:
            icc = _srgb_icc_profile()
        except Exception as exc:
            icc = b""
            print(f"[Enhance] No se pudo crear el perfil sRGB: {exc}", flush=True)
        if icc:
            kwargs["icc_profile"] = icc
    if fmt in ("jpg", "jpeg"):
        kwargs["quality"] = int(cfg["jpeg_quality"])
        kwargs["subsampling"] = int(cfg["jpeg_subsampling"])
    elif fmt == "png":
        kwargs["compress_level"] = int(cfg["png_compress_level"])
    return kwargs


# ---------------------------------------------------------------------------
# Utilidades de medición (las mismas que usa el Image Editor)
# ---------------------------------------------------------------------------
def _to_gray_u8(image: Image.Image) -> np.ndarray:
    g = np.array(image.convert("L"), dtype=np.uint8)
    m = max(g.shape[:2])
    if m > 1280:
        s = 1280.0 / m
        g = cv2.resize(g, (max(1, int(g.shape[1] * s)), max(1, int(g.shape[0] * s))),
                       interpolation=cv2.INTER_AREA)
    return g


def measure_sharpness_laplacian(image: Image.Image) -> float:
    """Varianza del Laplaciano (mayor = más nítido)."""
    g = _to_gray_u8(image)
    return float(cv2.Laplacian(g, cv2.CV_64F).var())


def measure_noise_laplacian(image: Image.Image) -> float:
    """Residuo mediano normalizado: los bordes aislados no dominan el ruido.

    Conserva el nombre de API. Usa la medición del acabado del Image Editor,
    con escala y suavizado configurados, en lugar de duplicar la nitidez.
    Es una estimación: una textura densa aún puede confundirse con ruido.
    """
    config = load_enhance_config().get("noise_measurement", {})
    gray = _to_gray_u8(image).astype(np.float32)
    sigma = float(config.get("blur_sigma", 1.4))
    normalization = float(config.get("normalization", 18.0))
    if sigma <= 0 or normalization <= 0:
        raise ValueError("La medición de ruido requiere sigma y normalización positivos")
    blur = cv2.GaussianBlur(gray, (0, 0), sigma)
    return float(np.clip(np.median(np.abs(gray - blur)) / normalization, 0.0, 1.0))


def _measure_flat_noise_gray(gray: np.ndarray) -> float:
    """Estimate visible noise where scene edges and texture have least influence."""
    cfg = load_enhance_config()
    noise_cfg = cfg["noise_measurement"]
    sigma = float(noise_cfg["blur_sigma"])
    normalization = float(noise_cfg["normalization"])
    flat_fraction = float(cfg["autopilot"]["noise_flat_fraction"])
    if sigma <= 0 or normalization <= 0 or not 0 < flat_fraction <= 1:
        raise ValueError("La medición de ruido plano requiere parámetros positivos")
    gray_f = gray.astype(np.float32)
    blur = cv2.GaussianBlur(gray_f, (0, 0), sigma)
    residual = np.abs(gray_f - blur)
    gx = cv2.Sobel(blur, cv2.CV_32F, 1, 0)
    gy = cv2.Sobel(blur, cv2.CV_32F, 0, 1)
    gradient = np.abs(gx) + np.abs(gy)
    flat = residual[gradient <= np.quantile(gradient, flat_fraction)]
    return float(np.clip(np.median(flat) / normalization, 0.0, 1.0))


def _get_face_analyser():
    """Analizador facial CUDA si está disponible; si no, CPU."""
    import roop.face_util as fu
    try:
        analyser = fu.get_face_analyser()
        if analyser is not None:
            return analyser
    except Exception:
        pass
    return fu.get_face_analyser_cpu()


def detect_faces_count(image: Image.Image) -> int:
    """Cuenta caras con InsightFace (CUDA si está disponible)."""
    return detect_faces_metrics(image)["count"]


def _detect_faces_mapped(analyser, bgr):
    """Detect faces and return copies with bbox in ORIGINAL image coords.

    v5.1511: small photos and frame-filling faces come back empty from the
    raw detector (measured on test_face 336x489: raw/2x/1024/CLAHE = 0 faces;
    with a grey pad it detects at score 0.26). Detection runs on a 2x copy
    for small sides and retries once with padding only when the first pass
    finds nothing. Only bbox is remapped — current consumers (metrics and
    recover_faces) use bbox/det_score, not kps.
    """
    import types as _types

    scale = 2.0 if max(bgr.shape[:2]) < 640 else 1.0
    det_img = (cv2.resize(bgr, None, fx=scale, fy=scale,
                          interpolation=cv2.INTER_LINEAR)
               if scale != 1.0 else bgr)
    faces = analyser.get(det_img) or []
    pad = 0
    if not faces:
        pad = max(16, int(0.15 * max(bgr.shape[:2])))
        padded = cv2.copyMakeBorder(
            det_img, pad, pad, pad, pad,
            cv2.BORDER_CONSTANT, value=(128, 128, 128),
        )
        faces = analyser.get(padded) or []
        if not faces:
            pad = 0
    if scale == 1.0 and pad == 0:
        return faces
    mapped = []
    for face in faces:
        # copy.copy() fails on InsightFace Face objects (broken reducer,
        # measured TypeError); consumers here only read bbox/det_score.
        clone = _types.SimpleNamespace(**vars(face))
        bbox = getattr(face, "bbox", None)
        if bbox is not None and len(bbox) >= 4:
            clone.bbox = np.asarray(
                [(float(value) - pad) / scale for value in bbox[:4]],
                dtype=np.float32,
            )
        mapped.append(clone)
    return mapped


def detect_faces_metrics(image: Image.Image) -> dict:
    """Cuenta caras y mide la cobertura aproximada de la cara principal."""
    try:
        analyser = _get_face_analyser()
        if analyser is None:
            return {"count": 0, "largest_ratio": 0.0,
                    "face_brightness": None, "face_noise": None}
        bgr = cv2.cvtColor(np.array(image.convert("RGB")), cv2.COLOR_RGB2BGR)
        faces = _detect_faces_mapped(analyser, bgr)
        if not faces:
            return {"count": 0, "largest_ratio": 0.0,
                    "face_brightness": None, "face_noise": None}
        h, w = bgr.shape[:2]
        largest_ratio = 0.0
        cfg = load_enhance_config()["autopilot"]
        face_confidence = float(cfg["face_confidence"])
        min_area_ratio = float(cfg["face_brightness_min_area_ratio"])
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        face_measurements = []
        for face in faces:
            bbox = getattr(face, "bbox", None)
            if bbox is None or len(bbox) < 4:
                continue
            x1, y1, x2, y2 = [float(value) for value in bbox[:4]]
            fw = max(0.0, x2 - x1)
            fh = max(0.0, y2 - y1)
            area_ratio = (fw * fh) / max(1.0, float(w * h))
            largest_ratio = max(largest_ratio, area_ratio)
            confidence = float(getattr(face, "det_score", 0.0) or 0.0)
            if confidence < face_confidence or area_ratio < min_area_ratio:
                continue
            ix1, iy1 = max(0, int(x1)), max(0, int(y1))
            ix2, iy2 = min(w, int(x2)), min(h, int(y2))
            if ix2 <= ix1 or iy2 <= iy1:
                continue
            roi = gray[iy1:iy2, ix1:ix2]
            face_measurements.append((float(roi.mean() / 255.0),
                                      _measure_flat_noise_gray(roi), confidence * roi.size))
        face_brightness = face_noise = None
        if face_measurements:
            total_weight = sum(weight for _, _, weight in face_measurements)
            face_brightness = sum(value * weight for value, _, weight in face_measurements) / total_weight
            face_noise = sum(value * weight for _, value, weight in face_measurements) / total_weight
        return {"count": len(faces), "largest_ratio": largest_ratio,
                "face_brightness": face_brightness, "face_noise": face_noise}
    except Exception:
        return {"count": 0, "largest_ratio": 0.0,
                "face_brightness": None, "face_noise": None}


# ---------------------------------------------------------------------------
# Mejoras clásicas (OpenCV vectorizado)
# ---------------------------------------------------------------------------
def apply_denoise_cv2(image: Image.Image, strength: float) -> Image.Image:
    """Denoise que conserva el poro y el detalle fino. strength 0-100.

    v5.1437 — un bilateral único a fuerza alta (d=14, sigma=36) borraba el
    poro y el pelo fino y, con el sharpen posterior, dejaba piel de cera
    («muy muñeco»). Ahora se separa croma de luminancia: el croma se suaviza
    (manchas de color) y en la luminancia se devuelve una fracción del detalle
    que el filtro se llevó, así la textura de la piel sobrevive.
    """
    if strength <= 0:
        return image
    s = float(np.clip(strength, 0, 100)) / 100.0
    img = np.array(image.convert("RGB"))
    lab = cv2.cvtColor(img, cv2.COLOR_RGB2LAB)
    luma, a, b = cv2.split(lab)
    lf = luma.astype(np.float32)

    # Croma: aquí sí conviene un suavizado fuerte (ruido de color, blotches).
    d_c = 5 + int(round(9 * s))
    sigma_c = 12 + 38 * s
    space_c = 8 + 18 * s
    a = cv2.bilateralFilter(a, d_c, sigma_c, space_c)
    b = cv2.bilateralFilter(b, d_c, sigma_c, space_c)

    # Luminancia: filtro moderado + reinyección de textura.
    # v5.1627: a fuerza alta se conserva más microtextura (medido: denoise 60
    # dejaba la piel en 0,83 de su textura original = cera). Los porcentajes
    # viven en config (`denoise.detail_keep_start/end`).
    _dn_cfg = load_enhance_config()["denoise"]
    _keep_start = _cfg_number(_dn_cfg, "detail_keep_start")
    _keep_end = _cfg_number(_dn_cfg, "detail_keep_end")
    d_l = 5 + int(round(5 * s))
    sigma_l = 8 + 22 * s
    space_l = 6 + 10 * s
    l_dn = cv2.bilateralFilter(lf, d_l, sigma_l, space_l)
    keep = _keep_start + (_keep_end - _keep_start) * s
    l_out = np.clip(l_dn + keep * (lf - l_dn), 0, 255).astype(np.uint8)

    out = cv2.cvtColor(cv2.merge([l_out, a, b]), cv2.COLOR_LAB2RGB)
    return Image.fromarray(out)


def apply_sharpen_cv2(image: Image.Image, strength: float) -> Image.Image:
    """Unsharp mask con umbral y recorte de halo. strength 0-100.

    v5.1437 — el unsharp clásico (amount hasta 1.5) amplificaba el ruido de la
    piel lisa y dejaba bordes duros con halo, que es la mitad del aspecto de
    muñeco. Ahora se descarta el microdetalle por debajo de un umbral (piel,
    cielo) y se recorta el exceso del halo antes de sumar.
    """
    if strength <= 0:
        return image
    s = float(np.clip(strength, 0, 100)) / 100.0
    img = np.array(image.convert("RGB"), dtype=np.float32) / 255.0
    sigma = 0.8 + 1.2 * s
    blur = cv2.GaussianBlur(img, (0, 0), sigma)
    detail = img - blur
    threshold = 0.004 + 0.012 * s
    detail = np.sign(detail) * np.maximum(np.abs(detail) - threshold, 0.0)
    limit = 0.05 + 0.05 * s
    detail = np.clip(detail, -limit, limit)
    amount = 0.25 + 0.85 * s
    sharpened = np.clip(img + amount * detail, 0, 1)
    return Image.fromarray((sharpened * 255).astype(np.uint8))


def apply_lighting_color_cv2(
    image: Image.Image,
    exposure: float,
    shadow: float,
    highlight: float,
    temperature: float,
) -> Image.Image:
    """Exposición, sombras, luces y temperatura (LAB)."""
    img = np.array(image.convert("RGB"), dtype=np.float32) / 255.0
    if exposure != 1.0:
        img = img * exposure
    if shadow != 1.0 or highlight != 1.0:
        # v5.1627: la curva de luz se aplica a la base de baja frecuencia y el
        # detalle fino se reinyecta. Medido: la curva comprimía la microtextura
        # de la piel (HDR 0,81; Nocturna 0,82; Vintage 0,80) y es la mitad del
        # aspecto «muñeco». Sigma en config (`lighting.detail_sigma_frac`).
        _lt_cfg = load_enhance_config()["lighting"]
        _sigma = max(
            _cfg_number(_lt_cfg, "detail_sigma_min"),
            _cfg_number(_lt_cfg, "detail_sigma_frac") * min(img.shape[:2]),
        )
        base = cv2.GaussianBlur(img, (0, 0), _sigma)
        detail = img - base
        if shadow != 1.0:
            mask = np.clip((0.5 - base) / 0.5, 0.0, 1.0)
            base = base * (1.0 + (shadow - 1.0) * mask)
        if highlight != 1.0:
            mask = np.clip((base - 0.5) / 0.5, 0.0, 1.0)
            base = base * (1.0 + (highlight - 1.0) * mask)
        img = base + detail
    if temperature != 50:
        lab = cv2.cvtColor(np.clip(img, 0, 1), cv2.COLOR_RGB2LAB)
        temp_factor = (temperature - 50) / 50.0
        lab[:, :, 1] = lab[:, :, 1] - temp_factor * 20
        lab[:, :, 2] = lab[:, :, 2] + temp_factor * 15
        img = cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)
    img = np.clip(img, 0, 1)
    return Image.fromarray((img * 255).astype(np.uint8))


def apply_grain_cv2(
    image: Image.Image,
    strength: float,
    grain_size: float,
    grain_type: str = "gaussian",
    seed: Optional[int] = None,
) -> Image.Image:
    """Añade grano fotográfico (determinista si se pasa `seed`)."""
    if strength <= 0:
        return image
    rng = np.random.default_rng(seed)
    img = np.array(image.convert("RGB"), dtype=np.float32) / 255.0
    h, w = img.shape[:2]
    if grain_type == "grey":
        g = rng.normal(0, strength / 100.0 * 0.04, (h, w))
        grain = np.stack([g, g, g], axis=2)
    elif grain_type == "silver_rich":
        grain = rng.normal(0, strength / 100.0 * 0.06, (h, w, 3))
        grain[:, :, 0] *= 1.1
        grain[:, :, 2] *= 0.9
    else:
        grain = rng.normal(0, strength / 100.0 * 0.05, (h, w, 3))
    if grain_size > 1.0:
        gh, gw = max(1, int(h / grain_size)), max(1, int(w / grain_size))
        small_grain = cv2.resize(grain, (gw, gh), interpolation=cv2.INTER_LINEAR)
        grain = cv2.resize(small_grain, (w, h), interpolation=cv2.INTER_LINEAR)
    # v5.1437 — el grano pesa más en medios tonos: en luces y sombras apenas
    # se nota, como en una foto real, en vez de ensuciar toda la imagen.
    luma = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    weight = 1.0 - 0.55 * np.abs(luma - 0.5) * 2.0
    if grain.ndim == 3:
        weight = weight[..., None]
    out = np.clip(img + grain * weight, 0, 1)
    return Image.fromarray((out * 255).astype(np.uint8))


def suppress_vertical_stripes_cv2(luma: np.ndarray, repair: Dict[str, Any]) -> np.ndarray:
    """Resta un campo local de franjas verticales medido solo en zonas lisas.

    Un único perfil de columna modela franjas constantes en toda la altura; en
    estas fotos la amplitud y la fase cambian con la escena, así que restarlo
    dejaba líneas visibles. Aquí el sesgo de cada columna se estima en ventanas
    verticales cortas sobre los píxeles lisos y se desvanece donde no hay
    soporte suficiente (pelo, ropa, bordes), de modo que la textura no recibe
    corrección inventada.
    """
    base = luma.astype(np.float32)
    height = base.shape[0]
    window = max(3, min(int(repair["stripe_field_window"]), height))
    residual = base - cv2.GaussianBlur(base, (0, 1), float(repair["stripe_blur_sigma"]), 0)
    gradient = np.abs(cv2.Sobel(base, cv2.CV_32F, 1, 0, ksize=3) / 8.0)
    # El umbral es más permisivo que el del detector: el borde de una franja
    # suave (~12 niveles) debe entrar en la medición, pero un borde real de la
    # escena, mucho más contrastado, queda fuera.
    strong_edges = (gradient >= float(repair["stripe_scene_edge_gradient_min"])).astype(np.uint8)
    radius = int(repair["stripe_edge_guard_radius"])
    edge_guard = cv2.dilate(strong_edges, np.ones((1, 2 * radius + 1), dtype=np.uint8)) > 0
    flat = ((gradient < float(repair["stripe_field_gradient_max"])) & ~edge_guard).astype(np.float32)
    support = cv2.boxFilter(flat, -1, (1, window))
    field = cv2.boxFilter(residual * flat, -1, (1, window)) / np.maximum(support, 1.0 / window)
    gate = np.clip(support / float(repair["stripe_field_flat_share_min"]), 0.0, 1.0)
    limit = float(repair["stripe_correction_limit"])
    corrected = base - np.clip(field * gate, -limit, limit)
    return np.clip(corrected, 0, 255).astype(np.uint8)


def apply_deband_cv2(image: Image.Image, strength: float, seed: Optional[int] = None) -> Image.Image:
    """Suaviza bandas de cuantización en LAB y añade dither fino.

    strength 0-100. No reemplaza un denoise fuerte: elimina la posterización
    de degradados (cielos, sombras) sin destruir el detalle.
    """
    if strength <= 0:
        return image
    rng = np.random.default_rng(seed)
    img = np.array(image.convert("RGB"))
    lab = cv2.cvtColor(img, cv2.COLOR_RGB2LAB)
    luma, a, b = cv2.split(lab)
    repair = load_enhance_config()["extreme_repair"]
    if strength >= float(repair["activation_deband_strength"]):
        metrics, _ = measure_extreme_artifacts(image)
        if metrics["stripes"] >= float(load_enhance_config()["preset_recommendation"]["extreme_stripes_min"]):
            # v5.1584 — segunda pasada medida: la métrica de compuerta
            # cae a ~0 tras la primera corrección pero el sesgo por
            # columna residual persiste (foto real 2026-12-15: p75
            # 5,29→6,07 niveles tras la 1ª, →3,53 tras la 2ª, con cambio
            # medio de 0,74 niveles). Se repite solo si el sesgo p75
            # sigue ≥ stripe_min_amplitude y baja entre pasadas, con el
            # tope de config (anti sobre-sustracción).
            _max_passes = int(repair["stripe_max_correction_passes"])
            _prev_bias = None
            for _pass in range(max(1, _max_passes)):
                luma = suppress_vertical_stripes_cv2(luma, repair)
                if _pass + 1 >= _max_passes:
                    break
                _preview = Image.fromarray(cv2.cvtColor(
                    cv2.merge([luma, a, b]), cv2.COLOR_LAB2RGB))
                _, _bias = measure_extreme_artifacts(_preview)
                if _bias.size == 0:
                    break
                _residual = float(np.percentile(np.abs(_bias), 75))
                if _residual < float(repair["stripe_min_amplitude"]):
                    break
                if _prev_bias is not None and _residual >= _prev_bias:
                    break
                _prev_bias = _residual
        if metrics["posterization"] >= float(load_enhance_config()["preset_recommendation"]["extreme_posterization_min"]):
            base = luma.astype(np.float32)
            diameter = int(repair["luma_filter_diameter"])
            softened = cv2.bilateralFilter(luma, diameter, float(repair["luma_bilateral_sigma"]), diameter).astype(np.float32)
            detail = np.abs(base - cv2.GaussianBlur(base, (0, 0), float(repair["detail_blur_sigma"])))
            protection = np.clip(1.0 - detail / float(repair["flat_detail_max"]), 0.0, 1.0)
            blend = float(repair["luma_blend"]) * protection
            luma = np.clip(base * (1.0 - blend) + softened * blend, 0, 255).astype(np.uint8)
    d = 3 + int(strength / 100 * 9)
    sigma_color = 8 + int(strength / 100 * 30)
    sigma_space = 8 + int(strength / 100 * 30)
    a = cv2.bilateralFilter(a, d, sigma_color, sigma_space)
    b = cv2.bilateralFilter(b, d, sigma_color, sigma_space)
    noise = rng.normal(0.0, strength / 100 * 1.5, luma.shape).astype(np.float32)
    luma = np.clip(luma.astype(np.float32) + noise, 0, 255).astype(np.uint8)
    out = cv2.cvtColor(cv2.merge([luma, a, b]), cv2.COLOR_LAB2RGB)
    return Image.fromarray(out)


def measure_extreme_artifacts(image: Image.Image, max_side: Optional[int] = None) -> Tuple[Dict[str, float], np.ndarray]:
    """Measure flat-area tonal steps and coherent column bias at bounded resolution."""
    cfg = load_enhance_config()["extreme_repair"]
    sample = image.convert("RGB")
    max_side = int(max_side or cfg["analysis_max_side"])
    if max(sample.size) > max_side:
        sample.thumbnail((max_side, max_side), Image.Resampling.BOX)
    luma = cv2.cvtColor(np.asarray(sample), cv2.COLOR_RGB2LAB)[:, :, 0].astype(np.float32)
    if min(luma.shape) < int(cfg["stripe_band_count"]):
        return {"posterization": 0.0, "stripes": 0.0}, np.zeros(luma.shape[1], dtype=np.float32)
    gx = np.abs(np.diff(luma, axis=1))
    gy = np.abs(np.diff(luma, axis=0))
    smooth_limit = float(cfg["smooth_gradient_max"])
    fine = np.concatenate((gx.ravel(), gy.ravel()))
    if fine.size:
        zero_tol = float(cfg["posterization_zero_tolerance"])
        zero = float(np.mean(fine < zero_tol))
        small = float(np.mean((fine >= zero_tol) & (fine < float(cfg["posterization_step_min"]))))
        steps = float(np.mean((fine >= float(cfg["posterization_step_min"])) & (fine <= float(cfg["posterization_step_max"]))))
        posterization = zero * steps / max(steps + small, 1e-6) * float(cfg["posterization_zero_weight"])
    else:
        posterization = 0.0
    # A true stripe leaves a similar horizontal residual in several separated
    # rows; doors, people and edges are inconsistent or outside smooth areas.
    low = cv2.GaussianBlur(luma, (0, 1), float(cfg["stripe_blur_sigma"]), 0)
    residual = luma - low
    gradient = cv2.Sobel(luma, cv2.CV_32F, 1, 0, ksize=3) / 8.0
    flat = np.abs(gradient) < smooth_limit
    bands = np.array_split(np.arange(luma.shape[0]), int(cfg["stripe_band_count"]))
    profiles = []
    for rows in bands:
        masked = np.where(flat[rows], residual[rows], np.nan)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            profile = np.nanmedian(masked, axis=0)
        profile = np.where(np.mean(flat[rows], axis=0) >= float(cfg["stripe_flat_coverage_min"]), profile, 0.0)
        profiles.append(np.nan_to_num(profile, nan=0.0))
    profiles = np.stack(profiles)
    bias = np.median(profiles, axis=0)
    consistent = np.mean(np.sign(profiles) == np.sign(bias)[None, :], axis=0)
    valid = (consistent >= float(cfg["stripe_min_consistency"])) & (np.abs(bias) >= float(cfg["stripe_min_amplitude"]))
    amplitude = float(np.percentile(np.abs(bias[valid]), 75)) if np.any(valid) else 0.0
    signed = np.where(valid, np.sign(bias), 0)
    signed = signed[signed != 0]
    transitions = float(np.mean(signed[1:] != signed[:-1])) if signed.size > 1 else 0.0
    transition_rate = transitions * signed.size / max(luma.shape[1], 1)
    stripes = (
        min(1.0, amplitude / max(float(cfg["stripe_max_correction"]), 1e-6))
        * min(1.0, np.mean(valid) / float(cfg["stripe_min_valid_share"]))
        * min(1.0, transition_rate / float(cfg["stripe_min_transition_rate"]))
    ) if amplitude <= float(cfg["stripe_max_amplitude"]) else 0.0
    if np.any(valid):
        indices = np.flatnonzero(valid)
        bias = np.interp(np.arange(bias.size), indices, bias[indices]).astype(np.float32)
    return {"posterization": float(np.clip(posterization, 0, 1)), "stripes": float(stripes)}, bias


def apply_vibrance_cv2(image: Image.Image, vibrance: float) -> Image.Image:
    """Ajusta la saturación; el extremo 0 es blanco y negro real."""
    if vibrance <= 0:
        return ImageOps.grayscale(image).convert("RGB")
    if abs(vibrance - 100.0) < 1e-6:
        return image
    img = np.array(image.convert("RGB"), dtype=np.float32) / 255.0
    hsv = cv2.cvtColor(img, cv2.COLOR_RGB2HSV)
    h = hsv[:, :, 0]
    s = hsv[:, :, 1]
    # OpenCV usa H en 0-180: la piel cae en ~0-30 y ~165-180, no en 330.
    skin = ((h <= 30.0) | (h >= 165.0)).astype(np.float32)
    factor = 1.0 + (vibrance - 100.0) / 100.0 * (1.0 - s)
    factor = 1.0 + (factor - 1.0) * (1.0 - 0.6 * skin)
    hsv[:, :, 1] = np.clip(s * factor, 0.0, 1.0)
    out = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)
    return Image.fromarray((np.clip(out, 0.0, 1.0) * 255.0).astype(np.uint8))


# ---------------------------------------------------------------------------
# Procesadores ONNX (singletons, CUDA EP)
# ---------------------------------------------------------------------------
_UPSCALE_PROCESSORS: Dict[str, Frame_Upscale] = {}
_FACE_PROCESSORS: Dict[str, Any] = {}
_PROCESSORS_LOCK = threading.Lock()

_UPSCALE_SUBTYPES = {"esrganx2": 2, "esrganx4": 4, "lsdirx4": 4}

_FACE_MODEL_ALIASES = {
    "gfpgan": "GFPGAN",
    "codeformer": "CodeFormer",
    "restoreformer": "RestoreFormer++",
    "restoreformer++": "RestoreFormer++",
    "restoreformerpp": "RestoreFormer++",
    "gpen": "GPEN",
}


def _normalize_face_model(name: str) -> str:
    key = str(name or "GFPGAN").strip().lower()
    return _FACE_MODEL_ALIASES.get(key, "GFPGAN")


def _ensure_execution_providers() -> None:
    if not getattr(roop.globals, "execution_providers", None):
        import onnxruntime
        if "CUDAExecutionProvider" in onnxruntime.get_available_providers():
            roop.globals.execution_providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
        else:
            roop.globals.execution_providers = ["CPUExecutionProvider"]


def _cuda_available() -> bool:
    return "CUDAExecutionProvider" in getattr(roop.globals, "execution_providers", [])


def get_upscale_processor(subtype: str = "esrganx4") -> Frame_Upscale:
    """Devuelve (y cachea) un Frame_Upscale para el subtype pedido."""
    global _UPSCALE_PROCESSORS
    if subtype not in _UPSCALE_SUBTYPES:
        subtype = "esrganx4"
    with _PROCESSORS_LOCK:
        proc = _UPSCALE_PROCESSORS.get(subtype)
        if proc is None:
            _ensure_execution_providers()
            dev = "cuda" if _cuda_available() else "cpu"
            proc = Frame_Upscale()
            proc.Initialize({"devicename": dev, "subtype": subtype})
            _UPSCALE_PROCESSORS[subtype] = proc
            print(f"[Enhance] Frame_Upscale listo ({subtype}, {dev})", flush=True)
    return proc


def get_face_processor(name: str = "GFPGAN"):
    """Devuelve un procesador de caras (GFPGAN/CodeFormer/RestoreFormer++/GPEN).

    Solo hay uno activo: al cambiar de modelo se libera el anterior para no
    acumular VRAM en una RTX 3060 Ti de 8 GB.
    """
    model = _normalize_face_model(name)
    with _PROCESSORS_LOCK:
        active = _FACE_PROCESSORS.get("active")
        if active and active[0] == model:
            return active[1]
        if active:
            try:
                active[1].Release()
            except Exception:
                pass
            _FACE_PROCESSORS.pop("active", None)
        _ensure_execution_providers()
        dev = "cuda" if _cuda_available() else "cpu"
        if model == "GFPGAN":
            proc = Enhance_GFPGAN()
        elif model == "CodeFormer":
            from roop.processors.Enhance_CodeFormer import Enhance_CodeFormer
            proc = Enhance_CodeFormer()
        elif model == "RestoreFormer++":
            from roop.processors.Enhance_RestoreFormerPPlus import Enhance_RestoreFormerPPlus
            proc = Enhance_RestoreFormerPPlus()
        else:
            from roop.processors.Enhance_GPEN import Enhance_GPEN
            proc = Enhance_GPEN()
        proc.Initialize({"devicename": dev})
        _FACE_PROCESSORS["active"] = (model, proc)
        print(f"[Enhance] Motor de caras listo ({model}, {dev})", flush=True)
        return proc


def get_gfpgan_processor():
    """Compatibilidad: devuelve el motor GFPGAN."""
    return get_face_processor("GFPGAN")


def apply_upscale_onnx(image: Image.Image, factor: int, progress_cb=None, resample_mix: float = 0.25) -> Image.Image:
    """Upscale con Real-ESRGAN por tiles (CUDA); informa el fallo del modelo.

    v5.1438 — Real-ESRGAN sintetiza detalle pero se come el grano real de la
    foto: medido a 2x nativo, la barba y el poro desaparecen y la piel queda
    con brillo de plástico. Se conserva una fracción (``resample_mix``) del
    escalado Lanczos del original, que sí trae esa textura, manteniendo los
    bordes del modelo. Sin mezcla (0.0) se comporta como antes.
    """
    if factor == 6:
        out = apply_upscale_onnx(image, 4, resample_mix=resample_mix)
        return out.resize((out.width * 3 // 2, out.height * 3 // 2), Image.LANCZOS)
    subtype = "esrganx2" if factor == 2 else "esrganx4"
    try:
        proc = get_upscale_processor(subtype)
        if progress_cb:
            progress_cb({"phase": "upscale", "progress": 0.5, "detail": f"{factor}x"})
        bgr = cv2.cvtColor(np.array(image.convert("RGB")), cv2.COLOR_RGB2BGR)
        out_bgr = proc.Run(bgr)
        out_rgb = cv2.cvtColor(out_bgr, cv2.COLOR_BGR2RGB)
        if resample_mix > 0:
            # OJO: bgr está en BGR y out_rgb en RGB; mezclar sin convertir
            # intercambia rojo y azul (la piel sale azul).
            plain = cv2.resize(bgr, (out_rgb.shape[1], out_rgb.shape[0]), interpolation=cv2.INTER_LANCZOS4)
            plain = cv2.cvtColor(plain, cv2.COLOR_BGR2RGB)
            plain_f = plain.astype(np.float32)
            mixed = out_rgb.astype(np.float32) * (1.0 - resample_mix) + plain_f * resample_mix
            # El modelo también aclara y desplaza el color (medido: +1.5 pp de
            # blancos). Se le devuelve la luz/color a gran escala del escalado
            # limpio y se queda con su detalle: sin tinte ni velo.
            tone_sigma = float(np.clip(0.004 * max(out_rgb.shape[:2]), 3.0, 12.0))
            mixed = mixed + cv2.GaussianBlur(plain_f, (0, 0), tone_sigma) - cv2.GaussianBlur(mixed, (0, 0), tone_sigma)
            out_rgb = np.clip(mixed, 0, 255).astype(np.uint8)
        result = Image.fromarray(out_rgb)
        expected = (image.width * factor, image.height * factor)
        if result.size != expected:
            raise RuntimeError(f"Real-ESRGAN devolvió {result.size}; se esperaba {expected}")
        return result
    except Exception as e:
        raise RuntimeError(f"Real-ESRGAN {factor}x falló: {e}") from e


def apply_recover_faces_onnx(
    image: Image.Image,
    blend: float,
    model_name: str = "GFPGAN",
    progress_cb=None,
    cancel_check=None,
    tone_match: bool = True,
    status: Optional[Dict[str, int]] = None,
) -> Image.Image:
    """Recupera caras con el motor elegido (GFPGAN/CodeFormer/RestoreFormer++/GPEN).

    v5.1438 — con ``tone_match`` se conserva la luz y el color del original
    dentro de la cara y solo se toma del modelo la estructura: el modelo ya no
    puede imponer su propio brillo (en caras con otra iluminación aclara la
    piel y los dientes, que es la otra mitad del aspecto «muñeco»). En la
    muestra del probe no había blanqueo medible; esto lo previene.
    """
    try:
        analyser = _get_face_analyser()
        if analyser is None:
            raise RuntimeError("analizador facial no disponible")
        bgr = cv2.cvtColor(np.array(image.convert("RGB")), cv2.COLOR_RGB2BGR)
        # v5.1511: misma detección mapeada que las métricas; sin esto, las
        # caras que llenan el encuadre se contaban pero GFPGAN las omitía.
        faces = _detect_faces_mapped(analyser, bgr)
        if status is not None:
            status.update(detected=len(faces), applied=0)
        if not faces:
            return image
        proc = get_face_processor(model_name)
        out_bgr = bgr.copy()
        total_faces = len(faces)
        for fi, face in enumerate(faces):
            if cancel_check and cancel_check():
                raise RuntimeError("recuperación facial cancelada")
            if progress_cb:
                progress_cb({"phase": "recover_faces", "progress": 0.3 + 0.1 * (fi / max(1, total_faces)),
                            "detail": f"{model_name} cara {fi + 1}/{total_faces}"})
            x1, y1, x2, y2 = [int(v) for v in face.bbox]
            margin = int(max(x2 - x1, y2 - y1) * 0.3)
            x1, y1 = max(0, x1 - margin), max(0, y1 - margin)
            x2, y2 = min(bgr.shape[1], x2 + margin), min(bgr.shape[0], y2 + margin)
            crop = out_bgr[y1:y2, x1:x2]
            if crop.size == 0:
                continue
            enhanced, _sf = proc.Run(None, None, crop)
            if enhanced.shape[:2] != crop.shape[:2]:
                enhanced = cv2.resize(enhanced, (crop.shape[1], crop.shape[0]),
                                      interpolation=cv2.INTER_LANCZOS4)
            det = float(getattr(face, "det_score", 0.9) or 0.9)
            blend_factor = float(np.clip(det * 0.35 * blend, 0.08, 0.50))
            mask = _create_face_mask(crop, blend_factor)
            if mask is None:
                continue
            m3 = mask[..., None]
            roi = out_bgr[y1:y2, x1:x2].astype(np.float32)
            blended = roi * (1.0 - m3) + enhanced.astype(np.float32) * m3
            # v5.1437 — el modelo repinta la piel lisa (aspecto de muñeco). Se
            # devuelve el poro/microdetalle del original dentro de la máscara.
            texture = roi - cv2.GaussianBlur(roi, (0, 0), 1.0)
            blended = blended + texture * m3 * 0.6
            if tone_match:
                # Intercambio de frecuencias: el modelo aporta detalle, el
                # original aporta la luz y el color a gran escala.
                tone_sigma = max(4.0, 0.04 * min(crop.shape[:2]))
                low_blend = cv2.GaussianBlur(blended, (0, 0), tone_sigma)
                low_roi = cv2.GaussianBlur(roi, (0, 0), tone_sigma)
                blended = blended - low_blend + low_roi
            out_bgr[y1:y2, x1:x2] = np.clip(blended, 0, 255).astype(np.uint8)
            if status is not None:
                status["applied"] += 1
        out_rgb = cv2.cvtColor(out_bgr, cv2.COLOR_BGR2RGB)
        return Image.fromarray(out_rgb)
    except Exception as e:
        raise RuntimeError(f"Recuperación facial {model_name} falló: {e}") from e


def _create_face_mask(crop_bgr: np.ndarray, blend: float) -> Optional[np.ndarray]:
    """Máscara facial: MediaPipe si está disponible, si no elipse suave."""
    try:
        from roop.img_editor.top_tier_finish import _face_mesh_mask
        mask = _face_mesh_mask(crop_bgr, blend)
        if mask is not None:
            return mask
    except Exception:
        pass
    fh, fw = crop_bgr.shape[:2]
    mask = np.zeros((fh, fw), dtype=np.float32)
    cv2.ellipse(mask, (fw // 2, fh // 2),
                (max(8, int(fw * 0.46)), max(8, int(fh * 0.52))), 0, 0, 360, 1.0, -1)
    mask = cv2.GaussianBlur(mask, (0, 0), max(6.0, min(fh, fw) * 0.08))
    return mask * blend


# ---------------------------------------------------------------------------
# Gate de calidad. Normas en config `quality_gate` (v5.1585; antes
# literales y conjuntos de pasos escritos en este módulo).
# ---------------------------------------------------------------------------
def quality_gate_check(before: Image.Image, after: Image.Image, name: str) -> Tuple[Image.Image, str]:
    """Gate de calidad por paso. Revierte solo daño real, no mejoras legítimas.

    - Recorte de tonos: se revierte si empeora más que el límite del paso
      en config (lighting_color sube contraste a propósito).
    - Nitidez: solo en los pasos de config; se revierte si cae más que
      la razón configurada. La comparación es a la misma escala.
    - Ruido: en los pasos de config, se revierte si el ruido aumenta más
      que la razón configurada.
    - upscale / grain: solo guardia de recorte (cambian escala / añaden ruido
      por diseño, respectivamente).
    """
    gate_cfg = load_enhance_config()["quality_gate"]

    def clip(img):
        g = _to_gray_u8(img)
        return float((g <= _cfg_number(gate_cfg, "clip_black_max")).mean()
                     + (g >= _cfg_number(gate_cfg, "clip_white_min")).mean())

    if after.size != before.size:
        after_cmp = after.resize(before.size, Image.LANCZOS)
    else:
        after_cmp = after

    c_before, c_after = clip(before), clip(after_cmp)
    # v5.1438 — el upscale no puede caer por el recorte del propio modelo: en
    # fotos con fondo claro (cielo, pared blanca) ESRGAN sube ~1.5 pp de
    # blancos y el paso se revertía EN SILENCIO, así que «up2x» no escalaba.
    clip_limits = gate_cfg["clip_limits"]
    clip_limit = _cfg_number(
        clip_limits, name if name in clip_limits else "default")
    if c_after - c_before > clip_limit:
        return before, f"{name} revertido (recorte de tonos +{c_after - c_before:.1%})"

    if name in set(gate_cfg["sharp_guard_steps"]):
        s_before, s_after = measure_sharpness_laplacian(before), measure_sharpness_laplacian(after_cmp)
        if (s_before > _cfg_number(gate_cfg, "sharpness_min_before")
                and (1.0 - s_after / s_before)
                > _cfg_number(gate_cfg, "sharpness_max_loss_ratio")):
            return before, f"{name} revertido (nitidez -{1.0 - s_after / s_before:.0%})"

    if name in set(gate_cfg["noise_guard_steps"]):
        n_before, n_after = measure_noise_laplacian(before), measure_noise_laplacian(after_cmp)
        if (n_before > _cfg_number(gate_cfg, "noise_min_before")
                and (n_after / n_before - 1.0)
                > _cfg_number(gate_cfg, "noise_max_gain_ratio")):
            return before, f"{name} revertido (ruido +{n_after / n_before - 1.0:.0%})"

    return after, ""


# ---------------------------------------------------------------------------
# Autopilot: mide y propone la pila (como IA local)
# ---------------------------------------------------------------------------
def autopilot_propose(image: Image.Image) -> Dict[str, Any]:
    """Mide la foto y devuelve los ajustes propuestos + explicación."""
    gray = _to_gray_u8(image)
    global_noise = _measure_flat_noise_gray(gray)
    sharp = measure_sharpness_laplacian(image)
    face_metrics = detect_faces_metrics(image)
    face_noise = face_metrics.get("face_noise")
    noise = max(global_noise, float(face_noise)) if face_noise is not None else global_noise
    faces = int(face_metrics["count"])
    face_ratio = float(face_metrics["largest_ratio"])
    w, h = image.size
    global_brightness = float(gray.mean() / 255.0)

    # v5.1585 — todas las normas viven en config `autopilot` (mismos
    # valores medidos; antes literales en esta función). Clave ausente
    # o inválida = error visible, sin fallback silencioso.
    cfg = load_enhance_config()["autopilot"]
    noise_th = _cfg_number(cfg, "noise_threshold")
    sharp_th = _cfg_number(cfg, "sharpness_threshold")
    min_size = int(_cfg_number(cfg, "min_image_size"))
    recommended_grain = _cfg_number(cfg, "recommended_grain_strength")
    face_brightness = face_metrics.get("face_brightness")
    face_weight = _cfg_number(cfg, "face_brightness_weight")
    if not 0.0 <= face_weight <= 1.0:
        raise ValueError("El peso de iluminación facial debe estar entre 0 y 1")
    # v5.1585 — todas las normas se leen y validan al inicio: una clave
    # ausente falla siempre, no solo cuando la rama tomada la necesita.
    denoise_high = _cfg_number(cfg, "denoise_high")
    denoise_low = _cfg_number(cfg, "denoise_low")
    sharpen_high = _cfg_number(cfg, "sharpen_high")
    sharpen_low = _cfg_number(cfg, "sharpen_low")
    recover_no_faces = _cfg_number(cfg, "recover_no_faces")
    recover_tiers = cfg["recover_tiers"]
    if not isinstance(recover_tiers, list) or not recover_tiers:
        raise ValueError("autopilot.recover_tiers debe ser una lista no vacía")
    for _tier in recover_tiers:
        _cfg_number(_tier, "min_face_ratio")
        _cfg_number(_tier, "strength")
    dark_max = _cfg_number(cfg, "dark_brightness_max")
    bright_min = _cfg_number(cfg, "bright_brightness_min")
    exposure_dark = _cfg_number(cfg, "exposure_dark")
    exposure_bright = _cfg_number(cfg, "exposure_bright")
    exposure_neutral = _cfg_number(cfg, "exposure_neutral")
    shadow_dark = _cfg_number(cfg, "shadow_dark")
    shadow_neutral = _cfg_number(cfg, "shadow_neutral")
    highlight_bright = _cfg_number(cfg, "highlight_bright")
    highlight_neutral = _cfg_number(cfg, "highlight_neutral")
    deband_high = _cfg_number(cfg, "deband_high")
    deband_low = _cfg_number(cfg, "deband_low")
    vibrance_mid = _cfg_number(cfg, "vibrance_mid")
    vibrance_edge = _cfg_number(cfg, "vibrance_edge")
    temperature_now = int(_cfg_number(cfg, "temperature"))
    grain_size_now = int(_cfg_number(cfg, "grain_size"))
    brightness = (global_brightness if face_brightness is None else
                  (1.0 - face_weight) * global_brightness + face_weight * float(face_brightness))

    # v5.1437 — menos denoise/sharpen y recuperación de caras más suave: la
    # receta anterior era la que dejaba la piel de cera. Valores en config.
    denoise = denoise_high if noise > noise_th else denoise_low
    sharpen = sharpen_high if sharp < sharp_th * 100 else sharpen_low
    if faces <= 0:
        recover = recover_no_faces
    else:
        recover = _cfg_number(recover_tiers[-1], "strength")
        for tier in recover_tiers:
            if face_ratio >= _cfg_number(tier, "min_face_ratio"):
                recover = _cfg_number(tier, "strength")
                break
    upscale = 2 if max(w, h) < min_size * 2 else 1
    exposure = (exposure_dark if brightness < dark_max
                else exposure_bright if brightness > bright_min
                else exposure_neutral)
    shadow = shadow_dark if brightness < dark_max else shadow_neutral
    highlight = highlight_bright if brightness > bright_min else highlight_neutral
    # v5.1511: deband propuesto alto/bajo medido en 6 fotos reales (valores
    # en config, ver deband_high/deband_low).
    deband = deband_high if noise > noise_th else deband_low
    vibrance = vibrance_mid if dark_max <= brightness <= bright_min else vibrance_edge
    face_model = str(cfg["face_model"])

    reasons = []
    if face_brightness is not None:
        reasons.append(
            f"luz global {global_brightness:.2f} + caras {face_brightness:.2f} "
            f"→ evaluación {brightness:.2f}"
        )
    reasons.append(
        f"ruido en zonas lisas global {global_noise:.3f}"
        + (f", caras {face_noise:.3f}" if face_noise is not None else "")
    )
    if noise > noise_th:
        reasons.append(f"ruido σ={noise:.3f} → denoise {denoise}")
    if sharp < sharp_th * 100:
        reasons.append(f"nitidez={sharp:.1f} → sharpen {sharpen}")
    if faces > 0:
        reasons.append(
            f"{faces} cara(s), cobertura {face_ratio:.1%} "
            f"→ recover faces {recover}"
        )
    if upscale > 1:
        reasons.append(f"tamaño {w}×{h} → upscale {upscale}x")
    if brightness < dark_max:
        reasons.append(f"oscura (L={brightness:.2f}) → exposición {exposure}")
    elif brightness > bright_min:
        reasons.append(f"quemada (L={brightness:.2f}) → exposición {exposure}")
    if not reasons:
        reasons.append("foto dentro de rangos normales → ajustes suaves")

    return {
        "denoise_strength": denoise,
        "sharpen_strength": sharpen,
        "recover_faces_strength": recover / 100.0,
        "upscale_factor": upscale,
        "exposure": exposure,
        "shadow": shadow,
        "highlight": highlight,
        "temperature": temperature_now,
        "grain_strength": recommended_grain,
        "grain_size": grain_size_now,
        "deband_strength": deband,
        "vibrance": vibrance,
        "face_model": face_model,
        "metrics": {
            "noise": noise,
            "noise_global_flat": global_noise,
            "noise_face_flat": face_noise,
            "sharpness": sharp,
            "faces": faces,
            "face_ratio": face_ratio,
            "brightness": brightness,
            "brightness_global": global_brightness,
            "brightness_face": face_brightness,
            "size": [w, h],
        },
        "reasons": reasons,
    }


def recommend_preset(image: Image.Image, preset_catalog: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Recomienda la receta del catálogo más cercana a las necesidades medidas."""
    analysis = autopilot_propose(image)
    config = load_enhance_config()
    recommended_grain = float(config["autopilot"]["recommended_grain_strength"])
    recommended_scale = int(analysis["upscale_factor"])
    recommendation_config = config.get("preset_recommendation", {})
    weights = recommendation_config.get("weights", {})
    limits = config.get("control_limits", {})
    portrait_presets = set(recommendation_config["portrait_presets"])
    landscape_presets = set(recommendation_config["landscape_presets"])
    # v5.1585 — exclusiones por cobertura facial desde config (antes
    # nombres y ratios literales en esta función).
    small_face_excluded = set(recommendation_config["small_face_excluded_presets"])
    small_face_ratio_max = _cfg_number(recommendation_config, "small_face_ratio_max")
    dominant_preset = recommendation_config["dominant_single_face_excluded_preset"]
    dominant_min_ratio = _cfg_number(
        recommendation_config, "dominant_single_face_min_ratio")
    manual_only_presets = set(recommendation_config["manual_only_presets"])
    max_technical_applied_ratio = recommendation_config["max_technical_applied_ratio"]
    if any(not np.isfinite(float(ratio)) or float(ratio) <= 0.0
           for ratio in max_technical_applied_ratio.values()):
        raise ValueError("Los límites técnicos automáticos deben ser positivos y finitos")
    faces = int(analysis["metrics"].get("faces", 0))
    face_ratio = float(analysis["metrics"].get("face_ratio", 0.0))

    from .presets import load_presets

    catalog = preset_catalog if preset_catalog is not None else load_presets()
    artifact_metrics, _ = measure_extreme_artifacts(image)
    analysis["metrics"].update(artifact_metrics)
    extreme_name = recommendation_config.get("extreme_preset")
    extreme = catalog.get(extreme_name)
    if extreme and (
        artifact_metrics["posterization"] >= float(recommendation_config["extreme_posterization_min"])
        or artifact_metrics["stripes"] >= float(recommendation_config["extreme_stripes_min"])
    ):
        reasons = list(analysis["reasons"])
        reasons.append(
            f"artefactos extremos: posterización={artifact_metrics['posterization']:.2f}, "
            f"franjas={artifact_metrics['stripes']:.2f}"
        )
        reasons.append(f"grano automático ajustado a {recommended_grain:g}")
        reasons.append(f"escala automática ajustada a {recommended_scale}x")
        return {
            "preset": extreme_name,
            "description": extreme.get("description", ""),
            "settings": dict(extreme["sliders"], grain_strength=recommended_grain,
                             upscale_factor=recommended_scale),
            "score": 0.0,
            "metrics": analysis["metrics"],
            "reasons": reasons,
        }

    candidates = []
    for name, preset in catalog.items():
        if name in manual_only_presets:
            continue
        if name == extreme_name and len(catalog) > 1:
            continue
        if faces <= 0 and name in portrait_presets:
            continue
        if faces > 0 and name in landscape_presets:
            continue
        if faces > 0 and face_ratio < small_face_ratio_max and name in small_face_excluded:
            continue
        if faces == 1 and face_ratio >= dominant_min_ratio and name == dominant_preset:
            continue
        sliders = dict(preset["sliders"], grain_strength=recommended_grain,
                       upscale_factor=recommended_scale)
        for key, max_ratio in max_technical_applied_ratio.items():
            sliders[key] = min(float(sliders[key]), float(analysis[key]) * float(max_ratio))
        weighted_error = 0.0
        total_weight = 0.0
        for key, raw_weight in weights.items():
            weight = float(raw_weight)
            if weight <= 0 or key not in analysis or key not in sliders:
                continue
            rule = limits.get(key, {})
            if "choices" in rule:
                values = [float(value) for value in rule["choices"]]
                low, high = min(values), max(values)
            else:
                low, high = float(rule["minimum"]), float(rule["maximum"])
                if key == "recover_faces_strength":
                    low /= 100.0
                    high /= 100.0
            span = max(high - low, 1e-12)
            difference = (float(analysis[key]) - float(sliders[key])) / span
            weighted_error += weight * difference * difference
            total_weight += weight
        if total_weight:
            candidates.append((weighted_error / total_weight, name, preset, sliders))

    if not candidates:
        raise ValueError("No hay presets válidos para recomendar.")

    score, name, preset, settings = min(candidates, key=lambda item: item[0])
    reasons = list(analysis["reasons"])
    reasons.append(f"grano automático ajustado a {recommended_grain:g}")
    reasons.append(f"escala automática ajustada a {recommended_scale}x")
    reasons.append(
        f"denoise/deband automáticos {float(settings['denoise_strength']):g}/"
        f"{float(settings['deband_strength']):g}"
    )
    return {
        "preset": name,
        "description": preset.get("description", ""),
        "settings": settings,
        "score": score,
        "metrics": analysis["metrics"],
        "reasons": reasons,
    }


def should_use_recommended_preset(settings: Dict[str, Any], autopilot: bool = False) -> bool:
    """Use a per-image recommendation for Autopilot or untouched defaults.

    v5.1591 — una elección manual explícita (`accumulated_presets`) manda
    incluso con Autopilot marcado: se aplica la receta guardada tal cual,
    incluidos grano y escala (así lo promete la propia UI). Medido en
    outputs reales 2026-12-15: con Autopilot activo, seleccionar
    «Hiperrealista» producía salidas de «Archivo» (`dn-sh-rf-db`) en
    `UPSCALED`; la recomendación sustituía silenciosamente la elección.
    """
    if settings.get("accumulated_presets"):
        return False
    if autopilot:
        return True

    defaults = load_enhance_config().get("default_slider_values", {})
    keys = (
        "denoise_strength", "sharpen_strength", "recover_faces_strength",
        "upscale_factor", "exposure", "shadow", "highlight", "temperature",
        "grain_strength", "grain_size", "deband_strength", "vibrance", "face_model",
    )
    for key in keys:
        if key not in settings or key not in defaults:
            return False
        if key == "face_model":
            if str(settings[key]) != str(defaults[key]):
                return False
            continue
        try:
            actual = float(settings[key])
            expected = float(defaults[key])
        except (TypeError, ValueError):
            return False
        if key == "recover_faces_strength" and expected > 1.0:
            expected /= 100.0
        if key == "upscale_factor":
            actual, expected = int(actual), int(expected)
        if abs(actual - expected) > 1e-6:
            return False
    return True


# ---------------------------------------------------------------------------
# Pipeline por imagen
# ---------------------------------------------------------------------------
def process_single_image(
    input_path: Path,
    settings: Dict[str, Any],
    progress_cb: Optional[Callable] = None,
    cancel_check: Optional[Callable] = None,
) -> Tuple[Image.Image, str, Dict[str, float]]:
    """Procesa una imagen completa con la pila de mejoras."""
    start = time.time()
    notes: List[str] = []
    metrics: Dict[str, Any] = {}

    with Image.open(input_path) as _img:
        original = ImageOps.exif_transpose(_img).convert("RGB")
    seed = zlib.crc32(original.tobytes()) & 0xFFFFFFFF
    if progress_cb:
        progress_cb({"phase": "cargando", "progress": 0.0, "detail": input_path.name})

    metrics["sharpness_before"] = measure_sharpness_laplacian(original)
    metrics["noise_before"] = measure_noise_laplacian(original)
    rfs_check = float(settings.get("recover_faces_strength", 0) or 0)
    metrics["faces"] = detect_faces_count(original) if rfs_check > 0 else 0
    metrics["size_before"] = list(original.size)

    current = original

    # 1. Denoise
    ds = float(settings.get("denoise_strength", 0) or 0)
    if ds > 0:
        if progress_cb:
            progress_cb({"phase": "denoise", "progress": 0.1, "detail": f"strength={ds}"})
        step_before = current
        current = apply_denoise_cv2(current, ds)
        current, note = quality_gate_check(step_before, current, "denoise")
        notes.append(note if note else f"denoise {ds:g}")

    # 1b. Deband (posterización de degradados)
    db = float(settings.get("deband_strength", 0) or 0)
    if db > 0:
        if progress_cb:
            progress_cb({"phase": "deband", "progress": 0.15, "detail": f"strength={db}"})
        step_before = current
        current = apply_deband_cv2(current, db, seed)
        current, note = quality_gate_check(step_before, current, "deband")
        notes.append(note if note else f"deband {db:g}")

    # 2. Sharpen
    # v5.1438 — si además se escala, Real-ESRGAN ya aporta microcontraste:
    # afinar antes duplica el borde (medido: banda 2.0× frente a un escalado
    # limpio) y saca halo. Se afina al 60% para compensarlo.
    uf = int(settings.get("upscale_factor", 1) or 1)
    ss = float(settings.get("sharpen_strength", 0) or 0) * (
        _cfg_number(load_enhance_config()["quality_gate"],
                    "upscale_sharpen_factor") if uf > 1 else 1.0)
    if ss > 0:
        if progress_cb:
            progress_cb({"phase": "sharpen", "progress": 0.2, "detail": f"strength={ss}"})
        step_before = current
        current = apply_sharpen_cv2(current, ss)
        current, note = quality_gate_check(step_before, current, "sharpen")
        notes.append(note if note else f"sharpen {ss:g}")

    # 3. Recover Faces
    rfs = float(settings.get("recover_faces_strength", 0) or 0)
    model_name = str(settings.get("face_model")
                     or load_enhance_config()["autopilot"]["face_model"])
    if rfs > 0:
        if progress_cb:
            progress_cb({"phase": "recover_faces", "progress": 0.3, "detail": f"{model_name} blend={rfs}"})
        step_before = current
        face_status: Dict[str, int] = {}
        current = apply_recover_faces_onnx(current, rfs, model_name, progress_cb=progress_cb,
                                           cancel_check=cancel_check, status=face_status)
        if face_status["applied"]:
            current, note = quality_gate_check(step_before, current, "recover_faces")
            count = face_status["applied"]
            notes.append(note if note else
                         f"recover_faces {model_name} {rfs:.0%} ({count} cara{'s' if count != 1 else ''})")
        else:
            notes.append("recover_faces omitido (sin caras detectadas)" if not face_status["detected"]
                         else "recover_faces omitido (sin recortes faciales válidos)")

    # 4. Upscale
    if uf > 1:
        if progress_cb:
            progress_cb({"phase": "upscale", "progress": 0.5, "detail": f"{uf}x"})
        step_before = current
        current = apply_upscale_onnx(current, uf, progress_cb=progress_cb)
        current, note = quality_gate_check(step_before, current, "upscale")
        if current.size != (step_before.width * uf, step_before.height * uf):
            raise RuntimeError(note or f"Upscale {uf}x no conservó la resolución solicitada")
        notes.append(note if note else f"upscale {uf}x")

    # 5. Luz y color
    exp = float(settings.get("exposure", 1.0) or 1.0)
    shd = float(settings.get("shadow", 1.0) or 1.0)
    hlg = float(settings.get("highlight", 1.0) or 1.0)
    temp = float(settings.get("temperature", 50) or 50)
    if exp != 1.0 or shd != 1.0 or hlg != 1.0 or temp != 50:
        if progress_cb:
            progress_cb({"phase": "lighting_color", "progress": 0.7,
                         "detail": f"exp={exp} shd={shd} hlg={hlg} temp={temp}"})
        step_before = current
        current = apply_lighting_color_cv2(current, exp, shd, hlg, temp)
        current, note = quality_gate_check(step_before, current, "lighting_color")
        notes.append(note if note else "lighting_color")

    # 5b. Vibrance (color)
    vib = float(settings.get("vibrance", 100))
    if abs(vib - 100.0) > 1e-6:
        if progress_cb:
            progress_cb({"phase": "vibrance", "progress": 0.75, "detail": f"vibrance={vib:g}"})
        step_before = current
        current = apply_vibrance_cv2(current, vib)
        current, note = quality_gate_check(step_before, current, "vibrance")
        notes.append(note if note else f"color {vib:g}")

    # 6. Grano
    gs = float(settings.get("grain_strength", 0) or 0)
    gsize = float(settings.get("grain_size", 2) or 2)
    if gs > 0:
        if progress_cb:
            progress_cb({"phase": "grain", "progress": 0.85, "detail": f"strength={gs}"})
        step_before = current
        current = apply_grain_cv2(
            current, gs, gsize,
            grain_type="grey" if vib <= 0 else "gaussian", seed=seed + 1,
        )
        current, note = quality_gate_check(step_before, current, "grain")
        notes.append(note if note else f"grain {gs:g}")

    metrics["sharpness_after"] = measure_sharpness_laplacian(current)
    metrics["noise_after"] = measure_noise_laplacian(current)
    metrics["size_after"] = list(current.size)
    metrics["elapsed"] = time.time() - start

    # Liberar VRAM entre imágenes
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass

    return current, " + ".join(notes), metrics


_LEGACY_ENHANCE_TOKENS = (
    "dn", "sh", "rf", "db", "co", "ex", "sd", "hl", "tp", "gr", "gs", "vb", "gm", "ld", "rsz", "nr", "lc",
)


def _clean_legacy_enhance_name(name: str) -> str:
    """Quita sufijos legacy de AutoAuto (_dn-sh-rf-up2x-db-co...) si venían en el nombre de entrada."""
    p = Path(name)
    stem = p.stem or ""
    # Bloque legacy al final: empieza por token conocido y contiene más tokens conocidos.
    m = re.match(
        r"^(?P<base>.+?)(?P<suffix>(?:_(?:dn|sh|rf|db|co|ex|sd|hl|tp|gr|gs|vb|gm|ld|rsz|nr|lc|up\d+x?)"
        r"(?:-[0-9a-z.]+)*)+)$",
        stem,
        re.IGNORECASE,
    )
    if not m:
        return name
    suffix = m.group("suffix")
    tokens = re.findall(r"(?<![a-z0-9])(dn|sh|rf|db|co|ex|sd|hl|tp|gr|gs|vb|gm|ld|rsz|nr|lc|up\d+x?)(?![a-z0-9])", suffix, re.IGNORECASE)
    if len(tokens) < 2:
        return name
    base = (m.group("base") or "").rstrip(" _-")
    if not base:
        return name
    return base + p.suffix


# ---------------------------------------------------------------------------
# Procesamiento por lotes
# ---------------------------------------------------------------------------
# Only files written by this session are eligible for optional cleanup.
_ENHANCE_OUTPUTS = {}
_ENHANCE_OUTPUTS_LOCK = threading.Lock()


def _output_signature(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def process_batch(
    file_paths: List[Path],
    settings: Dict[str, Any],
    output_dir: Path,
    export_format: str,
    apply_filters_to_filename: bool,
    allow_overwrite: bool,
    progress_cb: Optional[Callable] = None,
    cancel_check: Optional[Callable] = None,
    autopilot: bool = False,
    settings_by_path: Optional[Dict[str, Dict[str, Any]]] = None,
    clean_output_dir: bool = False,
) -> List[Dict[str, Any]]:
    """Procesa una lista de archivos de forma secuencial (VRAM segura).

    Si autopilot=True, cada imagen se mide individualmente y se procesa con
    el preset recomendado para ella, no con los ajustes manuales del lote.
    """
    results: List[Dict[str, Any]] = []
    total = len(file_paths)
    output_dir.mkdir(parents=True, exist_ok=True)
    input_paths = {Path(path).resolve() for path in file_paths}
    destination = output_dir.resolve()
    with _ENHANCE_OUTPUTS_LOCK:
        previous = dict(_ENHANCE_OUTPUTS.get(destination, {})) if clean_output_dir else {}
    preset_catalog = None
    needs_recommendation = autopilot or any(
        should_use_recommended_preset(
            (settings_by_path or {}).get(str(path)) or settings,
        )
        for path in file_paths
    )
    if needs_recommendation:
        from .presets import load_presets

        preset_catalog = load_presets()

    def process_one(idx: int, path: Path):
        if cancel_check and cancel_check():
            return None
        preset_name = None
        try:
            if progress_cb:
                progress_cb({"phase": "batch", "progress": idx / total,
                             "detail": f"{path.name} ({idx + 1}/{total})"})

            img_settings = (settings_by_path or {}).get(str(path), settings)
            if img_settings is None:
                img_settings = settings
            if should_use_recommended_preset(img_settings, autopilot):
                with Image.open(path) as _img:
                    probe_img = ImageOps.exif_transpose(_img).convert("RGB")
                recommendation = recommend_preset(probe_img, preset_catalog)
                img_settings = recommendation["settings"]
                preset_name = recommendation["preset"]
                if progress_cb:
                    progress_cb({
                        "phase": "autopilot" if autopilot else "recommendation",
                        "progress": idx / total,
                        "detail": f"{path.name}: preset «{preset_name}»",
                    })

            def _cb(payload):
                if not progress_cb:
                    return
                p = dict(payload or {})
                phase = str(p.get("phase", ""))
                detail = str(p.get("detail", ""))
                if phase not in ("batch",):
                    try:
                        frac = float(p.get("progress", 0.0))
                    except (TypeError, ValueError):
                        frac = 0.0
                    p["progress"] = (idx + max(0.0, min(1.0, frac))) / max(1, total)
                    p["detail"] = f"{path.name} ({idx + 1}/{total}) · {detail}".strip(" ·")
                progress_cb(p)

            out_img, notes, metrics = process_single_image(path, img_settings, _cb, cancel_check=cancel_check)

            # Mantener el nombre original del archivo (pedido del usuario),
            # pero limpiar sufijos legacy de AutoAuto si la entrada ya los traía.
            original_name = _clean_legacy_enhance_name(path.name or "") or f"image.{export_format.lower()}"
            orig_ext = Path(original_name).suffix or path.suffix or f".{export_format.lower()}"
            base_stem = Path(original_name).stem or path.stem or "image"
            if not Path(original_name).suffix:
                original_name = base_stem + orig_ext
            with _ENHANCE_OUTPUTS_LOCK:
                n = 0
                while True:
                    name = original_name if n == 0 else f"{base_stem}_{n}{orig_ext}"
                    out_path = destination / name
                    if (not out_path.is_symlink() and out_path not in input_paths
                            and out_path not in used_outputs and (allow_overwrite or not out_path.exists())):
                        break
                    n += 1
                fmt = out_path.suffix.lower().lstrip(".") or export_format.lower()
                if fmt == "jpg":
                    fmt = "jpeg"
                if fmt not in ("png", "jpeg", "webp"):
                    fmt = export_format.lower()
                with tempfile.NamedTemporaryFile(dir=destination, delete=False) as staging:
                    staged = Path(staging.name)
                try:
                    out_img.save(staged, format=fmt, **_export_save_kwargs(fmt))
                    os.replace(staged, out_path)
                finally:
                    staged.unlink(missing_ok=True)
                used_outputs.add(out_path)
                _ENHANCE_OUTPUTS.setdefault(destination, {})[out_path] = _output_signature(out_path)

            return {
                "input": str(path),
                "output": str(out_path),
                "notes": notes,
                "metrics": metrics,
                "preset": preset_name,
                "success": True,
            }
        except Exception as e:
            return {
                "input": str(path),
                "output": None,
                "error": str(e),
                "preset": preset_name,
                "success": False,
            }

    max_workers = 1  # Secuencial por VRAM (RTX 3060 Ti 8 GB)
    used_outputs: set = set()  # Evita que dos entradas con mismo stem se pisen
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(process_one, i, p): i for i, p in enumerate(file_paths)}
        for future in as_completed(futures):
            if cancel_check and cancel_check():
                break
            res = future.result()
            if res:
                results.append(res)
                if progress_cb:
                    progress_cb({"phase": "batch", "progress": len(results) / total,
                                 "detail": f"Completado {len(results)}/{total}"})

    if previous and total and len(results) == total and all(r["success"] for r in results):
        retained = input_paths | {Path(r["output"]).resolve() for r in results}
        with _ENHANCE_OUTPUTS_LOCK:
            managed = _ENHANCE_OUTPUTS[destination]
            for path, signature in previous.items():
                if path.parent != destination or path in retained or managed.get(path) != signature:
                    continue
                try:
                    if not path.is_symlink() and _output_signature(path) == signature:
                        path.unlink()
                except FileNotFoundError:
                    pass
                except OSError:
                    continue
                managed.pop(path, None)

    return results


# Persistencia de la carpeta de destino entre sesiones.
_PERSISTED_OUTPUT_FILE = Path(__file__).resolve().parents[3] / "config" / "enhance" / "last_output_dir.txt"


def load_persisted_output_dir() -> str:
    try:
        text = _PERSISTED_OUTPUT_FILE.read_text(encoding="utf-8").strip()
        if text:
            p = Path(text)
            if p.is_dir():
                return str(p)
    except Exception:
        pass
    try:
        from roop.output_paths import get_enhance_output_dir
        return get_enhance_output_dir()
    except Exception:
        return str(Path(__file__).resolve().parents[3] / 'enhance')


def save_persisted_output_dir(path: str) -> None:
    try:
        _PERSISTED_OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
        _PERSISTED_OUTPUT_FILE.write_text(str(path or "").strip(), encoding="utf-8")
    except Exception:
        pass
