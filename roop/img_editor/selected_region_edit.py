"""Explicit measured selection: one edit pass, restricted composition.

Called before textual routing so neither pose, body nor inferred quality can
override the region chosen by the user. An invalid choice never falls back to
a global edit. The original photo and measured support remain authoritative
after optional classical finishing.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

from roop.img_editor import element_selection as selection
from roop.img_editor.config.editor_selection import get_config
from roop.img_editor.gen_prompt_config import (
    get_kontext_model_config,
    get_longcat_model_config,
    get_qwen_edit_model_config,
)
from roop.img_editor.edit_execution import allow_model, permit_automatic_model, current_execution
from roop.img_editor.img_editor_manager import _skin_pixels

# El motor CON VISIÓN para un cambio corporal medido que reinterpreta el
# marco. Medido en FLUX.1/Kontext: la participación de piel en la zona de
# prenda medida baja de 0,2675 a 0,0676 (el modelo viste más) y el negative
# es inerte porque el muestreo va a CFG=1. El motor con visión (Qwen-VL ve la
# foto y el texto es la única autoridad) es el único del proyecto medido que
# sigue una instrucción de estado final: piel 0,5299. La excepción de motor
# sigue siendo estrecha: solo la pide la ruta global medida.
VISION_BODY_MODEL = "LongCat-Image-Edit-Turbo-Q4_K_S.gguf"


def _regional_model(engine, settings):
    """Use the chosen engine's configured native recipe for the same region."""
    if engine == "qwen_edit":
        version = settings["qwen_version"]
        model = dict(get_qwen_edit_model_config(version)["model"])
        model["model_file"] = "/".join(Path(model["model_file"]).parts[1:])
        model["qwen_version"] = version
        return model, f"Qwen Image Edit ({version})"
    if engine == "longcat":
        return get_longcat_model_config(), "LongCat Turbo"
    if engine == "kontext":
        return get_kontext_model_config(), "Kontext"
    raise ValueError(f"El motor no admite edición regional: {engine}")


def _load_regional_client(engine, model):
    if engine == "qwen_edit":
        from roop.img_editor.qwen_edit_comfy_client import get_qwen_edit_comfy_client
        client = get_qwen_edit_comfy_client()
        ok, note = client.load(qwen_version=model["qwen_version"])
    else:
        from roop.img_editor.flux_edit_comfy_client import get_flux_edit_comfy_client
        client = get_flux_edit_comfy_client()
        ok, note = client.load(flux_version=model["model_file"], allow_vision_engine=engine == "longcat")
    return client, ok, note


def _measured_clothing_zone(manager, image, support, analysis=None):
    """Measured clothing of the selected subject, inside the selection.

    The zone the model regenerates is measured, never a word list: the
    clothing segmenter locates the garments of the photo and they are
    intersected with the measured selection. Returns None when the garments
    cannot be located, so the caller falls back to the measured support.
    """
    try:
        segmenter = manager._get_clothing_segmenter()
    except Exception:
        return None
    if not segmenter or not segmenter.is_available():
        return None
    try:
        mask, _ = segmenter.segment_clothing(image, threshold=get_config()["instruction_scope"]["body_detection_threshold"])
    except Exception:
        return None
    if mask is None:
        return None
    clothes = np.asarray(mask.convert("L")) > 127
    if not clothes.any():
        return None
    # The garment border is part of the garment: the lining that survives
    # around the edges is what the model leaves behind. A small dilation
    # covers it without giving the model room to paint a new garment.
    clothes = _dilate(clothes, 14)
    zone = clothes & support
    # The head of the selected subject is not part of the garment: leaving it
    # out of the zone keeps the face of the photo, which the model otherwise
    # re-invents (measured: the whole silhouette as zone changed the face and
    # the hair).
    if analysis is not None:
        for region in analysis.regions:
            if region.kind == "head" and isinstance(region.mask, Image.Image):
                head = np.asarray(region.mask.convert("L")) > 127
                if head.shape == zone.shape:
                    zone = zone & ~_head_with_hair(head, support)
    # A garment zone smaller than a few pixels cannot carry the change.
    if int(zone.sum()) < 200:
        return None
    return zone


def _dilate(mask, radius):
    """Grow a boolean mask by a radius of pixels."""
    if radius <= 0:
        return mask
    import cv2
    if radius > 48:
        # v5.1519: kernel elíptico gigante = atasco medido (v5.1518); la
        # transformada de distancia da el mismo disco en tiempo lineal.
        dist = cv2.distanceTransform(
            (~np.asarray(mask, dtype=bool)).astype(np.uint8),
            cv2.DIST_L2, 5,
        )
        return dist <= float(radius)
    kernel = cv2.getStructuringElement(
        cv2.MORPH_ELLIPSE, (radius * 2 + 1, radius * 2 + 1))
    return cv2.dilate(mask.astype(np.uint8), kernel).astype(bool)


def _wrong_person_fraction(local_settings):
    """Fracción (config) de un componente sobre otra persona para descartarlo."""
    value = 0.5
    if isinstance(local_settings, dict):
        value = local_settings.get("wrong_person_component_fraction", value)
    return _residual_fraction(
        value, "local_target_refinement.wrong_person_component_fraction",
        positive=True)


def _fallback_clothing_viable(zone, subject, local_settings=None):
    """¿La ropa de respaldo cubre una fracción plausible de la sujeto?

    v5.1590 — medido 2026-12-15 21:43 (foto de grupo, mujer pequeña):
    los zapatos medidos eran de los hombres y se descartaron enteros;
    el respaldo de ropa medía 492 px (2,4 % de la sujeto de 20 818 px)
    y se quemaron tres pasadas regenerando ese micro-recorte sin quitar
    el objeto. En foto normal la cuota medida es 33 %. Sin cuota
    plausible no hay zona para un objetivo nombrado: se conserva.
    """
    if zone is None or subject is None:
        return False
    if local_settings is None:
        local_settings = selection.load_settings()["edit"].get(
            "local_target_refinement", {})
    min_share = _residual_fraction(
        local_settings["local_fallback_min_subject_share"],
        "local_target_refinement.local_fallback_min_subject_share",
        positive=True)
    subject_px = int(np.asarray(subject, dtype=bool).sum())
    zone_px = int(np.asarray(zone, dtype=bool).sum())
    return subject_px > 0 and zone_px / subject_px >= min_share


def _drop_wrong_person_components(manager, image, zone, subject, local_settings):
    """Descarta componentes del objetivo medido que pertenecen a otra persona.

    v5.1578 — medido 2026-12-15: «sleeves» sobre la foto de dos personas
    medía 100 % sobre el hombre y 0 % sobre la mujer nombrada, y aun así la
    zona se confirmó como objetivo (solape con la sujeto 0,00). Un componente
    se descarta solo si cae mayoritariamente sobre píxeles de persona que NO
    son de la sujeto (persona genérica menos la sujeto dilatada) y apenas
    toca a la sujeto: lo que cuelga fuera de la silueta (v5.1549, zapato
    bajo la silueta) no es píxel de otra persona y se conserva. Sin medida
    de persona no hay descarte: se devuelve la zona intacta.
    """
    zone_arr = np.asarray(zone, dtype=bool)
    subject_arr = np.asarray(subject, dtype=bool)
    if (not zone_arr.any() or not subject_arr.any()
            or zone_arr.shape != subject_arr.shape):
        return zone_arr, 0
    try:
        masker = manager._get_clipseg_masker()
        person = masker.generate_mask(image, "person") if masker is not None else None
    except Exception:
        return zone_arr, 0
    if person is None:
        return zone_arr, 0
    try:
        person_arr = np.asarray(
            person.convert("L").resize(image.size, Image.Resampling.NEAREST)
        ) > 127
    except Exception:
        return zone_arr, 0
    if person_arr.shape != zone_arr.shape:
        return zone_arr, 0
    fraction = _wrong_person_fraction(local_settings)
    ys, xs = np.nonzero(subject_arr)
    span = max(int(ys.max()) - int(ys.min()) + 1, int(xs.max()) - int(xs.min()) + 1)
    grow = max(8, int(round(0.03 * span)))
    near_subject = _dilate(subject_arr, grow)
    other_person = person_arr & ~near_subject
    if not other_person.any():
        return zone_arr, 0
    import cv2
    count, labels = cv2.connectedComponents(
        zone_arr.astype(np.uint8), connectivity=8)
    kept = np.zeros_like(zone_arr)
    dropped = 0
    for label in range(1, count):
        component = labels == label
        size = int(component.sum())
        if not size:
            continue
        frac_other = float((component & other_person).sum()) / float(size)
        frac_subject = float((component & near_subject).sum()) / float(size)
        if frac_other >= fraction and frac_subject < 0.05:
            dropped += size
        else:
            kept |= component
    return kept, dropped


def _zone_crop_box(x1, y1, x2, y2, width, height, context):
    """Crop box around a measured zone bbox with symmetric context.

    v5.1563 — the pad on BOTH axes comes from the LONGER side of the
    bbox. Per-axis padding left an elongated zone (measured 2026-12-14:
    a 52x160 part in a 95x272 crop) with almost no context on its short
    axis, and the engine repainted the removed target inside that
    sliver. The long axis keeps exactly the old pad, so its resolution
    at the configured maximum side does not change; only the short
    axis gains context. Square zones are unchanged.
    """
    span = max(int(x2) - int(x1), int(y2) - int(y1))
    pad = int(math.ceil(span * float(context)))
    return (max(0, int(x1) - pad), max(0, int(y1) - pad),
            min(int(width), int(x2) + pad), min(int(height), int(y2) + pad))


def _lab_mean(image, mask):
    """Mean Lab of the pixels of `image` inside `mask`, or None."""
    if mask is None or not mask.any():
        return None
    import cv2
    arr = np.asarray(image.convert("RGB"))
    lab = cv2.cvtColor(arr, cv2.COLOR_RGB2LAB).astype(np.float32)
    return lab[mask].mean(axis=0)


def _clothing_residual_threshold() -> float:
    """Umbral de residual de ROPA (configuración, no constante en el código).

    Distinto del residual de un objeto nombrado (`residual_failure_fraction`):
    aquí la pregunta es «queda ropa puesta en la zona», y la verificación por
    piel es la que decide el estado. El valor vigente no se cambia sin
    medición; vive en `config/editor_selection.json`.
    """
    try:
        settings = selection.load_settings()["edit"]
        value = settings.get("clothing_residual_failure_fraction", 0.4)
        return _residual_fraction(
            value, "clothing_residual_failure_fraction", positive=True,
        )
    except Exception:
        return 0.25


def _uncover_cover_enabled() -> bool:
    """¿Se cubre la ropa medida antes de pedirle al motor que la quite?

    v5.1552 — la cubierta que funcionó en un objetivo nombrado (medido
    2026-11-07: 74 % residual sin cubierta → 26 % con ella) no se aplicaba
    a un uncover de cuerpo/ropa sin objetivo nombrado: el motor recibía la
    foto vestida y la repintaba. Medido en `logs/ui_start_20261212_012117.log`
    («la mujer debe ir sin ropa», zona de ropa 626.967 px): 63 % de ropa
    residual en la pasada de 24 pasos y 62 % en el reintento, sin una sola
    línea de cubierta en todo el log.

    La decisión no es una lista de prendas: la toma el flag medido
    `check_clothing_residual` de `_uncover_verification_flags`. El
    interruptor vive en `config/editor_selection.json` para poder
    revertirlo sin tocar código.
    """
    try:
        value = selection.load_settings()["edit"].get(
            "covered_surface_for_uncover", True)
    except Exception:
        return True
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "no", "off")
    return bool(value)


def _measured_clothing_cover_mask(manager, image, zone):
    """Ropa que el segmentador mide DENTRO de la zona medida.

    v5.1552 — en una zona de cuerpo la ropa convive con piel; cubrir la
    zona entera borraría brazos y piernas. La máscara de cubierta es la
    misma medición que después decide el residual (`check_clothing
    _residual` usa `segment_clothing` sobre la misma imagen).
    """
    try:
        seg = manager._get_clothing_segmenter()
        if seg is None or not seg.is_available():
            return None
        clothing_mask, _ = seg.segment_clothing(image, threshold=0.45)
        if clothing_mask is None:
            return None
        measured = np.asarray(
            clothing_mask.convert("L").resize(
                image.size, Image.Resampling.NEAREST)) > 127
        measured = measured & np.asarray(zone, dtype=bool)
        return measured if measured.any() else None
    except Exception:
        return None


def _uncover_garment_components(zone, skin, support):
    """Prenda cubierta por la zona medida, componente a componente.

    v5.1572 — cuando el segmentador de ropa no mide ninguna prenda
    dentro de la zona de un uncover («la mujer debe ir descalza»,
    15/12: zapatos negros no detectados, sin cubierta y puntas de
    zapato intactas fuera de la zona), la prenda a quitar se mide
    sobre la foto: componentes no-piel dentro de la silueta de la
    persona de los que la zona medida cubre al menos la mitad. Un
    pantalón solo toca la zona por el bajo (fracción mínima) y queda
    fuera; un zapato medido en su mayor parte entra entero.
    """
    import cv2

    z = np.asarray(zone, dtype=bool)
    if support is None:
        s = np.ones_like(z)
    else:
        s = np.asarray(support, dtype=bool)
    sk = np.asarray(skin, dtype=bool)
    if s.shape != z.shape or sk.shape != z.shape or not z.any():
        return np.zeros_like(z)
    garment = s & ~sk
    if not garment.any():
        return np.zeros_like(z)
    count, labels = cv2.connectedComponents(
        garment.astype(np.uint8), connectivity=8)
    keep = np.zeros_like(z)
    for label in range(1, count):
        component = labels == label
        size = int(component.sum())
        if size < 48:
            continue
        overlapped = int((component & z).sum())
        if overlapped >= max(48, int(round(0.5 * size))):
            keep |= component
    return keep


def _uncover_verification_flags(direction, zone_label, target_on_body=False,
                                has_named_target=False):
    """Return the residual guards for a measured uncover operation."""
    uncover = str(direction or "").lower() == "uncover"
    if not uncover:
        return False, False
    check_clothing = zone_label in (
        "zona de ropa medida",
        "persona medida menos la cabeza",
        "zona medida de la instrucción (segmentador)",
    )
    if has_named_target and zone_label == "zona de ropa medida":
        # v5.1532 — con objetivo nombrado («sin zapatos») la zona de
        # ropa entera es solo el soporte de reserva: el residual de
        # TODA la ropa en esa zona es ~85 % aunque el objetivo haya
        # salido (medido 2026-12-10 23:02: «shoes» a 0 px en las 6
        # pasadas y ninguna aprobada, con reintentos que ampliaban la
        # zona hasta la persona entera). El residual del objetivo ya
        # se mide aparte contra su consulta; el de toda la ropa solo
        # aplica a peticiones sin objetivo nombrado.
        check_clothing = False
    check_state_skin = (
        zone_label in (
            "zona medida del estado (piel del sujeto)",
            "zona de ropa medida (estado)",
            "persona medida menos la cabeza",
            "zona medida de la instrucción (segmentador)",
        )
        or bool(target_on_body)
    )
    return check_clothing, check_state_skin


def _harmonization_settings() -> dict:
    """Ajustes de armonización de tono (configuración, no constantes)."""
    try:
        from roop.img_editor.measured_verification import load_verification_settings

        return load_verification_settings().get("harmonization", {})
    except Exception:
        return {}


def _harmonize_patch(patch, image, box, write_crop, skin, ring_px=28, person_mask=None,
                     harmonize_background=True):
    """Match the patch's skin tone to the ring of original skin around it.

    Measured on the user's photo (2026-10-26, V2/V4): the model delivers a
    skin that is lighter and less warm than the original (L 207 against 178 on
    the shoulder, ΔE 19). A feathered ellipse alone leaves that step. A
    measured Lab shift, bounded to ±40 per channel (was ±30), moves the whole
    patch toward the original without inventing color. The shift is measured
    on skin pixels (reliable reference) but applied to the ENTIRE patch so
    shadows, transitions and non-detected skin areas also match.

    For full-person zones (person_mask provided), use the original person's
    skin tone directly instead of a boundary ring (which would be background).
    """
    import cv2
    if skin is None or not skin.any():
        return patch
    # v5.1365 (P11): el tope del shift de piel vive en la configuración y el
    # tono entregado se mide después de armonizar (abajo).
    _harmonization = _harmonization_settings()
    _shift_limit = float(_harmonization.get("max_shift_l", 80.0))
    full_write = np.zeros((image.height, image.width), dtype=bool)
    full_write[box[1]:box[3], box[0]:box[2]] = write_crop
    
    # For full-person zones, use person's own skin as reference
    if person_mask is not None and person_mask.any():
        # Use original person's EXPOSED skin as reference (outside the
        # write zone). v5.1564 — skin inside the zone is the target
        # being replaced (shoe/foot pixels classified as skin), and a
        # boundary ring alone can be mostly warm floor classified as
        # skin by the colour detector (measured 2026-12-14: ring
        # reference L≈102 against real leg skin L≈141; feet delivered
        # dark red-brown). Exposed person skin is the measured tone
        # the patch must match.
        person_skin = person_mask & skin & ~full_write
        # v5.1572 — primero la piel del anillo cercano DENTRO de la
        # silueta: la media de toda la persona mezcla la cara clara
        # con las piernas en sombra y el bucle persigue un tono que
        # no es el de la zona (log 15/12: referencia L 157,7 para
        # piernas a L≈135). El anillo solo entra si es de la persona
        # (el suelo cálido clasificado como piel queda fuera), y la
        # media completa sigue siendo la reserva.
        _near_ring = (
            _dilate(full_write, ring_px) & ~full_write & skin & person_mask)
        _near_mean = (
            _lab_mean(image, _near_ring)
            if int(_near_ring.sum()) >= 200 else None)
        if _near_mean is not None:
            ring_mean = _near_mean
        elif person_skin.any():
            ring_mean = _lab_mean(image, person_skin)
        else:
            ring = _dilate(full_write, ring_px) & ~full_write & skin
            ring_mean = _lab_mean(image, ring) if ring.any() else None
    else:
        # Standard boundary ring for partial zones
        ring = _dilate(full_write, ring_px) & ~full_write & skin
        ring_mean = _lab_mean(image, ring) if ring.any() else None
    
    if ring_mean is None:
        return patch
    gen = np.asarray(patch.convert("RGB"))
    gen_lab = cv2.cvtColor(gen, cv2.COLOR_RGB2LAB).astype(np.float32)
    gen_skin = _skin_pixels(gen) & write_crop
    # La media del parche solo cuenta la piel que está POR ENCIMA de la
    # referencia: la alfombra que cuela el detector (L 82 frente a
    # referencia 102) tiraba de la media hacia abajo y el shift quedaba
    # corto justo para los pies. Con la puerta, patch_mean mide los pies.
    _above = gen_skin & (gen_lab[:, :, 0] > float(ring_mean[0]) + 5.0)
    patch_mean = _lab_mean(Image.fromarray(gen), _above if _above.any() else gen_skin)
    if patch_mean is None:
        return patch
    # Medido 2026-10-30 («sin zapatos», edit_1793353906): la referencia
    # pedía −54,7 niveles de L (piel generada L 156,4 dentro de la zona
    # frente a L 101,7 de la piel de la foto fuera de ella) y el recorte de
    # ±30 cortaba 25 de ellos: la zona salía +20,4 L sobre el resto de la foto
    # (104,8 contra 84,4), que es el descuadre de color que se ve. El tope
    # sube a ±50, que es el que proyecta la zona sobre el entorno (104,8 −
    # 20 ≈ 85 frente a 84,5) y sigue dejando margen para que un anillo de
    # referencia sin contenido no pueda disparar el tono.
    # Medido 2026-11-13 (log «ir sin sujetador», edición final del usuario):
    # la referencia pedía exactamente −50,0 en L —el tope— y el resultado
    # seguía con el tono equivocado («no era el color»). El recorte a ±50
    # truncaba el shift real, así que la zona quedaba a decenas de niveles del
    # entorno. El tope sube a ±80: sigue acotando un anillo de referencia sin
    # contenido, pero ya no corta un desplazamiento medido de piel real.
    shift = np.clip(ring_mean - patch_mean, -_shift_limit, _shift_limit)
    if float(np.linalg.norm(shift)) > 1.5:
        print(
            f"[ImgEditor] Armonización de tono Lab shift="
            f"{shift.round(1).tolist()}",
            flush=True,
        )
    # Apply shift ONLY to detected skin pixels in the generated patch, not to
    # the whole patch. When the model leaves fabric in the zone, shifting the
    # entire patch by a skin delta makes the fabric look off-colour and the
    # result looks wrong. Skin pixels are the only ones that need tone matching
    # to the original body; everything else stays as the model generated it.
    #
    # Medido 2026-10-30: aplicarlo sobre la máscara BINARIA del detector
    # moteaba la armonización. |blur(skin) − skin| dentro de la zona daba
    # 0,167, o sea 1 de cada 6 píxeles caía en el filo de la máscara y recibía
    # un trato distinto a su vecino: visión describía la salida como
    # «anomalías granuladas/pixeladas alrededor de tobillos y espinillas» y
    # «un anillo moteado superpuesto» sobre el mismo pie que el motor
    # devolvía liso. El peso pasa a la versión suavizada de la máscara, así la
    # transición es un gradiente continuo en vez de salpicadura por píxel.
    gen_lab = cv2.cvtColor(gen, cv2.COLOR_RGB2LAB).astype(np.float32)
    weight = cv2.GaussianBlur(gen_skin.astype(np.float32), (0, 0), 2.0)
    weight = np.clip(weight, 0.0, 1.0) * write_crop.astype(np.float32)
    # Medido 2026-10-30 (edit_1793355228): el 63 % de la alfombra que hay
    # dentro de la zona pasaba el detector de piel, así que la alfombra
    # recibía el mismo oscurecimiento que los pies: L 61,3 dentro de la zona
    # frente a L 72,4 de la MISMA alfombra fuera, 11,1 niveles de diferencia.
    # Esa es la mancha circular translúcida bajo los pies que ve visión.
    #
    # Un shift negativo solo puede bajar lo que ya está POR ENCIMA de la
    # referencia; lo que está por debajo no tiene dónde ir, y bajándolo se
    # separa del mismo material de alrededor. La puerta mide cuánto por encima
    # de la referencia de piel está cada píxel y entra en rampa sobre 20
    # niveles, así no se abre un filo en la línea de corte. La piel del pie
    # (L 144-154 frente a referencia 102) entra al 100 %; la alfombra (L 82)
    # queda intacta.
    gate = np.clip((gen_lab[:, :, 0] - float(ring_mean[0])) / 20.0, 0.0, 1.0)
    weight = weight * gate
    gen_lab = np.clip(
        gen_lab + weight[..., None] * shift.reshape(1, 1, 3), 0, 255,
    )
    # Fondo neutro: el modelo regenera también el fondo y lo deja con otro
    # tono (medido 2026-10-30, edit_1793355228: la alfombra generada sale a
    # L 72,1 dentro de la zona frente a L 54,6 de la MISMA alfombra fuera,
    # +17,5 niveles que se ven como disco translúcido bajo los pies). El
    # mismo principio que la piel: cada material se acerca a su anillo. Solo
    # píxeles neutros (saturación Lab < 25: alfombra, pared, sombra gris) y
    # no-piel, con peso complementario al de piel para no tocar ni pies ni
    # ropa saturada. Referencia: fondo neutro del anillo exterior. (Ojo: el
    # Lab de OpenCV en uint8 trae a/b desplazados +128; hay que restarlo.)
    _sat = np.linalg.norm(gen_lab[:, :, 1:3] - 128.0, axis=2)
    # Ojo: ~gen_skin NO sirve aquí: el detector mete alfombra en gen_skin
    # (55 % de la zona) y esos píxeles quedarían sin rama que los ajuste.
    # Lo que excluye es el peso de piel REALMENTE aplicado (ya con puerta:
    # la alfombra mal clasificada tiene peso 0 y entra; el pie peso ~1 y no).
    _skin_w = np.clip(weight, 0.0, 1.0)
    _bg_like = write_crop & (_sat < 25.0) & (_skin_w < 0.5)
    if harmonize_background and _bg_like.any():
        _bg_med = np.median(gen_lab[_bg_like], axis=0)
        _ring_bg = _dilate(full_write, ring_px) & ~full_write
        _ring_bg = _ring_bg & ~skin
        _ring_lab = np.asarray(image.convert("RGB"))
        _ring_lab = cv2.cvtColor(_ring_lab, cv2.COLOR_RGB2LAB).astype(np.float32)
        _ring_sat = np.linalg.norm(_ring_lab[:, :, 1:3] - 128.0, axis=2)
        _ring_bg = _ring_bg & (_ring_sat < 25.0)
        if _ring_bg.any():
            _bg_ref = _ring_lab[_ring_bg].mean(axis=0)
            # v5.1572 — el fondo se acota aparte y mucho más abajo que
            # la piel: un shift de fondo al tope de piel (log 15/12:
            # −80 L sobre el suelo de la zona) dibuja rayas oscuras
            # translúcidas entre los pies. El desplazamiento de fondo
            # medido en casos reales era ~17 L.
            _bg_cap = float(_harmonization.get("background_max_shift_l", 30.0))
            _bg_shift = np.clip(_bg_ref - _bg_med, -_bg_cap, _bg_cap)
            if float(np.linalg.norm(_bg_shift)) > 1.5:
                print(
                    f"[ImgEditor] Armonización de fondo Lab shift="
                    f"{_bg_shift.round(1).tolist()}",
                    flush=True,
                )
            _d = np.linalg.norm(gen_lab - _bg_med.reshape(1, 1, 3), axis=2)
            _bg_w = np.clip(1.0 - _d / 30.0, 0.0, 1.0)
            _bg_w = _bg_w * (1.0 - _skin_w)
            _bg_w = _bg_w * _bg_like.astype(np.float32)
            gen_lab = np.clip(
                gen_lab + _bg_w[..., None] * _bg_shift.reshape(1, 1, 3), 0, 255,
            )
    harmonized = Image.fromarray(cv2.cvtColor(gen_lab.astype(np.uint8), cv2.COLOR_LAB2RGB))
    # v5.1365 (P11): el tono ENTREGADO se mide después de armonizar. Antes
    # solo se medía el parche del motor (antes de armonizar) y la imagen
    # entregada llevaba un shift que nadie verificaba (medido −29 L en un
    # caso). Ahora se mide el tono final dentro de la zona y se avisa si se
    # aleja del esperado; el tope del shift de piel pasa a configuración.
    _harmonization = _harmonization_settings()
    _shift_limit = float(_harmonization.get("max_shift_l", 80.0))
    try:
        _max_residual = float(_harmonization.get("max_skin_l_residual", 12.0))
        # v5.1566 — el tono entregado converge a la referencia medida, no al
        # umbral de aviso. Medido 2026-12-14 (foto del vestido negro): la piel
        # entregada quedó en L 132,4 con referencia L 141,4 y el bucle paró
        # porque 9,1 L entraba en el umbral de 12 L. Ese escalón de 9 L sobre
        # la transición de 12 px es lo que se ve como anillo suave donde el
        # borde de la zona toca piel de la foto; no es un defecto del motor ni
        # de la máscara. El objetivo de convergencia es un parámetro medido
        # (configuración) y por defecto la mitad del umbral de aviso: la misma
        # regla para cualquier foto, prenda o parte del cuerpo.
        _converge_l = min(
            _max_residual,
            float(_harmonization.get("tone_converge_l", _max_residual * 0.5)),
        )
        # v5.1513: el desplazamiento único dejaba residuales de +41 L en
        # zonas grandes (log 2026-12-10): el tope recorta el shift y la
        # puerta de piel no lo aplica entero. Se re-mide lo entregado y se
        # corrige con el mismo peso suavizado de piel hasta entrar en el
        # objetivo o dejar de mejorar; el aviso se mantiene si aun así no
        # entra en el umbral.
        _prev_residual_l = None
        _last_residual_l = 0.0
        for _tone_iter in range(6):
            _delivered_lab = cv2.cvtColor(
                np.asarray(harmonized.convert("RGB")), cv2.COLOR_RGB2LAB,
            ).astype(np.float32)
            _delivered_skin = _skin_pixels(
                np.asarray(harmonized.convert("RGB"))) & write_crop
            if not _delivered_skin.any():
                break
            _delivered_mean = _delivered_lab[_delivered_skin].mean(axis=0)
            _residual = ring_mean - _delivered_mean
            _last_residual_l = abs(float(_residual[0]))
            if _tone_iter == 0:
                print(
                    f"[ImgEditor] Tono entregado: L={_delivered_mean[0]:.1f} "
                    f"(referencia L={ring_mean[0]:.1f}, "
                    f"residual={_residual[0]:+.1f}, "
                    f"objetivo={_converge_l:.1f})",
                    flush=True,
                )
            if _last_residual_l <= _converge_l:
                break
            # Sin ganancia real no se gasta otra pasada: la puerta direccional
            # puede dejar el residual donde está y el bucle giraría en vacío.
            if (
                _prev_residual_l is not None
                and _last_residual_l > _prev_residual_l - 0.3
            ):
                break
            _prev_residual_l = _last_residual_l
            _corr = np.clip(_residual, -_shift_limit, _shift_limit)
            _corr_w = cv2.GaussianBlur(
                (_delivered_skin & write_crop).astype(np.float32), (0, 0), 2.0)
            _corr_w = np.clip(_corr_w, 0.0, 1.0) * write_crop.astype(np.float32)
            # v5.1513: la corrección respeta la puerta direccional del shift
            # inicial (L243-251): oscurecer solo por encima de la referencia
            # y aclarar solo por debajo, para no arrastrar el material mal
            # clasificado como piel en la dirección equivocada.
            _l_now = _delivered_lab[:, :, 0]
            if _corr[0] < 0:
                _corr_gate = np.clip(
                    (_l_now - float(ring_mean[0])) / 20.0, 0.0, 1.0)
            elif _corr[0] > 0:
                _corr_gate = np.clip(
                    (float(ring_mean[0]) - _l_now) / 20.0, 0.0, 1.0)
            else:
                _corr_gate = 1.0
            _corr_w = _corr_w * _corr_gate
            print(
                f"[ImgEditor] Armonización iterativa de tono "
                f"(pasada {_tone_iter + 1}): shift={_corr.round(1).tolist()} "
                f"residual L={float(_residual[0]):+.1f}",
                flush=True,
            )
            _delivered_lab = np.clip(
                _delivered_lab + _corr_w[..., None] * _corr.reshape(1, 1, 3),
                0, 255,
            )
            harmonized = Image.fromarray(
                cv2.cvtColor(_delivered_lab.astype(np.uint8), cv2.COLOR_LAB2RGB))
        if _last_residual_l > _converge_l:
            print(
                f"[ImgEditor] Tono final: residual {_last_residual_l:.1f} L "
                f"(objetivo {_converge_l:.1f} L)",
                flush=True,
            )
        if _last_residual_l > _max_residual:
            print(
                f"[ImgEditor] Aviso: el tono entregado se aleja "
                f"{_last_residual_l:.1f} L del esperado "
                f"(tope {_max_residual:.0f} L)",
                flush=True,
            )
    except Exception as _tone_error:
        print(f"[ImgEditor] Tono entregado no medido: {_tone_error}", flush=True)
    # Smooth the boundary transition to avoid visible seam
    return _smooth_boundary_transition(harmonized, image, box, write_crop, blend_px=12)


def _debug_dump(name, image_obj):
    """Guarda una etapa intermedia solo si se pide por entorno (diagnóstico).

    Sin `AUTOAUTO_EDITOR_DUMP_DIR` no hace nada: el producto no escribe archivos
    extra. Sirve para separar un defecto del motor de uno del pegado sin
    cambiar el procesamiento.
    """
    import os
    folder = os.environ.get("AUTOAUTO_EDITOR_DUMP_DIR")
    if not folder or image_obj is None:
        return
    try:
        os.makedirs(folder, exist_ok=True)
        image_obj.save(os.path.join(folder, f"{name}.png"))
    except Exception as dump_error:
        print(f"[ImgEditor] Volcado {name} omitido: {dump_error}", flush=True)


def _match_edge_skin_tone(photo, composed, full_write):
    """Acerca el tono de la piel entregada al de la piel de la foto en el borde.

    Medido 2026-12-14 (tobillos, foto del vestido negro): la piel generada
    quedaba 10-20 niveles L más clara que la pierna original que toca el borde
    de la zona medida; esa pierna está en sombra y el tono medio de la persona
    no la representa, así que la armonización global no cierra el escalón y se
    ve una banda suave pegada al borde. El campo de tono de referencia se mide
    por interpolación normalizada de la piel exterior (foto, nunca inventada) y
    la corrección se aplica solo a piel entregada, con caída hacia el interior
    de la zona; fuera de la zona no se toca nada y el tope es de configuración.
    """
    import cv2
    settings = _harmonization_settings()
    falloff_px = float(settings.get("edge_skin_falloff_px", 24.0))
    limit_l = float(settings.get("edge_skin_max_shift_l", 14.0))
    if falloff_px <= 0 or limit_l <= 0 or not full_write.any():
        return composed
    photo_arr = np.asarray(photo.convert("RGB"))
    comp_arr = np.asarray(composed.convert("RGB"))
    photo_lab = cv2.cvtColor(photo_arr, cv2.COLOR_RGB2LAB).astype(np.float32)
    comp_lab = cv2.cvtColor(comp_arr, cv2.COLOR_RGB2LAB).astype(np.float32)
    outside = _skin_pixels(photo_arr) & ~full_write
    if int(outside.sum()) < 200:
        return composed
    sigma = max(8.0, falloff_px * 1.5)
    weight_ext = cv2.GaussianBlur(outside.astype(np.float32), (0, 0), sigma)
    num = cv2.GaussianBlur(photo_lab[:, :, 0] * outside, (0, 0), sigma)
    ref_l = num / np.maximum(weight_ext, 1e-3)
    valid = weight_ext > 0.15
    target = full_write & _skin_pixels(comp_arr) & valid
    if not target.any():
        return composed
    dist = cv2.distanceTransform(full_write.astype(np.uint8), cv2.DIST_L2, 5)
    fall = np.clip(1.0 - dist / falloff_px, 0.0, 1.0)
    w = cv2.GaussianBlur(target.astype(np.float32), (0, 0), 2.0)
    w = np.clip(w, 0.0, 1.0) * fall
    delta = np.clip(ref_l - comp_lab[:, :, 0], -limit_l, limit_l) * w
    if float(np.abs(delta).max()) < 0.5:
        return composed
    print(
        f"[ImgEditor] Tono de borde: shift máx {float(np.abs(delta).max()):.1f} L "
        f"en {int((np.abs(delta) > 0.5).sum())} px de piel",
        flush=True,
    )
    comp_lab[:, :, 0] = np.clip(comp_lab[:, :, 0] + delta, 0, 255)
    return Image.fromarray(
        cv2.cvtColor(comp_lab.astype(np.uint8), cv2.COLOR_LAB2RGB))


def _smooth_boundary_transition(patch, image, box, write_crop, blend_px=8):
    """Blend patch edges into original image over a feathered boundary.

    The Poisson blend in the caller only works inside the write zone.
    This adds an explicit cross-boundary feather so the tone shift doesn't
    create a hard edge at the mask boundary.
    """
    import cv2
    full_write = np.zeros((image.height, image.width), dtype=bool)
    full_write[box[1]:box[3], box[0]:box[2]] = write_crop
    if not full_write.any():
        return patch
    # La rampa va del parche (1, dentro de la zona) al original (0, fuera) y se
    # mide como distancia al EXTERIOR de la zona: 0 en el borde y crece al
    # salir. Así el interior nunca baja de 1 y la foto original no se cuela
    # dentro de la zona.
    #
    # Medido 2026-10-30 («sin zapatos», edit_1793345379): la versión anterior
    # construía la banda como `dilatada & ~erodida` y medía la distancia SOBRE
    # esa banda. En el aro interior de 1 px eso da 0,95 px, luego alpha =
    # 0,95/12 = 0,08, o sea que el aro se rellenaba con un 92 % de la FOTO
    # ORIGINAL. El perfil quedaba 100 % → 96 % → 50 % → 68 % → 100 % de
    # original: un pinchazo no monótono justo en el contorno. Los 122 píxeles
    # con desviación > 60 de su mediano 5×5 estaban TODOS a 0 px del borde de
    # la zona (perímetro 346 px) y la salida era irreconocible frente al
    # recorte que sí salió limpio del motor (0 píxeles impulsivos): era el
    # contorno del zapato original dibujado alrededor del pie generado.
    dist_out = cv2.distanceTransform((~full_write).astype(np.uint8),
                                     cv2.DIST_L2, 3)
    alpha_full = np.clip(1.0 - dist_out / float(blend_px), 0.0, 1.0)
    alpha_full[full_write] = 1.0
    patch_arr = np.asarray(patch.convert("RGB")).copy()
    orig_arr = np.asarray(image.crop(box).convert("RGB"))
    if orig_arr.shape != patch_arr.shape:
        return patch
    alpha = alpha_full[box[1]:box[3], box[0]:box[2]][..., None]
    blended = (patch_arr * alpha + orig_arr * (1.0 - alpha)).astype(np.uint8)
    return Image.fromarray(blended)


# Marcador estable: el caller no debe aceptar el resultado como cumplido.
TARGET_RESIDUAL_FAIL = "el motor no lo quitó"


def _target_mask_bool(manager, image, query):
    """Máscara booleana del objetivo según el segmentador, o None si no mide.

    v5.1576 — extraída de `_measured_residual` (misma medida: misma consulta,
    mismo umbral por defecto del masker, mismo resize NEAREST) para que la
    reconciliación por piel mida exactamente la misma máscara que el residual.
    """
    if not query or image is None:
        return None
    try:
        masker = manager._get_clipseg_masker()
        mask = masker.generate_mask(image, query) if masker is not None else None
    except Exception:
        return None
    if mask is None:
        return None
    try:
        return np.asarray(
            mask.convert("L").resize(image.size, Image.Resampling.NEAREST)
        ) > 127
    except Exception:
        return None


def _measured_residual(manager, image, zone, query):
    """Píxeles del objetivo que siguen medidos DENTRO de la zona medida.

    Se mide con el mismo segmentador y la misma consulta que decidieron la
    zona, así que la comparación antes/después es la misma medida, a la
    misma resolución (352 px del masker). Devuelve None si no se pudo medir:
    sin medida no se inventa un veredicto.
    """
    if not query or zone is None:
        return None
    arr = _target_mask_bool(manager, image, query)
    if arr is None:
        return None
    if arr.shape != np.asarray(zone).shape:
        return None
    return int((arr & np.asarray(zone, dtype=bool)).sum())


def _residual_skin_policy(settings=None):
    """Fracciones de la reconciliación por piel del residual (config validada)."""
    settings = selection.load_settings()["edit"] if settings is None else settings
    accept = _residual_fraction(
        settings.get("residual_skin_accept_fraction", 0.55),
        "residual_skin_accept_fraction", positive=True)
    improvement = _residual_fraction(
        settings.get("residual_skin_improvement_fraction", 0.25),
        "residual_skin_improvement_fraction")
    return accept, improvement


def _residual_skin_shares(manager, before, after, zone, query):
    """Piel dentro de la máscara residual∩zona, antes y después: (después, antes).

    v5.1576 — medido el 2026-12-15 sobre entregas reales: la máscara «shoes»
    sobre pies ya desnudos cae 68-78 % sobre piel de producción (75,1 % en la
    intersección con «bare feet»), mientras una prenda presente de control
    («skirt», edit_1797028222) cae 6,4 %. El segmentador nombra la parte del
    cuerpo desnuda con el nombre de la prenda retirada; el píxel ya no es la
    prenda. Devuelve None sin medida en algún lado: sin evidencia no se acepta.
    """
    if not query or zone is None or before is None or after is None:
        return None
    zone_arr = np.asarray(zone, dtype=bool)
    if zone_arr.shape != (before.height, before.width):
        return None
    if zone_arr.shape != (after.height, after.width):
        return None
    after_mask = _target_mask_bool(manager, after, query)
    before_mask = _target_mask_bool(manager, before, query)
    if after_mask is None or before_mask is None:
        return None
    after_residual = after_mask & zone_arr
    before_residual = before_mask & zone_arr
    if not after_residual.any() or not before_residual.any():
        return None
    try:
        after_share = float(
            _skin_pixels(np.asarray(after.convert("RGB")))[after_residual].mean())
        before_share = float(
            _skin_pixels(np.asarray(before.convert("RGB")))[before_residual].mean())
    except Exception:
        return None
    return after_share, before_share


def _skin_shares_pass_strongly(before_share, after_share, delivered_share):
    """Criterio local de reconciliación por piel (mismo de v5.1563).

    v5.1647 — extraído para probarlo sin montar la pasada completa. Exige
    piel efectiva (mínimo entre parche y zona entregada) ≥ 55 % y mejora
    ≥ 10 puntos sobre la partida: una prenda de color piel no se da por
    retirada sin cambio.
    """
    effective = min(float(after_share), float(delivered_share))
    return effective >= 0.55 and effective >= float(before_share) + 0.10


def _residual_skin_accepts(manager, before, after, zone, query, settings=None):
    """(acepta, piel_después, piel_antes) de la reconciliación por piel.

    Exige mayoría de piel entregada dentro de la máscara residual Y mejora
    medida sobre la misma máscara∩zona antes de la edición: una prenda de
    color piel que ya medía como piel no se da por quitada sin cambio.
    """
    accept_fraction, improvement = _residual_skin_policy(settings)
    shares = _residual_skin_shares(manager, before, after, zone, query)
    if shares is None:
        return False, None, None
    after_share, before_share = shares
    accepted = (
        after_share >= accept_fraction
        and after_share >= before_share + improvement
    )
    return accepted, after_share, before_share


def _partial_removal_accepts(manager, before, after, zone, query, settings=None):
    """(ok|None, before_px, after_px, ratio, reduction) de una retirada parcial."""
    from roop.img_editor import partial_removal

    policy = partial_removal.load_policy(settings)
    before_px = _measured_residual(manager, before, zone, query)
    after_px = _measured_residual(manager, after, zone, query)
    result = partial_removal.accepts(before_px, after_px, policy)
    if result is None:
        return None
    return (
        result["ok"], result["before_px"], result["after_px"],
        result["ratio"], result["reduction"],
    )


def _target_globally_remains(manager, before, after, support, query, settings,
                             partial_removal=False):
    """True when the named target still measures on the whole support.

    v5.1533 — measured 2026-12-10 23:30 («sin zapatos y sin medias»):
    the measured target zone (1574 px) sat on the wrong patch, the
    residual inside it fell to 1 % and the pass was approved while both
    shoes and stockings remained untouched outside the zone (whole-photo
    «shoes and stockings» barely moved: 5,9 % → 5,5 %). The zone-local
    residual alone cannot see a target its own zone missed, so the same
    query is re-measured over the whole measured person before/after.
    Only consulted when the zone-local residual already passes; a zone
    failure keeps its existing verdict.

    v5.1541 — medido en la sesión real del 2026-12-11 01:41 («sin
    medias»): con `support` = máscara de la mujer, la media de la
    pierna extendida quedaba FUERA de la región y el recuento previo
    caía por debajo de `target_global_min_pixels` (398 < 400), así que
    la comprobación se desactivaba justo cuando hacía falta. La región
    es ahora el soporte unido a la zona medida del objetivo, y una
    eliminación no puede aumentar la medida del objetivo cuando antes
    estaba por debajo del suelo de ruido: si aparece o crece, el
    objetivo sigue.

    v5.1644 — `_target_global_verdict` devuelve también el motivo del
    veredicto ("clean", "skin_accepted", "remains"...). El caller usa el
    motivo para no conservar un aviso local de residual cuando la
    verificación global ya contestó que el objetivo se eliminó.
    """
    return _target_global_verdict(
        manager, before, after, support, query, settings,
        partial_removal=partial_removal,
    )[0]


def _target_global_verdict(manager, before, after, support, query, settings,
                           partial_removal=False):
    """(remains, reason) de la verificación global de un objetivo retirado."""
    if support is None or not query:
        return False, "unmeasured"
    if partial_removal:
        result = _partial_removal_accepts(
            manager, before, after, np.asarray(support, dtype=bool), query, settings,
        )
        if result is None:
            print(
                f"[ImgEditor] Retirada parcial sin medida objetiva: «{query}»",
                flush=True,
            )
            return False, "unmeasured"
        ok, before_px, after_px, ratio, reduction = result
        if ok:
            print(
                f"[ImgEditor] Retirada parcial aceptada: «{query}» "
                f"{before_px}→{after_px} px ({ratio:.0%} residual, "
                f"{reduction:.0%} reducción)",
                flush=True,
            )
            return False, "partial_accepted"
        print(
            f"[ImgEditor] Retirada parcial fuera de banda: «{query}» "
            f"{before_px}→{after_px} px ({ratio:.0%} residual, "
            f"{reduction:.0%} reducción)",
            flush=True,
        )
        return True, "partial_out_of_band"
    fraction = _residual_fraction(
        settings["target_global_max_remaining_fraction"],
        "target_global_max_remaining_fraction", positive=True,
    )
    min_pixels = settings["target_global_min_pixels"]
    if isinstance(min_pixels, bool) or not isinstance(min_pixels, int) or min_pixels < 0:
        raise ValueError(
            "edit.target_global_min_pixels debe ser un entero no negativo"
        )
    zone = np.asarray(support, dtype=bool)
    if not zone.any():
        return False, "unmeasured"
    before_px = _measured_residual(manager, before, zone, query)
    after_px = _measured_residual(manager, after, zone, query)
    if after_px is None:
        return False, "unmeasured"
    if before_px is None:
        return False, "unmeasured"
    if float(after_px) <= fraction * float(before_px):
        return False, "clean"
    # Diagnóstico genérico: la reconciliación por piel manda cuando
    # aplica (umbrales de config); si no, el residual medido manda.
    skin_ok = False
    try:
        skin_ok, _skin_after, _skin_before = _residual_skin_accepts(
            manager, before, after, zone, query, settings)
        if skin_ok:
            print(
                f"[ImgEditor] Diagnóstico objetivo: «{query}» residual en máscara "
                f"({after_px} px) con piel en máscara {_skin_after:.0%} (antes {_skin_before:.0%}); "
                f"la reconciliación por piel (umbrales de config) considera el objetivo eliminado",
                flush=True,
            )
    except Exception:
        pass
    if skin_ok:
        # v5.1630 - la reconciliación por piel (umbrales de config)
        # considera el objetivo eliminado aunque el residual genérico
        # siga medido: lo restante es piel con mejora medida.
        return False, "skin_accepted"
    if before_px >= min_pixels:
        return True, "remains"
    # Antes el objetivo no llegaba al suelo de ruido: la proporción no
    # significa nada. Un QUITAR que lo hace medible sobre esa misma
    # región lo dejó (o lo pintó), así que el objetivo sigue.
    if int(after_px) >= min_pixels:
        return True, "grew"
    return False, "clean"


def _residual_fraction(value, name, *, positive=False):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or not 0 <= value <= 1
            or (positive and value == 0)):
        raise ValueError(f"edit.{name} debe ser una fracción finita válida")
    return float(value)


def _residual_policy(settings=None):
    """Read measured retry parameters without silently replacing invalid config."""
    settings = selection.load_settings()["edit"] if settings is None else settings
    try:
        threshold = _residual_fraction(
            settings["residual_failure_fraction"], "residual_failure_fraction", positive=True,
        )
        growth = _residual_fraction(
            settings["residual_retry_growth_fraction"], "residual_retry_growth_fraction",
        )
        growth2 = _residual_fraction(
            settings.get(
                "residual_retry_growth_fraction_2",
                settings["residual_retry_growth_fraction"],
            ),
            "residual_retry_growth_fraction_2",
        )
        radius = settings["residual_retry_min_radius_pixels"]
    except KeyError as error:
        raise ValueError(f"Falta edit.{error.args[0]} en editor_selection.json") from error
    if isinstance(radius, bool) or not isinstance(radius, int) or radius < 0:
        raise ValueError("edit.residual_retry_min_radius_pixels debe ser un entero no negativo")
    return threshold, growth, growth2, radius


def _residual_ratio_failed(residual, zone, threshold=None):
    """True when the measured target still covers too much of the edit zone."""
    if residual is None or zone is None:
        return False
    threshold = (
        _residual_policy()[0] if threshold is None
        else _residual_fraction(threshold, "residual_failure_fraction", positive=True)
    )
    before = max(1, int(np.asarray(zone, dtype=bool).sum()))
    return float(residual) / float(before) >= float(threshold)


def _component_split_policy(settings=None):
    """Split policy for multi-part measured zones (config, validated).

    v5.1551 — a named target measured as several separated parts (two
    shoes on two feet) was generated in ONE crop spanning both parts:
    measured 2026-12-12 on the real 2608x4263 photo («sin zapatos»,
    logs/ui_start_20261211_232254.log), the single 1903x2048 crop was
    reduced to 720x768, so each foot worked at thumbnail resolution and
    the three passes (same crop, seed+1/+2) left residual 64 %->51 %.
    Splitting only applies when the measured geometry says the parts are
    far apart: at least two substantial components and the union bbox
    clearly larger than the sum of the part bboxes.
    """
    settings = selection.load_settings()["edit"] if settings is None else settings
    min_share = settings.get("component_split_min_share", 0.10)
    max_components = settings.get("component_split_max_components", 4)
    min_gain = settings.get("component_split_min_bbox_gain", 1.5)
    min_share = _residual_fraction(
        min_share, "component_split_min_share", positive=True)
    if isinstance(max_components, bool) or not isinstance(max_components, int) \
            or max_components < 2:
        raise ValueError(
            "edit.component_split_max_components debe ser un entero >= 2")
    if isinstance(min_gain, bool) or not isinstance(min_gain, (int, float)) \
            or not math.isfinite(float(min_gain)) or float(min_gain) < 1.0:
        # Una ganancia no es una fraccion: la bbox de la union siempre es
        # >= la suma de las partes; el umbral util empieza en 1.
        raise ValueError(
            "edit.component_split_min_bbox_gain debe ser un numero >= 1")
    return min_share, max_components, float(min_gain)


def _split_zone_components(zone, settings=None):
    """Partition a measured zone by connected components, or keep it whole.

    Returns a list of boolean masks covering the zone exactly once:
    the substantial components (each >= min_share of the zone), with
    every smaller fragment assigned to the nearest substantial one.
    Returns ``[zone]`` when the split geometry does not apply (one
    component, too many, or parts too close for their own crops to gain
    resolution), preserving the single-pass behaviour.
    """
    zone = np.asarray(zone, dtype=bool)
    total = int(zone.sum())
    if total == 0:
        return [zone]
    settings = selection.load_settings()["edit"] if settings is None else settings
    min_share, max_components, min_gain = _component_split_policy(settings)
    import cv2
    count, labels, stats, centroids = cv2.connectedComponentsWithStats(
        zone.astype(np.uint8), connectivity=8)
    parts = []
    for label in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[label])
        parts.append({
            "label": label, "area": area, "bbox": (x, y, w, h),
            "centroid": (float(centroids[label][0]), float(centroids[label][1])),
        })
    min_native = settings.get("component_split_min_native_side", 0)
    if isinstance(min_native, bool) or not isinstance(min_native, int) or min_native < 0:
        raise ValueError("edit.component_split_min_native_side debe ser un entero no negativo")
    substantial = [p for p in parts if p["area"] >= min_share * total]
    if len(substantial) < 2 or len(substantial) > max_components:
        return [zone]
    if any(min(p["bbox"][2:]) < min_native for p in substantial):
        print("[ImgEditor] Componentes pequeños: se conserva el contexto conjunto", flush=True)
        return [zone]
    xs = [p["bbox"][0] for p in substantial]
    ys = [p["bbox"][1] for p in substantial]
    xe = [p["bbox"][0] + p["bbox"][2] for p in substantial]
    ye = [p["bbox"][1] + p["bbox"][3] for p in substantial]
    union_area = max(1, (max(xe) - min(xs)) * (max(ye) - min(ys)))
    parts_area = sum(p["bbox"][2] * p["bbox"][3] for p in substantial)
    if parts_area <= 0 or union_area < min_gain * parts_area:
        return [zone]
    masks = []
    for p in substantial:
        masks.append({
            "mask": labels == p["label"],
            "centroid": p["centroid"],
            "area": p["area"],
        })
    substantial_labels = {p["label"] for p in substantial}
    for p in parts:
        if p["label"] in substantial_labels:
            continue
        cx, cy = p["centroid"]
        nearest = min(
            masks,
            key=lambda m: (m["centroid"][0] - cx) ** 2
            + (m["centroid"][1] - cy) ** 2,
        )
        nearest["mask"] |= labels == p["label"]
        nearest["area"] += p["area"]
    masks.sort(key=lambda m: m["area"], reverse=True)
    return [m["mask"] for m in masks]


def _component_prompt_for(component, target_zone, local_prompt, global_prompt):
    """Prompt for one split zone component (v5.1560).

    The local target prompt («Remove the shoes…») describes only the
    named-target crop. When a mixed request joins other measured zones
    into one union zone (e.g. measured clothing for an unmeasured cover
    clause), the split also produces components that do not overlap the
    named target; sending them the local prompt makes the engine invent
    changes in a crop that shows none of the target (measured log
    2026-12-14: the clothing component received the shoes prompt and the
    dress became an invented jacket/white dress with altered hands).
    A component whose majority overlaps the measured target zone keeps
    the local prompt; every other component uses the general prompt of
    the full instruction. No target: always the local/general prompt as
    before (they are the same prompt in that case at the call site).
    """
    if target_zone is None:
        return local_prompt
    comp = np.asarray(component, dtype=bool)
    total = int(comp.sum())
    if total <= 0:
        return global_prompt
    overlap = int((comp & np.asarray(target_zone, dtype=bool)).sum())
    return local_prompt if overlap >= 0.5 * total else global_prompt


def _target_write_margin_px(zone, settings=None):
    """Write ring (px, full resolution) around a named-target zone.

    The measured mask stops at the segmenter's boundary; thin straps
    and soles just outside it are never overwritten, because the
    delivered composite is clipped to the measured zone (measured
    2026-12-12: dark sandal remnants at the toes/heel of a bare foot,
    outside the mask, diagnostics/diag_shoes_big_20261212.py). The ring
    scales with the zone's own size (sqrt of its area), so it is a
    similar relative margin on a thumbnail shoe and a foreground one.
    """
    settings = selection.load_settings()["edit"] if settings is None else settings
    fraction = _residual_fraction(
        settings.get("target_write_margin_fraction", 0.08),
        "target_write_margin_fraction", positive=True,
    )
    area = int(np.asarray(zone, dtype=bool).sum())
    if area <= 0:
        return 0
    return max(0, int(round(fraction * math.sqrt(area))))


def _note_reports_residual_failure(note):
    return bool(note) and TARGET_RESIDUAL_FAIL in str(note)


_RESIDUAL_PX_RE = re.compile(r"\((\d+) px,\s*\d+\s*% de lo medido antes\)")


def _note_residual_pixels(note):
    """Píxeles residuales medidos que la nota reporta (objetivo o ropa).

    v5.1639 — misma cifra que imprime la verificación, para comparar
    antes/después de un reintento también cuando no hay objetivo nombrado.
    """
    if not note:
        return None
    values = [int(value) for value in _RESIDUAL_PX_RE.findall(str(note))]
    return max(values) if values else None


def _retry_improvement_fraction(settings=None):
    """Mejora relativa mínima del residual para considerar útil un reintento."""
    settings = selection.load_settings()["edit"] if settings is None else settings
    return _residual_fraction(
        settings.get("residual_retry_min_improvement_fraction", 0.05),
        "residual_retry_min_improvement_fraction",
    )


# v5.1325 — límites de la comprobación de destrucción corporal, medidos en
# `diagnostics/probe_editor_body_destruction_20261110.py`.
BODY_OUTSIDE_MAX_FRACTION = 0.002
BODY_FLAT_STD_BEFORE = 4.0
BODY_FLAT_STD_AFTER = 1.5
BODY_SKIN_REWRITE_SHARE = 0.15
BODY_SKIN_BLOCK_SHARE = 0.05
BODY_SKIN_MIN_FRACTION = 0.002


def _body_destruction_metrics(original, edited, zone, write_support=None) -> dict:
    """Measure whether a pass destroyed the body instead of editing it.

    v5.1325 — el 2026-11-10 el caso «la mujer debe ir descalza» entregó las
    piernas convertidas en bloques planos y aun así pasó como
    «Integridad visual OK»: la única comprobación miraba caras e identidad.
    Aquí se mide el síntoma real, sin vocabulario y sin motores nuevos:

    - **Fuera de la zona**: píxeles que cambiaron lejos de lo medido. La
      pasada solo puede escribir su zona; el feather y el Poisson viven en
      un anillo alrededor, que se permite.
    - **Piel reescrita**: piel que tenía textura en la foto y queda plana
      (relleno de un color) tras la pasada. Quitar un zapato o una prenda
      cambia piel por piel o ropa por piel, pero no aplana la piel que ya
      estaba: eso es taparla con un bloque.
    """
    if original is None or edited is None or zone is None:
        return {}
    import cv2

    before = np.asarray(original.convert("RGB"))
    after_img = edited.convert("RGB")
    if after_img.size != original.size:
        after_img = after_img.resize(original.size, Image.Resampling.LANCZOS)
    after = np.asarray(after_img)
    mask = np.asarray(zone, dtype=bool)
    if mask.shape != before.shape[:2]:
        mask = np.asarray(
            Image.fromarray(mask.astype(np.uint8) * 255, "L").resize(
                original.size, Image.Resampling.NEAREST)
        ) > 127

    exterior_support = mask
    if write_support is not None:
        exterior_support = np.asarray(write_support, dtype=bool)
        if exterior_support.shape != before.shape[:2]:
            raise ValueError("El soporte de escritura no corresponde a la foto")

    # Mismo criterio a <=1024 px: coste acotado y medidas comparables.
    longest = max(before.shape[:2])
    scale = min(1.0, 1024.0 / float(longest))
    if scale < 1.0:
        size = (max(1, int(round(before.shape[1] * scale))),
                max(1, int(round(before.shape[0] * scale))))
        before_s = cv2.resize(before, size, interpolation=cv2.INTER_AREA)
        after_s = cv2.resize(after, size, interpolation=cv2.INTER_AREA)
        mask_s = cv2.resize(mask.astype(np.uint8), size,
                            interpolation=cv2.INTER_NEAREST) > 0
        exterior_s = cv2.resize(exterior_support.astype(np.uint8), size,
                                interpolation=cv2.INTER_NEAREST) > 0
    else:
        before_s, after_s, mask_s = before, after, mask
        exterior_s = exterior_support
    if mask_s.shape != before_s.shape[:2]:
        return {}

    total = float(before_s.shape[0] * before_s.shape[1])
    diff = np.abs(after_s.astype(np.int16) - before_s.astype(np.int16)).max(axis=2)
    radius = max(8, int(round(min(before_s.shape[:2]) * 0.03)))
    kernel = cv2.getStructuringElement(
        cv2.MORPH_ELLIPSE, (radius * 2 + 1, radius * 2 + 1),
    )
    allowed = cv2.dilate(exterior_s.astype(np.uint8), kernel) > 0
    outside = (~allowed) & (diff > 12)

    from roop.img_editor.img_editor_manager import _skin_pixels
    skin = _skin_pixels(before_s) & mask_s
    skin_px = int(skin.sum())
    rewritten_px = 0
    rewritten_largest = 0
    if skin_px >= max(400, int(BODY_SKIN_MIN_FRACTION * total)):
        gray_before = cv2.cvtColor(before_s, cv2.COLOR_RGB2GRAY).astype(np.float32)
        gray_after = cv2.cvtColor(after_s, cv2.COLOR_RGB2GRAY).astype(np.float32)

        def _local_std(gray):
            mean = cv2.blur(gray, (9, 9))
            square = cv2.blur(gray * gray, (9, 9))
            return np.sqrt(np.maximum(square - mean * mean, 0.0))

        textured = _local_std(gray_before) >= BODY_FLAT_STD_BEFORE
        flattened = _local_std(gray_after) <= BODY_FLAT_STD_AFTER
        rewritten = skin & textured & flattened & (diff > 12)
        rewritten_px = int(rewritten.sum())
        if rewritten_px:
            # v5.1325 — un bloque tapado es CONTIGUO; un cuerpo regenerado
            # suaviza la piel de forma difusa. Exigir un componente grande
            # evita rechazar un «desnudo» legítimo por pérdida de grano.
            count, _, stats, _ = cv2.connectedComponentsWithStats(
                rewritten.astype(np.uint8), connectivity=8,
            )
            if count > 1:
                rewritten_largest = int(stats[1:, cv2.CC_STAT_AREA].max())

    return {
        "outside_px": int(outside.sum()),
        "outside_fraction": float(outside.sum()) / max(1.0, total),
        "skin_px": skin_px,
        "rewritten_px": rewritten_px,
        "rewritten_fraction": float(rewritten_px) / max(1, skin_px),
        "rewritten_largest": rewritten_largest,
        "rewritten_largest_fraction": float(rewritten_largest) / max(1, skin_px),
    }


def _body_destruction_reason(original, edited, zone, write_support=None) -> str:
    """Empty when the pass kept the body; the measured reason when it did not."""
    metrics = _body_destruction_metrics(original, edited, zone, write_support=write_support)
    if not metrics:
        return ""
    if metrics["outside_fraction"] > BODY_OUTSIDE_MAX_FRACTION:
        return (
            f"escribió {metrics['outside_px']} px fuera de la zona medida "
            f"({metrics['outside_fraction']:.1%} de la foto)"
        )
    if (metrics["rewritten_fraction"] >= BODY_SKIN_REWRITE_SHARE
            and metrics["rewritten_largest_fraction"] >= BODY_SKIN_BLOCK_SHARE):
        return (
            f"la piel con textura quedó plana en {metrics['rewritten_px']} px "
            f"({metrics['rewritten_fraction']:.0%} de la piel de la zona, "
            f"bloque contiguo de {metrics['rewritten_largest_fraction']:.0%}): "
            "el cuerpo se tapó en vez de editarse"
        )
    return ""


def _seam_policy(settings=None):
    """Umbrales de costura de pegado (config validada, `seam_verification`)."""
    settings = selection.load_settings()["edit"] if settings is None else settings
    raw = settings.get("seam_verification") if isinstance(settings, dict) else None
    if not isinstance(raw, dict):
        raise ValueError("Falta edit.seam_verification en editor_selection.json")

    def _level(name):
        value = raw[name]
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value < 0):
            raise ValueError(f"edit.seam_verification.{name} debe ser un nivel finito no negativo")
        return float(value)

    min_pairs = raw["min_pairs"]
    if isinstance(min_pairs, bool) or not isinstance(min_pairs, int) or min_pairs <= 0:
        raise ValueError("edit.seam_verification.min_pairs debe ser un entero positivo")
    return {
        "median_ratio_min": _level("median_ratio_min"),
        "mean_ratio_min": _level("mean_ratio_min"),
        "median_delta_min": _level("median_delta_min"),
        "min_pairs": min_pairs,
        "step_floor": _level("step_floor"),
    }


def _paste_seam_metrics(original, delivered, zone, settings=None):
    """Paso a través del contorno de la zona: original frente a entrega.

    v5.1581 — medido 2026-12-15 sobre la sesión 13:41: la entrega
    1797339778 pegó un parche con costura recta visible (bikini de la
    mujer recortado por la silueta de la niña) y se aceptó por piel
    (30 %→90 %) porque ninguna verificación mira el borde. La medida:
    pares de píxeles interior/exterior a través del MISMO contorno en
    ambas fotos; una costura de pegado multiplica el paso donde el
    contorno original era suave, mientras el contenido regenerado
    alineado conserva el paso natural del contorno. Devuelve None sin
    pares suficientes: sin medida no hay veredicto.
    """
    if original is None or delivered is None or zone is None:
        return None
    policy = _seam_policy(settings)
    import cv2

    before = np.asarray(original.convert("RGB"))
    after_img = delivered.convert("RGB")
    if after_img.size != original.size:
        after_img = after_img.resize(original.size, Image.Resampling.LANCZOS)
    after = np.asarray(after_img)
    mask = np.asarray(zone, dtype=bool)
    if mask.shape != before.shape[:2]:
        mask = np.asarray(
            Image.fromarray(mask.astype(np.uint8) * 255, "L").resize(
                original.size, Image.Resampling.NEAREST)
        ) > 127
    longest = max(before.shape[:2])
    scale = min(1.0, 1024.0 / float(longest))
    if scale < 1.0:
        size = (max(1, int(round(before.shape[1] * scale))),
                max(1, int(round(before.shape[0] * scale))))
        before = cv2.resize(before, size, interpolation=cv2.INTER_AREA)
        after = cv2.resize(after, size, interpolation=cv2.INTER_AREA)
        mask = cv2.resize(mask.astype(np.uint8), size,
                          interpolation=cv2.INTER_NEAREST) > 0
    height, width = mask.shape
    inside_parts = []
    outside_parts = []
    for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        shifted = np.roll(np.roll(mask, dy, axis=0), dx, axis=1)
        boundary = mask & ~shifted
        ys, xs = np.nonzero(boundary)
        oy, ox = ys - dy, xs - dx
        valid = (oy >= 0) & (oy < height) & (ox >= 0) & (ox < width)
        if not valid.any():
            continue
        inside_parts.append(np.stack([ys[valid], xs[valid]], axis=1))
        outside_parts.append(np.stack([oy[valid], ox[valid]], axis=1))
    if not inside_parts:
        return None
    inside_px = np.concatenate(inside_parts)
    outside_px = np.concatenate(outside_parts)
    if len(inside_px) < policy["min_pairs"]:
        return None

    def _steps(arr):
        return np.abs(
            arr[inside_px[:, 0], inside_px[:, 1]].astype(np.int16)
            - arr[outside_px[:, 0], outside_px[:, 1]].astype(np.int16)
        ).max(axis=1)

    before_steps = _steps(before)
    after_steps = _steps(after)
    floor = policy["step_floor"]
    metrics = {
        "pairs": int(len(inside_px)),
        "before_mean": float(before_steps.mean()),
        "after_mean": float(after_steps.mean()),
        "before_median": float(np.median(before_steps)),
        "after_median": float(np.median(after_steps)),
    }
    metrics["mean_ratio"] = metrics["after_mean"] / max(metrics["before_mean"], floor)
    metrics["median_ratio"] = metrics["after_median"] / max(metrics["before_median"], floor)
    metrics["median_delta"] = metrics["after_median"] - metrics["before_median"]
    return metrics


def _paste_seam_reason(original, delivered, zone, settings=None) -> str:
    """Razón de rechazo si el pegado deja costura medida; vacía si encaja."""
    metrics = _paste_seam_metrics(original, delivered, zone, settings)
    if not metrics:
        return ""
    policy = _seam_policy(settings)
    if (metrics["median_ratio"] >= policy["median_ratio_min"]
            and metrics["mean_ratio"] >= policy["mean_ratio_min"]
            and metrics["median_delta"] >= policy["median_delta_min"]):
        return (
            f"costura de pegado en el contorno de la zona: paso mediano "
            f"{metrics['before_median']:.1f}→{metrics['after_median']:.1f} "
            f"(ratio {metrics['median_ratio']:.2f}, media "
            f"{metrics['mean_ratio']:.2f}, {metrics['pairs']} pares): "
            "el parche no encaja con la foto alrededor"
        )
    return ""


_FACE_DET_MODEL = None


def _face_boxes_cpu(image):
    """Face boxes (x1, y1, x2, y2) on CPU with the buffalo_l detector.

    Same detector and threshold the head-exclusion fallback above already
    uses inline; cached here because the scale guard runs it on the crop
    and on the motor patch for every zone pass. Raises on failure: the
    caller treats "could not measure" as "no verdict", never as a pass or
    a rejection invented from nothing.
    """
    global _FACE_DET_MODEL
    import cv2

    if _FACE_DET_MODEL is None:
        from insightface.model_zoo import get_model

        model = get_model(
            str(Path(__file__).resolve().parents[3]
                / "models" / "buffalo_l" / "det_10g.onnx"),
            providers=["CPUExecutionProvider"],
        )
        model.prepare(ctx_id=-1, input_size=(1024, 1024), det_thresh=0.5)
        _FACE_DET_MODEL = model
    bgr = cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2BGR)
    boxes, _scores = _FACE_DET_MODEL.detect(bgr)
    if boxes is None:
        return []
    return [
        (float(box[0]), float(box[1]), float(box[2]), float(box[3]))
        for box in boxes
    ]


def _regenerated_scale_reason(crop, raw_patch, write_crop, settings):
    """Empty when the motor kept the subject's scale inside the crop.

    v5.1525 — measured on logs/ui_start_20261210_185627.log: two described
    passes were saved as «Validación visual OK» (edit_1796925914 «ropa
    interior» and edit_1796926441 «desnuda») while the delivered zone held
    a miniature regenerated person. Skin share and clothing residual both
    pass on a miniature (it is skin, wearing little), and the crop paste
    contract only writes the measured zone, so nothing downstream saw the
    shrink. The signature is geometric: a face written inside the zone
    that matches no face of the photo, or the matched face regenerated at
    a fraction of its photographed area. Faces outside the written zone
    are context the paste discards, so they never reject.
    """
    try:
        min_area_ratio = _residual_fraction(
            settings["regenerated_face_min_area_ratio"],
            "regenerated_face_min_area_ratio", positive=True,
        )
        match_fraction = settings["regenerated_face_match_fraction"]
        if (isinstance(match_fraction, bool)
                or not isinstance(match_fraction, (int, float))
                or not math.isfinite(match_fraction)
                or not 0 < match_fraction <= 4):
            raise ValueError(
                "edit.regenerated_face_match_fraction debe ser una fracción "
                "finita válida"
            )
        min_side = settings["regenerated_face_min_side_px"]
        if isinstance(min_side, bool) or not isinstance(min_side, int) or min_side < 0:
            raise ValueError(
                "edit.regenerated_face_min_side_px debe ser un entero no negativo"
            )
    except KeyError as error:
        raise ValueError(
            f"Falta edit.{error.args[0]} en editor_selection.json"
        ) from error

    def _usable(boxes):
        kept = []
        for x1, y1, x2, y2 in boxes:
            width, height = x2 - x1, y2 - y1
            if width <= 0 or height <= 0:
                continue
            if min(width, height) < min_side:
                continue
            kept.append((x1, y1, x2, y2))
        return kept

    def _inside(box, mask):
        cy = int(round((box[1] + box[3]) * 0.5))
        cx = int(round((box[0] + box[2]) * 0.5))
        cy = min(max(cy, 0), mask.shape[0] - 1)
        cx = min(max(cx, 0), mask.shape[1] - 1)
        return bool(mask[cy, cx])

    mask = np.asarray(write_crop, dtype=bool)
    if mask.shape != (crop.height, crop.width) or not mask.any():
        return ""
    original_faces = _usable(_face_boxes_cpu(crop))
    generated_faces = _usable(_face_boxes_cpu(raw_patch))
    for gen in generated_faces:
        gc_x = (gen[0] + gen[2]) * 0.5
        gc_y = (gen[1] + gen[3]) * 0.5
        gen_area = (gen[2] - gen[0]) * (gen[3] - gen[1])
        matched = None
        matched_distance = None
        for orig in original_faces:
            oc_x = (orig[0] + orig[2]) * 0.5
            oc_y = (orig[1] + orig[3]) * 0.5
            side = max(orig[2] - orig[0], orig[3] - orig[1])
            distance = math.hypot(gc_x - oc_x, gc_y - oc_y)
            if distance <= float(match_fraction) * side and (
                    matched_distance is None or distance < matched_distance):
                matched = orig
                matched_distance = distance
        if matched is not None:
            orig_area = (matched[2] - matched[0]) * (matched[3] - matched[1])
            in_zone = _inside(gen, mask) or _inside(matched, mask)
            if in_zone and gen_area < min_area_ratio * orig_area:
                return (
                    f"la cara de la zona se regeneró a otra escala "
                    f"({gen_area:.0f} px frente a {orig_area:.0f} px de la foto)"
                )
        elif _inside(gen, mask):
            return (
                "aparece una cara nueva dentro de la zona medida "
                "(sujeto regenerado a otra escala)"
            )
    return ""


def _expand_zone_within_support(zone, support, grow_frac=None):
    """Grow a measured target inside its support without naming garments.

    The zone the model regenerates is measured, never a word list: the
    clothing segmenter locates the garments of the photo and they are
    intersected with the measured selection. Returns None when the garments
    cannot be located, so the caller falls back to the measured support.

    v5.1336: `grow_frac` es el factor de crecimiento REAL (antes se pasaba
    por dos validaciones con nombres distintos y `growth2` se calculaba sin
    usarse nunca). El radio efectivo es `max(minimum_radius, span*factor)`:
    con una zona pequeña el `minimum_radius` domina y dos factores
    distintos producen la MISMA máscara.
    """
    import cv2

    threshold, growth, growth2, minimum_radius = _residual_policy()
    if grow_frac is not None:
        growth = _residual_fraction(grow_frac, "residual_retry_growth_fraction")
    z = np.asarray(zone, dtype=bool)
    if support is None:
        s = np.ones_like(z, dtype=bool)
    else:
        s = np.asarray(support, dtype=bool)
        if s.shape != z.shape:
            return z
    ys, xs = np.nonzero(z)
    if not xs.size:
        return z
    span = max(int(ys.max() - ys.min() + 1), int(xs.max() - xs.min() + 1))
    radius = max(minimum_radius, int(round(span * growth)))
    # v5.1518: dilación por transformada de distancia, no por kernel. Con
    # span ~3000 px el radio era ~1050 px y un kernel elíptico de 2101x2101
    # sobre 12 Mpx dejaba la petición quemando CPU minutos sin escribir
    # nada tras la verificación (log 2026-12-10 15:53, foto 2814x4263). La
    # transformada euclídea da el mismo disco con coste lineal.
    distance = cv2.distanceTransform((~z).astype(np.uint8), cv2.DIST_L2, 5)
    grown = distance <= float(radius)
    return grown & s


def _vision_zone_pass(manager, client, image, zone, support, prompt,
                      negative_prompt, seed, settings, progress_callback,
                      cancel_check, recipe=None, label="motor con visión",
                      analysis=None, faces=None, is_vision_zone=True,
                      target_query="", verify_zone=None,
                      check_clothing_residual=False, check_state_skin=False,
                      reference_image=None,
                      no_hole=False, auto_cover=True, write_mask=None,
                      protected_mask=None, subject_query="",
                      restore_background=False, write_recorder=None,
                      partial_removal=False):
    """Measured zone on the vision engine, at the person's own resolution.

    Measured on the user's photo (2026-10-26, nine real renders, seed
    424242): Kontext answers the measured garment zone with ANOTHER garment
    - a leopard body, an orange top, two red bikinis, a green swimsuit -
    at denoise 0.80-1.00, guidance 3.5/4.6, with the affirmative end state
    and at twice the resolution. In the whole 640x640 frame the woman is
    ~250x540 px, so the garment zone has almost no latent room: the fabric
    is re-resolved as fabric whatever the text says. The vision engine does
    remove it, and on the crop of the person (768 px, 480x768) it keeps the
    pose (silhouette IoU 0.93) with the exterior at 0 px. The crop is the
    measured zone with the configured context, never a fixed box.

    Returns the composed photo; the caller keeps the measured zone as its
    support, so nothing outside it is written.
    """
    if target_query:
        _residual_policy(settings)
        _residual_skin_policy(settings)
    if recipe is None:
        recipe = {"steps": 12, "guidance": 1.0, "denoise": 1.0, "no_kontext": True}
    source_reference = recipe.get("regional_reference") == "source"
    native_finish = recipe.get("regional_finish") == "native"
    zone = np.asarray(zone, dtype=bool).copy()
    if protected_mask is not None:
        protected_mask = np.asarray(protected_mask, dtype=bool)
        if protected_mask.shape != zone.shape:
            return None, "la protección no corresponde a la zona medida"
        zone &= ~protected_mask
    if support is not None:
        measured_support = np.asarray(support, dtype=bool)
        if measured_support.shape != zone.shape:
            return None, "el soporte medido no corresponde a la zona"
        # v5.1541 — un objetivo con nombre ya está medido sobre la
        # foto (máscara del objeto + componentes completos). Recortarlo
        # con la silueta de la persona vuelve a perder el miembro
        # extendido que el segmentador de persona no dibuja (medido el
        # 2026-12-11: media de la pierna fuera del soporte, 4 % de
        # residual falso). El recorte por silueta se mantiene para
        # zonas de estado/cuerpo, donde el soporte sí es el contrato.
        if not target_query:
            zone &= measured_support
    region = support if support is not None else zone
    # Save original clothing zone for crop positioning and mask
    original_zone = np.asarray(zone, dtype=bool).copy()
    # Crop from clothing zone (measured size), matching _kontext_zone_pass behavior
    crop_source = original_zone
    # FIX para evitar que la cabeza (con pelo) quede dentro del recorte: usar la
    # zona SIN la cabeza para calcular el box, de forma que el modelo no vea la
    # cabeza en el frame del crop aunque la máscara de generación la excluya.
    # La cabeza puede estar en zone antes de la resta de _head_with_hair en
    # _measured_clothing_zone, así que aplicamos la misma lógica aquí.
    zone_no_head = zone.copy()
    # Siempre intentar eliminar la cabeza, tanto con análisis como sin él.
    # Si hay regiones de cabeza en el análisis, usarlas directamente.
    if analysis is not None:
        for region in analysis.regions:
            if region.kind == "head" and isinstance(region.mask, Image.Image):
                head = np.asarray(region.mask.convert("L")) > 127
                if head.shape == zone.shape:
                    zone_no_head = zone_no_head & ~_head_with_hair(head, support)
    # Sin análisis (ruta "Sin selección"): usar las caras detectadas si hay,
    # si no, detectar caras automáticamente para eliminar la cabeza del zona.
    elif faces is not None and len(faces) > 0:
        for face in faces:
            box = face.bbox
            head_box = np.array([
                max(0, box[0]),
                max(0, box[1]),
                min(zone.shape[1], box[0] + box[2] * 0.9),  # 90% del ancho = cabeza
                min(zone.shape[0], box[1] + box[3] * 0.7)   # 70% del alto = parte superior
            ])
            if head_box[2] > head_box[0] and head_box[3] > head_box[1]:
                head_mask = np.zeros(zone.shape, dtype=bool)
                head_mask[int(head_box[1]):int(head_box[3]),
                          int(head_box[0]):int(head_box[2])] = True
                zone_no_head = zone_no_head & ~head_mask
    else:
        # Sin caras detectadas: intentar detectar caras automáticamente
        # para eliminar la cabeza del zona de edición.
        try:
            from insightface.model_zoo import get_model
            import cv2 as _cv2
            import numpy as _np
            det_model = get_model(
                str(Path(__file__).resolve().parents[3] / "models" / "buffalo_l" / "det_10g.onnx"),
                providers=["CPUExecutionProvider"]
            )
            det_model.prepare(ctx_id=-1, input_size=(1024, 1024), det_thresh=0.5)
            bgr = _cv2.cvtColor(_np.asarray(image.convert("RGB")), _cv2.COLOR_RGB2BGR)
            boxes, _ = det_model.detect(bgr)
            del det_model
            if boxes is not None:
                for box in boxes:
                    x1f, y1f, x2f, y2f = box[:4]
                    head_box = _np.array([
                        max(0, x1f),
                        max(0, y1f),
                        min(zone.shape[1], x1f + (x2f - x1f) * 0.9),
                        min(zone.shape[0], y1f + (y2f - y1f) * 0.7),
                    ])
                    if head_box[2] > head_box[0] and head_box[3] > head_box[1]:
                        head_mask = _np.zeros(zone.shape, dtype=bool)
                        head_mask[int(head_box[1]):int(head_box[3]),
                                  int(head_box[0]):int(head_box[2])] = True
                        zone_no_head = zone_no_head & ~head_mask
        except Exception:
            # Si no se pueden detectar caras, dejar zone_no_head como está (con cabeza)
            pass
    # Usar la zona sin cabeza para la máscara de generación, pero el soporte (persona) para posicionar el crop
    ys, xs = np.nonzero(crop_source)
    if not xs.size:
        ys, xs = np.nonzero(original_zone)
    if not xs.size:
        return None, "la zona medida no tiene píxeles"
    x1, y1, x2, y2 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
    context = float(settings.get("crop_context_fraction", 0.35))
    if not math.isfinite(context) or context < 0:
        return None, "contexto de recorte inválido"
    # v5.1563 — contexto simétrico desde el lado mayor (ver _zone_crop_box).
    box = _zone_crop_box(x1, y1, x2, y2, image.width, image.height, context)
    # v5.1552 — un uncover de cuerpo/ropa sin objetivo nombrado también
    # necesita la vista cubierta: sin ella el motor repinta la prenda que
    # ve (logs/ui_start_20261212_012117.log: 63 % y 62 % de ropa residual
    # en dos pasadas de 24). La señal sale del flag medido, no del texto.
    _cover_measured_clothing = bool(
        check_clothing_residual and _uncover_cover_enabled())
    _cover_mask = zone
    _garment_fallback = np.zeros_like(zone)
    if _cover_measured_clothing and not target_query:
        # Cubrir solo la ropa que el segmentador mide DENTRO de la zona
        # (ver `_measured_clothing_cover_mask`): en una zona de cuerpo la
        # ropa convive con piel y cubrirla entera borraría brazos y piernas.
        _cover_mask = _measured_clothing_cover_mask(manager, image, zone)
        if _cover_mask is None:
            # v5.1572 — sin medición del segmentador de ropa, los
            # componentes no-piel que la zona medida ya cubre en su
            # mayor parte (el zapato bajo la zona «descalza») son la
            # prenda medida: entran enteros en cubierta, generación y
            # escritura. Log 15/12: sin esto, el motor repintaba la
            # silueta del zapato y las puntas quedaban intactas.
            _garment_fallback = _uncover_garment_components(
                zone_no_head, _skin_pixels(np.asarray(image.convert("RGB"))),
                support)
            if _garment_fallback.any():
                _cover_mask = _garment_fallback
                zone = zone | _garment_fallback
                zone_no_head = zone_no_head | _garment_fallback
                original_zone = original_zone | _garment_fallback
                print(
                    "[ImgEditor] Cubierta de uncover por componentes "
                    f"medidas: {int(_garment_fallback.sum())} px de prenda "
                    "dentro de la zona",
                    flush=True,
                )
            else:
                print(
                    "[ImgEditor] Cubierta de uncover omitida: el segmentador no "
                    "mide ropa dentro de la zona",
                    flush=True,
                )
    if (_cover_mask is not None
            and (target_query or _cover_measured_clothing)
            and reference_image is None and auto_cover and not source_reference):
        # v5.1318 — superficie cubierta automática en un QUITAR: Qwen repite
        # la superficie que ve en la foto, así que se le enseña la zona ya
        # pintada con el color de alrededor (el objeto no está). Medido en el
        # caso real «la mujer debe ir sin zapatos» (2026-11-07,
        # diagnostics/out/shoe_removal_variants_20261107): residuo del 26 %
        # con cubierta (PASS, umbral 40 %) vs 74 % sin ella. Sin cubierta
        # el motor devolvía el zapato pintado; ver también write_zone.
        try:
            # v5.1538 — primero relleno LaMa real (textura del entorno,
            # sin la forma del objeto); la cubierta plana por mediana
            # deja un parche con la silueta del objetivo y el modelo lo
            # repinta (medido 2026-12-11: residual 73 %→86 %→33 % con
            # cubierta plana aplicada en las 3 pasadas). Sin LaMa
            # disponible se conserva la cubierta por mediana.
            covered_full = None
            _used_lama = False
            try:
                from roop.img_editor.lama_inpaint import (
                    is_available as _lama_available,
                    lama_inpaint as _lama_inpaint,
                )

                if _lama_available():
                    # v5.1551 — LaMa sobre el RECORTE de la zona, no sobre
                    # la foto entera: big-lama recibe un lienzo 512x512 y
                    # sobre una foto 2608x4263 el objetivo ocupaba ~20 px
                    # de ese lienzo (relleno borroso con la silueta del
                    # objeto, medido 2026-12-12). Sobre el recorte —y más
                    # con las pasadas por componente— el relleno conserva
                    # la textura del entorno cercano al objetivo.
                    _crop_mask = np.asarray(_cover_mask, dtype=np.uint8)[
                        box[1]:box[3], box[0]:box[2]]
                    _filled_crop = _lama_inpaint(
                        image.crop(box),
                        Image.fromarray(_crop_mask * 255, "L"),
                    )
                    if _filled_crop is not None:
                        covered_full = image.copy()
                        covered_full.paste(_filled_crop, box)
                    _used_lama = covered_full is not None
            except Exception:
                covered_full = None
                _used_lama = False
            if covered_full is None:
                covered_full = manager._covered_surface_view(
                    image,
                    Image.fromarray(
                        np.asarray(_cover_mask, dtype=np.uint8) * 255, "L"),
                    Image.fromarray(
                        np.asarray(support, dtype=bool).astype(np.uint8) * 255, "L"),
                )
            if covered_full is not None:
                reference_image = covered_full.crop(box)
                _covered_target = (
                    f"«{target_query}»" if target_query
                    else "la ropa medida")
                print(
                    "[ImgEditor] Superficie "
                    + ("rellenada con LaMa" if _used_lama else "cubierta")
                    + f" para Qwen: {_covered_target} no "
                    "se le enseña",
                    flush=True,
                )
        except Exception:
            reference_image = None
    minimum = max(64, int(settings.get("minimum_reference_side", 64)))
    maximum = max(minimum, int(settings.get("maximum_reference_side", 768)))
    crop = image.crop(box)
    scale = maximum / max(1, max(crop.size))
    size = (max(minimum, int(round(crop.width * scale / 16)) * 16),
            max(minimum, int(round(crop.height * scale / 16)) * 16))
    crop_big = crop.resize(size, Image.Resampling.LANCZOS)
    # FIX: la máscara de generación usa zone_no_head (sin cabeza),
    # no la zone original, para que no se edite la cara.
    zone_crop = np.asarray(zone_no_head, dtype=bool)[box[1]:box[3], box[0]:box[2]]
    if not zone_crop.any():
        # Fallback: si la zona sin cabeza está vacía, usar la original
        zone_crop = np.asarray(zone, dtype=bool)[box[1]:box[3], box[0]:box[2]]
    if not zone_crop.any():
        return None, "la zona medida quedó fuera del recorte"
    # v5.1551 — anillo (px a resolucion completa) que la escritura de un
    # objetivo nombrado puede pisar fuera de la mascara medida; ver
    # `_target_write_margin_px`.
    _target_margin_px = (
        _target_write_margin_px(zone, settings) if target_query else 0)
    zone_big = np.asarray(
        Image.fromarray(zone_crop.astype(np.uint8) * 255, "L").resize(
            size, Image.Resampling.NEAREST)
    ) > 127
    if target_query and _target_margin_px:
        # La mascara de generacion crece el mismo anillo (a la escala del
        # recorte entregado al motor): sin el, el muestreador conserva el
        # latente original justo donde quedan las correas finas.
        _margin_gen = max(
            1, int(round(_target_margin_px * size[0] / max(1, crop.width))))
        zone_big = _dilate(zone_big, _margin_gen)
    if no_hole:
        # v5.1318 — sin agujero: el modelo transforma el recorte entero (un
        # agujero con forma de objeto se rellena con otro objeto) y la
        # escritura sigue limitada a la zona medida, así que el resto de la
        # foto queda píxel a píxel. Misma opción que `_kontext_zone_pass`.
        zone_big = np.ones((size[1], size[0]), dtype=bool)
    if protected_mask is not None:
        protected_big = np.asarray(Image.fromarray(
            protected_mask[box[1]:box[3], box[0]:box[2]].astype(np.uint8) * 255,
            "L").resize(size, Image.Resampling.NEAREST)) > 127
        zone_big &= ~protected_big
    # Compute write_zone (same logic as _kontext_zone_pass)
    skin = _skin_pixels(np.asarray(image.convert("RGB")))
    garment = zone & ~skin
    if target_query:
        # v5.1318 — la zona medida ES el objeto que hay que quitar: la guarda
        # de color de piel no puede protegerlo. Medido sobre la foto real del
        # caso «sin zapatos» (2026-11-07, diagnostics/out/
        # shoe_removal_variants_20261107): _skin_pixels clasifica 4248 de los
        # 6575 px de la zona (64,6 %) como piel —suela y flores tienen tono
        # cálido—, write_zone se quedaba en 2327 px de CONTORNO y se escribía
        # el suelo alrededor mientras el calzado quedaba intacto: 0 de 4248 px
        # cambiados en las cuatro variantes de render. Kontext ya escribía la
        # zona entera (write_mask=target_zone); con visión, la misma medida.
        # v5.1551 — mas el anillo de `_target_write_margin_px`: la mascara
        # medida deja fuera correas/suelas finas junto al borde y, sin
        # anillo, el compuesto final las devolvia intactas (medido
        # 2026-12-12: restos oscuros junto a dedos/talon ya descalzos).
        write_zone = (
            _dilate(zone, _target_margin_px) if _target_margin_px else zone)
    elif check_clothing_residual or check_state_skin:
        # State/uncover verifications operate on the whole measured support.
        # Protecting only non-skin pixels leaves exposed clothing residual
        # untouched by the write contract and makes a weak visual output pass.
        write_zone = zone
    else:
        write_zone = (zone & ~skin) if (skin is not None and skin.any() and int(garment.sum()) >= 400) else zone
    if write_mask is not None:
        # v5.1323 — un reintento con la zona ampliada solo puede ESCRIBIR lo
        # que el segmentador midió al principio. El recorte mayor le da al
        # motor contexto y resolución, pero los píxeles nuevos no son el
        # objeto: escribirlos inventa contenido en la pierna o en el fondo
        # (log 2026-11-10: 18848 → 81345 px y el cuerpo reescrito).
        measured_write = np.asarray(write_mask, dtype=bool)
        if measured_write.shape == write_zone.shape:
            if target_query and _target_margin_px:
                # v5.1551 — el limite de lo medido lleva el mismo anillo
                # de escritura que la zona (si no, el reintento recortaria
                # el anillo que la primera pasada si puede escribir).
                measured_write = _dilate(measured_write, _target_margin_px)
            write_zone = write_zone & measured_write
    if protected_mask is not None:
        write_zone &= ~protected_mask
    print(
        f"[ImgEditor] Sin selección: {label} en el recorte de la "
        f"zona medida {crop.size} → {size}, denoise="
        f"{float(recipe.get('denoise', 1.0)):.2f}",
        flush=True,
    )
    manager._release_local_gpu_before_comfy()
    # v5.1537 — con vista cubierta, la imagen de generación ES la
    # cubierta, no la foto original. Medido el 2026-12-11 («sin
    # zapatos», v5.1536): la cubierta tapaba latente y referencia pero
    # image1 seguía siendo el recorte con los zapatos, y el modelo los
    # repintaba (residual 34 %→46 %→47 % con cubierta aplicada en las
    # tres pasadas). Sin referencia duplicada: el latente sale de la
    # misma imagen cubierta.
    if reference_image is not None:
        generation_image = reference_image.resize(
            size, Image.Resampling.LANCZOS,
        )
        reference_image = None
    else:
        generation_image = crop_big
    if source_reference:
        generation_image = image
    generate_options = {
        "prompt": recipe["source_prompt"] if source_reference else prompt,
        "negative_prompt": negative_prompt,
        "num_inference_steps": int(recipe.get("steps", 12)),
        "guidance_scale": float(recipe.get("guidance", 1.0)),
        "denoise": float(recipe.get("denoise", 1.0)),
        "seed": seed,
        "progress_callback": progress_callback,
        "prompt_authority": True,
        "no_kontext": bool(recipe.get("no_kontext", True)),
        "image": generation_image,
        "mask_image": Image.fromarray(zone_big.astype(np.uint8) * 255, "L"),
        # v5.1318 — superficie cubierta opcional: Qwen repite lo que ve en
        # image1, así que para QUITAR un objeto la vista cubierta (la zona
        # pintada con el color de alrededor) evita que el motor vuelva a
        # pintar el objeto que debe desaparecer. Sin referencia se conserva
        # el comportamiento anterior.
        "reference_image": reference_image,
        "keep_source_pixels": True,
        "preserve_frame": True,
        "cancel_check": cancel_check,
    }
    if source_reference:
        generate_options.pop("mask_image", None)
    if recipe.get("kontext_img2img_denoise") is not None:
        generate_options["kontext_img2img_denoise"] = float(
            recipe["kontext_img2img_denoise"])
    # v5.1345d — el `steps` de la receta se ignoraba en Turbo: sin `step_cap`
    # el cliente cae a 12. Medido 2026-11-13 (log «sin ropa»/«desnuda»): la
    # pasada corporal iba a 12 pasos aunque la receta pidiera más, y el modelo
    # no completaba la instrucción. El presupuesto de pasos se forwardea
    # siempre; el cliente lo acota a 4..28.
    try:
        generate_options["step_cap"] = int(recipe.get("steps", 12) or 12)
    except (TypeError, ValueError):
        generate_options["step_cap"] = 12
    generated, note = client.generate(**generate_options)
    if cancel_check and cancel_check():
        return None, "Cancelado"
    if generated is None or generated.image is None:
        return None, f"el motor no produjo una imagen: {note}"
    import cv2
    if source_reference:
        patch = generated.image.convert("RGB").resize(image.size, Image.Resampling.LANCZOS).crop(box)
    else:
        patch = generated.image.convert("RGB").resize(crop.size, Image.Resampling.LANCZOS)
    # v5.1353 — copia sin armonizar: la verificación del estado mide lo que
    # produjo el MOTOR. La armonización de tono puede bajar la piel ~29 niveles
    # (log 2026-11-13 23:21) y `_skin_pixels` la lee como no-piel, disparando
    # un reintento de 60 s por un artefacto del post-proceso.
    raw_patch = patch.copy()
    _debug_dump("raw_patch", raw_patch)
    write_crop = write_zone[box[1]:box[3], box[0]:box[2]]
    if not write_crop.any():
        write_crop = zone_crop
    # v5.1253 — el parche se escribe sobre la ZONA MEDIDA (la ropa), no sobre
    # todo el agujero: el antebrazo delante de la prenda vuelve de la foto
    # original. La máscara del pegado es la write_zone, no el agujero entero.
    # v5.1564 — referencia de tono: piel expuesta del soporte medido
    # (como ya hacia la pasada Kontext), no el anillo, que junto a los
    # pies es suelo calido clasificado como piel (ver _harmonize_patch).
    if not native_finish:
        patch = _harmonize_patch(
            patch, image, box, write_crop, skin, ring_px=28, person_mask=support,
            harmonize_background=not restore_background,
        )
    if restore_background and not native_finish:
        from roop.img_editor.object_grounding import compose_local_subject_surface

        patch, composition_note = compose_local_subject_surface(
            manager, patch, raw_patch, image, box, write_crop, subject_query, settings,
        )
        if composition_note:
            note = f"{note} | {composition_note}"
    soft_zone = Image.fromarray(write_crop.astype(np.uint8) * 255, "L")
    # Larger feathering for vision zone clothing edges
    radius = max(4, min(10, int(min(crop.size) * 0.03))) if is_vision_zone else max(2, min(6, int(min(crop.size) * 0.02)))
    # El feather va hacia FUERA de la zona medida, nunca hacia dentro.
    #
    # El anterior era un blur simétrico con `feathered[~write_crop] = 0`, que
    # descarta justo la mitad que sangra hacia fuera y se queda con la que
    # erosiona hacia dentro: en el borde la FOTO ORIGINAL entraba al 50 % y se
    # desvanecía hacia dentro en ~4 px. En un «quitar» eso resucita lo que hay
    # que quitar. Medido en edit_1793348045 («la mujer debe ir sin zapatos»):
    # LongCat devolvió los pies limpios (0 píxeles impulsivos, imagen natural)
    # y la salida traía un cascarón translúcido despegado de la piel con
    # contorno rojo, huecos en la pantorrilla y las hebillas del zapato
    # original alrededor del pie. El tono de la zona salía 42 niveles por
    # debajo del generado pese a un shift medido de -30: los 12 extra eran la
    # sombra del zapato colada por el feather.
    #
    # La zona medida es el contenido que debe DESAPARECER, así que dentro se
    # escribe la generación al 100 % y la transición con la foto ocurre fuera
    # de ella, donde la foto tiene que seguir intacta. La anchura sigue
    # escalando con el recorte (`radius`), igual que antes.
    d_out = cv2.distanceTransform((~write_crop).astype(np.uint8),
                                  cv2.DIST_L2, 3)
    feathered = np.clip(1.0 - (d_out - 1.0) / float(radius), 0.0, 1.0) * 255.0
    feathered[write_crop] = 255.0
    soft = Image.fromarray(feathered.astype(np.uint8), "L")
    composed = image.copy()
    composed.paste(Image.composite(patch, crop, soft), box)
    _debug_dump("composed_before_poisson", composed)
    # Poisson blend also for vision zone: larger alpha/dilation smooths clothing edges
    blend_write_limit = np.zeros_like(original_zone)
    try:
        full_write = np.zeros((image.height, image.width), dtype=bool)
        full_write[box[1]:box[3], box[0]:box[2]] = write_crop
        effective = _dilate(full_write, 6)
        blend_write_limit = effective
        alpha = cv2.GaussianBlur(
            effective.astype(np.float32) * 255.0, (31, 31), 0)
        alpha[~effective] = 0.0
        alpha_arr = np.asarray(Image.fromarray(alpha.astype(np.uint8), "L"))
        ys, xs = np.nonzero(alpha_arr >= 128)
        if xs.size and not native_finish:
            center = (int((xs.min() + xs.max()) // 2),
                      int((ys.min() + ys.max()) // 2))
            blended = cv2.seamlessClone(
                cv2.cvtColor(np.asarray(composed.convert("RGB")),
                             cv2.COLOR_RGB2BGR),
                cv2.cvtColor(np.asarray(image.convert("RGB")),
                             cv2.COLOR_RGB2BGR),
                alpha.astype(np.uint8), center, cv2.NORMAL_CLONE,
            )
            composed = Image.fromarray(
                cv2.cvtColor(blended, cv2.COLOR_BGR2RGB))
            print("[ImgEditor] Borde del cuerpo armonizado con la foto", flush=True)
    except cv2.error as blend_error:
        print(f"[ImgEditor] Ajuste de borde omitido: {blend_error}", flush=True)
    # v5.1566 — el tono de la piel entregada se cierra contra la piel de la
    # foto en el borde (sombra local incluida), no solo contra el tono medio
    # de la persona.
    try:
        if not native_finish:
            composed = _match_edge_skin_tone(image, composed, full_write)
    except Exception as _edge_error:
        print(f"[ImgEditor] Tono de borde no medido: {_edge_error}", flush=True)
    # Feathering and Poisson operate on a wider context, but the measured zone
    # is the write contract returned to the caller, including holes/neighbors.
    write_limit = np.zeros_like(original_zone)
    write_limit[box[1]:box[3], box[0]:box[2]] = write_crop
    # v5.1551 — con objetivo nombrado, lo entregado incluye el anillo de
    # escritura (write_limit ya lo lleva dentro del recorte); sin
    # objetivo nombrado se conserva el recorte exacto a la zona medida
    # original (v5.1352: la zona ampliada solo da contexto).
    # v5.1562 — con objetivo nombrado se entrega el compuesto tal cual:
    # el pegado ya lleva el feather hacia fuera acotado por su radio y
    # Poisson solo actúa dentro de su alpha dilatado, así que fuera de
    # ahí el compuesto ES la foto. Reimponer el borde binario de
    # write_limit descartaba ese feather y dibujaba el contorno medido
    # sobre la foto (log 2026-12-14, pies fantasma en
    # edit_1797205092; probe_zone_delivery_budget). Sin objetivo
    # nombrado el recorte exacto se conserva.
    _delivered_limit = write_limit
    if not target_query:
        _delivered_limit = write_limit & original_zone
        composed = Image.composite(
            composed, image,
            Image.fromarray(_delivered_limit.astype(np.uint8) * 255, "L"),
        )
    if protected_mask is not None:
        composed = Image.composite(
            image, composed,
            Image.fromarray(protected_mask.astype(np.uint8) * 255, "L"),
        )
    del soft_zone
    # El guard de destruccion sigue midiendo la zona medida exacta (su
    # calibracion v5.1325 es sobre esa zona): el anillo de escritura es
    # una franja acotada por la propia generacion, y un bloque plano
    # sobre la zona misma sigue disparando el guard igual que antes.
    destroyed = _body_destruction_reason(
        image, composed, write_limit & original_zone,
        write_support=write_limit if target_query else None,
    )
    if destroyed:
        print(f"[ImgEditor] Resultado rechazado: {destroyed}", flush=True)
        return None, f"resultado rechazado: {destroyed}"
    # v5.1581 — costura de pegado: el parche puede pasar piel, residual y
    # destrucción y aun así no encajar (1797339778: rectángulo pegado
    # aceptado por piel 90 %). Se mide el paso a través del contorno de
    # la zona exacta entregada, mismo rechazo duro que la destrucción.
    try:
        _seam_reason = _paste_seam_reason(
            image, composed, write_limit & original_zone, settings)
    except Exception:
        _seam_reason = ""
    if _seam_reason:
        print(f"[ImgEditor] Resultado rechazado: {_seam_reason}", flush=True)
        return None, f"resultado rechazado: {_seam_reason}"
    # v5.1525 — escala del sujeto regenerado: una miniatura dentro de la
    # zona pasa piel y residual (también es piel) y salía como
    # «Validación visual OK» (edit_1796925914, edit_1796926441). Se mide
    # sobre el parche del motor sin armonizar, igual que la piel; sin
    # detección no hay veredicto y el resto de comprobaciones manda.
    try:
        _scale_reason = _regenerated_scale_reason(
            crop, raw_patch, write_crop, settings,
        )
    except Exception:
        _scale_reason = ""
    if _scale_reason:
        message = f"{_scale_reason}: {TARGET_RESIDUAL_FAIL}"
        print(f"[ImgEditor] Verificación de escala: {message}", flush=True)
        note = f"{note} | {message}" if note else message
    # v5.1516: shares de piel calculadas una sola vez y compartidas por las
    # verificaciones de objetivo/ropa/estado. Log 2026-12-10: el residual
    # segmentado («blouse» 12 %) declaraba fallo con la piel entregada al
    # 78 % — los pliegues de piel se segmentan como prenda residual. Cuando
    # la piel cumple (efectiva ≥55% o ≥antes+10pp: negación del fallo de
    # piel), su evidencia manda sobre el residual segmentado (que sigue
    # mandando cuando la piel no cumple). v5.1563 — para VETAR un
    # residual fallido se exige además mejora sobre la partida
    # (efectiva ≥antes+10pp junto a la mayoría): una zona que ya era
    # «piel» antes de editar (pie con media dentro de un tacón
    # transparente, 75 %) no puede aceptar un residual del 97 % con la
    # piel entregada menor que la de partida (log 2026-12-14).
    _skin_shares = None

    def _compute_skin_shares():
        nonlocal _skin_shares
        # v5.1551 — las shares tambien se miden con objetivo nombrado
        # (sin check_state_skin): el residual segmentado del objetivo no
        # distingue el pie descalzo del calzado (medido 2026-12-12: la
        # mascara 'shoes' tras la edicion cubre los pies desnudos, 88 %
        # solapada con 'feet'), asi que la reconciliacion por piel de
        # v5.1516 debe poder aplicar tambien aqui, no solo en estados.
        if _skin_shares is None and (check_state_skin or target_query) \
                and write_crop.any():
            try:
                _before = np.asarray(crop.convert("RGB"))
                _after = np.asarray(raw_patch.convert("RGB"))
                _area = max(1, int(write_crop.sum()))
                _before_share = float(
                    (_skin_pixels(_before) & write_crop).sum()) / _area
                _after_share = float(
                    (_skin_pixels(_after) & write_crop).sum()) / _area
                _delivered_zone = _delivered_limit
                _delivered_area = max(1, int(_delivered_zone.sum()))
                _delivered_share = float(
                    (_skin_pixels(np.asarray(composed.convert("RGB")))
                     & _delivered_zone).sum()) / _delivered_area
            except Exception:
                # v5.1516 (delta F1 revisor): un fallo midiendo piel nunca
                # debe tirar una imagen ya generada; sin shares no hay
                # veredicto de piel y mandan objetivo/ropa como antes.
                return None
            _skin_shares = (_before_share, _after_share, _delivered_share)
        return _skin_shares

    def _skin_passes_strongly():
        shares = _compute_skin_shares()
        if shares is None:
            return False
        _before_share, _after_share, _delivered_share = shares
        # v5.1563 — esta ayuda solo veta residuales fallidos (objetivo,
        # global y ropa): exige mayoría Y mejora sobre la partida. La
        # verificación de estado de piel conserva su criterio propio
        # (efectiva ≥55% o ≥antes+10pp, abajo).
        return _skin_shares_pass_strongly(
            _before_share, _after_share, _delivered_share,
        )

    if target_query:
        # v5.1285 — «no cambia bien ropa» no se veía en ninguna parte: el guard
        # de la ruta descrita solo exige que ALGO haya cambiado, así que un
        # render que conservó las medias de rejilla salió como «Validación
        # visual OK» (log 2026-11-03 13:47 y 13:48). Se vuelve a medir el
        # objetivo sobre el resultado, dentro de la zona medida, y se dice con
        # la cifra; el objetivo no se da por quitado porque el píxel cambió.
        # v5.1311 — residual ≥40 % marca TARGET_RESIDUAL_FAIL: el caller no
        # puede aceptar el resultado como cumplido (log 2026-11-06 zapatos).
        _verify_zone = verify_zone if verify_zone is not None else original_zone
        _verify_zone = np.asarray(_verify_zone, dtype=bool)
        residual = _measured_residual(manager, composed, _verify_zone, target_query)
        if residual is not None:
            before = max(1, int(_verify_zone.sum()))
            ratio = float(residual) / float(before)
            if partial_removal:
                _partial = _partial_removal_accepts(
                    manager, image, composed, _verify_zone, target_query, settings,
                )
                _failed = _partial is not None and not _partial[0]
            else:
                _partial = None
                _failed = _residual_ratio_failed(residual, _verify_zone)
            _shares_now = _compute_skin_shares()
            if _shares_now is not None and not check_state_skin:
                # v5.1551 — la evidencia de piel del objetivo nombrado se
                # dice siempre (antes solo existia con check_state_skin),
                # para que el log muestre por que el residual segmentado
                # manda o cede (pie descalzo segmentado como calzado).
                print(
                    f"[ImgEditor] Piel en la zona (objetivo): parche "
                    f"{_shares_now[0]:.0%} → {_shares_now[1]:.0%}; "
                    f"entregada {_shares_now[2]:.0%}",
                    flush=True,
                )
            _local_skin_accepted = False
            if _failed and not partial_removal:
                # v5.1647 — la reconciliación por piel local estaba definida
                # (`_skin_passes_strongly`) pero nunca se consultaba aquí: el
                # residual segmentado marcaba fallo y gastaba un reintento
                # (~50 s) aunque la piel medida ya mostrara el objetivo
                # retirado (log real 2026-12-29: medias 32%→57%, entregada
                # 57%). Mismo criterio de config que la verificación global;
                # la comprobación global de más abajo sigue decidiendo si el
                # objetivo permanece fuera de la zona.
                try:
                    _local_skin_accepted = bool(_skin_passes_strongly())
                except Exception:
                    _local_skin_accepted = False
            if _failed:
                # Diagnóstico genérico (no decide): medir piel solo como señal
                # informativa, sin aceptar por piel (el usuario puede pedir
                # cualquier cambio, no solo dejar piel).
                _skin_diag = ""
                try:
                    _shares = _compute_skin_shares()
                    if _shares is not None:
                        _skin_diag = (
                            f" | diagnostico piel parche={_shares[0]:.0%}->"
                            f"{_shares[1]:.0%} entregada={_shares[2]:.0%}"
                        )
                except Exception:
                    pass
                if _local_skin_accepted and _shares_now is not None:
                    print(
                        f"[ImgEditor] Verificación del objetivo: «{target_query}» "
                        f"sigue segmentado ({residual} px, {100.0 * ratio:.0f} % "
                        f"de lo medido antes) pero la piel entregada "
                        f"({_shares_now[2]:.0%}, antes {_shares_now[0]:.0%}) "
                        "cumple los umbrales de config: la reconciliación por "
                        "piel considera el objetivo eliminado (sin reintento local)",
                        flush=True,
                    )
                elif partial_removal and _partial is not None:
                    message = (
                        f"retirada parcial fuera de banda: «{target_query}» "
                        f"{_partial[1]}→{_partial[2]} px "
                        f"({_partial[3]:.0%} residual, "
                        f"{_partial[4]:.0%} reducción)"
                    )
                    print(f"[ImgEditor] Verificación del objetivo: {message}", flush=True)
                    note = f"{note} | {message}" if note else message
                else:
                    message = (
                        f"el objetivo «{target_query}» sigue medido en la zona "
                        f"({residual} px, {100.0 * ratio:.0f} % de lo medido antes): "
                        f"{TARGET_RESIDUAL_FAIL}{_skin_diag}"
                    )
                    print(f"[ImgEditor] Verificación del objetivo: {message}", flush=True)
                    note = f"{note} | {message}" if note else message
            else:
                print(
                    f"[ImgEditor] Verificación del objetivo: «{target_query}» "
                    f"reducido a {residual} px ({100.0 * ratio:.0f} % de lo "
                    "medido antes)",
                    flush=True,
                )
            # v5.1533/v5.1595 — la zona puede estar limpia y el objetivo
            # seguir fuera de ella (zona medida en el sitio equivocado,
            # log 2026-12-10 23:30). También se consulta cuando el residual
            # local se "aceptó por piel": una aceptación local por piel en una
            # zona pequeña puede ser falso positivo (piel/pixeles de tono piel
            # dentro de la máscara residual) mientras el objetivo nombrado sigue
            # medido en la foto; la comprobación global con reconciliación por
            # piel sobre la región completa evita guardar ese falso positivo
            # como éxito. Un fallo local no-skin conserva su veredicto.
            if (not _failed) or _local_skin_accepted:
                try:
                    # v5.1541 — la región global es la persona MÁS la
                    # zona medida del objetivo: la pierna extendida
                    # puede quedar fuera de la máscara de persona
                    # (medido 2026-12-11) y entonces la comprobación
                    # no la veía.
                    _global_region = np.asarray(zone, dtype=bool) | np.asarray(
                        support, dtype=bool)
                    # v5.1545 — la región global incluye también la máscara
                    # del objetivo medida ANTES sobre la foto completa. La
                    # silueta de persona puede excluir justo el miembro que
                    # lleva el objetivo (medido 2026-12-11 19:15: máscara
                    # «The woman» y96–870 y «shoes» y670–1279 con SOLAPE 0 px
                    # en la foto de 850×1280; «sin zapatos» guardó las
                    # sandalias con residual de zona 0 px). Sin esa unión la
                    # comprobación global mide donde el objetivo no está.
                    try:
                        _masker = manager._get_clipseg_masker()
                        _target_mask = (
                            _masker.generate_mask(image, target_query)
                            if _masker is not None else None
                        )
                        if _target_mask is not None:
                            _target_before = np.asarray(
                                _target_mask.convert("L").resize(
                                    image.size, Image.Resampling.NEAREST,
                                )
                            ) > 127
                            if _target_before.shape == _global_region.shape:
                                _global_region = (
                                    _global_region | _target_before
                                )
                    except Exception:
                        pass
                    # v5.1546 — también la máscara medida DESPUÉS: si el
                    # modelo mueve el objetivo fuera de la máscara de
                    # antes (y fuera de persona/zona), la unión solo-con-
                    # antes no lo ve y el residual bajaría en falso.
                    try:
                        _masker = manager._get_clipseg_masker()
                        _target_after_mask = (
                            _masker.generate_mask(composed, target_query)
                            if _masker is not None else None
                        )
                        if _target_after_mask is not None:
                            _target_after = np.asarray(
                                _target_after_mask.convert("L").resize(
                                    image.size, Image.Resampling.NEAREST,
                                )
                            ) > 127
                            if _target_after.shape == _global_region.shape:
                                _global_region = (
                                    _global_region | _target_after
                                )
                    except Exception:
                        pass
                    _global_left = _target_globally_remains(
                        manager, image, composed, _global_region,
                        target_query, settings, partial_removal=partial_removal,
                    )
                    if _global_left:
                        _gdiag = ""
                        try:
                            _gshares = _compute_skin_shares()
                            if _gshares is not None:
                                _gdiag = f" | diagnostico piel entregada={_gshares[2]:.0%}"
                        except Exception:
                            pass
                        message = (
                            f"el objetivo «{target_query}» sigue medido "
                            f"sobre la persona fuera de la zona verificada: "
                            f"{TARGET_RESIDUAL_FAIL}{_gdiag}"
                        )
                        print(
                            f"[ImgEditor] Verificación del objetivo: {message}",
                            flush=True,
                        )
                        note = f"{note} | {message}" if note else message
                except Exception:
                    pass
    if check_clothing_residual:
        try:
            seg = manager._get_clothing_segmenter()
            if seg is not None and seg.is_available():
                before_mask, _ = seg.segment_clothing(image, threshold=0.45)
                after_mask, _ = seg.segment_clothing(composed, threshold=0.45)
                if before_mask is not None and after_mask is not None:
                    bz = np.asarray(before_mask.convert("L")) > 127
                    az = np.asarray(after_mask.convert("L")) > 127
                    if bz.shape == original_zone.shape and az.shape == original_zone.shape:
                        before_count = int((bz & original_zone).sum())
                        after_count = int((az & original_zone).sum())
                        if before_count > 0 and (
                            float(after_count) / float(before_count)
                        ) >= _clothing_residual_threshold():
                            # Diagnóstico genérico: no aceptar por piel.
                            _cdiag = ""
                            try:
                                _shares = _compute_skin_shares()
                                if _shares is not None:
                                    _cdiag = f" | diagnostico piel entregada={_shares[2]:.0%}"
                            except Exception:
                                pass
                            message = (
                                f"la ropa sigue medida en la zona "
                                f"({after_count} px, "
                                f"{100.0 * after_count / before_count:.0f} % de lo "
                                f"medido antes): {TARGET_RESIDUAL_FAIL}{_cdiag}"
                            )
                            print(f"[ImgEditor] Verificación del objetivo: {message}", flush=True)
                            note = f"{note} | {message}" if note else message
        except Exception:
            pass
    if check_state_skin:
        # Señal diagnóstica genérica: medir piel visible en la zona, pero NO
        # como criterio de fallo duro. El usuario puede pedir cualquier cambio
        # (no solo dejar piel). La decisión real la da el residual del objetivo.
        try:
            shares = _compute_skin_shares()
            if shares is not None:
                before_share, after_share, delivered_share = shares
                print(
                    f"[ImgEditor] Piel en la zona (diagnostico): parche {before_share:.0%} -> "
                    f"{after_share:.0%}; entregada {delivered_share:.0%}",
                    flush=True,
                )
        except Exception:
            pass
    if _garment_fallback.any() and (
            check_state_skin or check_clothing_residual):
        # v5.1572 — residual medido por componentes: la misma
        # medición que construyó la cubierta decide si la prenda
        # sigue ahí, sin depender del segmentador de ropa que no la
        # vio (log 15/12: piel 75 % «OK» con las puntas del zapato
        # intactas en la foto).
        try:
            _after_skin = _skin_pixels(np.asarray(composed.convert("RGB")))
            _residual_px = int((_garment_fallback & ~_after_skin).sum())
            _fallback_px = max(1, int(_garment_fallback.sum()))
            _ratio = _residual_px / _fallback_px
            print(
                f"[ImgEditor] Verificación de componentes: prenda medida "
                f"{_fallback_px} px, residual no-piel {_residual_px} px "
                f"({100.0 * _ratio:.0f} %)",
                flush=True,
            )
            if _ratio >= 0.60:
                message = (
                    "la prenda medida por componentes sigue en la zona "
                    f"({_residual_px} px, {100.0 * _ratio:.0f} %): "
                    f"{TARGET_RESIDUAL_FAIL}"
                )
                print(
                    f"[ImgEditor] Verificación de componentes: {message}",
                    flush=True,
                )
                note = f"{note} | {message}" if note else message
        except Exception:
            pass
    if write_recorder is not None:
        allowed_write = np.zeros_like(original_zone)
        if target_query:
            allowed_write[box[1]:box[3], box[0]:box[2]] = feathered > 0
            allowed_write |= blend_write_limit
        else:
            allowed_write = _delivered_limit.copy()
        if protected_mask is not None:
            allowed_write &= ~protected_mask
        composed = Image.composite(
            composed, image, Image.fromarray(allowed_write.astype(np.uint8) * 255, "L"),
        )
        write_recorder(allowed_write)
    return composed, note


def _kontext_zone_pass(manager, client, image, zone, support, prompt,
                      negative_prompt, seed, settings, progress_callback,
                      cancel_check, denoise=0.90, label="Kontext img2img puro",
                      write_mask=None, no_hole=False):
    """Measured zone with Kontext img2img puro (crop-based like vision engine).

    Same crop logic as _vision_zone_pass but with Kontext img2img puro parameters:
    - kontext_img2img_denoise acotado 0.80-0.90
    - steps=24, guidance=3.5
    - keep_source_pixels=True, preserve_frame=True
    - CFG=1 (FluxGuidance), no negative branch effect

    This gives the model resolution on the measured zone while keeping
    the full-frame anchor for color/lighting consistency.
    """
    original_zone = np.asarray(zone, dtype=bool).copy()
    # Grow zone for generation hole (same as vision pass)
    zone = _dilate(original_zone, 14)
    if support is not None:
        zone &= np.asarray(support, dtype=bool)
    skin = _skin_pixels(np.asarray(image.convert("RGB")))
    garment = zone & ~skin
    write_zone = (zone & ~skin) if (skin is not None and skin.any()
                                    and int(garment.sum()) >= 400) else zone
    if skin is not None and skin.any() and int(garment.sum()) < 400:
        print("[ImgEditor] la prenda es del color de la piel: "
              "no se excluye piel al escribir", flush=True)
    # Crop from original zone (not dilated)
    ys, xs = np.nonzero(original_zone)
    if not xs.size:
        return None, "la zona medida no tiene píxeles"
    x1, y1, x2, y2 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
    context = float(settings.get("crop_context_fraction", 0.35))
    if not math.isfinite(context) or context < 0:
        return None, "contexto de recorte inválido"
    # v5.1563 — contexto simétrico desde el lado mayor (ver _zone_crop_box).
    box = _zone_crop_box(x1, y1, x2, y2, image.width, image.height, context)
    minimum = max(64, int(settings.get("minimum_reference_side", 64)))
    maximum = max(minimum, int(settings.get("maximum_reference_side", 768)))
    crop = image.crop(box)
    scale = maximum / max(1, max(crop.size))
    size = (max(minimum, int(round(crop.width * scale / 16)) * 16),
            max(minimum, int(round(crop.height * scale / 16)) * 16))
    crop_big = crop.resize(size, Image.Resampling.LANCZOS)
    zone_crop = np.asarray(zone, dtype=bool)[box[1]:box[3], box[0]:box[2]]
    if not zone_crop.any():
        return None, "la zona medida quedó fuera del recorte"
    if write_mask is not None:
        # El modelo transforma el recorte entero (no un agujero con forma de
        # zapato, que rellenaba con otro zapato) y solo se escribe el objeto
        # medido: el resto del recorte vuelve de la foto.
        write_zone = np.asarray(write_mask, dtype=bool)
        write_crop = write_zone[box[1]:box[3], box[0]:box[2]]
        if not write_crop.any():
            return None, "la zona a escribir quedó fuera del recorte"
    if no_hole:
        zone_big = np.ones((size[1], size[0]), dtype=bool)
    else:
        zone_big = np.asarray(
            Image.fromarray(zone_crop.astype(np.uint8) * 255, "L").resize(
                size, Image.Resampling.NEAREST)
        ) > 127
    print(
        f"[ImgEditor] Sin selección: {label} en el recorte de la "
        f"zona medida {crop.size} → {size}, denoise={denoise:.2f}",
        flush=True,
    )
    manager._release_local_gpu_before_comfy()
    generate_options = {
        "prompt": prompt,
        "negative_prompt": negative_prompt,
        "num_inference_steps": 24,
        "guidance_scale": 3.5,
        "denoise": 0.88,
        "seed": seed,
        "progress_callback": progress_callback,
        "prompt_authority": True,
        "no_kontext": False,
        "kontext_img2img_denoise": max(0.80, min(0.90, denoise)),
        "step_cap": 24,
        "image": crop_big,
        "mask_image": Image.fromarray(zone_big.astype(np.uint8) * 255, "L"),
        "keep_source_pixels": True,
        "preserve_frame": True,
        "cancel_check": cancel_check,
    }
    generated, note = client.generate(**generate_options)
    if cancel_check and cancel_check():
        return None, "Cancelado"
    if generated is None or generated.image is None:
        return None, f"el motor no produjo una imagen: {note}"
    import cv2
    patch = generated.image.convert("RGB").resize(crop.size, Image.Resampling.LANCZOS)
    if write_mask is None:
        write_crop = write_zone[box[1]:box[3], box[0]:box[2]]
        if not write_crop.any():
            write_crop = zone_crop
    # v5.1525: copia sin armonizar para la guarda de escala, como en la
    # pasada con visión.
    raw_patch = patch.copy()
    _debug_dump("raw_patch", raw_patch)
    # Harmonize tone and paste back (same as vision pass)
    patch = _harmonize_patch(patch, image, box, write_crop, skin, person_mask=support)
    soft_zone = Image.fromarray(write_crop.astype(np.uint8) * 255, "L")
    radius = max(2, min(6, int(min(crop.size) * 0.02)))
    # Mismo criterio que en la ruta con visión: el feather sale HACIA FUERA
    # de la zona medida. Un blur simétrico recortado con `~write_crop = 0`
    # solo deja la erosión hacia dentro, y eso mezcla la foto original dentro
    # de la zona — en un «quitar» devuelve justo el contenido retirado como
    # un cascarón translúcido con contorno (medido en edit_1793348045, pies
    # limpios en el motor y zapatos originales resucitados en la salida).
    d_out = cv2.distanceTransform((~write_crop).astype(np.uint8),
                                  cv2.DIST_L2, 3)
    feathered = np.clip(1.0 - (d_out - 1.0) / float(radius), 0.0, 1.0) * 255.0
    feathered[write_crop] = 255.0
    soft = Image.fromarray(feathered.astype(np.uint8), "L")
    composed = image.copy()
    composed.paste(Image.composite(patch, crop, soft), box)
    # Poisson boundary blend
    try:
        full_write = np.zeros((image.height, image.width), dtype=bool)
        full_write[box[1]:box[3], box[0]:box[2]] = write_crop
        effective = _dilate(full_write, 2)
        alpha = cv2.GaussianBlur(
            effective.astype(np.float32) * 255.0, (17, 17), 0)
        alpha[~effective] = 0.0
        alpha_arr = np.asarray(Image.fromarray(alpha.astype(np.uint8), "L"))
        ys, xs = np.nonzero(alpha_arr >= 128)
        if xs.size:
            center = (int((xs.min() + xs.max()) // 2),
                      int((ys.min() + ys.max()) // 2))
            blended = cv2.seamlessClone(
                cv2.cvtColor(np.asarray(composed.convert("RGB")),
                             cv2.COLOR_RGB2BGR),
                cv2.cvtColor(np.asarray(image.convert("RGB")),
                             cv2.COLOR_RGB2BGR),
                alpha.astype(np.uint8), center, cv2.NORMAL_CLONE,
            )
            composed = Image.fromarray(
                cv2.cvtColor(blended, cv2.COLOR_BGR2RGB))
            print("[ImgEditor] Borde del cuerpo armonizado con la foto", flush=True)
    except cv2.error as blend_error:
        print(f"[ImgEditor] Ajuste de borde omitido: {blend_error}", flush=True)
    # v5.1566 — misma medida de tono de borde que en la ruta con visión.
    try:
        composed = _match_edge_skin_tone(image, composed, full_write)
    except Exception as _edge_error:
        print(f"[ImgEditor] Tono de borde no medido: {_edge_error}", flush=True)
    del soft_zone
    written = np.zeros((image.height, image.width), dtype=bool)
    written[box[1]:box[3], box[0]:box[2]] = write_crop
    destroyed = _body_destruction_reason(image, composed, written)
    if destroyed:
        print(f"[ImgEditor] Resultado rechazado: {destroyed}", flush=True)
        return None, f"resultado rechazado: {destroyed}"
    # v5.1581 — misma guarda de costura que la pasada con visión.
    try:
        _seam_reason = _paste_seam_reason(image, composed, written, settings)
    except Exception:
        _seam_reason = ""
    if _seam_reason:
        print(f"[ImgEditor] Resultado rechazado: {_seam_reason}", flush=True)
        return None, f"resultado rechazado: {_seam_reason}"
    # v5.1525 — misma guarda de escala que la pasada con visión: esta ruta
    # no verificaba residual ni piel, así que una miniatura regenerada
    # salía sin ningún «no» medido.
    try:
        _scale_reason = _regenerated_scale_reason(
            crop, raw_patch, write_crop, settings,
        )
    except Exception:
        _scale_reason = ""
    if _scale_reason:
        message = f"{_scale_reason}: {TARGET_RESIDUAL_FAIL}"
        print(f"[ImgEditor] Verificación de escala: {message}", flush=True)
        note = f"{note} | {message}" if note else message
    return composed, note


def _person_without_head(support, analysis):
    """The measured person, with the head that belongs to them removed.

    The head stays out of the hole so the sampler keeps that face. Heads
    that do not overlap this person are not part of the zone anyway.
    """
    person = np.asarray(support, dtype=bool)
    zone = person.copy()
    if analysis is not None:
        for region in analysis.regions:
            if region.kind != "head" or not isinstance(region.mask, Image.Image):
                continue
            head = np.asarray(region.mask.convert("L")) > 127
            if head.shape != zone.shape or not head.any():
                continue
            if float((head & zone).sum()) / float(head.sum()) < 0.30:
                continue
            zone &= ~_head_with_hair(head, person)
    if int(zone.sum()) < 200:
        return None
    return zone


def _head_ellipse(face, shape):
    """Face box grown into the head, in the same proportions used elsewhere."""
    height, width = shape
    try:
        x1, y1, x2, y2 = [float(value) for value in face.bbox]
    except Exception:
        return None
    fw, fh = max(1.0, x2 - x1), max(1.0, y2 - y1)
    canvas = np.zeros((height, width), dtype=np.uint8)
    import cv2
    cv2.ellipse(
        canvas,
        (int(round((x1 + x2) * 0.5)), int(round(y1 + fh * 0.42))),
        (max(1, int(round(fw * 0.58))), max(1, int(round(fh * 0.65)))),
        0, 0, 360, 255, -1,
    )
    return canvas > 0


def _head_hair_margin() -> float:
    """Margen bajo el borde inferior de la cabeza, en fracción de su alto.

    Read from config; falls back to 0.15 (measured on the real photo: the
    nape and ponytail hang below the trimmest possible head ellipse).
    """
    try:
        value = float(selection.load_settings()["edit"].get(
            "head_hair_margin_ratio", 0.15))
        if 0.0 <= value <= 0.5:
            return value
    except Exception:
        pass
    return 0.15


def _head_with_hair(head, person):
    """The measured head plus the hair that belongs to that same head.

    The detector fits its box to the *visible* face. On a profile that leaves
    the ponytail out of any face-fitted ellipse, so the nape and the jaw stay
    inside the generation zone and the sampler paints a second head there.
    Measured on the user's photo (27/10, 640x640): 61 % of the ponytail and
    72 % of the jaw/neck were inside the zone, and the delivery came back
    with a duplicated translucent head.

    The hair of that head is the part of THAT person, above the head's own
    lower edge plus the configured margin, that touches the head. No wording,
    no colour list: the person support the editor already measured decides.
    """
    if head is None:
        return None
    head = np.asarray(head, dtype=bool)
    if not head.any() or person is None:
        return head
    person = np.asarray(person, dtype=bool)
    if person.shape != head.shape:
        return head
    import cv2

    ys = np.nonzero(head)[0]
    span = int(ys.max() - ys.min() + 1)
    height = head.shape[0]
    limit = int(round(ys.max() + _head_hair_margin() * span))
    limit = max(0, min(height - 1, limit))
    band = person & (np.arange(height)[:, None] <= limit)
    if not band.any():
        return head
    count, labels = cv2.connectedComponents(
        band.astype(np.uint8), connectivity=8)
    keep = head.copy()
    for index in range(1, count):
        component = labels == index
        if (component & head).any():
            keep |= component
    return keep


def _faces_inside(mask, faces):
    """Faces whose center falls inside the measured subject."""
    if mask is None or not faces:
        return []
    height, width = mask.shape
    inside = []
    for face in faces:
        try:
            x1, y1, x2, y2 = [float(value) for value in face.bbox]
        except Exception:
            continue
        cx = int(round((x1 + x2) * 0.5))
        cy = int(round((y1 + y2) * 0.5))
        if 0 <= cx < width and 0 <= cy < height and bool(mask[cy, cx]):
            inside.append(face)
    return inside


def _face_center(face):
    try:
        x1, y1, x2, y2 = [float(value) for value in face.bbox]
    except Exception:
        return None
    return (x1 + x2) * 0.5, (y1 + y2) * 0.5


def _zone_of_face(mask, faces, chosen):
    """Pixels of a shared mask that sit closer to one measured face."""
    if mask is None or chosen is None or not mask.any():
        return None
    chosen_center = _face_center(chosen)
    if chosen_center is None:
        return None
    others = []
    for face in faces or []:
        if face is chosen:
            continue
        center = _face_center(face)
        if center is not None:
            others.append(center)
    if not others:
        return mask
    ys, xs = np.nonzero(mask)
    if ys.size == 0:
        return None
    chosen_d = (xs - chosen_center[0]) ** 2 + (ys - chosen_center[1]) ** 2
    other_d = None
    for center in others:
        distance = (xs - center[0]) ** 2 + (ys - center[1]) ** 2
        other_d = distance if other_d is None else np.minimum(other_d, distance)
    zone = np.zeros(mask.shape, dtype=bool)
    zone[ys[chosen_d <= other_d], xs[chosen_d <= other_d]] = True
    if int(zone.sum()) < 200:
        return None
    return zone


def _zone_measured_for_subject(manager, image, faces, query):
    """The region the segmenter assigns to one face for this subject phrase.

    Each face is scored by the mean of the segmenter's own map inside its
    box. The winner has to lead the next face by the same margin the concept
    scorer already uses, and the map is cut with the segmenter's own
    threshold. No word list decides the side.
    """
    query = (query or "").strip()
    if not query or len(faces or []) < 2:
        return None, None
    try:
        masker = manager._get_clipseg_masker()
    except Exception:
        return None, None
    if masker is None or not hasattr(masker, "probability"):
        return None, None
    try:
        heat = masker.probability(image, query)
    except Exception:
        return None, None
    if heat is None:
        return None, None
    heat = np.asarray(heat, dtype=float)
    if heat.shape[:2] != (image.height, image.width):
        return None, None
    scored = []
    for face in faces:
        try:
            x1, y1, x2, y2 = [int(round(float(value))) for value in face.bbox]
        except Exception:
            continue
        x1, x2 = max(0, min(image.width, x1)), max(0, min(image.width, x2))
        y1, y2 = max(0, min(image.height, y1)), max(0, min(image.height, y2))
        if x2 <= x1 or y2 <= y1:
            continue
        face_level = float(heat[y1:y2, x1:x2].mean())
        # La prenda que nombra al sujeto ("mujer de azul") no esta en la
        # cara sino en el cuerpo bajo ella (log 2026-10-30: 4 caras, cara
        # 0,008 y cuerpo 0,10; la cara nunca puntua y la foto se devolvia
        # intacta). Se mide tambien la franja del cuerpo bajo cada cara,
        # con geometria de esa misma cara y sin listas de palabras.
        face_w = max(1, x2 - x1)
        face_h = max(1, y2 - y1)
        bx1 = max(0, x1 - face_w // 2)
        bx2 = min(image.width, x2 + face_w // 2)
        by1 = max(0, y2)
        by2 = min(image.height, y2 + 3 * face_h)
        body_level = 0.0
        if bx2 > bx1 and by2 > by1:
            body_level = float(heat[by1:by2, bx1:bx2].mean())
        scored.append((max(face_level, body_level), face))
    if len(scored) < 2:
        return None, None
    scored.sort(key=lambda item: item[0], reverse=True)
    best, second = scored[0][0], scored[1][0]
    if best < 0.40 or best < second * 1.25:
        return None, None
    answered = heat >= 0.40
    zone = _zone_of_face(answered, faces, scored[0][1])
    if zone is None:
        return None, None
    return zone, scored[0][1]


def _described_subject_mask(manager, image, queries, max_coverage=0.70):
    """CLIPSeg mask of a subject the prompt already named.

    A speck is not a person. A mask of the whole frame is not one person
    either, unless the caller is about to split it between measured faces.
    """
    try:
        masker = manager._get_clipseg_masker()
    except Exception:
        return None, ""
    if masker is None:
        return None, ""
    for query in queries:
        query = (query or "").strip()
        if not query:
            continue
        try:
            mask = masker.generate_mask(image, query)
        except Exception:
            continue
        if mask is None:
            continue
        arr = np.asarray(mask.convert("L").resize(image.size, Image.Resampling.NEAREST)) > 127
        coverage = float(arr.mean()) if arr.size else 0.0
        if arr.any() and 0.02 <= coverage <= max_coverage:
            return arr, query
    return None, ""


def _measured_state_zone(manager, image, subject_mask, raw_prompt, instruction,
                         exclude_named_targets=False):
    """Segmenter zone of the STATE the instruction asks for.

    A state («descalza», «topless») is skin by definition and
    `_request_region_on_subject` drops it (skin_share >= 0.50). It is measured
    here accepting skin, clause by clause, and the measured parts are united:
    «descalza y sin medias» is feet + stockings, and keeping only the largest
    part left the footwear out (log 2026-11-13 23:18).

    Returns (mask, query_label, part_of_person) or (None, "", 0.0).
    """
    if subject_mask is None:
        return None, "", 0.0
    try:
        masker = manager._get_clipseg_masker()
    except Exception:
        masker = None
    if masker is None:
        return None, "", 0.0
    import cv2
    subj = np.asarray(subject_mask, dtype=bool)
    subject_area = max(1, int(subj.sum()))
    queries, clause_queries, seen = [], [], set()
    state_clauses = []
    for text in (raw_prompt, instruction):
        if not text:
            continue
        for clause in re.split(
            r"\s*(?:[,;]|\band\b|\by\b|\bwhile\b|\bmientras\b)\s*",
            text, flags=re.I,
        ):
            clause = (clause or "").strip()
            if not clause:
                continue
            if exclude_named_targets and manager._requested_removal_target(clause, clause):
                continue
            state_clauses.append(clause)
            try:
                scope = manager._requested_change_scope(clause)
            except Exception:
                scope = ""
            query = (scope or clause).strip()
            if query and query not in seen:
                seen.add(query)
                queries.append(query)
                clause_queries.append(query)
    if exclude_named_targets and not state_clauses:
        return None, "", 0.0
    query_texts = state_clauses if exclude_named_targets else [raw_prompt, instruction]
    try:
        queries.extend(manager._visual_request_queries(query_texts))
    except Exception:
        pass
    for extra in (state_clauses if exclude_named_targets else (instruction, raw_prompt)):
        if extra and extra not in seen:
            seen.add(extra)
            queries.append(extra)

    def _measure(query):
        try:
            found = masker.generate_mask(image, query)
        except Exception:
            return None
        if found is None:
            return None
        arr = np.asarray(found.convert("L"))
        if arr.shape[:2] != subj.shape:
            arr = cv2.resize(arr, (subj.shape[1], subj.shape[0]),
                             interpolation=cv2.INTER_LINEAR)
        part_mask = (arr >= 96) & subj
        part = float(part_mask.sum()) / subject_area
        if 0.01 <= part <= 0.55:
            return part_mask, part
        return None

    parts = []
    for query in clause_queries:
        found = _measure(query)
        if found is not None:
            parts.append((found[0], query, found[1]))
    if parts:
        # v5.1513: una parte que segmenta a la persona entera (la frase
        # completa como query; medido 2026-12-10: 39 % del sujeto para
        # «descalza») no es la zona del estado si hay partes menores
        # medidas. Se descartan las partes >0,35 cuando existen menores;
        # sin menores se conserva el comportamiento anterior.
        small_parts = [item for item in parts if item[2] <= 0.35]
        kept_parts = small_parts if small_parts else parts
        union = np.zeros(subj.shape, dtype=bool)
        for part_mask, _query, _part in kept_parts:
            union |= part_mask
        union_part = float(union.sum()) / subject_area
        if 0.01 <= union_part <= 0.60:
            return union, " + ".join(item[1] for item in kept_parts[:3]), union_part
        best = max(kept_parts, key=lambda item: item[2])
        return best[0], best[1], best[2]
    # v5.1513: sin partes de cláusula, mandar la parte MENOR plausible, no
    # la mayor: la mayor solía ser la frase entera segmentando a la persona
    # (829653 px, 39 % del sujeto, log 2026-12-10) y diluía el estado.
    found_parts = []
    for query in queries:
        found = _measure(query)
        if found is not None:
            found_parts.append((found[0], query, found[1]))
    if not found_parts:
        return None, "", 0.0
    eligible = [item for item in found_parts if item[2] >= 0.03] or found_parts
    best_mask, best_query, best_part = min(eligible, key=lambda item: item[2])
    return best_mask, best_query, best_part


def _whole_target_zone(manager, image, query, max_ratio=0.5):
    """Objeto nombrado medido sobre la foto completa.

    v5.1549 — para un objetivo nombrado («sin zapatos», «quita el coche»), la
    medida a foto completa es la que ve el objeto entero; la silueta de
    persona puede terminar por encima de él (pies fuera de la máscara de
    «The woman», medido 2026-12-11) y el barrido dentro de esa caja pierde la
    mayor parte. El tope es la foto: un objeto local no puede cubrir media
    imagen. Sin medición utilizable devuelve None y el caller conserva la
    medición por mitades.
    """
    if not query:
        return None
    try:
        masker = manager._get_clipseg_masker()
        mask = masker.generate_mask(image, query) if masker is not None else None
    except Exception:
        return None
    if mask is None:
        return None
    try:
        found = np.asarray(
            mask.convert("L").resize(image.size, Image.Resampling.NEAREST)
        ) > 127
    except Exception:
        return None
    pixels = int(found.sum())
    photo_px = max(1, int(image.width) * int(image.height))
    if pixels < 400 or pixels > max_ratio * photo_px:
        return None
    return found


def _measured_target_zone(manager, image, support, query, faces=(),
                          max_ratio=0.5, threshold=0.35):
    """Measured region of the object a LOCAL removal names.

    The whole-photo CLIPSeg pass runs at 352 px, so on a 6395 px photo a shoe
    is ~10 px and the measured person ends at the ankles: the zone never
    contained the object that had to leave (log 2026-10-29 17:53: «sin
    zapatos», mask above the feet, shoes untouched). The query is measured
    on the person's own halves, where the object has room, and the result is
    still the segmenter's mask, not a vocabulary box.
    """
    if not query:
        return None
    try:
        masker = manager._get_clipseg_masker()
    except Exception:
        return None
    if masker is None:
        return None
    support = np.asarray(support, dtype=bool)
    ys, xs = np.nonzero(support)
    if not xs.size:
        return None
    # El objetivo local que pide quitar (zapato, mochila, brazalete...) puede
    # tocar al cuerpo o ser algo que cuelga/colga fuera del cuerpo (un animal,
    # un objeto de la escena) o estar libre en la foto (un segundo personaje,
    # un elemento de fondo). Medir solo a la persona deja fuera lo que quita
    # pero no lleva: el «quitar» local ya no se limita a lo que la persona
    # lleva, porque cualquier objeto medido sirve de zona.
    # v5.1549 — el objetivo NOMBRADO se mide primero a foto completa. Medido
    # 2026-12-11 en la foto real de 850x1280 («la mujer debe ir sin zapatos»):
    # el segmentador da 109.265 px de «shoes» en dos componentes limpios, pero
    # la silueta «The woman» termina en y870 y no solapa el calzado (0 px), así
    # que el barrido por mitades sobre la caja de la persona solo veía 6.782 px
    # (una loncha de sandalia) y la ruta editaba esa loncha mientras el resto
    # del objetivo quedaba fuera (residual 9 % de la loncha, 0 % visible). El
    # objeto medido para la consulta manda sobre la silueta.
    zone = _whole_target_zone(manager, image, query, max_ratio)
    if zone is not None:
        print(
            f"[ImgEditor] Objetivo «{query}»: medido a foto completa "
            f"({int(zone.sum())} px); la zona es el objeto medido",
            flush=True,
        )
    else:
        try:
            body_zone = _measured_body_zone(manager, image, support, query,
                                            threshold, max_ratio)
        except Exception:
            body_zone = None
        zone = body_zone
    if zone is not None:
        # v5.1533 — la medición en mitades puede quedarse en un
        # fragmento del objeto (1435 px sobre un muslo cuando los
        # zapatos reales miden miles, log 2026-12-10 23:30). La medida
        # a foto completa del mismo objetivo aporta los componentes
        # que tocan la semilla de mitades: se unen enteros, recortados
        # a la silueta extendida de la persona como en la zona de
        # cuerpo. Sin solape no se añade nada.
        try:
            import cv2 as _cv2

            whole = masker.generate_mask(image, query)
        except Exception:
            whole = None
        if whole is not None:
            wb = np.asarray(whole.convert("L"))
            if wb.shape[:2] != support.shape:
                wb = _cv2.resize(
                    wb, (support.shape[1], support.shape[0]),
                    interpolation=_cv2.INTER_NEAREST,
                )
            wb = wb > 127
            if wb.any():
                grow = max(8, int(round(0.03 * (int(ys.max()) - int(ys.min()) + 1))))
                # v5.1540 — la silueta medida puede excluir un miembro
                # extendido (pierna fuera del bbox de CLIPSeg, medida
                # el 2026-12-11: pie sobre otra persona a >100 px del
                # borde). El margen de unión escala también con la
                # semilla: el componente que cuelga del objetivo entra
                # entero aunque la silueta no lo dibuje.
                _seed_ys, _seed_xs = np.nonzero(zone)
                if _seed_ys.size:
                    _seed_span = max(
                        int(_seed_ys.max()) - int(_seed_ys.min()) + 1,
                        int(_seed_xs.max()) - int(_seed_xs.min()) + 1,
                    )
                    grow = max(grow, int(round(0.5 * _seed_span)))
                near_person = _dilate(support, grow)
                count, labels = _cv2.connectedComponents(
                    wb.astype(np.uint8), connectivity=8,
                )
                keep = np.zeros(wb.shape, dtype=bool)
                for label in range(1, count):
                    component = labels == label
                    # v5.1540 — un componente que toca la semilla es el
                    # mismo objetivo y entra ENTERO, sin recortarlo con
                    # la silueta: medido el 2026-12-11 (sesión real
                    # 01:41, «sin medias»), la pierna extendida de la
                    # mujer cae fuera de la máscara de persona de
                    # CLIPSeg y el recorte por silueta dejaba fuera la
                    # media de esa pierna: el motor solo editaba el
                    # muslo, la media seguía puesta y la verificación
                    # daba 4 % (medía solo el trozo editado).
                    # v5.1541 — el recorte por silueta se queda solo
                    # para componentes que NO tocan la semilla: esos
                    # son protección contra otros objetos de la escena,
                    # no parte del objetivo medido.
                    if int((component & zone).sum()) >= 1:
                        keep |= component
                    elif int((component & near_person).sum()) >= 400:
                        keep |= component & near_person
                united = zone | keep
                if int(united.sum()) > int(zone.sum()):
                    print(
                        f"[ImgEditor] Objetivo «{query}»: la medida global "
                        f"une componentes completos ({int(zone.sum())} → "
                        f"{int(united.sum())} px)",
                        flush=True,
                    )
                    zone = united
    if zone is None:
        # Queda fuera del cuerpo: buscar, sobre todo el lienzo, un objeto que
        # la consulta encienda, como mínimo el tamaño mínimo y sin invadir más
        # de la mitad del volumen de la persona.
        zone = _measured_scene_zone(manager, image, support, query,
                                   threshold, max_ratio)
    if zone is None:
        return None
    for face in faces or ():
        head = _head_ellipse(face, zone.shape)
        if head is not None:
            zone &= ~_head_with_hair(head, support)
    pixels = int(zone.sum())
    person = int(support.sum())
    # v5.1549 — un objetivo NOMBRADO («sin zapatos», «quita el coche») no se
    # descarta por ser grande respecto a la silueta medida: la foto real del
    # caso «la mujer debe ir sin zapatos» (850x1280) mide «shoes» 109 k px y
    # la silueta «The woman» solo 196 k px (los pies quedan fuera de esa
    # máscara), así que la cuota de la persona (50 %) rechazaba el objetivo
    # real y la ruta editaba la ropa con el prompt de los zapatos (medido
    # 2026-12-11 21:47: residual 0 % en la zona de ropa y objetivo intacto
    # fuera de ella). El tope pasa a ser la foto: un objeto local no puede
    # cubrir media imagen, pero sí más de media silueta fragmentada.
    photo_px = max(1, int(image.width) * int(image.height))
    if pixels < 400 or pixels > max_ratio * photo_px:
        return None
    if person and pixels > max_ratio * person:
        print(
            f"[ImgEditor] Objetivo local «{query}»: {pixels} px = "
            f"{100.0 * pixels / person:.0f} % de la silueta medida; es el "
            "objetivo nombrado y la silueta no lo contiene entero",
            flush=True,
        )
    print(
        f"[ImgEditor] Objetivo local «{query}» medido en la persona: "
        f"{pixels} px ({100.0 * pixels / max(1, person):.1f} % de ella)",
        flush=True,
    )
    return zone


def _measure_named_target_zone(manager, image, subject, target_query, faces,
                               target_protection, local_target_settings):
    """Zona final medida de un objetivo nombrado.

    v5.1644 — mide a foto completa, localiza el objetivo y descarta los
    componentes que caen sobre otra persona. La usan tanto la confirmación
    de la zona como la reasignación de dueño, para que ambas decidan sobre
    la MISMA medida final: en la sesión real del 2026-12-29 la medida cruda
    conservaba un resto sobre el sujeto (≥400 px) y la localizada caía
    entera sobre otra persona (373.260 → 0 px); el dueño no se reasignaba y
    luego la zona confirmada se descartaba.

    Devuelve (zona_final|None, confirmada, px_descartados,
    px_medidos_antes_de_descartar, zona_antes_de_descartar).
    """
    if not target_query:
        return None, False, 0, 0, None
    target_zone = _measured_target_zone(manager, image, subject, target_query, faces)
    if target_zone is None:
        return None, False, 0, 0, None
    measured_px = int(np.asarray(target_zone, dtype=bool).sum())
    try:
        from roop.img_editor.object_grounding import localize_target_mask

        target_zone, local_target_confirmed = localize_target_mask(
            image, target_zone, target_query, manager._get_clipseg_masker(),
            local_target_settings, protected=target_protection,
        )
        _fixed_zone, _dropped_px = _drop_wrong_person_components(
            manager, image, target_zone, subject, local_target_settings)
        if _dropped_px:
            print(
                f"[ImgEditor] Objetivo «{target_query}»: "
                f"{int(_dropped_px)} px caen sobre otra persona y se "
                f"descartan (zona {int(np.asarray(target_zone).sum())} "
                f"→ {int(np.asarray(_fixed_zone).sum())} px)",
                flush=True,
            )
            pre_drop = np.asarray(target_zone, dtype=bool).copy()
            target_zone = _fixed_zone if _fixed_zone.any() else None
            local_target_confirmed = False
            measured_px = int((pre_drop).sum())
        else:
            pre_drop = np.asarray(target_zone, dtype=bool).copy()
    except Exception:
        return None, False, 0, 0, None
    if target_zone is None:
        return None, False, int(_dropped_px), measured_px, pre_drop
    return (
        target_zone, local_target_confirmed, int(_dropped_px),
        measured_px, pre_drop,
    )


def _confirm_named_target_zone(manager, image, subject, target_query, faces,
                              target_protection, local_target_settings):
    """Mide el objetivo nombrado a foto completa y descarta otras personas.

    La medición por nombre no puede pasar por el filtro de solape/piel de
    `_request_region_on_subject`: un zapato (u otro objeto) suele quedar fuera
    de la silueta de la persona y aun así es el objetivo. La medición a foto
    completa de `_measured_target_zone` sí lo conserva y une componentes. Se
    aplica a cualquier objetivo nombrado, no a un objeto concreto.
    """
    if not target_query:
        return None, False, None, False
    target_zone, local_target_confirmed, _dropped_px, _measured_px, _pre = \
        _measure_named_target_zone(
            manager, image, subject, target_query, faces,
            target_protection, local_target_settings)
    if target_zone is None:
        return None, False, None, False
    initial_target_zone = np.asarray(target_zone, dtype=bool).copy()
    person_ys = np.nonzero(subject)[0]
    lower_body_target = False
    if person_ys.size:
        top, bottom = float(person_ys.min()), float(person_ys.max())
        _tz_ys = np.nonzero(target_zone)[0]
        if _tz_ys.size:
            center = float(_tz_ys.mean())
            _tz_bottom = float(_tz_ys.max())
            lower_body_target = (
                (center - top) / max(1.0, bottom - top) >= 0.65
                or (_tz_bottom - top) / max(1.0, bottom - top) >= 0.60)
        else:
            lower_body_target = False
    print(
        "[ImgEditor] Sin selección: «%s» localizado y medido en la "
        "foto → zona local del objetivo%s" % (
            target_query,
            " (parte baja de la persona)" if lower_body_target else "",
        ),
        flush=True,
    )
    return target_zone, local_target_confirmed, initial_target_zone, lower_body_target


def _resolve_named_target_owner(manager, image, subject, people, inside,
                               target_query, local_settings):
    """Si el objetivo nombrado está en otra persona, usa a su dueño como sujeto.

    «La mujer debe ir sin zapatos» en una foto con dos mujeres: la zona «shoes»
    puede medir los zapatos de la mujer de la izquierda mientras la silueta
    «The woman» elige la de la derecha. Editar a la de la derecha deja los
    zapatos y repinta a la otra. Se mide el objetivo contra el sujeto; si no le
    pertenece y hay un componente de persona que lo contiene, ese componente
    y su cara pasan a ser el sujeto. Sin objetivo nombrado o sin dueño claro
    no se cambia nada.
    """
    if not target_query or subject is None or not people:
        return subject, inside, False
    target_protection = np.zeros_like(subject, dtype=bool)
    for face in people:
        head = _head_ellipse(face, target_protection.shape)
        if head is not None:
            target_protection |= _head_with_hair(head, subject)
    target_zone, _confirmed, dropped, target_px, pre_drop = \
        _measure_named_target_zone(
            manager, image, subject, target_query, inside,
            target_protection, local_settings)
    if target_px < 400:
        return subject, inside, False
    if target_zone is not None and int(np.asarray(target_zone).sum()) >= 400:
        # El sujeto tiene una parte real del objetivo (medida final ya
        # localizada); se le respeta y no se cambia de sujeto.
        return subject, inside, False
    if int(dropped) < target_px * 0.98 or pre_drop is None:
        return subject, inside, False
    # El objetivo entero está en otra persona: se elige el componente de
    # persona que más lo contiene y la cara dentro de él.
    try:
        masker = manager._get_clipseg_masker()
        person_mask = masker.generate_mask(image, "person") if masker is not None else None
        if person_mask is None:
            return subject, inside, False
        person_arr = np.asarray(
            person_mask.convert("L").resize(image.size, Image.Resampling.NEAREST)
        ) > 127
    except Exception:
        return subject, inside, False
    import cv2

    count, labels = cv2.connectedComponents(person_arr.astype(np.uint8), connectivity=8)
    target_arr = np.asarray(pre_drop, dtype=bool)
    best_label, best_overlap = None, 0
    for label in range(1, count):
        component = labels == label
        overlap = int((component & target_arr).sum())
        if overlap > best_overlap:
            best_label, best_overlap = label, overlap
    if best_label is None or best_overlap < 400:
        return subject, inside, False
    owner_component = labels == best_label
    component_faces = _faces_inside(owner_component, people)
    if len(component_faces) > 1:
        # A merged person segment cannot disambiguate by detector order.
        if len(inside) != 1 or not any(face is inside[0] for face in component_faces):
            return subject, inside, False
        owner_face = inside[0]
    else:
        owner_face = next(iter(component_faces), None)
    if owner_face is None:
        ys, xs = np.nonzero(target_arr)
        if ys.size == 0:
            return subject, inside, False
        tx, ty = float(xs.mean()), float(ys.mean())
        best_face, best_dist = None, None
        for face in people:
            try:
                x1, y1, x2, y2 = [float(value) for value in face.bbox]
            except Exception:
                continue
            fx, fy = (x1 + x2) / 2, (y1 + y2) / 2
            dist = (fx - tx) ** 2 + (fy - ty) ** 2
            if best_dist is None or dist < best_dist:
                best_dist, best_face = dist, face
        owner_face = best_face
    if owner_face is None:
        return subject, inside, False
    print(
        "[ImgEditor] Sin selección: objetivo «%s» está en otra persona "
        "(componente %d, %d px); se usa a su dueña como sujeto"
        % (target_query, best_label, best_overlap),
        flush=True,
    )
    return owner_component, [owner_face], True


def _measured_body_zone(manager, image, support, query, threshold=0.35,
                        max_ratio=0.5):
    """Objeto local que toca o cuelga del cuerpo de la persona medida.

    Se mantiene el comportamiento cerrado del punto anterior (silueta
    extendida con margen + barrido por mitades + crecimiento del objeto).

    Los tres datos de los que vive esta función (la caja de la persona, el
    masker y las mitades) se miden AQUÍ: sin ellos la primera línea lanza
    NameError, el caller lo traga con `except Exception` y la ruta cae siempre
    al barrido global de 352 px, que devuelve una zona enorme y fuera del
    objeto (medido 2026-10-29: 381870 px con solo 55 % dentro de la caja del
    calzado, frente a 164 k px / 97 % midiendo en las mitades).
    """
    if not query:
        return None
    try:
        masker = manager._get_clipseg_masker()
    except Exception:
        return None
    if masker is None:
        return None
    support = np.asarray(support, dtype=bool)
    ys, xs = np.nonzero(support)
    if not xs.size:
        return None
    margin = max(8, int(round(0.04 * max(
        int(xs.max()) - int(xs.min()) + 1,
        int(ys.max()) - int(ys.min()) + 1))))
    x1 = max(0, int(xs.min()) - margin)
    y1 = max(0, int(ys.min()) - margin)
    x2 = min(image.width, int(xs.max()) + 1 + margin)
    y2 = min(image.height, int(ys.max()) + 1 + margin)
    half = max(1, (y2 - y1) // 2)
    found = np.zeros(support.shape, dtype=bool)
    for by1, by2 in ((y1, min(y2, y1 + half)), (max(y1, y2 - half), y2)):
        if by2 - by1 < 16:
            continue
        try:
            probability = masker.probability(
                image.crop((x1, by1, x2, by2)), query)
        except Exception:
            continue
        if probability is None:
            continue
        binary = np.asarray(probability) > threshold
        if binary.shape != (by2 - by1, x2 - x1):
            binary = np.asarray(
                Image.fromarray(binary.astype(np.uint8) * 255, "L").resize(
                    (x2 - x1, by2 - by1), Image.Resampling.NEAREST)) > 127
        found[by1:by2, x1:x2] |= binary
    if not found.any():
        return None
    fys, fxs = np.nonzero(found)
    object_side = max(int(fxs.max()) - int(fxs.min()) + 1,
                      int(fys.max()) - int(fys.min()) + 1)
    found = _dilate(found, max(3, int(round(0.06 * object_side))))
    grow = max(8, int(round(0.03 * (int(ys.max()) - int(ys.min()) + 1))))
    zone = found & _dilate(support, grow)
    return zone if int(zone.sum()) >= 400 else None


def _measured_scene_zone(manager, image, support, query, threshold=0.35,
                         max_ratio=0.5):
    """Objeto local que no toca al cuerpo: animales, personas, objetos,
    partes de fondo que la instrucción de quitar/ocultar pide.

    La persona sigue como filtro de pertenencia solo cuando el objeto la
    toca (la misma lógica del punto anterior), pero nunca obliga al
    resultado a estar dentro de la silueta.
    """
    if not query:
        return None
    try:
        from roop.img_editor.img_editor_manager import (
            _visual_request_queries_from_query,
        )
        queries = _visual_request_queries_from_query(query)
    except Exception:
        queries = []
    if not queries:
        queries = [query]
    try:
        masker = manager._get_clipseg_masker()
    except Exception:
        return None
    if masker is None or not hasattr(masker, "generate_mask"):
        return None
    found = np.zeros(image.size[::-1], dtype=bool)
    for q in queries:
        try:
            mask = masker.generate_mask(image, q)
        except Exception:
            continue
        if mask is None:
            continue
        arr = np.asarray(mask.convert("L").resize(image.size,
                       Image.Resampling.NEAREST)) > 127
        if not arr.any():
            continue
        found |= arr
    if not found.any():
        return None
    obj_px = int(found.sum())
    # v5.1549 — la cuota se mide contra la foto, no contra la silueta: la
    # máscara de persona puede terminar por encima de los pies (medido
    # 2026-12-11: «The woman» y96–870, «shoes» y670–1279) y convertir el
    # objetivo real en «más de media persona». El objeto sigue siendo local
    # si no cubre media imagen.
    photo_px = max(1, int(image.width) * int(image.height))
    if obj_px >= max_ratio * photo_px:
        return None
    # Crecer ligeramente el objeto medido, nunca al cuerpo, para no dejar
    # restos (mismo razonamiento anterior).
    fys, fxs = np.nonzero(found)
    object_side = max(int(fxs.max()) - int(fxs.min()) + 1,
                      int(fys.max()) - int(fys.min()) + 1)
    found = _dilate(found, max(3, int(round(0.06 * object_side))))
    ys, xs = np.nonzero(support)
    if xs.size:
        grow = max(8, int(round(0.03 * (int(ys.max()) - int(ys.min()) + 1))))
        near_person = _dilate(support, grow)
    else:
        near_person = np.zeros(image.size[::-1], dtype=bool)
    # El objeto pertenece a la persona si toca su silueta extendida;
    # si no la toca, se considera local dentro de la población de la foto.
    if (found & near_person).any():
        zone = found & near_person
    else:
        zone = found
    return zone if int(zone.sum()) >= 400 else None


def _zone_prompt(manager, settings, instruction, regime, negative_prompt):
    """The measured text for a change inside the selected zone.

    The template of the route, the shared enforcement clause, the measured
    recipe of the bald request (the one that avoids the documented "cap") and
    the measured negative inside the text (with CFG=1 the negative has no
    effect of its own).
    """
    text = settings["prompt_template"].format(instruction=instruction)
    if regime["enforce_clause"]:
        text += regime["enforce_clause"]
    try:
        text += manager._bald_recipe_tail(instruction)
    except Exception:
        pass
    negative = negative_prompt or regime["negative_prompt"]
    if negative:
        text += f" Avoid: {negative}."
    return text, negative


def _blend_head_boundary(image, patch, effective, box):
    """Match the patch boundary to the photo while retaining source gradients.

    The model can brighten the background around an otherwise correct head.
    A feathered ellipse still displays that bright oval. Poisson composition
    matches the measured boundary; exact exterior restoration remains final.
    """
    import cv2

    support = np.asarray(effective.convert("L")) >= 128
    ys, xs = np.where(support)
    if not xs.size:
        raise ValueError("La cabeza no tiene soporte de integración")
    center = ((int(xs.min()) + int(xs.max()) + 1) // 2,
              (int(ys.min()) + int(ys.max()) + 1) // 2)
    blended = cv2.seamlessClone(
        cv2.cvtColor(np.asarray(patch.convert("RGB")), cv2.COLOR_RGB2BGR),
        cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2BGR),
        np.asarray(effective.crop(box).convert("L")), center, cv2.NORMAL_CLONE,
    )
    candidate = Image.fromarray(cv2.cvtColor(blended, cv2.COLOR_BGR2RGB))
    return Image.composite(candidate, image, effective)


def edit_painted_qwen_region(
    manager, image, prompt, mask, *, seed=None, progress_callback=None,
    cancel_check=None, quality_mode=False, auto_upscale=False, enhance_tier="hd",
    quality_preserve_faces=True, quality_steps=None, finish_only=False,
):
    """A real user-painted mask is authoritative, without fabricated selector IDs."""
    def omitted(reason):
        return image.copy(), f"Omitida: {reason}; se conserva la imagen", None

    try:
        if not isinstance(mask, Image.Image) or mask.size != image.size:
            return omitted("la máscara pintada no corresponde a la foto")
        effective = mask.convert("L")
        box = effective.getbbox()
        if box is None or (not prompt.strip() and not finish_only):
            return omitted("la zona pintada o la instrucción está vacía")
        if cancel_check and cancel_check():
            return None, "Cancelado", None
        if finish_only:
            from roop.img_editor.top_tier_finish import run_top_tier_quality
            steps = dict(quality_steps or {})
            steps["upscale"] = False
            result, note, quality = run_top_tier_quality(
                image, enhance_tier=enhance_tier, use_generative=False,
                preserve_faces=quality_preserve_faces, quality_steps=steps,
                progress_callback=progress_callback, cancel_check=cancel_check,
            )
            if cancel_check and cancel_check():
                return None, "Cancelado", None
            if result is None:
                return omitted("el acabado no produjo una imagen")
            manager._last_quality_analysis = quality
            result = Image.composite(
                result.convert("RGB").resize(image.size, Image.Resampling.LANCZOS), image, effective,
            )
            manager._last_instruction_compliance = {
                "compliant": None, "source": "regional_finish", "note": "solo acabado clásico",
            }
            return result, f"Solo acabado regional | exterior protegido | {note}", effective
        if not manager._active_budget_left():
            return None, "Presupuesto de pasadas agotado", None
        settings = selection.load_settings()["edit"]
        context = float(settings["crop_context_fraction"])
        if not math.isfinite(context) or context < 0:
            return omitted("el contexto de recorte no es válido")
        box = _zone_crop_box(*box, image.width, image.height, context)
        model, label = _regional_model("qwen_edit", settings)
        allowed, note = allow_model(model["model_file"])
        if not allowed:
            return None, note, None
        from ui.tabs.comfy_launcher import is_comfyui_running, start
        if not is_comfyui_running():
            ok, note, _ = start(directly_run=True)
            if not ok:
                return omitted(f"ComfyUI no disponible: {note}")
        from roop.img_editor.prompt_translator import translate_prompt
        from roop.img_editor.edit_execution import record_execution_scope
        instruction = translate_prompt(prompt.strip())
        record_execution_scope("zona pintada por el usuario; exterior protegido")
        manager._release_local_gpu_before_comfy()
        client, ok, note = _load_regional_client("qwen_edit", model)
        if not ok:
            return omitted(f"{label} no disponible: {note}")
        generated, note = client.generate(
            image=image.crop(box), prompt=instruction, seed=seed,
            num_inference_steps=model["steps"], guidance_scale=model["cfg"],
            denoise=model["denoise"], progress_callback=progress_callback,
            cancel_check=cancel_check,
        )
        if cancel_check and cancel_check():
            return None, "Cancelado", None
        if generated is None or generated.image is None:
            return omitted(f"{label} no produjo una imagen: {note}")
        manager._spend_active_pass()
        result = image.copy()
        result.paste(generated.image.convert("RGB").resize(image.crop(box).size, Image.Resampling.LANCZOS), box)
        result = Image.composite(result, image, effective)
        finish_note = ""
        if quality_mode or auto_upscale:
            from roop.img_editor.top_tier_finish import run_top_tier_quality
            steps = dict(quality_steps or {})
            steps["upscale"] = False
            result, finish_note, quality = run_top_tier_quality(
                result, enhance_tier=enhance_tier, use_generative=False,
                preserve_faces=quality_preserve_faces, quality_steps=steps,
                progress_callback=progress_callback, cancel_check=cancel_check,
            )
            manager._last_quality_analysis = quality
        if cancel_check and cancel_check():
            return None, "Cancelado", None
        if result is None:
            return omitted("el acabado no produjo una imagen")
        # Restore only the exterior: do not multiply a soft brush alpha twice.
        keep = Image.fromarray((np.asarray(effective) > 0).astype(np.uint8) * 255, "L")
        result = Image.composite(result.convert("RGB").resize(image.size, Image.Resampling.LANCZOS), image, keep)
        manager._last_instruction_compliance = {
            "compliant": None, "source": "painted_region", "note": "cumplimiento visual pendiente",
        }
        return result, f"{label}: {note} | zona pintada; exterior protegido {finish_note}", effective
    except Exception as error:
        return omitted(f"no se pudo editar la zona pintada ({error})")


def edit_selected_region(
    manager, image, prompt, analysis, ids, *, engine, negative_prompt="",
    num_inference_steps=None, guidance_scale=None, seed=None,
    progress_callback=None, quality_mode=False, auto_upscale=False,
    enhance_tier="hd", quality_preserve_faces=True, quality_steps=None,
    cancel_check=None, finish_only=False,
):
    """Return a protected edit or the original with an explicit omission."""
    print(f"[ImgEditor] DEBUG edit_selected_region: ids={ids}, engine={engine}", flush=True)
    def omitted(reason):
        print(f"[ImgEditor] DEBUG omitted: {reason}", flush=True)
        return image.copy(), f"Omitida: {reason}; se conserva la imagen", None

    try:
        valid, reason = selection.validate_selection(image, analysis, ids)
        if not valid:
            return omitted(reason)
        if engine not in ("kontext", "longcat", "qwen_edit"):
            return omitted("el motor elegido no admite selección visual")
        if engine == "qwen_edit" and not finish_only and not manager._active_budget_left():
            return None, "Presupuesto de pasadas agotado", None
        if not (prompt or "").strip() and not finish_only:
            return omitted("escribe el cambio para las zonas seleccionadas")

        settings = selection.load_settings()["edit"]
        mask = selection.union_mask(analysis, ids)
        if mask is None:
            return omitted("la selección no tiene una máscara medible")
        support = np.asarray(mask) > 0
        protected = selection.protection_mask(analysis, ids)
        if protected is not None:
            support &= np.asarray(protected) == 0
        if not support.any():
            return omitted("la región coincide completamente con cabezas protegidas")
        if engine == "qwen_edit" and finish_only:
            return edit_painted_qwen_region(
                manager, image, prompt, Image.fromarray(support.astype(np.uint8) * 255, "L"),
                quality_mode=quality_mode, auto_upscale=auto_upscale, enhance_tier=enhance_tier,
                quality_preserve_faces=quality_preserve_faces, quality_steps=quality_steps,
                progress_callback=progress_callback, cancel_check=cancel_check, finish_only=True,
            )
        from roop.img_editor.edit_execution import record_execution_scope
        record_execution_scope(
            f"selección visual protegida ({float(support.mean()):.1%} del fotograma)"
        )
        ys, xs = np.where(support)
        x1, y1, x2, y2 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
        context = float(settings["crop_context_fraction"])
        # A detected head is already a bounded anatomical reference. Object
        # segmenters can return only a small visible part: show enough of the
        # source around that part for the editor to recognize the whole item.
        # The write mask remains exactly the measured user selection.
        selected_kinds = {region.kind for region in analysis.regions if region.id in set(ids)}
        if "head" in selected_kinds:
            # A head crop with wide context can contain a second person, and
            # the editor then applies the instruction to the wrong face. The
            # head is already bounded, so it only needs a narrow margin.
            head_context = float(settings["head_crop_context_fraction"])
            if not math.isfinite(head_context) or head_context < 0:
                return omitted("configuración de contexto de cabeza inválida")
            context = min(context, head_context)
        if "object" in selected_kinds:
            object_context = float(settings["object_context_fraction"])
            if not math.isfinite(object_context) or object_context < 0:
                return omitted("configuración de contexto de objeto inválida")
            context = max(context, object_context)
        minimum = int(settings["minimum_reference_side"])
        if not math.isfinite(context) or context < 0 or minimum < 1:
            return omitted("configuración de recorte inválida")
        pad_x, pad_y = math.ceil((x2 - x1) * context), math.ceil((y2 - y1) * context)
        x1, x2 = max(0, x1 - pad_x), min(image.width, x2 + pad_x)
        y1, y2 = max(0, y1 - pad_y), min(image.height, y2 + pad_y)
        # Expand context for narrow objects. Never resize a mask or feed a
        # zero-sized latent to the client (it floors dimensions to 64).
        for axis in (0, 1):
            lo, hi, limit = (x1, x2, image.width) if axis == 0 else (y1, y2, image.height)
            extra = max(0, minimum - (hi - lo))
            lo = max(0, lo - (extra + 1) // 2)
            hi = min(limit, max(hi, lo + minimum))
            lo = max(0, min(lo, hi - minimum))
            if axis == 0:
                x1, x2 = lo, hi
            else:
                y1, y2 = lo, hi
        if x2 - x1 < minimum or y2 - y1 < minimum:
            return omitted("la foto no permite un recorte válido para Kontext")
        maximum = int(settings["maximum_reference_side"])
        if maximum < minimum:
            return omitted("configuración de resolución inválida")
        # The client's thumbnail then floors both axes to latent blocks. Add
        # real context for very tall/wide selections instead of a zero axis.
        target_width = max(minimum, math.ceil((y2 - y1) * minimum / maximum))
        target_height = max(minimum, math.ceil((x2 - x1) * minimum / maximum))
        for axis, target in ((0, target_width), (1, target_height)):
            lo, hi, limit = (x1, x2, image.width) if axis == 0 else (y1, y2, image.height)
            extra = max(0, target - (hi - lo))
            lo = max(0, lo - (extra + 1) // 2)
            hi = min(limit, max(hi, lo + target))
            lo = max(0, min(lo, hi - target))
            if hi - lo < target:
                return omitted("el formato de la foto no permite un latente válido")
            if axis == 0:
                x1, x2 = lo, hi
            else:
                y1, y2 = lo, hi
        if (x2 - x1) * (y2 - y1) > image.width * image.height * float(settings["crop_max_area"]):
            return omitted("el contexto supera el límite de recorte configurado")
        box = (x1, y1, x2, y2)
        original_crop = image.crop(box)
        if cancel_check and cancel_check():
            return None, "Cancelado", None

        # A nearby unselected person inside the crop makes the target
        # ambiguous, and the editor applies the instruction to that face.
        # The reference is blinded for the unselected heads; the original
        # pixels of those heads are restored by the protected composition.
        blind_radius = int(settings["blind_dilate_radius"])
        if blind_radius < 0:
            return omitted("configuración de cegado inválida")
        selected_mask = selection.union_mask(analysis, ids)
        blinded = selection.blind_unselected_in_reference(
            analysis, ids, image, dilate_radius=blind_radius, keep_mask=selected_mask)
        reference = blinded.crop(box)
        blind_note = ""
        if not np.array_equal(np.asarray(reference.convert("L")),
                              np.asarray(original_crop.convert("L"))):
            blind_note = f" | halo gris de {blind_radius}px en las cabezas no seleccionadas"
        if cancel_check and cancel_check():
            return None, "Cancelado", None

        from roop.img_editor.prompt_translator import translate_prompt
        instruction = translate_prompt(prompt.strip())
        model, engine_label = _regional_model(engine, settings)
        # v5.1227 — el régimen de la ruta regional se MIDE con el mismo
        # analizador de conceptos que la ruta global. Antes esta ruta usaba un
        # régimen fijo (EDIT + ancla 'offset'), y con tokens limpios el ancla
        # copia la foto: el modelo devolvía la misma imagen con el zapato
        # quitado y la ropa intacta (log real 21:03). Ahora la ruta regional
        # recibe el mismo tratamiento medido: reference method, negative por
        # dirección y frase de estado final.
        regime = manager.measured_body_regime(
            prompt.strip(), instruction, engine=engine)
        # v5.1232 — la misma medición, para la APARIENCIA sobre una cabeza
        # seleccionada. Medido en el caso real del usuario (log 22:14, foto
        # con dos personas, cabeza seleccionada + «debe ser calvo»): la ruta
        # con ancla (`EDIT ref=offset`, 20 pasos) NO editó nada — el ancla
        # copia la foto y el pelo se quedó igual. El motor que sigue el
        # texto es el mismo con visión que en el cambio corporal.
        appearance_facts = {}
        try:
            appearance_facts = manager._prompt_authority_facts(
                prompt.strip(), instruction)
        except Exception:
            appearance_facts = {}
        head_selected = any(
            region.kind == "head" and region.id in set(ids)
            for region in analysis.regions)
        # People from the visual inventory have kind "object". The same
        # measured containment already makes their head editable/unblinded;
        # use it here too, rather than sending the entire scene to Kontext.
        contained_head = None
        if (not head_selected and len(ids) == 1 and not regime["body"]
                and appearance_facts.get("local_appearance")):
            contained = [
                region for region in analysis.regions
                if region.kind == "head" and selection._head_inside_selection(
                    region.mask, selected_mask,
                    float(settings["head_inclusion_coverage"]))
            ]
            if len(contained) == 1:
                contained_head = contained[0]
        # v5.1234 — el cambio de apariencia sobre la cabeza seleccionada usa
        # la RECETA FOCAL de la ruta global: el recorte con su contexto (sin
        # el lienzo regional), la edición anclada y el texto medido de
        # apariencia (con la receta de calvicie, que evita el «gorrito»).
        # Medido: esa receta SÍ ejecuta (pelo 139,4 → 196,9, cabeza calva
        # coherente) y respeta la selección (solo se escribe el soporte
        # medido). Descartadas las otras: el ancla con el lienzo no cambia
        # nada (copy machine), el agujero con el motor con visión sustituye la
        # cabeza por una inventada (el usuario, 01:40: «una edición pésima»)
        # y reinterpretar el marco ignora la zona marcada (el usuario:
        # «lo de la selección de formas detectadas no funciona»).
        appearance_head = bool(
            not regime["body"] and (head_selected or contained_head is not None)
            and appearance_facts.get("local_appearance"))
        # v5.1238 — cambio de POSE/ÁNGULO medido («CAMBIA EL ANGULO, IMAGEN
        # DE LATERAL», caso real del usuario 22/10 que no hizo nada). Un
        # cambio de postura no es un parche local: el cuerpo se mueve entero,
        # así que solo puede rehacerlo el motor que SIGUE EL TEXTO (el de
        # visión, sin ancla y sin agujero). La ruta ordinaria con lienzo +
        # ancla está medida como «copia la foto y no cambia nada» (copy
        # machine), que es exactamente lo que falló. El marco se reinterpreta
        # y las caras medidas de las demás personas se conservan de la foto
        # original (la regla de protección del proyecto).
        pose_change = bool(
            not regime["body"] and not appearance_head
            and appearance_facts.get("pose"))
        if appearance_head:
            print(
                "[ImgEditor] Selección: cambio de apariencia medido sobre la "
                "cabeza seleccionada → recorte con contexto y texto medido "
                "(la zona marcada es lo que se escribe)",
                flush=True,
            )
        # v5.1233 — SEÑAL CERO = SEÑAL, pero AVISADO, no secuestrado: una
        # instrucción que el analizador no mide no es un pedido débil, es un
        # pedido que su vocabulario no cubre (caso real del usuario, 00:09:
        # «debe ser cxalvo»). La ruta global regenera el marco y puede
        # tratarlo como señal fuerte; la ruta de selección escribe solo la
        # zona medida, así que secuestrar su motor rompería los casos
        # validados (calidad, ángulo, postura). Lo que sí se hace es **decirlo**:
        # un no-op silencioso se convierte en un aviso.
        measured_signal = bool(
            appearance_facts.get("body")
            or appearance_facts.get("local_appearance")
            or appearance_facts.get("local_region")
            or appearance_facts.get("region_ambiguous")
            or appearance_facts.get("structural_add")
            or appearance_facts.get("pose")
            or appearance_facts.get("authority")
            or appearance_facts.get("structural_remove")
            or appearance_facts.get("scenario"))
        unmeasured_note = ""
        if not measured_signal and not regime["body"]:
            unmeasured_note = (
                " | sin señal medida en la instrucción (revisa la ortografía "
                "o el vocabulario: puede que el motor no la ejecute)")
            print(
                "[ImgEditor] Selección: la instrucción no tiene ninguna señal "
                "medida; se avisa en el resultado",
                flush=True,
            )
        # v5.1228 — la zona que el modelo REGENERA se mide aparte de la zona
        # que se ESCRIBE. Medido sobre la foto real: con la silueta entera como
        # zona de generación, el modelo re-inventa a la persona (cara y pelo
        # distintos). La ropa medida es la superficie de un cambio local.
        # v5.1244 — una exposición de todo el cuerpo no cabe en el fragmento
        # de ropa (log 00:54: 21568 px, el torso sí y el pantalón no). La
        # zona es la persona medida menos la cabeza.
        generation_zone = None
        zone_label = "zona medida"
        vision_body = False
        if appearance_head and contained_head is not None:
            generation_zone = support & (np.asarray(contained_head.mask.convert("L")) >= 128)
            head_mask = Image.fromarray(generation_zone.astype(np.uint8) * 255, "L")
            focal = manager._crop_focal_context(
                image, head_mask, max_area=float(settings["crop_max_area"]))
            if focal is None:
                return omitted("la cabeza contenida no admite un recorte fiable")
            box = focal[2]
            original_crop = image.crop(box)
            reference = blinded.crop(box)
        if regime["body"]:
            uncover = str(regime["direction"]).lower() == "uncover"
            full_body = bool(
                uncover and manager.measured_full_body_exposure(instruction))
            clothing = None
            if not full_body:
                clothing = _measured_clothing_zone(
                    manager, image, support, analysis)
                # Coordinated body removals can name more than the clothing
                # segmenter measured. Give the motor the selected person below
                # the head while keeping the requested state local in the text.
                if (clothing is not None and uncover
                        and manager.measured_uncover_is_whole_person(
                            instruction, int(support.sum()), int(clothing.sum()))):
                    generation_zone = _person_without_head(support, analysis)
                    zone_label = "persona medida menos la cabeza"
                    print(
                        "[ImgEditor] Selección: retirada corporal coordinada; "
                        f"zona ampliada a {zone_label}",
                        flush=True,
                    )
            if full_body:
                true_full_body = manager.is_true_full_body_exposure(instruction)
                # Explicit full-body vocabulary ("sin ropa", "naked", etc.) ALWAYS uses full person
                if true_full_body:
                    generation_zone = np.asarray(support, dtype=bool).copy()
                    zone_label = "persona medida completa (con cabeza)"
                    print(
                        "[ImgEditor] Selección: exposición completa EXPLÍCITA "
                        f"→ {zone_label}",
                        flush=True,
                    )
                elif manager.measured_full_body_exposure(instruction):
                    # v5.125x — para exposición completa medida ("sin ropa",
                    # "naked"), probar primero la zona de ropa medida. Si la
                    # ropa cubre suficiente de la persona, regenerar solo la
                    # ropa (cabeza excluida) en vez de todo el cuerpo. Si la
                    # ropa es un fragmento (p. ej. 33 %), regenerar la persona
                    # COMPLETA (con cabeza) para color/escala coherentes.
                    clothing = _measured_clothing_zone(
                        manager, image, support, analysis)
                    person_px = int(
                        np.asarray(support, dtype=bool).sum())
                    min_ratio = manager._clothing_zone_min_ratio()
                    if (clothing is not None
                            and int(clothing.sum())
                            >= min_ratio * max(1, person_px)):
                        generation_zone = clothing
                        zone_label = "zona de ropa medida"
                        print(
                            "[ImgEditor] Selección: exposición completa "
                            "medida pero la ropa cubre suficiente de la "
                            f"persona → zona de ropa medida "
                            f"({int(clothing.sum())} px)",
                            flush=True,
                        )
                    else:
                        # Clothing is a fragment or not found: replace entire person
                        # including head for coherent result.
                        generation_zone = np.asarray(support, dtype=bool).copy()
                        zone_label = "persona medida completa (con cabeza)"
                        if clothing is not None:
                            print(
                                "[ImgEditor] Selección: exposición completa "
                                f"medida pero la ropa ({int(clothing.sum())} px) "
                                f"es un fragmento de la persona ({person_px} px) → "
                                "persona medida completa (con cabeza)",
                                flush=True,
                            )
                        else:
                            print(
                                "[ImgEditor] Selección: ropa no medida → "
                                "persona medida completa (con cabeza)",
                                flush=True,
                            )
                else:
                    # Non-full-body: always use person without head to include legs.
                    generation_zone = _person_without_head(support, analysis)
                    zone_label = "persona medida menos la cabeza"
                    if true_full_body:
                        print(
                            "[ImgEditor] Selección: exposición completa real "
                            f"(body_exposure_full) → {zone_label}",
                            flush=True,
                        )
            if generation_zone is None:
                if clothing is None:
                    clothing = _measured_clothing_zone(
                        manager, image, support, analysis)
                generation_zone = clothing
                if generation_zone is not None:
                    zone_label = "zona de ropa medida"
            if generation_zone is not None:
                print(
                    f"[ImgEditor] Selección: cambio corporal medido "
                    f"(dirección={regime['direction']}, "
                    f"intensidad={regime['intensity']:.2f}) → {zone_label} "
                    f"({int(generation_zone.sum())} px)",
                    flush=True,
                )
            else:
                print(
                    f"[ImgEditor] Selección: cambio corporal medido "
                    f"(dirección={regime['direction']}, "
                    f"intensidad={regime['intensity']:.2f}) → zona medida completa",
                    flush=True,
                )
            vision_body = bool(
                engine in ("longcat", "qwen_edit") and regime["body"]
                and generation_zone is not None)
        # v5.1251 — la ruta regional se ejecuta siempre con el Kontext
        # configurado, así que el modelo planificado tiene que existir TAMBIÉN
        # cuando la instrucción no es un cambio corporal. Antes se asignaba
        # solo dentro de la rama corporal y cualquier otra edición con
        # selección moría con «local variable 'planned_model' referenced
        # before assignment» (probe de régimen: 3/11). Igual con `vision_body`:
        # solo existe cuando la instrucción es un cambio corporal medido.
        planned_model = model["model_file"]
        _report = current_execution()
        if _report is not None and getattr(_report, "automatic", False):
            permit_automatic_model(planned_model)
        allowed, policy_note = allow_model(planned_model)
        if not allowed:
            return None, policy_note, None
        from ui.tabs.comfy_launcher import is_comfyui_running, start
        if not is_comfyui_running():
            ok, note, _ = start(directly_run=True)
            if not ok:
                return omitted(f"ComfyUI no disponible: {note}")
        manager._release_local_gpu_before_comfy()
        client, ok, note = _load_regional_client(engine, model)
        if not ok:
            return omitted(f"{engine_label} no disponible: {note}")
        if cancel_check and cancel_check():
            return None, "Cancelado", None
        if vision_body:
            # LongCat sees the measured region and instruction; the masked
            # composition below keeps the rest of the original photo.
            body_prompt = manager._compose_generation_prompt(
                instruction, engine=engine,
                magnitude=max(0.75, float(regime["magnitude"])),
                body_transform=True,
                body_direction=regime["direction"],
                body_intensity=regime["intensity"],
            )
            if regime["enforce_clause"] and regime["enforce_clause"] not in body_prompt:
                body_prompt += regime["enforce_clause"]
            measured_negative = negative_prompt or regime["negative_prompt"]
            if measured_negative:
                body_prompt += f" Avoid: {measured_negative}."
            gen_options = {
                "prompt": body_prompt,
                "negative_prompt": measured_negative,
                "num_inference_steps": model["steps"],
                "step_cap": model["steps"],
                "guidance_scale": model["cfg"],
                "denoise": 1.0,
                "seed": seed,
                "progress_callback": progress_callback,
                "prompt_authority": True,
                "no_kontext": engine == "longcat",
                "keep_source_pixels": True,
                "preserve_frame": True,
                "cancel_check": cancel_check,
            }
            gen_options.update({
                "image": reference,
                "mask_image": Image.fromarray(
                    (generation_zone if generation_zone is not None else support).astype(np.uint8) * 255, "L").crop(box),
                "reference_image": reference,
            })
            print(
                f"[ImgEditor] Selección: cambio corporal medido → {engine_label} con máscara, "
                f"el prompt se escribe en la {zone_label} "
                "(el resto de la foto se conserva)",
                flush=True,
            )
        elif appearance_head:
            # v5.1235 — el cambio de apariencia sobre la cabeza seleccionada:
            # la RECETA FOCAL de la ruta global, que es la única medida que
            # edita una cabeza de forma coherente: el recorte con su contexto
            # a **buena resolución** (una cabeza de 136 px en una foto de 2841
            # no le da nada al modelo: medido, inventa el fragmento), la
            # edición ANCLADA (Kontext es un modelo de edición: con el ancla
            # la foto se conserva y el cambio se aplica encima; sin ancla
            # pinta una escena nueva) y el texto medido de apariencia (con la
            # receta de calvicie, que evita el «gorrito»). Lo que se escribe
            # sigue siendo solo el soporte medido: la selección manda.
            head_prompt, measured_negative = _zone_prompt(
                manager, settings, instruction, regime, negative_prompt)
            _focal = (
                manager._scale_kontext_focal_reference(reference)
                if engine == "kontext" else reference
            )
            gen_options = {
                "image": _focal,
                "prompt": head_prompt,
                "negative_prompt": measured_negative,
                "num_inference_steps": (
                    model["steps"] if engine == "longcat" or num_inference_steps is None
                    else num_inference_steps
                ),
                "guidance_scale": (
                    model["cfg"] if engine == "longcat" or guidance_scale is None
                    else guidance_scale
                ),
                "seed": seed,
                "progress_callback": progress_callback,
                "reference_latents_method": model.get("reference_latents_method", "index"),
                "cancel_check": cancel_check,
            }
            engine_options = dict(regime["engine"])
            engine_options.pop("measured_zone_mask", None)
            engine_options.pop("img2img_denoise", None)
            gen_options.update(engine_options)
        elif pose_change:
            # Cambio de postura/ángulo medido con Kontext en modo img2img puro:
            # el muestreador parte del latente de la foto con denoise alto y
            # SIN ReferenceLatent, porque el ancla con tokens limpios conserva
            # la postura vieja (copy machine medido).
            zone_prompt, measured_negative = _zone_prompt(
                manager, settings, instruction, regime, negative_prompt)
            gen_options = {
                "image": image,
                "prompt": zone_prompt,
                "negative_prompt": measured_negative,
                "num_inference_steps": model["steps"] if engine == "longcat" else 24,
                "step_cap": model["steps"] if engine == "longcat" else 24,
                "guidance_scale": model["cfg"] if engine == "longcat" else 3.5,
                "denoise": 1.0 if engine == "longcat" else 0.88,
                # v5.1251 — sin este kwarg el cliente mantiene el
                # ReferenceLatent y el ancla devuelve la postura vieja: el
                # mensaje decía «img2img puro» y el workflow iba anclado.
                "seed": seed,
                "progress_callback": progress_callback,
                "prompt_authority": True,
                "no_kontext": engine == "longcat",
                "keep_source_pixels": True,
                "preserve_frame": False,
                "cancel_check": cancel_check,
            }
            if engine == "kontext":
                gen_options["kontext_img2img_denoise"] = 0.90
            print(
                "[ImgEditor] Selección: cambio de postura/ángulo medido → "
                "Kontext img2img puro, marco reinterpretado (el texto manda; "
                "las caras de las demás personas se conservan)",
                flush=True,
            )
        else:
            # En Kontext el prompt negativo es inerte (la guía va en
            # FluxGuidance y el muestreo va a CFG=1): en un cambio corporal
            # medido, el «avoid» medido viaja dentro del texto positivo.
            _negative_in_text = (
                f" Avoid: {regime['negative_prompt']}."
                if regime["body"] and regime["negative_prompt"] else ""
            )
            gen_options = {
                "image": reference,
                # v5.1228 — la frase de estado va pegada a la instrucción, antes
                # de la cláusula de contexto: el modelo lee el estado final como
                # parte de lo que tiene que hacer en esa zona.
                "prompt": settings["prompt_template"].format(
                    instruction=instruction + regime["state_suffix"])
                + regime["enforce_clause"] + _negative_in_text,
                "negative_prompt": negative_prompt or regime["negative_prompt"],
                "num_inference_steps": (
                    model["steps"] if engine == "longcat" or num_inference_steps is None
                    else num_inference_steps
                ),
                "guidance_scale": (
                    model["cfg"] if engine == "longcat" or guidance_scale is None
                    else guidance_scale
                ),
                "seed": seed,
                "progress_callback": progress_callback,
                "reference_latents_method": model.get("reference_latents_method", "index"),
                "cancel_check": cancel_check,
            }
            if engine == "kontext":
                gen_options["reference_canvas"] = {
                    "max_side": settings["maximum_reference_side"],
                    "multiple": settings["reference_canvas_multiple"],
                }
            # v5.1228 — el cambio corporal medido se ejecuta sobre la ZONA MEDIDA
            # (modo «foto»): el modelo regenera solo el interior de la máscara y la
            # foto de alrededor se conserva. Sin la máscara, el ancla copia la foto
            # entera (medido: registro 0,999 y ropa intacta) y el cambio no se
            # ejecuta; con la foto regenerada entera el resultado no encaja con el
            # original (medido: registro 0,625, desplazamiento 24 px).
            engine_options = dict(regime["engine"])
            measured_zone = bool(engine_options.pop("measured_zone_mask", False))
            if measured_zone:
                zone = support if generation_zone is None else generation_zone
                measured_mask = Image.fromarray(zone.astype(np.uint8) * 255, "L")
                gen_options["mask_image"] = measured_mask.crop(box)
                gen_options["keep_source_pixels"] = True
                # v5.1228 — sin el ancla, el modelo no puede copiar la foto: solo
                # se regenera la zona medida (el resto lo conserva el muestreador).
                # Medido sobre la foto real: con ancla la ropa quedaba intacta
                # (torso 5,2 niveles); sin ancla y con la zona de ropa medida la
                # ropa cambia y la persona sobrevive.
                engine_options["kontext_img2img_denoise"] = float(
                    engine_options.pop("img2img_denoise", 1.0))
            # El régimen medido manda sobre el valor por defecto de la config.
            gen_options.update(engine_options)
        generated, note = client.generate(**gen_options)
        if cancel_check and cancel_check():
            return None, "Cancelado", None
        if generated is None or generated.image is None:
            return omitted(f"{engine_label} no produjo una imagen: {note}")
        if engine == "qwen_edit":
            manager._spend_active_pass()
        patch = generated.image.convert("RGB").resize(reference.size, Image.Resampling.LANCZOS)
        radius = float(settings["feather_radius"])
        if not math.isfinite(radius) or radius < 0:
            return omitted("configuración de borde inválida")
        if pose_change:
            # v5.1238 — la postura reinterpreta el marco: el cuerpo se mueve
            # entero. Las caras medidas de las demás personas se conservan.
            # El cambio corporal no entra aquí: se escribe en su zona.
            patch = generated.image.convert("RGB").resize(
                image.size, Image.Resampling.LANCZOS)
            if protected is not None and np.asarray(protected).any():
                effective = Image.fromarray(
                    (np.asarray(protected) == 0).astype(np.uint8) * 255, "L")
            else:
                effective = Image.new("L", image.size, 255)
            result = patch
        else:
            # The patch may come from the no-op retry (the vision engine).
            compose_zone = generation_zone if generation_zone is not None else support
            effective = Image.fromarray(compose_zone.astype(np.uint8) * 255, "L")
            alpha = np.asarray(effective.filter(ImageFilter.GaussianBlur(radius))).copy()
            alpha[~compose_zone] = 0
            alpha = Image.fromarray(alpha, "L")
            # The fallback inside the crop is the original photo, never the
            # blinded reference: the grey patch must never reach the result.
            result = image.copy()
            result.paste(Image.composite(patch, original_crop, alpha.crop(box)), box)
            if appearance_head and settings.get("head_blend_method") == "normal_clone":
                try:
                    matched = _blend_head_boundary(image, patch, effective, box)
                    if not manager._edit_is_nearly_unchanged(original_crop, matched.crop(box)):
                        result = matched
                        print("[ImgEditor] Borde de cabeza armonizado con la foto", flush=True)
                    else:
                        print("[ImgEditor] Ajuste de borde descartado: anulaba el cambio", flush=True)
                except Exception as blend_error:
                    print(f"[ImgEditor] Ajuste de borde omitido: {blend_error}", flush=True)
        finish_note = ""
        if quality_mode or auto_upscale:
            from roop.img_editor.top_tier_finish import run_top_tier_quality
            # v5.1321 — el exterior de una selección conserva píxeles y tamaño:
            # ampliar aquí se pagaba y se tiraba en el resize de abajo.
            selection_steps = dict(quality_steps or {})
            selection_steps["upscale"] = False
            result, finish_note, quality_analysis = run_top_tier_quality(
                result, enhance_tier=enhance_tier, use_generative=False,
                preserve_faces=quality_preserve_faces, quality_steps=selection_steps,
                progress_callback=progress_callback, cancel_check=cancel_check,
            )
            manager._last_quality_analysis = quality_analysis
        if cancel_check and cancel_check():
            return None, "Cancelado", None
        if result is None:
            return omitted("el acabado no devolvió una imagen")
        # Keep the source geometry so exterior protection is pixel-exact even
        # when a finisher enlarges the image. Restore after every finish step.
        result = result.convert("RGB").resize(image.size, Image.Resampling.LANCZOS)
        result = Image.composite(result, image, effective)
        manager._last_instruction_compliance = {
            "compliant": None, "source": "explicit_selection",
            "note": ("Marco reinterpretado (cambio de postura); "
                     "cumplimiento visual pendiente de inspección")
            if pose_change else
            "Zona medida; el resto de la foto se conserva; "
            "cumplimiento visual pendiente de inspección",
        }
        labels = ", ".join(region.label for region in analysis.regions if region.id in set(ids))
        if pose_change:
            message = (f"Selección: {labels} | {engine_label}: {note} | "
                       "marco reinterpretado (cambio de postura; las caras "
                       f"de las demás personas se conservan){unmeasured_note}")
        elif vision_body:
            message = (f"Selección: {labels} | {engine_label}: {note} | "
                       f"prompt escrito en la {zone_label}; el resto "
                       "de la foto se conserva")
        else:
            message = (f"Selección: {labels} | {engine_label}: {note} | "
                       f"exterior protegido{blind_note}{unmeasured_note}")
        if finish_note:
            message += f" | {finish_note} (tamaño de entrada conservado para proteger el exterior)"
        # v5.1547 — la selección manual tampoco declaraba el objetivo
        # medido: si una eliminación sigue medida con la misma consulta,
        # la nota lo avisa (se entrega la imagen, sin OK falso).
        _selected_left = manager._measured_removal_left(
            image, result, prompt, instruction, effective,
        )
        if _selected_left:
            manager._last_instruction_compliance = {
                "compliant": False,
                "source": "measured_removal",
                "detail": (
                    f"el objetivo «{_selected_left}» sigue medido en la foto"
                ),
            }
            message += (
                f" | Aviso: el objetivo «{_selected_left}» sigue medido "
                "en la foto (cumplimiento visual no verificado)"
            )
        return result, message, effective
    except Exception as error:
        return omitted(f"no se pudo editar la región ({error})")


def edit_described_subject(
    manager, image, raw_prompt, translated_prompt, faces, *, engine,
    automatic=False, negative_prompt="", seed=None, progress_callback=None, quality_mode=False,
    auto_upscale=False, enhance_tier="hd", quality_preserve_faces=True,
    quality_steps=None, cancel_check=None, pass_budget=None,
    force_partial: bool = False, partial_target: str = "",
):
    """One vision pass on the person the prompt names, when nobody is selected.

    Returns None when this request is not a body uncover, so the caller keeps
    its own route. A body uncover that cannot be placed on one person keeps
    the photo: the global route was redrawing the whole frame. Auto may use
    this measured route before its general LongCat pass; manual LongCat keeps
    its separate dispatcher.

    `pass_budget` is the shared counter of generation passes of the request
    (v5.1357, P3): this route may spend a pass only while the budget allows
    it, so a request that does not comply stops instead of chaining three
    passes and the direct route.
    """

    # v5.1562 — pasadas extra de la división en componentes: las N
    # pasadas iniciales de una zona dividida no son N rondas de mejora,
    # son una. Sin este margen, con max_passes=2 una zona de 2
    # componentes gastaba el presupuesto en la primera ronda y ningún
    # componente fallido llegaba al reintento (log 2026-12-14).
    _split_extra_passes = 0

    def _budget_left() -> bool:
        if not isinstance(pass_budget, dict):
            return True
        try:
            used = int(pass_budget.get("used", 0))
            limit = int(pass_budget.get("max", 0))
        except (TypeError, ValueError):
            return True
        return used < limit + int(_split_extra_passes)

    def _spend_pass() -> None:
        if isinstance(pass_budget, dict):
            try:
                pass_budget["used"] = int(pass_budget.get("used", 0)) + 1
            except (TypeError, ValueError):
                pass_budget["used"] = 1
    automatic_longcat = automatic and engine == "longcat"
    if engine not in ("kontext", "qwen_edit") and not automatic_longcat:
        return None
    raw_prompt = (raw_prompt or "").strip()
    translated_prompt = (translated_prompt or "").strip()
    if not raw_prompt and not translated_prompt:
        return None
    try:
        facts = manager._prompt_authority_facts(raw_prompt, translated_prompt)
    except Exception:
        return None
    _partial_force = False
    _partial_hint_target = ""
    from roop.img_editor import partial_removal as _partial_policy

    if (force_partial
            or _partial_policy.is_requested(raw_prompt, translated_prompt, "partial")):
        _hint = (partial_target
                 or manager._requested_removal_target(raw_prompt, translated_prompt))
        if _hint:
            _partial_force = True
            _partial_hint_target = _hint
    if _partial_force:
        facts = dict(facts)
        facts["body"] = True
        facts["body_direction"] = "uncover"
        facts["body_intensity"] = max(
            float(facts.get("body_intensity", 0.0) or 0.0), 0.9)
    else:
        if facts.get("pose") or not facts.get("body"):
            return None
        if str(facts.get("body_direction", "change")).lower() != "uncover":
            return None
    instruction = translated_prompt or raw_prompt
    clauses = manager._split_compound_instruction(instruction) or [instruction]
    if len(clauses) > 1 and not _partial_force:
        for clause in clauses:
            try:
                clause_facts = manager._prompt_authority_facts(clause, clause)
            except Exception:
                return None
            # v5.1246 — «sin pantalón» y «sin blusa» no miden body por sí
            # solas: son la misma frase corporal cortada por comas. El veto
            # por falta de body anulaba la pasada medida y la guarda del
            # router global devolvía la foto idéntica (log del usuario
            # 2026-10-23, edit_1792748448.png). Una cláusula neutra no aporta
            # otro régimen y el texto completo llega igual al motor; sí veta
            # la que pide postura, escena, región, apariencia o quitar un
            # objeto, porque esa pasada no la escribe.
            if (clause_facts.get("pose") or clause_facts.get("scenario")
                    or clause_facts.get("local_region")
                    or clause_facts.get("local_appearance")
                    or clause_facts.get("structural_remove")):
                return None

    # This route writes the change on the measured zone of one person with
    # Kontext. If it cannot place the change on one person, it keeps the photo
    # and no model is loaded.
    _km, regional_label = _regional_model(
        "longcat" if automatic_longcat else engine, selection.load_settings()["edit"],
    )
    _km_file = _km["model_file"]
    if automatic:
        permit_automatic_model(get_longcat_model_config()["model_file"])
        permit_automatic_model(get_kontext_model_config()["model_file"])
    allowed, policy_note = allow_model(_km_file)
    if not allowed:
        return None, policy_note, None

    def kept(reason):
        print(f"[ImgEditor] Sin selección: {reason}", flush=True)
        return image.copy(), f"Sin selección: {reason}", None

    queries = []
    try:
        queries = manager._subject_queries(raw_prompt, instruction)
    except Exception:
        queries = []
    subject, query = _described_subject_mask(manager, image, queries)
    people = list(faces or [])
    inside = _faces_inside(subject, people)
    located = False
    if subject is not None:
        if len(people) >= 2 and len(inside) == 1:
            located = True
        elif len(people) == 1 and len(inside) == 1:
            located = True
        elif len(people) == 0:
            located = True
    # The binary mask covered every face. The same subject phrase is scored
    # on each face with the segmenter's map. The face that answers wins.
    if not located and len(people) >= 2:
        for candidate in queries:
            measured, chosen = _zone_measured_for_subject(
                manager, image, people, candidate)
            if measured is None or chosen is None:
                continue
            subject = measured
            inside = [chosen]
            query = candidate
            located = True
            break
    # La prenda que nombra al sujeto («mujer de azul») no cubre la cara:
    # la mascara del vestido existe (8-10 % en el log 2026-10-30) pero ningun
    # centro de cara cae dentro y la ruta devolvia la foto intacta. Con varias
    # personas se obedece igual: se asigna la cara mas cercana al centroide
    # del sujeto medido. Sin listas de palabras, solo geometria medida.
    if not located and subject is not None and len(people) >= 2:
        try:
            _ys, _xs = np.nonzero(np.asarray(subject, dtype=bool))
            if _ys.size and _xs.size:
                _cy, _cx = float(_ys.mean()), float(_xs.mean())
                _best, _best_face = None, None
                for _face in people:
                    try:
                        _x1, _y1, _x2, _y2 = [float(v) for v in _face.bbox]
                    except Exception:
                        continue
                    _fx, _fy = (_x1 + _x2) * 0.5, (_y1 + _y2) * 0.5
                    _dist = (_fx - _cx) ** 2 + (_fy - _cy) ** 2
                    if _best is None or _dist < _best:
                        _best, _best_face = _dist, _face
                if _best_face is not None:
                    inside = [_best_face]
                    located = True
                    print(
                        "[ImgEditor] Sin selección: sujeto medido sin cara dentro; "
                        "se usa la cara mas cercana al sujeto para obedecer el prompt",
                        flush=True,
                    )
        except Exception:
            pass
    if not located:
        return kept(
            "no se pudo localizar a una sola persona descrita; "
            "se conserva la foto"
        )

    # v5.1523: si el sujeto medido contiene DOS O MÁS caras, esta ruta (un
    # pase, una zona) no sirve: medido 2026-12-10 («las dos mujeres deben
    # ir sin ropa», log 160822): zona fusionada de ambas, cabezas excluidas
    # y un cuerpo en miniatura desconectado de la cabeza grande. Se
    # devuelve None y la ruta directa aplica sus pases por sujeto (uno por
    # persona, a su resolución). La señal es geométrica medida (centros de
    # cara dentro del sujeto), no el número de componentes: dos personas
    # abrazadas son una sola masa conexa.
    # v5.1633: una cara extra pequeña y pegada a la cara seleccionada puede
    # ser una detección parcial/revelada (p. ej. persona de atrás visible al
    # quitar pelo). No debe bloquear la edición de la persona seleccionada.
    regime = manager.measured_body_regime(raw_prompt, instruction, engine=engine)
    full_body = manager.measured_full_body_exposure(instruction)
    if _partial_force:
        regime = dict(regime)
        regime["direction"] = "uncover"
        regime["intensity"] = max(float(regime.get("intensity", 0.0)), 0.9)
        regime["body"] = True
        full_body = False
        print(
            f"[ImgEditor] Disparo parcial forzado: objetivo "
            f"«{_partial_hint_target}» con dirección uncover",
            flush=True,
        )
    target_query = (manager._requested_removal_target(
        raw_prompt, translated_prompt) or _partial_hint_target)
    local_target_settings = selection.load_settings()["edit"].get(
        "local_target_refinement", {})
    if (not full_body
            and str(regime.get("direction", "")).lower() == "uncover"
            and target_query and subject is not None and len(people) >= 2):
        subject, inside, switched = _resolve_named_target_owner(
            manager, image, subject, people, inside, target_query,
            local_target_settings)
        if switched:
            print(
                "[ImgEditor] Sin selección: el objetivo nombrado se reasigna "
                "a la persona que lo lleva; la edición se hace sobre ella",
                flush=True,
            )
    confirmed_multi_target = None
    _faces_in_subject_list = _faces_inside(subject, people)
    _faces_in_subject = len(_faces_in_subject_list)
    if _faces_in_subject >= 2:
        _effective_faces = list(_faces_in_subject_list)
        if len(inside) == 1:
            try:
                _ecfg = selection.load_settings()["edit"]
                _adj_ratio = float(_ecfg.get("added_face_adjacent_head_size_ratio", 0.75))
                _adj_up = float(_ecfg.get("added_face_adjacent_head_up_fraction", 1.0))
                _adj_side = float(_ecfg.get("added_face_adjacent_head_side_fraction", 0.5))
                _adj_down = float(_ecfg.get("added_face_adjacent_head_down_fraction", 0.15))
            except Exception:
                _adj_ratio, _adj_up, _adj_side, _adj_down = 0.75, 1.0, 0.5, 0.15
            try:
                _sx1, _sy1, _sx2, _sy2 = [float(v) for v in inside[0].bbox]
                _sw, _sh = _sx2 - _sx1, _sy2 - _sy1
                _scx, _scy = (_sx1 + _sx2) / 2.0, (_sy1 + _sy2) / 2.0
            except Exception:
                _sw = _sh = 0.0
            if _sw > 0 and _sh > 0:
                _filtered = []
                for _face in _faces_in_subject_list:
                    if _face is inside[0]:
                        _filtered.append(_face)
                        continue
                    try:
                        _fx1, _fy1, _fx2, _fy2 = [float(v) for v in _face.bbox]
                    except Exception:
                        _filtered.append(_face)
                        continue
                    _fw, _fh = _fx2 - _fx1, _fy2 - _fy1
                    _fcx, _fcy = (_fx1 + _fx2) / 2.0, (_fy1 + _fy2) / 2.0
                    _is_adjacent_revealed = (
                        max(_fw, _fh) <= _adj_ratio * max(_sw, _sh)
                        and (_sx1 - _adj_side * _sw) <= _fcx <= (_sx2 + _adj_side * _sw)
                        and (_sy1 - _adj_up * _sh) <= _fcy <= (_sy2 + _adj_down * _sh)
                        and (((_fcx - _scx) ** 2 + (_fcy - _scy) ** 2) ** 0.5) > 0.6 * _fh
                    )
                    if _is_adjacent_revealed:
                        print(
                            f"[ImgEditor] Sin selección: cara extra ({int(max(_fw,_fh))}px) "
                            f"pegada a la cara seleccionada ({int(max(_sw,_sh))}px); "
                            "detección parcial/revelada, no bloquea la edición",
                            flush=True,
                        )
                        continue
                    _filtered.append(_face)
                _effective_faces = _filtered
        if (len(_effective_faces) >= 2 and not _partial_force and target_query
                and not full_body and len(inside) == 1
                and str(regime.get("direction", "")).lower() == "uncover"):
            protected = np.zeros_like(subject, dtype=bool)
            for face in people:
                head = _head_ellipse(face, protected.shape)
                if head is not None:
                    protected |= _head_with_hair(head, subject)
            measured = _confirm_named_target_zone(
                manager, image, subject, target_query, inside, protected, local_target_settings)
            if measured[0] is not None and measured[1]:
                # In a merged silhouette, independently ground the object with its
                # named subject. A generic object mask may include another person's item.
                masker = manager._get_clipseg_masker()
                joint = masker.probability(image, f"{query}'s {target_query}") if masker else None
                if joint is not None:
                    joint_mask = np.asarray(joint) >= local_target_settings["probability_threshold"]
                    parts = _split_zone_components(measured[0])
                    # The joint measurement can occupy less than the generic
                    # object's refined mask. Verify recall in both directions.
                    margin = _target_write_margin_px(measured[0], {
                        "target_write_margin_fraction": local_target_settings["write_margin_fraction"]})
                    footprint = _dilate(measured[0], margin) & ~protected
                    supported = (joint_mask.any()
                                 and np.count_nonzero(footprint & joint_mask) >=
                                 joint_mask.sum() * local_target_settings["min_candidate_anchor"]
                                 and all(np.count_nonzero(part & joint_mask) >=
                                         part.sum() * local_target_settings["min_seed_retention"]
                                         for part in parts))
                    if supported:
                        confirmed_multi_target = measured
                if confirmed_multi_target is None:
                    return kept("la zona del objetivo se comparte entre personas y su dueño no está confirmado")
        if len(_effective_faces) >= 2 and not _partial_force and confirmed_multi_target is None:
            print(
                "[ImgEditor] Sin selección: el sujeto medido contiene "
                f"{len(_effective_faces)} caras; esta ruta de un solo pase no "
                "aplica: se devuelve a la ruta por sujetos",
                flush=True,
            )
            # Devolver None para que el manager aplique ruta por sujetos/pases
            # separados. Antes Qwen devolvía kept() y se quedaba sin hacer nada.
            # Se marca en el manager para que la guarda de cuerpo sin selección
            # no capture la petición antes de la ruta por sujetos/pasadas.
            if manager is not None:
                try:
                    manager._last_described_subject_skip = "multi_face"
                except Exception:
                    pass
            return None

    clothing = None
    zone = None
    zone_label = None
    if not full_body and confirmed_multi_target is None:
        clothing = _measured_clothing_zone(manager, image, subject, None)
        # v5.1247 — mismo criterio de la ruta de selección: cuando el
        # vocabulario no mide hasta dónde llega el «quitar», decide la foto.
        if (clothing is not None
                and manager.measured_uncover_is_whole_person(
                    instruction, int(subject.sum()), int(clothing.sum()))):
            full_body = True
            print(
                "[ImgEditor] Sin selección: la ropa medida cubre poco de la "
                "persona; la zona es la persona medida menos la cabeza",
                flush=True,
            )
    target_zone = None
    _unmeasured_state_clauses = []
    _state_union_applied = False
    lower_body_target = False
    initial_target_zone = None
    local_target_confirmed = False
    target_protection = np.zeros_like(subject, dtype=bool)
    for protected_face in people:
        protected_head = _head_ellipse(protected_face, target_protection.shape)
        if protected_head is not None:
            target_protection |= _head_with_hair(protected_head, subject)
    # v5.1255 (2026-10-29): _requested_removal_target detecta el objeto local
    # a remover («sin zapatos», «sin gafas», …) usando el semantic analyzer
    # local (conceptos, sin hardcode de usuario). Antes la señal uncover
    # lo promovía a exposición completa: prompt «fully nude» y zona de toda
    # la persona, con los zapatos fuera del recorte.
    if (not full_body
            and str(regime.get("direction", "")).lower() == "uncover"):
        if target_query:
            print(
                f"[ImgEditor] Sin selección: objetivo de cambio detectado: «{target_query}»",
                flush=True,
            )
            target_zone, local_target_confirmed, initial_target_zone, lower_body_target = \
                confirmed_multi_target or _confirm_named_target_zone(
                    manager, image, subject, target_query, inside,
                    target_protection, local_target_settings)
            if target_zone is not None:
                zone = target_zone
                zone_label = f"zona medida de «{target_query}»"
        else:
            print(
                "[ImgEditor] Sin selección: uncover local sin objetivo nombrado "
                "detectado; se medirá por instrucción/estado",
                flush=True,
            )
            target_zone = _measured_target_zone(
                manager, image, subject, target_query, inside)
            if target_zone is not None:
                from roop.img_editor.object_grounding import localize_target_mask

                target_zone, local_target_confirmed = localize_target_mask(
                    image, target_zone, target_query, manager._get_clipseg_masker(),
                    local_target_settings, protected=target_protection,
                )
                # v5.1578 — la zona confirmada puede ser de OTRA persona
                # («sleeves» medido 100 % sobre el hombre, 0 % sobre la mujer
                # nombrada, 2026-12-15): se descartan esos componentes. Si no
                # queda nada, la zona es None y manda la medicion sobre la
                # propia sujeto de abajo (request_zone/ropa medida).
                _fixed_zone, _dropped_px = _drop_wrong_person_components(
                    manager, image, target_zone, subject, local_target_settings)
                if _dropped_px:
                    print(
                        f"[ImgEditor] Objetivo «{target_query}»: "
                        f"{int(_dropped_px)} px caen sobre otra persona y se "
                        f"descartan (zona {int(np.asarray(target_zone).sum())} "
                        f"→ {int(_fixed_zone.sum())} px)",
                        flush=True,
                    )
                    target_zone = _fixed_zone if _fixed_zone.any() else None
                    local_target_confirmed = False
                if target_zone is not None:
                    zone = target_zone
                    zone_label = f"zona medida de «{target_query}»"
                    initial_target_zone = np.asarray(target_zone, dtype=bool).copy()
                    person_ys = np.nonzero(subject)[0]
                    if person_ys.size:
                        top, bottom = float(person_ys.min()), float(person_ys.max())
                        _tz_ys = np.nonzero(target_zone)[0]
                        if _tz_ys.size:
                            center = float(_tz_ys.mean())
                            _tz_bottom = float(_tz_ys.max())
                            # El centro falla en pose sentada (piernas plegadas: el
                            # zapato queda a media altura de la persona, log 00:17
                            # «sin zapatos» sin frase de pies desnudos -> media orden).
                            # El borde inferior de la zona si llega al bajo de la
                            # persona: geometria medida, sin listas de prendas.
                            lower_body_target = (
                                (center - top) / max(1.0, bottom - top) >= 0.65
                                or (_tz_bottom - top) / max(1.0, bottom - top) >= 0.60)
                        else:
                            lower_body_target = False
                    print(
                        "[ImgEditor] Sin selección: «%s» localizado y medido en la "
                        "foto → zona local del objetivo%s" % (
                            target_query,
                            " (parte baja de la persona)" if lower_body_target else "",
                        ),
                        flush=True,
                    )
        if zone is None:
            # v5.1346b - un estado local sin objeto nombrado («descalza»,
            # «topless», «sin sujetador») no puede caer en la ropa MEDIDA
            # entera. Medido 2026-11-13 (log «IR DESCALZA»): ropa medida
            # 126662 px = 87 % de la persona → se repintaba el cuerpo entero
            # para quitar los zapatos. La zona la decide el segmentador sobre
            # la propia instrucción (misma medición que usa la ruta directa).
            try:
                _subject_pil = Image.fromarray(
                    (np.asarray(subject, dtype=bool).astype(np.uint8) * 255), "L")
                _rq_texts = [raw_prompt, instruction]
                _rq_queries = None
                if target_query:
                    # Objetivo nombrado: priorizar el objeto concreto medido en
                    # foto (ej. prenda a quitar), no solo la frase de estado.
                    _rq_queries = [target_query]
                    print(
                        f"[ImgEditor] Sin selección: objetivo nombrado "
                        f"«{target_query}» sin zona confirmada; midiendo "
                        "zona por nombre de objeto",
                        flush=True,
                    )
                request_zone = manager._request_region_on_subject(
                    image, _subject_pil, _rq_texts, queries=_rq_queries)
                if request_zone is None and _rq_queries is not None:
                    # Reintento con consultas derivadas de la instrucción.
                    request_zone = manager._request_region_on_subject(
                        image, _subject_pil, _rq_texts)
            except Exception:
                request_zone = None
            if request_zone is not None:
                measured = np.asarray(request_zone.convert("L")) >= 96
                if measured.shape[:2] != np.asarray(subject).shape[:2]:
                    import cv2
                    measured = cv2.resize(
                        measured.astype(np.uint8),
                        (np.asarray(subject).shape[1], np.asarray(subject).shape[0]),
                        interpolation=cv2.INTER_NEAREST,
                    ) > 0
                zone = measured
                zone_label = "zona medida de la instrucción (segmentador)"
                print(
                    "[ImgEditor] Sin selección: la instrucción mide su propia "
                    f"zona ({int(zone.sum())} px); no se usa la ropa entera",
                    flush=True,
                )
            else:
                print(
                    "[ImgEditor] Sin selección: la instrucción no produjo una "
                    "zona medida util; se prueba zona de estado/ropa",
                    flush=True,
                )
            if zone is None:
                # v5.1348/v5.1351/v5.1353 - un ESTADO («descalza», «topless»)
                # es piel y el medidor de objetos lo descarta; se mide aquí
                # aceptando piel, cláusula a cláusula, y se unen las partes.
                _state_zone, _state_query, _state_part = _measured_state_zone(
                    manager, image, subject, raw_prompt, instruction)
                if _state_zone is not None:
                    zone = _state_zone
                    zone_label = "zona medida del estado (piel del sujeto)"
                    print(
                        "[ImgEditor] Sin selección: el estado mide su propia "
                        f"zona «{_state_query}» ({int(zone.sum())} px, "
                        f"{_state_part:.0%} de la persona)",
                        flush=True,
                    )
                    # v5.1520: si la zona de frase supera el 35 % de la
                    # persona y la ropa medida es menor, manda la ropa
                    # (acota el estado a la prenda real; log 2026-12-10
                    # «solo en tanga»: zona de frase 38 % de la persona).
                    if _state_part > 0.35 and clothing is not None:
                        _cloth_zone = (
                            np.asarray(clothing, dtype=bool)
                            & np.asarray(subject, dtype=bool)
                        )
                        if 400 <= int(_cloth_zone.sum()) < int(zone.sum()) \
                                and int(_cloth_zone.sum()) >= 0.5 * int(_state_zone.sum()):
                            zone = _cloth_zone
                            zone_label = "zona de ropa medida (estado)"
                            print(
                                "[ImgEditor] Sin selección: la ropa "
                                f"medida ({int(zone.sum())} px) acota "
                                "mejor el estado que la zona de frase "
                                f"({int(_state_zone.sum())} px); manda la ropa",
                                flush=True,
                            )
                    # Zona de estado demasiado grande sin objetivo local
                    # confirmado: repintaría media persona (caso real 2026-12-19,
                    # «sin chaqueta»: 44% sujeto -> costura y no cambio). Mejor
                    # abortar seguro que generar a ciegas.
                    _state_part_now = float(np.asarray(zone, dtype=bool).sum()) / max(1, int(np.asarray(subject, dtype=bool).sum()))
                    if _state_part_now > 0.35 and not local_target_confirmed:
                        print(
                            "[ImgEditor] Sin selección: zona de estado demasiado "
                            f"grande ({int(np.asarray(zone, dtype=bool).sum())} px, "
                            f"{_state_part_now:.0%} de la persona) sin objetivo local "
                            "confirmado; no se repinta a ciegas",
                            flush=True,
                        )
                        zone = None
                        zone_label = ""
        elif target_zone is not None:
            # v5.1353 — «descalza y sin medias» mide objetivo Y estado: la zona
            # es la unión medida (pies + medias), no solo la prenda nombrada.
            state_options = {"exclude_named_targets": True} if local_target_confirmed else {}
            _state_zone, _state_query, _state_part = _measured_state_zone(
                manager, image, subject, raw_prompt, instruction, **state_options)
            if _state_zone is not None:
                _union = np.asarray(target_zone, dtype=bool) | _state_zone
                _person_px = max(1, int(np.asarray(subject, dtype=bool).sum()))
                _union_part = float(_union.sum()) / _person_px
                if _union_part <= 0.60:
                    zone = _union
                    print(
                        "[ImgEditor] Sin selección: objetivo medido + estado "
                        f"«{_state_query}» → zona unida ({int(zone.sum())} px)",
                        flush=True,
                    )
            # v5.1517 (delta revisor): banda inferior SOLO con cláusula de
            # estado real sin medir/parcial. Una cláusula es de estado si
            # mide cuerpo (sin el hint del selector, para no contaminar)
            # y no pide quitar un objeto nombrado: «descalza» sí; «sin
            # zapatos» no (su objetivo ES el zapato). Sin esa señal, un
            # objetivo bajo medido jamás gana la banda por la cara.
            _state_requested = False
            if lower_body_target:
                try:
                    from roop.img_editor.img_editor_manager import (
                        _SCOPE_HINT_EVALUATING,
                    )
                    _tok = _SCOPE_HINT_EVALUATING.set(True)
                    try:
                        # Ambas lenguas: el analizador mide el estado en
                        # inglés ('go barefoot' body 0,71) y en español la
                        # cláusula de pies a veces no mide body sola; los
                        # objetivos ('sin zapatos'→'zapatos') discriminan.
                        for _text in (raw_prompt, instruction):
                            if _state_requested:
                                break
                            for _clause in (
                                    manager._split_compound_instruction(_text)
                                    or [_text]):
                                if manager._prompt_authority_facts(
                                        _clause, _clause).get("body") and not (
                                        manager._requested_removal_target(
                                            _clause, _clause)):
                                    _state_requested = True
                                    break
                    finally:
                        _SCOPE_HINT_EVALUATING.reset(_tok)
                except Exception:
                    _state_requested = False
            if lower_body_target and _state_requested:
                # v5.1517 (delta): el estado puede medir PARCIAL (la
                # cláusula de chaqueta sí, la de pies no: medido 2026-12-10
                # 'go barefoot' vacío con 'without a jacket' medido). Si la
                # zona resultante apenas cubre la banda inferior, se le une
                # la banda medida por geometría y queda avisado.
                _band2 = np.asarray(subject, dtype=bool).copy()
                _band2_ys = np.nonzero(_band2)[0]
                if _band2_ys.size:
                    _band2_top = int(
                        float(_band2_ys.min())
                        + 0.65 * float(_band2_ys.max() - _band2_ys.min())
                    )
                    _band2[:_band2_top, :] = False
                    _base_zone = np.asarray(
                        zone if zone is not None else target_zone, dtype=bool)
                    # v5.1550 — el objetivo medido ya llega al bajo de la
                    # persona: no hay estado que la banda vaya a añadir, y la
                    # banda inferior de una persona sentada incluye el regazo
                    # y la falda. Medido 2026-12-11 con el selector en
                    # «clothing» («la mujer debe ir sin zapatos», 850x1280):
                    # el traductor devolvió «go barefoot» (sin objeto), la
                    # compuerta de estado se abrió y la zona pasó de 94.095 px
                    # (objeto) a 137.530 px (objeto + banda); el motor repintó
                    # el vestido y dejó el calzado. La geometría medida decide:
                    # si el objeto ya alcanza el bajo de la silueta, se queda.
                    _base_ys = np.nonzero(_base_zone)[0]
                    _person_ys = np.nonzero(np.asarray(subject, dtype=bool))[0]
                    _reaches_bottom = bool(
                        _base_ys.size and _person_ys.size
                        and float(_base_ys.max())
                        >= float(_person_ys.max())
                        - 0.02 * float(_person_ys.max() - _person_ys.min())
                    )
                    if _reaches_bottom:
                        print(
                            "[ImgEditor] Sin selección: el objetivo medido ya "
                            "alcanza el bajo de la persona; la banda inferior "
                            "no se une (zona = objeto medido)",
                            flush=True,
                        )
                    _band_px = max(1, int(_band2.sum()))
                    _in_band = float((_base_zone & _band2).sum()) / _band_px
                    if _in_band < 0.5 and not _reaches_bottom:
                        zone = _base_zone | _band2
                        zone_label = (
                            "objetivo + banda inferior "
                            "(estado sin medir o parcial)"
                        )
                        print(
                            "[ImgEditor] Sin selección: la zona del "
                            "objetivo apenas cubre la banda inferior "
                            f"({_in_band:.0%}); se une la banda medida "
                            f"({int(_band2.sum())} px) por geometría",
                            flush=True,
                        )

    if full_body and manager.measured_full_body_exposure(instruction):
        clothing = _measured_clothing_zone(manager, image, subject, None)
        person_px = int(subject.sum())
        min_ratio = manager._clothing_zone_min_ratio()
        if (clothing is not None
                and int(clothing.sum())
                >= min_ratio * max(1, person_px)):
            zone = clothing
            zone_label = "zona de ropa medida"
            print(
                "[ImgEditor] Sin selección: exposición completa medida pero "
                "la ropa cubre suficiente de la persona → "
                f"zona de ropa medida ({int(clothing.sum())} px)",
                flush=True,
            )
        elif clothing is not None:
            zone = subject.copy()
            for face in inside:
                head = _head_ellipse(face, zone.shape)
                if head is not None:
                    zone &= ~_head_with_hair(head, subject)
            zone_label = "persona medida menos la cabeza"
            print(
                "[ImgEditor] Sin selección: exposición completa medida pero "
                f"la ropa ({int(clothing.sum())} px) es un fragmento de la "
                f"persona ({person_px} px) → persona medida menos la cabeza",
                flush=True,
            )
        else:
            zone = subject.copy()
            for face in inside:
                head = _head_ellipse(face, zone.shape)
                if head is not None:
                    zone &= ~_head_with_hair(head, subject)
            zone_label = "persona medida menos la cabeza"
            print(
                "[ImgEditor] Sin selección: exposición completa medida pero "
                "no se detectó ropa; la zona es la persona medida menos la "
                "cabeza",
                flush=True,
            )
    # v5.1524: cláusulas de estado sin zona en compuestos no se pierden en
    # silencio (medido 2026-12-10: «ropa interior» con máscaras vacías a
    # cuerpo entero lejano mientras «descalza» sí medía; el pegado se
    # limitó a los pies y el resultado se declaró OK). Si alguna cláusula
    # mide cuerpo sin objetivo y su request por cláusula no midió, la ropa
    # medida entra en la zona y queda avisado en la nota final.
    if (zone is not None and clothing is not None and len(clauses) > 1
            and str(regime.get("direction", "")).lower() == "uncover"):
        try:
            from roop.img_editor.img_editor_manager import (
                _SCOPE_HINT_EVALUATING,
            )
            _tok = _SCOPE_HINT_EVALUATING.set(True)
            try:
                _subject_pil3 = Image.fromarray(
                    (np.asarray(subject, dtype=bool).astype(np.uint8) * 255),
                    "L",
                )
                for _clause in clauses:
                    if not manager._prompt_authority_facts(
                            _clause, _clause).get("body"):
                        continue
                    if manager._requested_removal_target(_clause, _clause):
                        continue
                    _cz = manager._request_region_on_subject(
                        image, _subject_pil3, [_clause])
                    _cz_px = (
                        int((np.asarray(_cz.convert("L")) >= 96).sum())
                        if _cz is not None else 0
                    )
                    if _cz_px < 400:
                        _unmeasured_state_clauses.append(_clause)
            finally:
                _SCOPE_HINT_EVALUATING.reset(_tok)
        except Exception:
            _unmeasured_state_clauses = []
        if _unmeasured_state_clauses:
            _cloth_zone = (
                np.asarray(clothing, dtype=bool)
                & np.asarray(subject, dtype=bool)
            )
            _zone_bool = np.asarray(zone, dtype=bool)
            if int((_cloth_zone & ~_zone_bool).sum()) >= 400:
                zone = _zone_bool | _cloth_zone
                _state_union_applied = True
                print(
                    "[ImgEditor] Sin selección: cláusula(s) de estado "
                    f"sin zona medida ({', '.join(_unmeasured_state_clauses)}); "
                    "se une la ropa medida a la zona",
                    flush=True,
                )
    if zone is None:
        # v5.1251 — sin decisión previa (no se midió exposición completa) la
        # zona es la ropa medida. Antes esta rama se ejecutaba SIEMPRE y
        # borraba la zona ya decidida arriba: con la ropa no localizada
        # (`clothing=None`) la ruta devolvía la foto idéntica con el mensaje
        # «la zona medida quedó vacía».
        # v5.1348 — pero un estado LOCAL sin medición no puede convertirse en
        # «toda la ropa». Medido 2026-11-13 13:14 («IR DESCALZA»): ropa
        # 93105 px = 55 % de 168688 px de persona → se repintó el cuerpo
        # entero con shift −58,9 L y la foto empeoró. Sin zona medida del
        # estado no se repinta a ciegas.
        _person_px = int(np.asarray(subject, dtype=bool).sum())
        if (clothing is not None and not full_body
                and str(regime.get("direction", "")).lower() == "uncover"
                and not target_query
                and int(clothing.sum()) >= 0.5 * max(1, _person_px)):
            print(
                "[ImgEditor] Sin selección: estado local sin zona medida "
                f"(la ropa abarca {int(clothing.sum())} px de {_person_px}); "
                "no se repinta a ciegas",
                flush=True,
            )
            return kept(
                "estado local sin zona medida (la ropa abarca la persona); "
                "se conserva la foto")
        # v5.1590 — objetivo nombrado perdido (descartado en otra
        # persona o no localizado) con respaldo de ropa diminuto: no se
        # fabrican pasadas sobre un micro-recorte del 2 % de la sujeto
        # (medido 2026-12-15 21:43, tres pasadas sin quitar el objeto).
        if target_query and clothing is not None and not _fallback_clothing_viable(
                clothing, subject, local_target_settings):
            _share = int(clothing.sum()) / max(1, _person_px)
            print(
                "[ImgEditor] Sin selección: el objetivo nombrado no se "
                "localizó en la persona descrita y la ropa de respaldo "
                f"solo cubre el {_share:.1%} de ella; se conserva la foto",
                flush=True,
            )
            return kept(
                f"objetivo «{target_query}» no localizado en la persona "
                f"descrita (respaldo de ropa {_share:.1%} de la sujeto); "
                "se conserva la foto")
        zone = clothing
        zone_label = "zona de ropa medida"
        if target_query and clothing is not None and (
                int(clothing.sum()) >= 0.5 * max(1, _person_px)):
            # v5.1520: la prenda nombrada ES el objetivo y abarca a la
            # persona («vestido de flores» medido 2026-12-10): no es un
            # estado local a ciegas, es la zona pedida.
            print(
                f"[ImgEditor] Sin selección: la prenda nombrada "
                f"(«{target_query}») abarca la persona; "
                "zona = ropa medida del objetivo",
                flush=True,
            )
            # v5.1521 (delta F1 revisor): la ropa medida no excluye la
            # cabeza (se midió sin análisis); se resta la cabeza con pelo
            # de cada cara dentro, como en la rama de cuerpo entero.
            zone = np.asarray(zone, dtype=bool)
            for face in inside:
                head = _head_ellipse(face, zone.shape)
                if head is not None:
                    zone &= ~_head_with_hair(head, subject)
    if zone is None:
        # v5.1257 (2026-10-30): si el usuario pidió explícitamente quitar algo
        # (target_query) pero ni CLIPSeg ni la ropa midieron zona, NO se
        # conserva la foto. Usamos la banda inferior de la persona (pies/pantorrillas)
        # como fallback para que "sin zapatos", "sin medias", etc. SÍ editen.
        # v5.1257 (2026-10-30): si el usuario pidió explícitamente quitar algo
        # (target_query) o no, cuando ni CLIPSeg ni ropa dieron zona,
        # NO conservamos la foto: banda inferior obligatoria para que
        # "sin zapatos", "sin medias", etc. SIEMPRE editen.
        person_ys = np.nonzero(subject)[0]
        if person_ys.size:
            top, bottom = float(person_ys.min()), float(person_ys.max())
            h = bottom - top
            band_top = int(top + 0.65 * h)
            zone = subject.copy()
            zone[:band_top, :] = False
            zone_label = "banda inferior (fallback 'uncover')"
            print(
                "[ImgEditor] Sin selección: fallback a banda inferior "
                f"({int(zone.sum())} px) — editará localmente",
                flush=True,
            )
    if zone is None:
        return kept("la zona medida quedó vacía; se conserva la foto")

    print(
        f"[ImgEditor] Sin selección: «{query}» localizada "
        f"({int(subject.sum())} px) → {zone_label} ({int(zone.sum())} px)",
        flush=True,
    )
    if cancel_check and cancel_check():
        return None, "Cancelado", None
    from ui.tabs.comfy_launcher import is_comfyui_running, start
    if not is_comfyui_running():
        ok, note, _ = start(directly_run=True)
        if not ok:
            return kept(f"ComfyUI no disponible: {note}")
    manager._release_local_gpu_before_comfy()
    if engine != "qwen_edit":
        from roop.img_editor.flux_edit_comfy_client import get_flux_edit_comfy_client
        client = get_flux_edit_comfy_client()
        _km = get_kontext_model_config()
    # v5.1252 — el cambio corporal medido sobre la ZONA DE ROPA va al motor con
    # visión. Medido en la foto del usuario (9 renders, semilla 424242):
    # Kontext responde a esa zona con otra prenda (bañador) con denoise
    # 0,80-1,00, guidance 3,5/4,6, estado afirmativo y hasta a doble resolución;
    # el motor con visión la quita y conserva la pose. El resto de casos
    # (cambio de una prenda, zona de cuerpo entero) sigue con Kontext, que es
    # lo medido hasta ahora para ellos.
    # Paso A (2026-10-26): respetar engine=kontext explícito del usuario.
    # La excepción vision_zone (LongCat) solo aplica cuando el usuario NO
    # ha pedido kontext explícito. Si pide kontext, usar Kontext con
    # denoise 0.80-0.90 según _kontext_body_regime.
    # For explicit full-body ("persona medida completa (con cabeza)"),
    # Kontext img2img puro works better than vision engine on large zone.
    vision_zone = (
        (zone_label in ("zona de ropa medida", "zona de ropa medida (estado)", "persona medida menos la cabeza", "banda inferior (fallback 'uncover')")
         or target_zone is not None
         or automatic_longcat)
        and bool(regime.get("body"))
        and str(regime.get("direction", "")).lower() == "uncover"
        # Paso A (2026-10-26): el usuario elegía Kontext y la excepción se
        # respetaba. A partir de 2026-10-27 la decisión la toma el prompt, no
        # el desplegable: si pide quitar ropa sobre una zona de ropa medida, se
        # usa el motor con visión aunque el desplegable diga Kontext.
        # v5.1255 — lo mismo vale para la ZONA OBJETIVO: es la receta ya
        # medida para quitar una prenda medida (Kontext responde con otra
        # prenda), y el soporte es persona ∪ objetivo porque la silueta de
        # 352 px termina por encima de la suela del calzado.
    )
    # El soporte de composición es la persona medida; un objetivo local (los
    # zapatos) puede caer fuera de esa máscara de 352 px, así que se une a ella
    # para que la escritura no se recorte a sí misma. Las dos rutas lo comparten.
    compose_support = subject if target_zone is None else (subject | zone)
    if engine == "qwen_edit":
        vision_zone = True
        client, ok, note = _load_regional_client(engine, _km)
        if not ok:
            return kept(f"{regional_label} no disponible: {note}")
    elif vision_zone:
        vision_model = get_longcat_model_config()["model_file"]
        if automatic:
            permit_automatic_model(vision_model)
        ok, note = client.load(flux_version=vision_model,
                               allow_vision_engine=True)
        if not ok:
            return kept(f"el motor con visión no está disponible: {note}")
    else:
        if automatic:
            permit_automatic_model(_km["model_file"])
        ok, note = client.load(flux_version=_km["model_file"])
        if not ok:
            return kept(f"Kontext no disponible: {note}")
    if cancel_check and cancel_check():
        return None, "Cancelado", None
    _partial_removal = False
    if target_query:
        try:
            from roop.img_editor import partial_removal

            _partial_removal = bool(force_partial) or partial_removal.is_requested(
                raw_prompt, translated_prompt, target_query,
            )
        except Exception:
            _partial_removal = False
    body_prompt = manager._compose_generation_prompt(
        instruction, engine="kontext",
        magnitude=max(0.75, float(regime["magnitude"])),
        body_transform=True,
        body_direction=regime["direction"],
        body_intensity=regime["intensity"],
        partial_removal=_partial_removal,
    )
    if regime["enforce_clause"] and regime["enforce_clause"] not in body_prompt:
        body_prompt += regime["enforce_clause"]
    # v5.1560 — el prompt general se conserva para los componentes de la
    # zona unida que no solapan el objetivo nombrado (ver
    # _component_prompt_for): el local solo describe su propio recorte.
    global_body_prompt = body_prompt
    if target_zone is not None:
        # Un objetivo local no se describe con el sujeto entero: el recorte
        # solo enseña la zona y nombrar a «la mujer» hacía que el motor
        # inventara una persona dentro del recorte. El prompt describe el
        # resultado medido en esa zona.
        # v5.1571 — la cláusula de piel descubierta solo tiene sentido si lo
        # que queda bajo el objetivo es cuerpo: zona SOBRE la persona
        # (solape medido) y señal corporal medida suficiente (intensidad del
        # régimen). Un casco en la mano (solape 0.72 pero intensidad 0.20)
        # se reconstruye neutro; antes recibía «bare skin of the legs and
        # feet» (medido 14/12). Zapatos (0.745) y medias (0.37) sí la llevan.
        _tz = np.asarray(target_zone, dtype=bool)
        _on_subject = (
            int((_tz & np.asarray(subject, dtype=bool)).sum())
            / max(1, int(_tz.sum()))
        )
        _skin_min = float(selection.load_settings()["edit"].get(
            "local_target_skin_min_intensity", 0.3))
        _intensity = float(regime.get("intensity", 0.0))
        _skin_clause = _on_subject >= 0.5 and _intensity >= _skin_min
        print(
            "[ImgEditor] Prompt local: solape objetivo/persona "
            f"{_on_subject:.2f}, intensidad corporal {_intensity:.2f} "
            f"(umbral {_skin_min}) -> "
            f"{'reconstrucción de estado final' if _skin_clause else 'reconstrucción neutra'}",
            flush=True,
        )
    if target_zone is not None:
        body_prompt = manager._compose_local_target_prompt(
            instruction, target_query, lower_body=lower_body_target,
            body_transform=_skin_clause, partial_removal=_partial_removal,
        )
    elif target_query and _partial_removal:
        body_prompt = manager._compose_local_target_prompt(
            instruction, target_query, lower_body=lower_body_target,
            body_transform=False, partial_removal=True,
        )
    measured_negative = negative_prompt or regime["negative_prompt"]
    if measured_negative and not vision_zone and target_zone is None:
        # Con CFG=1 (motor con visión y Kontext) el negative no tiene efecto
        # propio: en Kontext el «avoid» viaja en el texto positivo mediado.
        body_prompt += f" Avoid: {measured_negative}."
    print(
        "[ImgEditor] Sin selección: cambio corporal medido → "
        f"{regional_label if engine == 'qwen_edit' else 'motor con visión (LongCat)' if vision_zone else 'Kontext img2img puro'}, "
        f"zona={zone_label}, cuerpo={regime.get('body')}, dirección={regime.get('direction')}, "
        f"motor del desplegable={engine} (el resto de la foto se conserva)",
        flush=True,
    )
    import cv2
    effective = Image.fromarray(zone.astype(np.uint8) * 255, "L")
    radius = max(2, min(6, int(min(image.size) * 0.006)))
    feathered = cv2.GaussianBlur(zone.astype(np.float32) * 255.0, (radius * 2 + 1, radius * 2 + 1), 0)
    feathered[~zone] = 0.0
    regional_writes = []
    if vision_zone:
        # El recorte de la persona le da al muestreador la resolución que el
        # marco completo le niega (ver `_vision_zone_pass`). La escritura
        # sigue siendo solo la zona medida: el exterior no se toca.
        settings = selection.load_settings()["edit"]
        if local_target_confirmed:
            settings = dict(settings)
            settings["crop_context_fraction"] = local_target_settings["generation_context_fraction"]
            settings["target_write_margin_fraction"] = local_target_settings["write_margin_fraction"]
            if local_target_settings["group_small_components"]:
                settings["component_split_min_native_side"] = int(settings["minimum_reference_side"])
            print("[ImgEditor] Objetivo local confirmado: contexto ampliado", flush=True)
        # denoise=1.0 (full noise within mask): CLIPSeg residual 567px vs 24022px at
        # 0.95 — the 5% preserved latent at 0.95 keeps fabric structure. The "tono
        # de piel oscuro" documented for 1.0 was caused by ±40 harmonization (now ±30).
        _vision_denoise = 1.0
        # v5.1345d — 24 pasos (antes 12) para cambios de cuerpo/ropa: con 12
        # el modelo a veces conservaba la prenda (log 2026-11-13 «sin ropa»,
        # «desnuda», «sin sujetador»). denoise sigue a 1.0 y el cliente acota
        # a 28; el resto del recorrido (pasos configurables) no cambia.
        vision_recipe = {
            "steps": 24,
            "guidance": 3.5,
            "denoise": _vision_denoise,
            "no_kontext": True,
        }
        if local_target_confirmed or engine == "qwen_edit":
            model_recipe = _km if engine == "qwen_edit" else get_longcat_model_config()
            vision_recipe["steps"] = int(model_recipe["steps"])
            vision_recipe["guidance"] = float(model_recipe["cfg"])
            if engine == "qwen_edit":
                vision_recipe["denoise"] = float(model_recipe["denoise"])
                vision_recipe["regional_reference"] = (
                    "crop" if confirmed_multi_target is not None and not _partial_removal
                    else model_recipe["regional_reference"]
                )
                vision_recipe["regional_finish"] = model_recipe["regional_finish"]
                vision_recipe["source_prompt"] = instruction
        if _partial_removal:
            from roop.img_editor import partial_removal as _partial_policy

            _policy = _partial_policy.load_policy()
            vision_recipe["denoise"] = float(_policy["denoise"])
            vision_recipe["steps"] = int(_policy["steps"])
        print(
            f"[ImgEditor] Sin selección: {regional_label if engine == 'qwen_edit' else 'motor con visión (LongCat)'} "
            f"pasos={vision_recipe['steps']}, "
            f"denoise={float(vision_recipe.get('denoise', _vision_denoise)):.2f}, "
            f"guidance={vision_recipe['guidance']}",
            flush=True,
        )
        # v5.1345c — la verificación de ropa residual también aplica a la
        # exposición completa. Medido 2026-11-13 (log «sin ropa» y «desnuda»):
        # con zona «persona medida menos la cabeza» _check_clothing quedaba a
        # False y la ruta declaraba «Validación visual OK: cambio real» aunque
        # la ropa siguiera puesta. La referencia es la ropa MEDIDA en la imagen
        # original dentro de la zona pegada; no depende del tipo de prenda.
        _check_clothing = False
        _check_state_skin = False
        # Un estado medido por el segmentador («descalza») se verifica por la
        # piel descubierta en su propia zona. Un objetivo que se lleva PUESTO
        # («sin medias», «sin zapatos»: ≥80 % dentro de la persona) se verifica
        # igual: quitar la prenda debe dejar piel, no otra prenda. Medido
        # 2026-11-13 21:49 («descalza y sin medias»): residuo de «stockings»
        # al 16 % aceptado como «Validación visual OK» y las medias seguían.
        _target_on_body = bool(
            initial_target_zone is not None
            and int((np.asarray(initial_target_zone, dtype=bool)
                     & np.asarray(subject, dtype=bool)).sum())
            >= 0.8 * max(1, int(np.asarray(initial_target_zone, dtype=bool).sum()))
        )
        _check_clothing, _check_state_skin = _uncover_verification_flags(
            regime.get("direction"),
            zone_label,
            target_on_body=_target_on_body,
            has_named_target=bool(target_query),
        )

        def _run_zone_passes(base_image, zones_list, verify_base, write_base,
                             seed_base, label, worst_first=False):
            """Vision passes over a measured zone, one per separated part.

            v5.1551 — when `_split_zone_components` finds separated
            substantial parts, each part gets its own pass at its own
            crop resolution (measured 2026-12-12: two feet in one
            1903x2048 crop reduced to 720x768 never resolved the toes).
            Each component pass starts from the previous component's
            output, verifies against its own part of the measured
            target (v5.1351) and writes only the measured part
            (v5.1352). Every executed pass spends shared budget; on
            retries the worst-measuring part goes first so a scarce
            budget is spent where the residual actually remains.
            Returns (image or None, combined note, passes executed, failed
            zones); None only when no pass produced an image. The failed
            zones are what a retry must reprocess: a part that already
            passed is never regenerated (measured 2026-12-12: re-running
            the clean foot spent the last pass and marked it
            "sin presupuesto", poisoning an otherwise clean note).
            """
            zones = [
                np.asarray(z, dtype=bool) for z in zones_list
                if np.asarray(z, dtype=bool).any()
            ]
            if not zones:
                return None, "sin zona medida para generar", 0, []
            if len(zones) > 1:
                print(
                    "[ImgEditor] Sin selección: zona medida en "
                    f"{len(zones)} componentes separados "
                    f"({', '.join(str(int(z.sum())) for z in zones)} px); "
                    "una pasada por componente a su resolución",
                    flush=True,
                )
            if worst_first and target_query and len(zones) > 1:
                def _part_residual(comp):
                    try:
                        value = _measured_residual(
                            manager, base_image, comp, target_query)
                    except Exception:
                        value = None
                    return -1 if value is None else int(value)

                zones = sorted(zones, key=_part_residual, reverse=True)
            current = base_image
            notes = []
            failed = []
            executed = 0
            succeeded = 0
            for idx, comp in enumerate(zones):
                if not _budget_left():
                    # Lo que queda sin pasar son zonas por procesar de
                    # ESTA lista: en un reintento la lista ya son solo
                    # las que fallaron, asi que el marcador es exacto.
                    failed.extend(zones[idx:])
                    if target_query:
                        notes.append(
                            f"componente {idx + 1}/{len(zones)} sin "
                            f"presupuesto de pasadas: {TARGET_RESIDUAL_FAIL}")
                    break
                verify_comp = comp if verify_base is None else (
                    np.asarray(verify_base, dtype=bool) & comp)
                write_comp = comp if write_base is None else (
                    np.asarray(write_base, dtype=bool) & comp)
                comp_label = label if len(zones) == 1 else (
                    f"{label} {idx + 1}/{len(zones)}")
                comp_seed = None if seed_base is None else int(seed_base) + idx
                comp_prompt = _component_prompt_for(
                    comp, target_zone, body_prompt, global_body_prompt)
                if comp_prompt is global_body_prompt and body_prompt is not global_body_prompt:
                    print(
                        "[ImgEditor] Componente sin el objetivo nombrado: "
                        "prompt general de la petición (no el local del "
                        "objetivo)",
                        flush=True,
                    )
                _partial_removal = False
                if target_query:
                    try:
                        from roop.img_editor import partial_removal

                        _partial_removal = bool(force_partial) or partial_removal.is_requested(
                            raw_prompt, translated_prompt, target_query,
                        )
                    except Exception:
                        _partial_removal = False
                out, nt = _vision_zone_pass(
                    manager, client, current, comp, compose_support,
                    comp_prompt, measured_negative, comp_seed, settings,
                    progress_callback, cancel_check,
                    recipe=vision_recipe, label=comp_label,
                    is_vision_zone=True, target_query=target_query,
                    verify_zone=verify_comp, write_mask=write_comp,
                    check_clothing_residual=_check_clothing,
                    check_state_skin=_check_state_skin,
                    partial_removal=_partial_removal,
                    auto_cover=(confirmed_multi_target is not None and not _partial_removal)
                    or not (local_target_confirmed and local_target_settings["preserve_original_reference"]),
                    protected_mask=target_protection if local_target_confirmed or engine == "qwen_edit" else None,
                    subject_query=query,
                    restore_background=local_target_confirmed and local_target_settings["restore_background"],
                    **({"write_recorder": regional_writes.append} if engine == "qwen_edit" else {}),
                )
                # v5.1595: un componente vacío/fuera de recorte no es una pasada
                # de generación (no se llamó al motor) y no debe consumir
                # presupuesto ni bloquear el resto de componentes.
                _note_text = str(nt or "")
                _no_generation = out is None and any(
                    marker in _note_text
                    for marker in (
                        "no tiene píxeles",
                        "quedó fuera del recorte",
                        "no corresponde a la zona",
                    )
                )
                if not _no_generation:
                    executed += 1
                    _spend_pass()
                if nt:
                    notes.append(_note_text)
                if out is not None:
                    _accept_comp = True
                    if target_query and not _no_generation:
                        try:
                            _before_px = _measured_residual(manager, current, verify_comp, target_query)
                            _after_px = _measured_residual(manager, out, verify_comp, target_query)
                        except Exception:
                            _before_px = _after_px = None
                        if (_before_px is not None and _after_px is not None
                                and int(_after_px) > int(_before_px)):
                            _accept_comp = False
                            print(
                                f"[ImgEditor] Componente {idx + 1}/{len(zones)}: "
                                f"reintento peor ({_after_px} px > {_before_px} px); "
                                "se conserva el resultado anterior",
                                flush=True,
                            )
                            notes.append(
                                f"componente {idx + 1}/{len(zones)} empeoró "
                                f"({_after_px}>{_before_px} px); se conserva anterior")
                            failed.append(comp)
                    if _accept_comp:
                        current = out
                        succeeded += 1
                        if _note_reports_residual_failure(nt):
                            failed.append(comp)
                else:
                    failed.append(comp)
                    if target_query and not _no_generation:
                        notes.append(
                            f"el componente {idx + 1}/{len(zones)} no produjo "
                            f"imagen: {TARGET_RESIDUAL_FAIL}")
            if executed == 0 or succeeded == 0:
                return None, " | ".join(notes), executed, failed
            return current, " | ".join(notes), executed, failed

        _failed_zones = []
        _initial_zones = _split_zone_components(zone, settings)
        if len(_initial_zones) > 1:
            _split_extra_passes = len(_initial_zones) - 1
            if isinstance(pass_budget, dict):
                print(
                    "[ImgEditor] Zona dividida en "
                    f"{len(_initial_zones)} componentes: presupuesto "
                    f"efectivo {int(pass_budget.get('max', 0)) + _split_extra_passes} "
                    f"pasadas (max_passes + {_split_extra_passes} de la division)",
                    flush=True,
                )
        result, note, _passes_used, _failed_zones = _run_zone_passes(
            image, _initial_zones, None, None,
            seed, regional_label if engine == "qwen_edit" else "motor con visión (LongCat)")
        if result is None:
            return kept(note)
        # v5.1549 — los reintentos por residual se quedan con el MEJOR
        # candidato medido, no con el último. Medido el 2026-12-11 (foto real
        # 850x1280, «sin zapatos», zona 109.265 px): pasadas sucesivas dieron
        # 51 % → 43 % → 51 % y la tercera, peor, sustituía a la segunda. La
        # medida es la misma que decide el residual (`_measured_residual`
        # sobre la zona del objetivo); si no hay objetivo nombrado o no se
        # puede medir, se conserva el comportamiento anterior (último válido).
        _residual_zone_for_best = (
            initial_target_zone if initial_target_zone is not None else zone)

        def _best_residual(candidate):
            if candidate is None or not target_query:
                return None
            try:
                value = _measured_residual(
                    manager, candidate, _residual_zone_for_best, target_query)
            except Exception:
                return None
            return None if value is None else int(value)

        _best_px = _best_residual(result)
        # v5.1517: early-stop — si la piel medida no cumple y no hay zona de
        # objetivo más pequeña sobre la que reintentar, ampliar la zona
        # solo diluye (log 2026-12-10: 60%→53%→47% en 3 pasadas). Se para.
        _objective_switch = bool(
            _check_state_skin
            and initial_target_zone is not None
            and int(np.asarray(initial_target_zone, dtype=bool).sum())
            < int(np.asarray(zone, dtype=bool).sum())
        )
        _early_stop_worse = bool(
            _check_state_skin
            and not _objective_switch
            and "no muestra piel" in (note or "")
            and not target_query
        )
        if _early_stop_worse:
            print(
                "[ImgEditor] Primera pasada sin piel suficiente y sin "
                "zona de objetivo menor: no se reintenta la "
                "misma ruta",
                flush=True,
            )
        # v5.1311 — residual alto: un reintento con la zona crecida dentro
        # del soporte ya medido (sin listas de prendas). Si sigue fallando,
        # el marcador TARGET_RESIDUAL_FAIL impide «Validación visual OK».
        # v5.1345c — el reintento también cubre la exposición completa medida
        # (antes solo con target_query, así que «sin ropa» no reintentaba).
        residual_improved = False
        _retry_ran = False
        _retry_start_px = (
            _best_px if _best_px is not None else _note_residual_pixels(note)
        )
        try:
            _retry_min_gain = _retry_improvement_fraction()
        except Exception:
            _retry_min_gain = 0.05
        if (
            not _early_stop_worse
            and (target_query or _check_clothing or _check_state_skin)
            and _note_reports_residual_failure(note)
            and not (cancel_check and cancel_check())
            and _budget_left()
        ):
            _retry_ran = True
            expanded = _expand_zone_within_support(zone, compose_support)
            grew = int(expanded.sum()) > int(np.asarray(zone, dtype=bool).sum())
            if (
                _check_state_skin
                and initial_target_zone is not None
                and int(np.asarray(initial_target_zone, dtype=bool).sum())
                < int(np.asarray(zone, dtype=bool).sum())
            ):
                # v5.1513: con estado de piel, ampliar diluye el objetivo
                # (medido 2026-12-10: zona de estado 39 % de la persona y
                # el motor no quitaba el calzado en 2 pasadas). El reintento
                # genera sobre la zona del objetivo medido, a su resolución.
                expanded = np.asarray(initial_target_zone, dtype=bool).copy()
                grew = True
            elif target_query:
                # v5.1536 — con objetivo nombrado, ampliar la zona de
                # generación es contraproducente (medido en
                # logs/ui_start_20261210_234822.log: pasada 1 con cubierta
                # aplicada y residual 6 %; el reintento amplió a 81177 px,
                # la cubierta se descartó por tamaño y el modelo repintó
                # los zapatos, residual 21 %). El reintento varía la
                # semilla sobre la misma zona medida; el recorte ya lleva
                # contexto por `crop_context_fraction`.
                expanded = np.asarray(zone, dtype=bool).copy()
                grew = True
            if grew:
                print(
                    "[ImgEditor] Objetivo residual: reintento con zona de "
                    f"generación ajustada dentro del soporte "
                    f"({int(zone.sum())} → {int(expanded.sum())} px)",
                    flush=True,
                )
                # v5.1551 — salto de semilla por ronda: con componentes, la
                # semilla de un reintento no puede coincidir con la inicial
                # de ese componente (medido 2026-12-12: peor-primero con
                # seed+1 repitio exactamente la generacion rechazada).
                retry_seed = (int(seed) + 100) if seed is not None else None
                # v5.1549 — el reintento parte del CANDIDATO ya generado, no
                # de la foto original. Medido el 2026-12-11 en la foto real de
                # 850x1280 («sin zapatos», zona de 109.265 px): el primer pase
                # dejó el pie izquierdo descalzo y el derecho con la sandalia
                # translúcida; cada reintento volvía a empezar desde los dos
                # zapatos y solo cambiaba la semilla, así que el residual
                # oscilaba (51 % → 52 % → 50 %) sin limpiar lo que ya estaba
                # bien. Generar sobre el resultado anterior es lo que puede
                # terminar el trabajo que quedó a medias.
                # v5.1351 — el reintento también verifica contra el objetivo
                # medido; v5.1352 — la zona ampliada solo da contexto, se
                # escribe lo MEDIDO (v5.1323). v5.1551 — por componente
                # medido, peor residual primero (ver `_run_zone_passes`).
                _verify_base = (
                    initial_target_zone
                    if initial_target_zone is not None else zone)
                # v5.1551 — el reintento solo reprocesa los componentes
                # que fallaron (medido 2026-12-12: reprocesar el limpio
                # gastaba la ultima pasada y ensuciaba la nota).
                _retry_zones = [
                    np.asarray(fc, dtype=bool) & np.asarray(expanded, dtype=bool)
                    for fc in _failed_zones
                    if (np.asarray(fc, dtype=bool)
                        & np.asarray(expanded, dtype=bool)).any()
                ]
                if not _retry_zones:
                    _retry_zones = _split_zone_components(expanded, settings)
                result2, note2, _used2, _failed2 = _run_zone_passes(
                    result, _retry_zones, _verify_base, _verify_base,
                    retry_seed, f"{regional_label} (residual)" if engine == "qwen_edit" else "motor con visión (LongCat, residual)",
                    worst_first=True)
                if result2 is not None:
                    _new_px = _best_residual(result2)
                    if (not target_query or _new_px is None
                            or _best_px is None or _new_px <= _best_px):
                        result, note = result2, note2
                        _failed_zones = _failed2
                        # v5.1639 — «mejoró» exige mejora medida real
                        # (≥ fracción de config), no ruido de 1 %.
                        _cand_px = (
                            _new_px if target_query
                            else _note_residual_pixels(note2)
                        )
                        if (_retry_start_px is not None and _cand_px is not None
                                and _cand_px <= _retry_start_px * (1.0 - _retry_min_gain)):
                            residual_improved = True
                        if target_query:
                            _best_px = _new_px
                        effective = Image.fromarray(
                            expanded.astype(np.uint8) * 255, "L")
                    else:
                        print(
                            "[ImgEditor] Reintento descartado: residual "
                            f"{_new_px} px frente a {_best_px} px del "
                            "candidato vigente",
                            flush=True,
                        )
        # Segundo reintento con zona aún más amplia dentro del soporte medido.
        # v5.1336: este reintento se comparaba con `zone` (la zona ORIGINAL),
        # así que se disparaba aunque produjera EXACTAMENTE la misma máscara
        # que el primer reintento: una tercera llamada idéntica a la segunda,
        # gastando una iteración de GPU sin ninguna posibilidad de progreso
        # (medido: 3 llamadas con las máscaras 100 → 600 → 600 px). El radio
        # efectivo lo fija `residual_retry_min_radius_pixels` cuando la zona
        # es pequeña (`max(minimum_radius, span*factor)`), así que dos
        # factores distintos dan la misma zona.
        # Ahora se compara con la zona del PRIMER reintento: si no hay
        # margen real dentro del soporte medido, no se llama (se ahorra la
        # iteración en vez de repetirla). Con zonas grandes el segundo
        # reintento sí aporta (factor `residual_retry_growth_fraction_2`).
        if (
            _retry_ran
            and not residual_improved
            and _note_reports_residual_failure(note)
            and not (cancel_check and cancel_check())
        ):
            # v5.1639 — medido 2026-12-27: el segundo reintento repetía la
            # misma zona y el residual (384756 → 384756 px; 101 % → 99 % →
            # 101 %) sin quitar el objetivo. Sin mejora medida en el primer
            # reintento no se gasta otra pasada estéril.
            print(
                "[ImgEditor] Segundo reintento omitido: el primer reintento "
                "no mejoró el residual medido",
                flush=True,
            )
        if (
            not _early_stop_worse
            and (target_query or _check_clothing or _check_state_skin)
            and _note_reports_residual_failure(note)
            and not (cancel_check and cancel_check())
            and residual_improved
        ):
            # Si mejoró pero el presupuesto general se agotó, permitir una
            # pasada extra medida (solo este reintento, solo con mejora real).
            if residual_improved and not _budget_left() and isinstance(pass_budget, dict):
                try:
                    pass_budget["max"] = int(pass_budget.get("max", 0)) + 1
                except (TypeError, ValueError):
                    pass
            _growth_2 = _residual_policy()[2]
            # v5.1513: el crecimiento parte de la zona YA usada en el primer
            # reintento (`expanded`, objetivo si hubo switch), no de la
            # original: si no, la 3ª pasada regeneraba la zona grande que
            # el switch acababa de evitar.
            # v5.1536: con objetivo nombrado tampoco se amplia aquí
            # (misma causa que el primer reintento); tercera semilla
            # sobre la misma zona medida.
            _base_zone = expanded if "expanded" in locals() else zone
            expanded2 = np.asarray(_base_zone, dtype=bool).copy()
            grew2 = True
            if grew2:
                _expanded_px = int(expanded.sum()) if "expanded" in locals() else int(zone.sum())
                print(
                    "[ImgEditor] Objetivo residual: segundo reintento sobre "
                    f"la zona medida ({_expanded_px} → {int(expanded2.sum())} px)",
                    flush=True,
                )
                retry_seed2 = (int(seed) + 200) if seed is not None else None
                # v5.1549 — tercer pase también sobre el candidato vigente.
                # v5.1551 — tercer pase también por componente medido
                # (v5.1351/v5.1352: verifica y escribe lo medido).
                _verify_base3 = (
                    initial_target_zone
                    if initial_target_zone is not None else zone)
                _retry_zones3 = [
                    np.asarray(fc, dtype=bool) & np.asarray(expanded2, dtype=bool)
                    for fc in _failed_zones
                    if (np.asarray(fc, dtype=bool)
                        & np.asarray(expanded2, dtype=bool)).any()
                ]
                if not _retry_zones3:
                    _retry_zones3 = _split_zone_components(expanded2, settings)
                result3, note3, _used3, _failed3 = _run_zone_passes(
                    result, _retry_zones3, _verify_base3, _verify_base3,
                    retry_seed2, f"{regional_label} (residual 2)" if engine == "qwen_edit" else "motor con visión (LongCat, residual 2)",
                    worst_first=True)
                if result3 is not None:
                    _new_px3 = _best_residual(result3)
                    if (not target_query or _new_px3 is None
                            or _best_px is None or _new_px3 <= _best_px):
                        result, note = result3, note3
                        _failed_zones = _failed3
                        _best_px = _new_px3
                        effective = Image.fromarray(
                            expanded2.astype(np.uint8) * 255, "L")
                    else:
                        print(
                            "[ImgEditor] Segundo reintento descartado: "
                            f"residual {_new_px3} px frente a {_best_px} px "
                            "del candidato vigente",
                            flush=True,
                        )
    else:
        # v5.1251 — SIN ancla: la receta medida para «quitar» es img2img puro
        # sobre el latente de la foto con el ruido acotado a la zona medida.
        # Crop-based approach (same as vision engine) for resolution on measured zone.
        _zone_denoise = float(regime["engine"].get("img2img_denoise", 0.90))
        if not math.isfinite(_zone_denoise) or _zone_denoise <= 0:
            _zone_denoise = 0.90
        _zone_denoise = max(0.80, min(0.90, _zone_denoise))
        print(
            f"[ImgEditor] Sin selección: Kontext img2img puro (crop-based), "
            f"denoise={_zone_denoise:.2f} en la {zone_label}",
            flush=True,
        )
        settings = selection.load_settings()["edit"]
        result, note = _kontext_zone_pass(
            manager, client, image, zone, compose_support, body_prompt,
            measured_negative, seed, settings, progress_callback, cancel_check,
            denoise=_zone_denoise, label="Kontext img2img puro (crop)",
            write_mask=target_zone, no_hole=target_zone is not None,
        )
        if result is not None:
            _spend_pass()
        if result is None:
            return kept(note)
    if cancel_check and cancel_check():
        return None, "Cancelado", None
    if quality_mode or auto_upscale:
        # The caller rejects an unchanged/ghost candidate and continues on its
        # existing retry route. Finishing it first wastes a full TOP pass and
        # can disguise the failed edit with unrelated pixel changes. Keep the
        # raw candidate for that caller; successful finishes still receive its
        # final validation, including any changes introduced by the finisher.
        # Residual failure is not a visual pass either: skip TOP so the
        # alternative route sees the raw candidate.
        if _note_reports_residual_failure(note):
            finish_allowed, reason = False, TARGET_RESIDUAL_FAIL
        else:
            finish_allowed, reason = manager._validate_visual_edit(
                image, result, instruction,
            )
        if cancel_check and cancel_check():
            return None, "Cancelado", None
        if finish_allowed:
            from roop.img_editor.top_tier_finish import run_top_tier_quality
            # v5.1321 — esta ruta conserva el resto de la foto: ampliar el
            # lienzo no aporta y costaba el paso más caro del acabado.
            selection_steps = dict(quality_steps or {})
            selection_steps["upscale"] = False
            result, finish_note, quality_analysis = run_top_tier_quality(
                result, enhance_tier=enhance_tier, use_generative=False,
                preserve_faces=quality_preserve_faces, quality_steps=selection_steps,
                progress_callback=progress_callback, cancel_check=cancel_check,
            )
            manager._last_quality_analysis = quality_analysis
            if finish_note:
                note = f"{note} | {finish_note}"
        else:
            print(
                f"[ImgEditor] Acabado TOP omitido: candidato rechazado antes del acabado ({reason})",
                flush=True,
            )
    if cancel_check and cancel_check():
        return None, "Cancelado", None
    if engine == "qwen_edit":
        if result is None or not regional_writes:
            return kept("el motor no entregó una región de escritura verificada")
        allowed_write = np.logical_or.reduce(regional_writes) & ~target_protection
        effective = Image.fromarray(allowed_write.astype(np.uint8) * 255, "L")
        result = Image.composite(
            result.convert("RGB").resize(image.size, Image.Resampling.LANCZOS), image, effective,
        )
    nearby_residual = False
    if confirmed_multi_target is not None and engine == "qwen_edit" and not _partial_removal:
        from roop.img_editor.object_grounding import nearby_target_residual
        nearby_residual = nearby_target_residual(
            image, result, effective, target_query, query, manager._get_clipseg_masker(),
            settings["removal_grounding"], local_target_settings)
        if nearby_residual:
            note = f"{note} | Se sigue midiendo «{target_query}» fuera de la zona editada; comprueba a quién pertenece."
    manager._last_instruction_compliance = {
        "compliant": False if nearby_residual else None, "source": "described_subject",
        "nearby_target_residual": nearby_residual,
        "note": f"{zone_label}; el resto de la foto se conserva",
        "local_target_confirmed": local_target_confirmed,
    }
    _state_note = (
        f" | aviso: sin zona medida para «{', '.join(_unmeasured_state_clauses)}» "
        + ("(ropa medida unida a la zona)" if _state_union_applied
           else "(sin unión de ropa medida)")
        if _unmeasured_state_clauses else ""
    )
    return result, (
        f"Sin selección: «{query}» | prompt escrito en la {zone_label}; "
        f"el resto de la foto se conserva | {note}{_state_note}"
    ), effective
