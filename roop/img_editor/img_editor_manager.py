#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os
import cv2
import re
import contextvars
from types import SimpleNamespace
from typing import Any, Dict, Optional, Tuple
from PIL import Image, ImageFilter
import numpy as np
from roop.utils import get_vram_gb
from roop.img_editor.gen_prompt_config import (
    get_kontext_model_config,
    get_longcat_model_config,
    get_longcat_full_model_config,
    get_route_editor_config,
    SubjectPromptConfigError,
)

from roop.utilities import resolve_relative_path


# Selector «Tipo de edición» del Image Editor (v5.1349).
# Es un PRIOR de ruta y una ayuda para la caja: con "auto" el comportamiento es
# idéntico al anterior. Con una categoría solo se eleva su eje medido, salvo que
# el prompt ya lidere otro eje (postura, cuerpo/escenario muy fuertes,
# apariencia o región locales ya medidas, o POV); entonces el selector se ignora
# y queda registrado. Una categoría estructural explícita (añadir/quitar/
# personas) no se desplaza por un descriptor local del mismo pedido. Nunca
# prohíbe ni sustituye un prompt.
_SCOPE_HINT = contextvars.ContextVar("img_editor_scope_hint", default="auto")
# Mientras se evalúa el propio selector no se vuelve a aplicar el hint: evita
# recursión al medir el POV dentro de _apply_scope_hint.
_SCOPE_HINT_EVALUATING = contextvars.ContextVar(
    "img_editor_scope_hint_evaluating", default=False,
)
# Avisos del selector ya emitidos en esta petición (evita repetirlos en cada
# medición de hechos de la misma generación).
_SCOPE_HINT_LOGGED = contextvars.ContextVar(
    "img_editor_scope_hint_logged", default=None,
)
# Motor propio de una categoría: solo el que NO elige ya la ruta medida.
# Las demás opciones dejan el modelo en manos de la ruta (sin entradas
# redundantes que parezcan forzar un motor).
_PINNED_ENGINE_BY_HINT = {
    "camera": "qwen_camera",
}
# Selector «Tipo de edición»: una sola tabla manda el eje y los hechos que
# eleva cada categoría. «camera» no eleva hechos: fuerza el POV en la ruta.
_SCOPE_HINT_EFFECTS = {
    "pose": {"axis": "pose", "facts": {"pose": True}},
    "clothing": {"axis": "body", "facts": {"body": True}},
    "body": {"axis": "body", "facts": {"body": True}},
    "features": {"axis": "local_appearance", "facts": {"local_appearance": True}},
    "background": {"axis": "scenario", "facts": {"scenario": True}},
    "camera": {"axis": "camera", "facts": {}},
    "add": {"axis": "structural_add", "facts": {"structural_add": True}},
    "remove": {"axis": "structural_remove", "facts": {"structural_remove": True}},
    "people": {"axis": "people", "facts": {}},
}
# Umbral de señal «muy alta» del prompt medido que gana al selector.
_SCOPE_HINT_STRONG_INTENSITY = 0.60
# Medidas del prompt ya hechas en esta petición (fact una vez por texto).
_SCOPE_HINT_MEASURED = contextvars.ContextVar(
    "img_editor_scope_hint_measured", default=None,
)
# v5.1509: la categoría puede ignorarse por una medición local; la verificación
# necesita saber si su eje llegó a aplicarse para no exigir un añadido ajeno.
_SCOPE_HINT_APPLIED = contextvars.ContextVar(
    "img_editor_scope_hint_applied", default=None,
)


def _strip_possessive(text: str) -> str:
    """Drop possessive markers so token projection stays real words.

    `re.findall(r"\\w+")` splits "woman's" into "woman" + "s". The orphan
    "s" then survives the projection (an instruction with another
    possessive contributes the token "s" itself), and CLIPSeg receives
    broken queries like 'man s' (log 2026-11-11: «el hombre debe ir con
    un top de mujer» midió 'man s' 3,2 % y no editó nada).
    """
    return re.sub(r"['\u2019\u02bc\u00b4`]s\b", "", text or "")


def _otsu_threshold(values: np.ndarray) -> float:
    """Level that splits a response histogram into its two measured groups.

    OpenCV's Otsu picks, from the data itself, the boundary between the weak
    response (resampling and shading of a sampled region) and the strong one
    (the requested edit). It carries no parameter, so the same measurement
    separates a shaved scalp from a recolored garment.
    """
    data = np.asarray(values, dtype=np.uint8)
    if data.size == 0:
        return 0.0
    scale = 256.0 / float(data.max() + 1) if data.max() > 255 else 1.0
    quantized = np.clip(data.astype(np.float32) * scale, 0, 255).astype(np.uint8)
    threshold, _ = cv2.threshold(
        quantized.reshape(-1, 1), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU,
    )
    return float(threshold) / scale if scale else float(threshold)


def _skin_pixels(photo: np.ndarray) -> np.ndarray:
    """Pixels whose color is skin, measured on the frame itself.

    Shared by the guards that keep a grown surface out of another person.
    """
    red, green, blue = photo[:, :, 0], photo[:, :, 1], photo[:, :, 2]
    return (
        (red > 90) & (green > 40) & (blue > 20)
        & (red > green) & (red > blue)
        & (np.abs(red - green) > 12)
    )


def _same_color_limit(distances: np.ndarray, surface: np.ndarray, subject: np.ndarray):
    """Distance where the measured color ends and a different one begins.

    The limit sits halfway between the measured color and the median of the
    pixels that are already past it. Lighter and darker changes both land
    past that color, so neither direction is special. When the requested
    surface is most of the subject, the leftover median is still that color;
    only the pixels that actually differ count as the other surface. A subject
    with nothing past the measured color is one color, and the peak stays put.
    """
    surface_d = distances[surface]
    if int(surface.sum()) < 48 or int(subject.sum()) < 48:
        return None
    spread = float(np.percentile(surface_d, 90))
    rest = subject & ~surface
    if not rest.any():
        return None
    # 18 is the separation already used for a flat photo on this path.
    other = distances[rest]
    other = other[other > spread + 18.0]
    if other.size < 48:
        return None
    other_level = float(np.median(other))
    if other_level < spread + 18.0:
        return None
    return spread + 0.5 * (other_level - spread)


def _supersede_residual_note(note, verdict):
    """Quita el aviso local de residual cuando la verificación final lo superó.

    v5.1644 - solo se llama cuando `verdict` es "clean" o "skin_accepted":
    el objetivo ya no se mide en la foto (sin residuo o piel resultado de la
    edición). Los segmentos con el marcador de fallo local se retiran y se
    añade la verificación final.
    """
    from roop.img_editor.selected_region_edit import TARGET_RESIDUAL_FAIL

    parts = [p.strip() for p in str(note or "").split("|")]
    cleaned = [p for p in parts if p and TARGET_RESIDUAL_FAIL not in p]
    result = " | ".join(cleaned)
    if verdict == "skin_accepted":
        tail = (
            "Verificación final: el objetivo ya no se mide "
            "(piel resultado de la edición)"
        )
    else:
        tail = "Verificación final: el objetivo ya no se mide"
    return f"{result} | {tail}" if result else tail


class ImgEditorManager:
    def __init__(self):
        self.flux_klein_client = None
        self.flux_schnell_client = None
        self.flux_dev_client = None
        self.flux_dev_abl_client = None
        self.qwen_edit_client = None
        self.omnigen2_client = None
        self.icedit_client = None
        self.boogu_edit_client = None
        self.clip_masker = None
        self.clothing_segmenter = None
        self.prompt_analyzer = None
        self.semantic_analyzer = None
        self._last_context = "normal"
        self._codeformer = None
        self._last_instruction_compliance = None
        self._last_removal_verdict = "unmeasured"

    def _get_prompt_analyzer(self):
        if self.prompt_analyzer is None:
            from roop.img_editor.prompt_analyzer import PromptAnalyzer, EditingMode
            self.prompt_analyzer = PromptAnalyzer()
            self.EditingMode = EditingMode
        return self.prompt_analyzer

    @staticmethod
    def _edit_is_nearly_unchanged(original: Image.Image, edited: Image.Image) -> bool:
        """Catch visual no-ops before a Quality finish makes them look successful."""
        sample_size = (256, max(1, int(round(256 * original.height / max(1, original.width)))))
        if original.height > original.width:
            sample_size = (max(1, int(round(256 * original.width / original.height))), 256)
        a = np.asarray(original.convert("RGB").resize(sample_size, Image.Resampling.BILINEAR), dtype=np.int16)
        b = np.asarray(edited.convert("RGB").resize(sample_size, Image.Resampling.BILINEAR), dtype=np.int16)
        difference = np.abs(a - b)
        pixel_change = np.max(difference, axis=2)
        if float(difference.mean()) >= 0.8 or float(np.mean(pixel_change > 12)) >= 0.01:
            return False
        h, w = pixel_change.shape
        for y in range(0, h, max(1, h // 8)):
            for x in range(0, w, max(1, w // 8)):
                if float(pixel_change[y:y + max(1, h // 8), x:x + max(1, w // 8)].mean()) >= 2.5:
                    return False
        return True

    @staticmethod
    def _edit_leaves_a_ghost(
        original: Image.Image, edited: Image.Image,
        change_floor: float = 0.004, change_ceiling: float = 0.60,
        corr_min: float = 0.45, amp_max: float = 0.75,
    ) -> bool:
        """Detecta el resto fantasma del material original tras un cambio real.

        Log 2026-10-17 01:49 (calvo sobre foto 718x600): el modelo no
        reemplazó el pelo, lo DESVANECIÓ hacia el fondo a opacidad parcial;
        la cáscara resultante midió cambio (no era no-op) así que se pegó tal
        cual y quedó el halo. La firma medida de ese fantasma, dentro de los
        píxeles que sí cambiaron, es doble: la estructura de alta frecuencia
        del original sigue legible (correlación alta entre HF(original) y
        HF(editado)) mientras su amplitud cae (el material perdió contraste).
        Un reemplazo real reescribe la textura: la correlación se rompe.
        Devuelve False en no-ops (los cubre `_edit_is_nearly_unchanged`) y en
        regeneraciones de escena (casi todo el encuadre cambia).
        """
        sample_size = (
            512, max(1, int(round(512 * original.height / max(1, original.width))))
        )
        if original.height > original.width:
            sample_size = (
                max(1, int(round(512 * original.width / original.height))), 512,
            )
        a = np.asarray(
            original.convert("RGB").resize(sample_size, Image.Resampling.BILINEAR),
            dtype=np.float32,
        )
        b = np.asarray(
            edited.convert("RGB").resize(sample_size, Image.Resampling.BILINEAR),
            dtype=np.float32,
        )
        pixel_change = np.abs(a - b).max(axis=2)
        changed = pixel_change > 12
        changed_frac = float(changed.mean())
        if changed_frac < change_floor or changed_frac > change_ceiling:
            return False
        gray_a = Image.fromarray(a.mean(axis=2).astype(np.uint8), "L")
        gray_b = Image.fromarray(b.mean(axis=2).astype(np.uint8), "L")
        hf_a = np.asarray(gray_a, dtype=np.float32) - np.asarray(
            gray_a.filter(ImageFilter.GaussianBlur(2)), dtype=np.float32
        )
        hf_b = np.asarray(gray_b, dtype=np.float32) - np.asarray(
            gray_b.filter(ImageFilter.GaussianBlur(2)), dtype=np.float32
        )
        fa = hf_a[changed]
        fb = hf_b[changed]
        std_a = float(fa.std())
        std_b = float(fb.std())
        if std_a < 1.0:
            return False
        corr = float(np.corrcoef(fa.ravel(), fb.ravel())[0, 1])
        return bool(corr >= corr_min and (std_b / std_a) <= amp_max)

    @staticmethod
    def _detect_edit_faces(image: Image.Image):
        """Caras del resultado editado, en coordenadas de la propia imagen.

        CPU para no pelear la VRAM con ComfyUI (FaceAnalysis CUDA ya se
        liberó antes de generar). Umbral 0.20, el mismo del preflight, y un
        segundo pase ampliado si el primero ve menos de dos caras (patrón de
        _build_person_removal_mask: una cara pequeña de foto pequeña no se
        caza a primera pasada).
        """
        try:
            from roop.face_util import get_face_analyser_cpu, preprocess_image_for_detection
            analyser = get_face_analyser_cpu()
            if analyser is None:
                return []
            bgr = cv2.cvtColor(np.array(image.convert("RGB")), cv2.COLOR_RGB2BGR)
            faces = list(analyser.get(bgr) or [])
            if len(faces) < 2:
                seen = {tuple(int(v) for v in f.bbox) for f in faces}
                enhanced = preprocess_image_for_detection(bgr)
                for extra in analyser.get(enhanced) or []:
                    key = tuple(int(v) for v in extra.bbox)
                    if key not in seen:
                        faces.append(extra)
                        seen.add(key)
            return [
                f for f in faces
                if float(getattr(f, "det_score", 0.0) or 0.0) >= 0.20
            ]
        except Exception:
            return []

    def _added_face_mask(
        self, original: Image.Image, edited: Image.Image, faces,
    ) -> Optional[Image.Image]:
        """Máscara sobre las caras que el modelo pintó y la foto no tiene.

        Log 2026-10-17 10:23 (calvo sobre foto 2847x4263): la entrada trajo
        2 caras («2 cara(s)» del arranque) y el modelo pintó una TERCERA cara
        sobre la coronilla mientras obedecía el calvo; el pegado por cambio
        medido la conserva porque textura nueva mide como cambio real, y ni
        el no-op ni el fantasma la cogen (contenido nuevo, correlación HF
        rota). Una persona que nadie pidió se mide igual que Fix D mide una
        cara colapsada: cada cara detectada en el resultado debe caer cerca
        de una cara de la entrada; una cuyo centro queda a más de 0.6 de su
        propia altura de TODO centro de la fuente no pertenece a nadie, y su
        bbox (más un margen del 20%) vuelve como máscara para que el caller
        restaure la foto original ahí. Devuelve None cuando no hay nada que
        rechazar (sin referencia no se juzga: ruta de cámara y fotos sin
        caras quedan fuera).

        v5.1632: una detección nueva pegada a la cabeza de una cara de la
        entrada y bastante menor que ella (ratio configurable
        `added_face_adjacent_head_size_ratio`) es una detección parcial o una
        cara revelada al quitar el pelo/ocluidor, no una persona añadida. En
        la foto real 400x600 del «calvo» (25/12), al quedar calvo el hombre
        se veía la cara de la persona de atrás, tapada por su pelo: el
        detector la marcaba como cara nueva a 106 px, el reintento no
        cambiaba nada y la restauración volvía a pegar el pelo original
        encima. No debe tratarse como añadida ni disparar reintento.
        """
        if original is None or edited is None or not faces:
            return None
        try:
            canvas = edited.convert("RGB")
            if canvas.size != original.size:
                canvas = canvas.resize(original.size, Image.Resampling.LANCZOS)
            generated = self._detect_edit_faces(canvas)
            if not generated:
                return None
            source_centers = []
            source_boxes = []
            max_source_side = 0.0
            for face in faces:
                try:
                    x1, y1, x2, y2 = [float(v) for v in face.bbox]
                except (TypeError, ValueError, AttributeError):
                    continue
                if x2 > x1 and y2 > y1:
                    source_centers.append(((x1 + x2) / 2.0, (y1 + y2) / 2.0))
                    source_boxes.append((x1, y1, x2, y2))
                    max_source_side = max(
                        max_source_side, x2 - x1, y2 - y1,
                    )
            if not source_centers:
                return None
            # v5.1630 - guarda geométrica: una cara "nueva" cuyo bbox
            # supera el ratio configurado de los lados de las caras de la
            # entrada no se marca como cara nueva (falso positivo en
            # fotos grandes, p. ej. bbox 948x583 sobre fuente 6398x4263).
            # v5.1632 - detecciones parciales/reveladas pegadas a una cabeza
            # de la entrada (ver docstring): tamaño y envoltura configurables.
            try:
                from roop.img_editor.element_selection import load_settings

                _edit_cfg = load_settings()["edit"]
                _af_ratio = float(_edit_cfg["added_face_max_bbox_side_ratio"])
                _af_adj_ratio = float(
                    _edit_cfg.get("added_face_adjacent_head_size_ratio", 0.75)
                )
                _af_adj_up = float(
                    _edit_cfg.get("added_face_adjacent_head_up_fraction", 1.0)
                )
                _af_adj_side = float(
                    _edit_cfg.get("added_face_adjacent_head_side_fraction", 0.5)
                )
                _af_adj_down = float(
                    _edit_cfg.get("added_face_adjacent_head_down_fraction", 0.15)
                )
            except (KeyError, TypeError, ValueError):
                _af_ratio = 3.0
                _af_adj_ratio = 0.75
                _af_adj_up = 1.0
                _af_adj_side = 0.5
                _af_adj_down = 0.15
            if _af_ratio <= 0:
                _af_ratio = 3.0
            if _af_adj_ratio <= 0:
                _af_adj_ratio = 0.75
            if _af_adj_up < 0:
                _af_adj_up = 0.0
            if _af_adj_side < 0:
                _af_adj_side = 0.0
            if _af_adj_down < 0:
                _af_adj_down = 0.0
            baseline_centers = None
            bad = np.zeros((original.height, original.width), dtype=np.uint8)
            found = False
            soft_sigma = 3.0
            for face in generated:
                try:
                    x1, y1, x2, y2 = [float(v) for v in face.bbox]
                except (TypeError, ValueError, AttributeError):
                    continue
                w, h = x2 - x1, y2 - y1
                if w < 16 or h < 16:
                    continue
                if max_source_side > 0 and max(w, h) > _af_ratio * max_source_side:
                    print(
                        f"[ImgEditor] Cara con bbox demasiado grande "
                        f"({int(max(w, h))} px vs lados de la entrada "
                        f"{int(max_source_side)} px); se conserva la foto",
                        flush=True,
                    )
                    continue
                cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
                distance = min(
                    ((cx - sx) ** 2 + (cy - sy) ** 2) ** 0.5
                    for sx, sy in source_centers
                )
                if distance <= 0.6 * h:
                    continue
                # v5.1632: detección parcial o cara revelada al quitar un
                # ocluidor (p. ej. pelo): está pegada a la cabeza de una cara
                # de la entrada y es bastante menor que ella. No es una
                # persona nueva; restaurar ahí deshace la edición pedida.
                adjacent_box = None
                candidate_side = max(w, h)
                for sx1, sy1, sx2, sy2 in source_boxes:
                    sw, sh = sx2 - sx1, sy2 - sy1
                    if sw <= 0 or sh <= 0:
                        continue
                    if candidate_side > _af_adj_ratio * max(sw, sh):
                        continue
                    if not (sx1 - _af_adj_side * sw <= cx <= sx2 + _af_adj_side * sw):
                        continue
                    if not (sy1 - _af_adj_up * sh <= cy <= sy2 + _af_adj_down * sh):
                        continue
                    adjacent_box = (sw, sh)
                    break
                if adjacent_box is not None:
                    sw, sh = adjacent_box
                    print(
                        f"[ImgEditor] Cara en el resultado a {distance:.0f} px "
                        f"pegada a una cabeza existente y menor que ella "
                        f"({candidate_side:.0f} vs {max(sw, sh):.0f} px): "
                        "detección parcial o revelada, no una persona añadida",
                        flush=True,
                    )
                    continue
                # The caller may have filtered weak detections from the
                # original. A face-like badge or poster that the same
                # detector sees in both images is not a newly added person.
                if baseline_centers is None:
                    baseline_centers = []
                    for reference in self._detect_edit_faces(original):
                        try:
                            rx1, ry1, rx2, ry2 = [float(v) for v in reference.bbox]
                        except (TypeError, ValueError, AttributeError):
                            continue
                        if rx2 > rx1 and ry2 > ry1:
                            baseline_centers.append(((rx1 + rx2) / 2.0, (ry1 + ry2) / 2.0))
                if any(
                    ((cx - sx) ** 2 + (cy - sy) ** 2) ** 0.5 <= 0.6 * h
                    for sx, sy in baseline_centers
                ):
                    continue
                radius = max(6, int(round(0.10 * max(w, h))))
                bx1 = max(0, int(x1) - radius)
                by1 = max(0, int(y1) - radius)
                bx2 = min(original.width, int(x2) + radius)
                by2 = min(original.height, int(y2) + radius)
                if bx2 - bx1 < 4 or by2 - by1 < 4:
                    continue
                bad[by1:by2, bx1:bx2] = 255
                found = True
                soft_sigma = max(soft_sigma, radius / 3.0)
                print(
                    f"[ImgEditor] Cara en el resultado a {distance:.0f} px "
                    f"de cualquier cara de la foto ({bx2 - bx1}x{by2 - by1}): "
                    "es nueva, no estaba en la entrada",
                    flush=True,
                )
            if not found:
                return None
            soft = cv2.GaussianBlur(bad, (0, 0), soft_sigma)
            soft = np.clip(soft.astype(np.int32) * 2, 0, 255).astype(np.uint8)
            return Image.fromarray(soft, "L")
        except Exception:
            return None

    @staticmethod
    def _validate_visual_edit(original: Image.Image, edited: Image.Image,
                              prompt: str = "") -> tuple:
        """
        Valida que la edición produjo un cambio real y sin fantasmas.

        Retorna (ok: bool, reason: str). Si ok es False, el caller debe
        rechazar el resultado o reintentar con más fuerza.
        """
        if original is None or edited is None:
            return False, "imagen original o editada nula"
        if original.size != edited.size:
            edited = edited.resize(original.size, Image.Resampling.LANCZOS)
        # 1) No-op: la imagen no cambió lo suficiente
        if ImgEditorManager._edit_is_nearly_unchanged(original, edited):
            return False, f"edición sin cambio real para '{prompt}'"
        # 2) Fantasma: el material original sigue visible (pelo remanente, etc.)
        if ImgEditorManager._edit_leaves_a_ghost(original, edited):
            return False, f"fantasma detectado en '{prompt}': material original persiste"
        return True, ""

    def _measure_requested_change(
        self, original: Image.Image, edited: Image.Image,
        raw_prompt: str, translated_prompt: str,
        zone: Optional[Image.Image] = None,
    ) -> Optional[Dict[str, Any]]:
        """Mide si lo pedido se ve en el resultado (P6, P7, P8).

        - P6 (personas): el número de caras detectadas tiene que subir.
        - P7 (apariencia local): el cambio tiene que estar DENTRO de la zona
          medida y no fuera.
        - P8 (objeto añadido): tiene que haber evidencia nueva del concepto.

        Devuelve None cuando no hay nada que medir, o un dict con `ok`,
        `unmet` y el detalle medido. No hay listas de palabras: todo sale de la
        segmentación, las caras detectadas y los píxeles.

        Calibrado el 2026-11-15 con fotos reales (`diagnostics/
        diag_new_concept_evidence_20261115.py`): la presencia global de un
        concepto NO discrimina cuando la ruta repinta el fotograma entero
        (bajó en los tres casos medidos), así que la evidencia nueva y el
        recuento de caras son las señales que se usan.
        """
        from roop.img_editor.measured_verification import (
            load_verification_settings,
            new_concept_evidence,
            zone_change,
        )

        _SCOPE_HINT_APPLIED.set(None)
        facts = self._prompt_authority_facts(raw_prompt, translated_prompt)
        hint = (_SCOPE_HINT.get() or "auto").strip().lower()
        applied = _SCOPE_HINT_APPLIED.get()
        settings = load_verification_settings()
        # v5.1509: si la categoría se ignoró por una medición local, su eje no
        # pide un añadido ni una zona propia. Sigue mandando lo medido.
        # v5.1520: una eliminación medida («elimina al chico») tampoco pide
        # evidencia de añadido aunque la categoría people se aplicara: el
        # log 2026-12-10 marcó NO cumple por «caras 4→4» en una eliminación.
        wants_addition = bool(facts.get("structural_add")) or (
            hint in ("add", "people") and applied is not False
            and not facts.get("structural_remove")
        )
        wants_zone = bool(
            facts.get("local_appearance") or facts.get("surface_recolor")
            or facts.get("local_region")
        ) or (hint == "features" and applied is not False)
        _removal_problem = None
        _removal_detail: Dict[str, Any] = {}
        if facts.get("structural_remove") and zone is not None:
            # v5.1522: la eliminación se verifica por residual medido del
            # objetivo en la zona («elimina al chico» con caras 4→4 era un
            # fantasma/redibujado que nadie declaraba). Sin medida no hay
            # veredicto inventado.
            _removal_target = (
                self._extract_removal_target(translated_prompt)
                or self._extract_removal_target(raw_prompt)
            )
            if _removal_target:
                try:
                    from roop.img_editor.selected_region_edit import (
                        _measured_residual, _residual_ratio_failed,
                    )
                    _zone_bool = (
                        np.asarray(zone.convert("L")) >= 128
                        if hasattr(zone, "convert")
                        else np.asarray(zone, dtype=bool)
                    )
                    _resid = _measured_residual(
                        self, edited, _zone_bool, _removal_target,
                    )
                    if _resid is not None and _residual_ratio_failed(
                            _resid, _zone_bool):
                        _ratio = float(_resid) / max(1, int(_zone_bool.sum()))
                        # v5.1522 (delta F3 revisor): se acumula, no retorna
                        # — en compuestos el resto de verificaciones manda.
                        _removal_problem = (
                            f"el objetivo «{_removal_target}» sigue "
                            f"medido en la zona ({_resid} px, "
                            f"{_ratio:.0%}): el motor no lo quitó"
                        )
                        _removal_detail = {
                            "removal_residual": int(_resid),
                            "removal_target": _removal_target,
                        }
                except Exception:
                    pass
        if not wants_addition and not wants_zone and _removal_problem is None:
            return None

        detail: Dict[str, Any] = {}
        problems: list = []
        if _removal_problem is not None:
            problems.append(_removal_problem)
            detail["removal"] = _removal_detail
        if wants_addition:
            faces_before = len(self._detect_edit_faces(original))
            faces_after = len(self._detect_edit_faces(edited))
            person_gain = faces_after - faces_before
            target = (
                self._extract_addition_target(translated_prompt)
                or self._extract_addition_target(raw_prompt)
            )
            evidence: Dict[str, Any] = {}
            if target:
                masker = None
                try:
                    masker = self._get_clipseg_masker()
                    if masker is not None:
                        # CPU a propósito: ComfyUI sigue con la VRAM y el
                        # segmentador no debe pelearla (mismo criterio que
                        # `_detect_edit_faces`).
                        masker.device = "cpu"
                        if masker.model is not None:
                            masker.model.to("cpu")
                        evidence = new_concept_evidence(
                            masker, original, edited, target,
                        )
                except Exception as error:
                    evidence = {"available": False, "reason": str(error)}
                finally:
                    if masker is not None:
                        masker.unload()
            fresh_area = float(evidence.get("fresh_area") or 0.0)
            min_fresh = settings["addition"]["min_fresh_area"]
            detail["addition"] = {
                "target": target,
                "faces_before": faces_before,
                "faces_after": faces_after,
                "person_gain": person_gain,
                "fresh_area": fresh_area,
                "evidence": evidence,
            }
            # A new face is not evidence that the requested object exists.
            # The exact target must be grounded even when faces increase.
            if fresh_area < min_fresh:
                problems.append(
                    "no se midió rastro del añadido pedido "
                    f"(caras {faces_before}→{faces_after}, "
                    f"evidencia nueva {fresh_area:.4%})"
                )
        missing_measurement = bool(wants_zone and zone is None)
        if wants_zone and zone is not None:
            zone_report = zone_change(original, edited, zone)
            detail["zone"] = zone_report
            missing_measurement = not bool(zone_report.get("available"))
            if zone_report.get("available") and not zone_report.get("ok"):
                problems.append(
                    "el cambio medido no se ciñó a la zona pedida "
                    f"(dentro {zone_report['inside_ratio']:.2%}, "
                    f"fuera {zone_report['outside_ratio']:.2%})"
                )
        if not problems and missing_measurement:
            return None
        if not problems:
            return {"ok": True, "unmet": "", "detail": detail}
        return {
            "ok": False,
            "unmet": "; ".join(problems),
            "detail": detail,
        }

    def _partial_removal_requested(
        self, raw_prompt: str, translated_prompt: str,
        facts: dict | None = None, target: str = "",
    ) -> bool:
        """True when a measured removal asks for a partial result."""
        from roop.img_editor import partial_removal

        try:
            policy = partial_removal.load_policy()
        except Exception:
            return False
        full_body = bool(
            facts and facts.get("body")
            and self.measured_full_body_exposure(raw_prompt or "")
        )
        return partial_removal.is_requested(
            raw_prompt, translated_prompt, target,
            full_body=full_body, policy=policy,
        )

    def _measured_removal_left(
        self, original, edited, raw_prompt, translated_prompt, zone=None,
        partial_removal: bool | None = None,
    ) -> str:
        """Return the removal target that still measures on the final photo.

        v5.1542 — medido 2026-12-11 («la mujer debe ir sin medias»): la ruta
        descrita rechazó sus tres pasadas por residual y cayó a la ruta
        directa (Kontext, foto completa). Esa ruta no volvía a medir el
        objetivo y entregó la media de la pierna extendida como OK. El
        residual de la ruta descrita no cubre las entregas hechas por otra
        ruta: la misma pregunta medida se contesta aquí antes de dar la
        edición por hecha.

        La región es la persona medida unida a la zona medida del objetivo
        (la pierna extendida puede quedar fuera de la máscara de persona,
        medido 2026-12-11). Sin segmentador, sin objetivo o sin zona no hay
        veredicto: devuelve "" y el caller conserva su ruta.
        """
        self._last_removal_verdict = "unmeasured"
        try:
            from roop.img_editor import element_selection as selection
            from roop.img_editor.selected_region_edit import (
                _target_global_verdict,
            )

            facts = self._prompt_authority_facts(raw_prompt, translated_prompt)
            # «sin medias» mide body+uncover, no siempre `structural_remove`
            # (medido 2026-12-11); el objetivo se extrae con la misma
            # medición local que usa la ruta descrita, sin vocabulario nuevo.
            target = self._requested_removal_target(raw_prompt, translated_prompt)
            if not target and facts.get("structural_remove"):
                target = (
                    self._extract_removal_target(translated_prompt)
                    or self._extract_removal_target(raw_prompt)
                )
            if not target:
                return ""
            if partial_removal is None:
                facts = self._prompt_authority_facts(raw_prompt, translated_prompt)
                partial_removal = self._partial_removal_requested(
                    raw_prompt, translated_prompt, facts, target,
                )
            if edited.size != original.size:
                edited = edited.resize(original.size, Image.Resampling.LANCZOS)
            zone_arr = None
            _target_arr = None
            if zone is not None:
                try:
                    if hasattr(zone, "convert"):
                        zone_arr = np.asarray(
                            zone.convert("L").resize(
                                original.size, Image.Resampling.NEAREST,
                            )
                        ) >= 128
                    else:
                        candidate = np.asarray(zone, dtype=bool)
                        if candidate.shape[:2] == (original.height, original.width):
                            zone_arr = candidate
                except Exception:
                    zone_arr = None
            if zone_arr is None:
                masker = self._get_clipseg_masker()
                measured = (
                    masker.generate_mask(original, target)
                    if masker is not None else None
                )
                if measured is None:
                    return ""
                zone_arr = np.asarray(
                    measured.convert("L").resize(
                        original.size, Image.Resampling.NEAREST,
                    )
                ) >= 128
                _target_arr = zone_arr
            if not zone_arr.any():
                return ""
            support = None
            try:
                person_mask = self._build_clipseg_person_mask(original)
                if person_mask is not None:
                    support = np.asarray(
                        person_mask.convert("L").resize(
                            original.size, Image.Resampling.NEAREST,
                        )
                    ) >= 128
                    if support.shape[:2] != zone_arr.shape:
                        support = None
            except Exception:
                support = None
            region = zone_arr | support if support is not None else zone_arr
            # v5.1545 — la región incluye la máscara del objetivo medida
            # ANTES sobre la foto completa, igual que en la ruta descrita:
            # la silueta de persona puede excluir el miembro con el
            # objetivo (medido: «shoes» solapa 0 px con «The woman»).
            if _target_arr is None:
                try:
                    _masker = self._get_clipseg_masker()
                    _measured_target = (
                        _masker.generate_mask(original, target)
                        if _masker is not None else None
                    )
                    if _measured_target is not None:
                        _target_arr = np.asarray(
                            _measured_target.convert("L").resize(
                                original.size, Image.Resampling.NEAREST,
                            )
                        ) >= 128
                except Exception:
                    _target_arr = None
            if _target_arr is not None and _target_arr.shape == region.shape:
                region = region | _target_arr
            # v5.1546 — también la máscara DESPUÉS (objetivo movido fuera
            # de la máscara de antes), igual que en la ruta descrita.
            try:
                _masker = self._get_clipseg_masker()
                _measured_after = (
                    _masker.generate_mask(edited, target)
                    if _masker is not None else None
                )
                if _measured_after is not None:
                    _after_arr = np.asarray(
                        _measured_after.convert("L").resize(
                            original.size, Image.Resampling.NEAREST,
                        )
                    ) >= 128
                    if _after_arr.shape == region.shape:
                        region = region | _after_arr
            except Exception:
                pass
            settings = selection.load_settings()["edit"]
            remains, verdict = _target_global_verdict(
                self, original, edited, region, target, settings,
                partial_removal=bool(partial_removal),
            )
            self._last_removal_verdict = verdict
            if remains:
                print(
                    f"[ImgEditor] Verificación del objetivo: «{target}» sigue "
                    "medido en la foto (persona unida a la zona medida); "
                    "cumplimiento visual no verificado",
                    flush=True,
                )
                return target
        except Exception as error:
            print(
                f"[ImgEditor] Verificación del objetivo omitida: {error}",
                flush=True,
            )
            return ""
        return ""

    @staticmethod
    def _preserves_face_layout(facts: dict) -> bool:
        """Only measured appearance/recolor edits imply the same face layout."""
        return bool(
            (facts.get("local_appearance") or facts.get("surface_recolor"))
            and not any(facts.get(key) for key in (
                "pose", "scenario", "body", "structural_remove",
            ))
        )

    def _instruction_preserves_face_layout(self, instruction: str) -> bool:
        clauses = self._split_compound_instruction(instruction) or [instruction]
        return all(
            self._preserves_face_layout(self._prompt_authority_facts(clause, clause))
            for clause in clauses
        )

    def _automatic_appearance_engine(
        self, raw_prompt: str, translated_prompt: str, current_engine: str,
    ) -> str:
        """Keep mixed edits on their route; recover the configured focal edit."""
        if current_engine != "longcat":
            return current_engine
        if any(self._split_compound_instruction(text)
               for text in (raw_prompt, translated_prompt) if text):
            return current_engine
        facts = self._prompt_authority_facts(raw_prompt, translated_prompt)
        if not facts.get("local_appearance") or any(facts.get(key) for key in (
            "pose", "body", "scenario", "structural_add", "structural_remove",
            "region_ambiguous", "local_region", "surface_recolor",
        )):
            return current_engine
        from roop.img_editor.gen_prompt_config import get_editor_ui_config
        selected = get_editor_ui_config().get(
            "automatic_appearance_engine", current_engine,
        )
        if selected not in ("kontext", "longcat"):
            raise ValueError(
                "editor_ui.automatic_appearance_engine debe ser kontext o longcat"
            )
        return selected

    def _instruction_moves_people_position(self, *instructions) -> bool:
        """Una postura o una escena nuevas mueven a la gente de sitio.

        v5.1287, medido el 2026-11-03 15:46 («la mujer debe estar de
        rodillas mirando con deseo al hombre», foto 1024x1024): la compuerta
        de caras añadidas de v5.1220 empareja el centro de cada cara del
        resultado con los de la foto de entrada y, cuando no empareja,
        restaura el rectángulo de la foto original en esas coordenadas. La
        cara REAL de la mujer bajó con la postura, quedó a 161 px de su sitio
        de pie y se midió como cara nueva: el segundo intento y la
        restauración pegaron sobre su cara el trozo de la foto original que
        vive a esa altura (el póster que sostiene). La medida solo vale
        mientras la gente no se mueva; con postura o escena nuevas, la gente
        nueva ES la petición y no hay coordenada de referencia que comparar.
        """
        try:
            from roop.img_editor.prompt_analyzer import PromptAnalyzer
            analyzer = PromptAnalyzer()
        except Exception:
            analyzer = None
        for instruction in instructions:
            if not instruction:
                continue
            clauses = self._split_compound_instruction(instruction) or [instruction]
            for clause in clauses:
                # Los conceptos de postura del analizador ya cubren «de
                # rodillas» / «kneeling»; el hecho medido de v5.1216 no
                # llegaba a cruzar el umbral en esta frase (log 15:46:
                # pose queda False y la petición se enruta como general).
                if analyzer is not None:
                    lowered = clause.lower()
                    try:
                        if (analyzer._pose_pattern.findall(lowered)
                                or analyzer.subset_hits(
                                    lowered, analyzer.POSE_KEYWORDS,
                                ) > 0):
                            return True
                    except Exception:
                        pass
                facts = self._prompt_authority_facts(clause, clause)
                if facts.get("pose") or facts.get("scenario"):
                    return True
        return False

    @staticmethod
    def _same_people_clause() -> str:
        """The contract of a photo whose people may not multiply."""
        return (
            "The result must contain exactly the same people as the input: "
            "no face may be added, copied or duplicated, and no new person "
            "may appear anywhere in the photo."
        )

    @staticmethod
    def _same_people_retry_prompt(instruction: str) -> str:
        return (
            "The previous edit painted a new face or person that is not in the "
            "input photo. "
            + ImgEditorManager._same_people_clause()
            + f" Do this visible edit now: {instruction}. "
            "Keep the pose and the framing, and leave every original person "
            "exactly where they are."
        )

    def _get_semantic_analyzer(self, full_ai: bool = False):
        if self.semantic_analyzer is None:
            from roop.img_editor.nlp.semantic_analyzer import get_semantic_analyzer
            self.semantic_analyzer = get_semantic_analyzer(full_ai=full_ai)
        return self.semantic_analyzer

    def _get_clothing_segmenter(self):
        if self.clothing_segmenter is None:
            from roop.img_editor.clothing_segmenter import get_clothing_segmenter
            seg = get_clothing_segmenter()
            if seg.is_available():
                self.clothing_segmenter = seg
        return self.clothing_segmenter

    def _get_clipseg_masker(self):
        if self.clip_masker is None:
            from roop.img_editor.clipseg_masker import get_clipseg_masker
            self.clip_masker = get_clipseg_masker()
        return self.clip_masker

    def auto_detect_params(self, analysis: Dict, engine: str) -> Dict:
        """
        Calcula parámetros dinámicos basados puramente en el análisis semántico (embeddings).
        Cero hardcode de palabras clave de usuario.
        Optimizado para 8GB VRAM (Kontext Q4_K_M).
        """
        magnitude = analysis.get("magnitude", 0.5)
        quality_only = bool(analysis.get("quality_only", False))
        if quality_only:
            tier = str(analysis.get("enhance_tier", "hd")).lower()
            print(
                f"[ImgEditor] Modo MEJORA UI tier={tier}: "
                "pipeline clásico medido (sin LongCat, sin editar contenido)"
            )
            return {
                "denoise": 0.0,
                "num_inference_steps": 0,
                "guidance_scale": 0.0,
                "mode": "quality_classical",
            }

        # Escalamiento lineal dinámico basado en magnitud (0.0 a 1.0)
        # Denoise: 0.20 (sutil) a 0.90 (radical)
        denoise = 0.20 + (magnitude * 0.70)
        denoise = min(denoise, 0.95)

        # Pasos: 12 (rápido) a 28 (calidad) para modelos estándar
        min_steps = 12
        max_steps = 28
        steps = int(min_steps + (magnitude * (max_steps - min_steps)))

        # Guidance: 3.0 a 7.0
        guidance = 3.0 + (magnitude * 4.0)

        if engine == "longcat":
            recipe = get_longcat_model_config()
            steps = int(recipe["steps"])
            guidance = float(recipe["cfg"])
            denoise = 1.0
        elif engine in ("imagine", "longcat_full", "kontext"):
            recipe = get_kontext_model_config()
            steps = int(recipe["steps"])
            guidance = float(recipe["cfg"])
            # El EDIT nativo arranca de latente vacío y usa la foto como
            # referencia, no la receta img2img heredada de otro modelo.
            denoise = 1.0
        elif engine == "flux_schnell":
            steps = 4 # Limitación técnica del modelo Schnell
        elif "qwen" in engine:
            steps = min(steps, 8) # Qwen es muy lento, limitamos por UX
            guidance = min(guidance, 4.0)
        elif engine == "klein_9b":
            steps = 4  # Klein 9B distilled, 4 pasos nativos
            guidance = 1.0  # Forzado para modelos distilled
            denoise = 0.85  # Denoise alto para edits fuertes
        elif engine == "klein" or "klein" in engine:
            steps = 4  # Klein 4B distilled, 4 pasos nativos (el cliente fuerza 4/CFG1.0/denoise1.0)
            guidance = 1.0
            denoise = 1.0  # Klein EDIT real usa latente vacio + ReferenceLatent: denoise 1.0 obligatorio
        elif engine == "hart":
            # HART es autoregresivo puro. Usa guidance alto y pasos limitados.
            steps = min(8, max(4, steps))
            guidance = 4.5
            denoise = 1.0  # No aplica denoise real (generación)
        elif engine == "qwen_edit":
            steps = min(steps, 20)
            guidance = min(guidance, 4.0)
            denoise = min(denoise, 0.95)

        print(f"[ImgEditor] Dynamic Params: Mag={magnitude:.2f}, Denoise={denoise:.2f}, Steps={steps}, CFG={guidance:.1f}")

        return {
            "denoise": denoise,
            "num_inference_steps": steps,
            "guidance_scale": guidance,
            "mode": "img2img"
        }

    _STOPWORDS = frozenset({"the", "and", "for", "are", "but", "not", "you", "all", "can",
                            "had", "her", "was", "one", "our", "out", "has", "how", "its",
                            "may", "now", "old", "see", "way", "who", "did", "got", "let",
                            "say", "she", "too", "use", "any", "per", "que", "del", "las",
                            "los", "con", "por", "una"})

    def _light_score(self, prompt_l: str, texts: list) -> float:
        p_words = set(w for w in prompt_l.split() if len(w) > 2 and w not in self._STOPWORDS)
        if not p_words:
            return 0.0
        best = 0.0
        for t in texts:
            t_words = set(w for w in t.lower().split() if len(w) > 2 and w not in self._STOPWORDS)
            if t_words:
                overlap = len(p_words & t_words) / max(len(t_words), 1)
                for pw in p_words:
                    for tw in t_words:
                        if pw in tw or tw in pw:
                            overlap += 0.08
                            break
                best = max(best, overlap)
        return min(1.0, best)

    def _strip_instruction_prefix(self, prompt: str) -> str:
        text = (prompt or "").strip()
        for prefix in ("instruction:", "instrucción:", "instruccion:"):
            if text.lower().startswith(prefix):
                return text[len(prefix):].strip()
        return text

    @staticmethod
    def _discard_rewrite_text(input_text: str, body_direction: str, engine: str) -> bool:
        """¿Descartar el TEXTO del rewriter y usar el traducido intacto?

        v5.1110 — REGLA GENERAL: si la entrada NO es inglés, el texto del
        rewriter 0.5B se descarta SIEMPRE (cualquier engine, cualquier
        dirección). Antes solo protegía uncover+no-kontext: los compuestos
        en change/cover/kontext seguían perdiendo mitades ("sigue sin hacer
        un prompt compuesto"). Evidencia de los 3 modos de fallo del 0.5B:
        inventa tokens (log 11:40), OMITE mitades (log 11:57) y alucina con
        typos (log 12:12). La traducción completa ya existe ANTES del
        rewriter (mappings locales + MyMemory locale completo, test live
        OK) — enriquecer un compuesto perdiendo la mitad es peor que un EN
        plano completo. Los METADATOS del rewriter (mag/target) se conservan.

        Entrada EN → rewriter se conserva (polish en el mismo idioma, seguro).

        NOTA: input_text debe ser el prompt CRUDO del usuario (prompt_raw),
        no el traducido — el texto mezclado puede parecer "inglés" aunque la
        traducción online fallara entera (log 11:57). Los params
        body_direction/engine se mantienen en la firma por compatibilidad
        (call site) pero ya no condicionan la decisión.
        """
        from roop.img_editor.prompt_translator import _is_english
        return not _is_english(input_text or "")

    @staticmethod
    def _rewriter_repairs_short_translation(
        translated: str, rewritten: str, raw_input: str,
    ) -> bool:
        """Acepta un repair del rewriter solo en el caso estrecho y comprobable.

        El rewriter pequeño no es fiable para reformular prompts compuestos en
        español. Pero un traductor puede dejar UN token roto dentro de una
        orden breve; descartar una corrección que conserva el contenido deja al
        modelo con una instrucción sin gramática. No se acepta una expansión
        libre: debe ser un único pedido, corto, eliminar el token sospechoso y
        conservar todos los tokens de contenido estables de la traducción.
        """
        try:
            from roop.img_editor.prompt_translator import (
                _count_conditions, _is_english, translation_suspect_tokens,
            )
            suspect = {token.lower() for token in translation_suspect_tokens(raw_input, translated)}
            if (not suspect or not _is_english(rewritten)
                    or _count_conditions(translated) != 1):
                return False
            translated_words = re.findall(r"[a-zA-Z]+", translated.lower())
            rewritten_words = set(re.findall(r"[a-zA-Z]+", rewritten.lower()))
            # Prompts largos o compuestos siguen por la ruta conservadora: ahí
            # el 0.5B puede borrar una de las condiciones sin que podamos
            # probar semánticamente que no lo hizo.
            if len(translated_words) > 8 or suspect & rewritten_words:
                return False
            stable_content = {
                word for word in translated_words
                if len(word) >= 4 and word not in suspect
            }
            return bool(stable_content) and stable_content.issubset(rewritten_words)
        except Exception:
            return False



    def _resolve_reference_latents_method(
        self,
        analysis: Dict,
        *,
        background_focus: bool,
        structural_inpaint: bool,
        engine: str,
        body_transform: bool = False,
    ) -> Optional[str]:
        if engine not in ("longcat", "imagine", "longcat_full", "kontext", "klein", "klein_base", "klein_9b"):
            return None
        structural_bias = str(analysis.get("structural_bias", "neutral"))
        if structural_inpaint and structural_bias == "remove":
            return "index"
        # Alias legacy longcat/imagine/longcat_full → método Kontext.
        # El workflow de Kontext usa `offset`/`uxo-uno` según el cuerpo;
        # en ediciones legacy sin cuerpo se usa `index`.
        if engine in ("longcat", "imagine", "longcat_full") and not body_transform:
            return "index"
        # Para body con Kontext (EDIT nativo v5.1099 + método v5.1101/1102/1103):
        # el ReferenceLatent aporta la foto y el nodo FluxKontextMultiRef-
        # erenceLatentMethod fija la fuerza del anclaje de forma explícita.
        # v5.1103: Q4+offset TAMBIÉN copia (log 09:36, std 55.55, sat 0.98) →
        # el ancla domina la instrucción incluso con modelo capaz. uncover
        # vuelve a "uxo/uno": es la combinación nunca probada (modelo capaz +
        # ancla mínima) y el test decisivo. Si Q4+uxo sale gris/incoherente,
        # el siguiente lever es "index" (punto medio entre offset y uxo).
        if body_transform and engine == "kontext":
            _bdir = str(analysis.get("body_direction", "change")).lower()
            if _bdir == "uncover":
                return "uxo/uno"
            return "offset"
        return "offset"

    def _route_body_engine(
        self,
        preferred_engine: str,
        body_direction: str,
        body_intensity: float,
        mag: float,
        vram_gb: float,
        angle_change: bool = False,
        pose_change: bool = False,
    ) -> Tuple[Optional[str], Optional[str], str]:
        """
        Router centralizado para body_transform (desnudo/vestir/cambiar ropa).

        Usa body_direction del semantic_analyzer (uncover/cover/change) para
        seleccionar el engine que mejor se adapta al tipo de cambio corporal,
        respetando las constraints de VRAM.

        Returns: (engine_override, version_override, log_reason)
                 (None, None, "") si el engine preferido ya es el correcto.
        """
        # Una petición explícita de Qwen conserva ese motor en esta ruta.
        if preferred_engine == "qwen_edit":
            return None, None, ""
        # v5.1102: Q4_K_M — el Q2_K era una "copy machine" (copia con offset,
        # gris con uxo). Q4 + offload en 8GB, adherencia real.
        # LongCat retirado del Editor (sustituido por Kontext): los alias
        # longcat/longcat_full/imagine se normalizan a kontext por
        # compatibilidad con UIs/APKs antiguas.
        _KONTEXT_VERSION = get_kontext_model_config()["model_file"]
        _LONGCAT_FULL_VERSION = get_longcat_full_model_config()["model_file"]

        # Kontext es el régimen fuerte. Se respeta salvo POV/postura: en esos
        # casos su ancla contradice la instrucción y debe dejar paso al router
        # fuerte (bypass sin ancla). Los alias legacy longcat/longcat_full/
        # imagine equivalen a kontext.
        if preferred_engine in ("kontext", "longcat", "longcat_full", "imagine") and not (angle_change or pose_change):
            return None, None, ""

        # Seleccionar engine según dirección del cambio
        if body_direction == "uncover":
            # Desnudo: bypass no_kontext (Qwen-VL ve la foto, sin ancla de
            # latentes) con LongCat Full (mayor exactitud corporal en 8GB).
            target_e, target_v = "longcat_full", _LONGCAT_FULL_VERSION
        elif body_direction == "cover":
            # Vestir: LongCat Full preserva estructura y añade ropa con mejor
            # adherencia que Turbo en cambios complejos de cuerpo/ropa.
            target_e, target_v = "longcat_full", _LONGCAT_FULL_VERSION
        else:
            # change: flexible. LongCat Full + buen following de instrucciones.
            target_e, target_v = "longcat_full", _LONGCAT_FULL_VERSION

        if preferred_engine == target_e:
            return None, None, ""

        reason = (
            f"body {body_direction} ({vram_gb:.1f}GB): "
            f"{preferred_engine} -> {target_e} "
            f"(intensity={body_intensity:.2f}, mag={mag:.2f})"
        )
        return target_e, target_v, reason

    def _route_edit_engine(
        self,
        preferred_engine: str,
        analysis: Dict,
        vram_gb: float,
    ) -> Tuple[Optional[str], Optional[str], str]:
        """
        Router GENERAL para CUALQUIER tipo de edición de imagen.

        Analiza el análisis semántico completo y selecciona el engine óptimo
        para el tipo de edición detectado. Cubre:
        - Body transforms (desnudo/vestir/cambiar ropa)
        - Structural changes (agregar/quitar objetos)
        - Background changes
        - Quality improvements
        - Pose/POV changes
        - Compound prompts (múltiples ejes)
        - Color/style edits

        Returns: (engine_override, version_override, log_reason)
                 (None, None, "") si el engine preferido ya es correcto.
        """
        # v5.1102: Q4_K_M — el Q2_K era una "copy machine".
        # Editor vuelve a LongCat Turbo (v5.1440): Kontext dev tarda ~5 min/paso
        # en RTX 3060 Ti 8 GB; LongCat Turbo (8 pasos, Qwen-VL con visión) es
        # ~2,5 min por edición y ya da resultados realistas.
        _KONTEXT_VERSION = get_kontext_model_config()["model_file"]
        _LONGCAT_VERSION = get_longcat_model_config()["model_file"]
        _LONGCAT_FULL_VERSION = get_longcat_full_model_config()["model_file"]

        body_transform = bool(analysis.get("body_transform", False))
        body_direction = str(analysis.get("body_direction", "change")).lower()
        body_intensity = float(analysis.get("body_transform_intensity", 0.0))
        mag = float(analysis.get("magnitude", 0.5))

        # NUEVA LÓGICA: Detector de señal cero determinista
        # Si el analyzer no encuentra conceptos medibles (all scores ~0), forzar régimen fuerte
        # Esto previene routing inconsistente cuando el prompt no contiene conceptos reconocidos
        all_scores_zero = (
            float(analysis.get("body_exposure_full", 0.0)) == 0.0
            and float(analysis.get("body_exposure_local", 0.0)) == 0.0
            and float(analysis.get("pose", 0.0)) == 0.0
            and float(analysis.get("camera_view", 0.0)) == 0.0
            and float(analysis.get("structural", 0.0)) == 0.0
        )
        if mag <= 0.55 and all_scores_zero:
            # Forzar régimen fuerte: mag alta + subject global, sin depender del LLM 0.5B
            mag = 0.90
            analysis["forced_strong_regime"] = True
            print("[ImgEditor] Señal cero detectada: mag forzado a 0.90 (regimen fuerte)", flush=True)
        high_structural = bool(analysis.get("high_structural", False))
        structural_bias = str(analysis.get("structural_bias", "neutral"))
        quality_only = bool(analysis.get("quality_only", False))
        angle_change = bool(analysis.get("angle_change", False))
        pose_change = bool(analysis.get("pose_change", False))

        # Engines que NO funcionan bien para edits fuertes / body / structural
        _WEAK_FOR_STRONG = ("hart", "boogu", "flux_dev_abliterated", "flux_q2")

        # Kontext es el régimen fuerte. Se respeta salvo POV/postura: en esos
        # casos su ancla contradice la instrucción y debe dejar paso al router
        # fuerte (bypass sin ancla). Los alias legacy longcat/longcat_full/
        # imagine equivalen a kontext.
        if preferred_engine in ("kontext", "longcat", "longcat_full", "imagine") and not (angle_change or pose_change):
            return None, None, ""

        # --- 1. BODY TRANSFORMS: router dedicado ---
        if body_transform:
            return self._route_body_engine(
                preferred_engine, body_direction, body_intensity, mag, vram_gb,
                angle_change=angle_change, pose_change=pose_change,
            )

        # --- 2. POV/postura/accion fisica: regimen fuerte SIN cambiar de pesos.
        # Turbo es el motor elegido; el bypass sin ancla se activa mas abajo
        # con pose_change (gen_params no_kontext). No se cambia a Full.
        if (angle_change or pose_change) and not body_transform:
            return None, None, ""
        if preferred_engine in _WEAK_FOR_STRONG:
            # Mag alta (>0.65) o structural add: necesita engine fuerte
            needs_strong = (
                mag >= 0.65
                or (high_structural and structural_bias == "add")
            )
            if needs_strong:
                # Régimen fuerte = Kontext (LongCat retirado).
                return (
                    "kontext", _KONTEXT_VERSION,
                    f"edit fuerte (mag={mag:.2f}, struct={high_structural}, "
                    f"pov={angle_change}): {preferred_engine} -> kontext"
                )

        # --- 3. Kontext es el motor del Editor. No hay upgrade automático:
        # el bypass sin ancla se activa más abajo con pose_change.
        # mag>=0.75 se queda en Kontext con régimen fuerte (bypass sin ancla),
        # sin cambiar de pesos.

        # --- 3b. Klein pedido a mano: vuelve a Kontext (motor del Editor).
        # Klein ignora la máscara por diseño (ReferenceLatent) y no
        # conserva cuerpos; Kontext con su workflow sí.
        # Solo magnitud, cero vocabulario.
        if preferred_engine in ("klein", "klein_base", "klein_9b"):
            return (
                "kontext", _KONTEXT_VERSION,
                "klein -> kontext (motor del Editor)"
            )

        # --- 4. Quality improvements: classical pipeline, sin override ---
        if quality_only:
            return None, None, ""

        # --- 5. Background: Kontext con máscara (motor del Editor). No hay
        # override a otro motor: la máscara focal ya manda a Kontext
        # con su workflow más abajo.

        # --- 6. Default: mantener engine preferido ---
        return None, None, ""

    @staticmethod
    def _select_longcat_version(client, magnitude: float, body_transform: bool) -> str:
        """Compatibilidad legacy: LongCat retirado, siempre Kontext Q4_K_M.

        Sin alternancia de pesos: el cambio de pesos descargaba el
        modelo residente y provocaba recargas de varios minutos.
        """
        return get_kontext_model_config()["model_file"]

    def _apply_prompt_rewriter(
        self,
        prompt: str,
        *,
        img_context: str = "",
        magnitude: float,
        body_transform: bool,
        allow_load: bool = True,
    ) -> Tuple[str, float, str, bool, bool, bool, list, str]:
        try:
            if not allow_load:
                # v5.1630 - el texto del rewriter se va a descartar
                # (la entrada no es ingles o el engine es kontext): no se
                # carga el modelo del rewriter; se conservan los valores
                # por defecto.
                return prompt, magnitude, "subject", True, False, False, [], ""
            from roop.img_editor.prompt_rewriter import get_prompt_rewriter
            rewriter = get_prompt_rewriter()
            rw = rewriter.rewrite(prompt, image_context=img_context, mode="img2img")
            if not isinstance(rw, dict):
                return prompt, magnitude, "subject", True, False, False, [], ""
            new_prompt = (rw.get("prompt") or prompt).strip()
            # The small text rewriter is useful for translation and structured
            # planning, but its scalar confidence is not a visual measurement.
            # Routing strength must remain tied to the image-aware semantic
            # analysis, never to a hallucinated number from text alone.
            new_mag = float(magnitude)
            mask_target = str(rw.get("mask_target", "subject")).lower()
            is_global = bool(rw.get("is_global", False))
            requires_scene_regeneration = bool(rw.get("requires_scene_regeneration", False))
            affected_regions = []
            raw_regions = rw.get("affected_regions", [])
            if isinstance(raw_regions, list):
                for raw_region in raw_regions:
                    region = str(raw_region or "").strip().lower()
                    if region and region not in affected_regions:
                        affected_regions.append(region)
            # Para una única edición localizada, la región anatómica (p. ej.
            # una cabeza) no identifica a quién pertenece. El rewriter entrega
            # una consulta visual separada y CLIPSeg la mide en la foto antes de
            # escoger una cara. No contiene reglas de nombres, géneros o lados.
            subject_query = str(rw.get("subject_query", "") or "").strip().lower()
            if subject_query and len(affected_regions) == 1:
                region_tokens = set(re.findall(r"\w+", affected_regions[0]))
                subject_tokens = set(re.findall(r"\w+", subject_query))
                # Una consulta genérica no puede borrar los descriptores que
                # ya distinguen al sujeto en el plan (p. ej. su prenda visible).
                _generic_subject = {
                    "woman", "man", "person", "girl", "boy", "people", "subject",
                    "she", "he", "they", "them", "her", "him", "lady", "guy",
                    "mujer", "hombre", "persona", "chica", "chico", "ella", "el",
                    "él", "sujeto",
                }
                if not subject_tokens.issubset(region_tokens):
                    if subject_tokens and subject_tokens.issubset(_generic_subject):
                        # Sujeto genérico: conserva la región objetivo (p. ej.
                        # "bra") y no la reemplaces por "woman", o se pierde el
                        # foco medido y cae a cabeza/cuerpo equivocado.
                        pass
                    else:
                        print(
                            f"[ImgEditor] Grounding de sujeto: {affected_regions[0]} → {subject_query}",
                            flush=True,
                        )
                        affected_regions = [subject_query]
            if len(affected_regions) == 1:
                explicit_subject = self._visual_subject_description(prompt).lower()
                explicit_tokens = set(re.findall(r"\w+", explicit_subject))
                region_tokens = set(re.findall(r"\w+", affected_regions[0]))
                if explicit_subject and region_tokens.issubset(explicit_tokens):
                    # También el plan puede haber perdido el descriptor; la
                    # frase del sujeto en la instrucción intacta es autoridad.
                    affected_regions = [explicit_subject]
            if body_transform:
                new_mag = max(new_mag, magnitude)
                mask_target = "subject"
                is_global = False
            # SAFETY semántico: solo forzar subject + global si hay exposición
            # corporal total medida (desnudez real, no cambios de entorno).
            # Según PROJECT_LOG_2026-09-29.md: mag>=0.80 + términos corporales.
            # Usar umbral de la configuración en lugar de hardcode
            # config/editor_selection.json tiene full_exposure_min_score: 0.3
            # antes el código usaba 0.9 causando discrepancias en el comportamiento
            try:
                _policy = self._body_scope_policy()
                exposure_threshold = _policy.get("full_exposure_min_score", 0.3)
            except Exception:
                exposure_threshold = 0.3

            if (mask_target == "background" and new_mag >= exposure_threshold
                    and self.is_true_full_body_exposure(new_prompt or prompt)):
                print(f"[ImgEditor] Rewriter target=background IGNORADO (mag sem={magnitude:.2f}, rw={new_mag:.2f}) body_exposure=True → subject + global", flush=True)
                mask_target = "subject"
                is_global = True
            print(
                f"[ImgEditor] Rewriter: mag={new_mag:.2f}, target={mask_target}, "
                f"regions={affected_regions}, global={is_global}, regen={requires_scene_regeneration}"
            )
            return (new_prompt, new_mag, mask_target, is_global, True,
                    requires_scene_regeneration, affected_regions, subject_query)
        except Exception as e:
            print(f"[ImgEditor] Rewriter omitido: {e}")
            return prompt, magnitude, "subject", True, False, False, [], ""

    @staticmethod
    def _apply_pov_hint(prompt_enhanced: str, analysis, quality_only: bool = False) -> str:
        """Descriptores de vista para POV (idempotente: no duplica)."""
        try:
            if analysis.get("angle_change", False) and not quality_only:
                _pl = (prompt_enhanced or "").lower()
                _view_hint = ""
                if any(k in _pl for k in ["detras", "detrás", "espaldas", "behind", "back view"]):
                    _view_hint = ", view from behind, back of head and back visible, no face visible"
                elif any(k in _pl for k in ["lado", "perfil", "side", "profile"]):
                    _view_hint = ", side profile view, face in profile"
                elif any(k in _pl for k in ["arriba", "cenital", "top", "above", "aerial", "overhead"]):
                    _view_hint = ", high angle top-down view"
                elif any(k in _pl for k in ["abajo", "picado", "low angle", "below"]):
                    _view_hint = ", low angle view from below"
                if _view_hint and _view_hint.split(",")[1].strip() not in _pl:
                    prompt_enhanced = (prompt_enhanced or "").rstrip(". ") + _view_hint
                    print(f"[ImgEditor] POV hint añadido:{_view_hint}", flush=True)
        except Exception:
            pass
        return prompt_enhanced

    def _change_enforce_clause(self) -> str:
        """Enforcement clause: the requested change must be visible.

        Generic, without vocabulary of the user: the requested change must
        not be resolved in favour of the previous state of the photo. The
        global route and the explicit-selection route share this sentence,
        so a measured instruction is enforced the same way in both.
        """
        return (
            " The requested change must be clearly visible in the result; "
            "do not preserve the previous state of what was asked to change. "
            "Leave every other person in the photo exactly as they are."
        )

    def _partial_change_enforce_clause(self) -> str:
        """Enforcement for a partial removal: the change must read, the rest stays."""
        return (
            " The requested change must be clearly visible in the result: "
            "the garment is mostly removed, but the remaining fabric must "
            "look natural and coherent. Leave every other person in the photo "
            "exactly as they are."
        )

    def _body_negative_prompt(self, body_direction: str,
                              partial_removal: bool = False) -> str:
        """Negative for a measured body direction (semantic, no user words).

        uncover (quitar) negates the garments that cover; cover/change
        (dress, change outfit...) get a neutral negative that does not fight
        the request.
        """
        if partial_removal and str(body_direction).lower() == "uncover":
            return (
                "fully naked, completely bare torso, no clothing at all, "
                "nude body"
            )
        if str(body_direction).lower() == "uncover":
            return (
                "fully clothed, dress, one-piece swimsuit, covered torso, "
                "leftover garment, censored, covered skin"
            )
        return (
            "blurry, low quality, distorted, leftover garment, "
            "incomplete clothing change, mismatched outfit"
        )

    def _kontext_body_regime(self, body_transform: bool, body_direction: str,
                             denoise: float) -> Dict:
        """Engine regime for a measured body change on Kontext.

        Measured with clean tokens, the anchored edit copies the photo
        (Q4+offset=copia, Q4+uxo=solo color): the anchor wins over the
        instruction even with a capable model. A body change therefore runs
        img2img puro, without the reference latent. Cover/change keep the
        anchored recipe, which is the measured one for them.
        """
        if not body_transform or str(body_direction).lower() != "uncover":
            return {}
        return {"kontext_img2img_denoise": float(denoise)}

    @staticmethod
    def _body_scope_policy() -> Dict:
        """Read the existing scope limits; invalid configuration cannot widen an edit."""
        from roop.img_editor.element_selection import load_settings

        policy = load_settings()["instruction_scope"]
        keys = ("full_exposure_min_score", "full_exposure_local_ratio",
                "body_state_min_intensity")
        if any(isinstance(policy[key], bool) or not isinstance(policy[key], (int, float))
               for key in keys):
            raise ValueError("instruction_scope requiere valores numéricos")
        values = {key: float(policy[key]) for key in keys}
        if (not all(np.isfinite(value) for value in values.values())
                or not 0 < values["full_exposure_min_score"] <= 1
                or values["full_exposure_local_ratio"] < 1
                or not 0 < values["body_state_min_intensity"] <= 1):
            raise ValueError("instruction_scope contiene límites inválidos")
        return values

    def _full_body_exposure_clauses(self, text: str) -> list:
        """Keep only clauses supported by a finite semantic measurement.

        Clause count is never evidence of scope. The same measured clauses
        serve the region decision and the state suffix, so an unrelated first
        subject cannot acquire another clause's requested state.
        """
        try:
            policy = self._body_scope_policy()
            scorer = self._get_semantic_analyzer(full_ai=False)
            measured = []
            for clause in self._instruction_clauses(text):
                scores = scorer.score_concepts(self._requested_change_scope(clause) or clause)
                full = float(scores.get("body_exposure_full", 0.0))
                local = float(scores.get("body_exposure_local", 0.0))
                if not np.isfinite(full) or not np.isfinite(local):
                    raise ValueError("medición de alcance no finita")
                if (full >= policy["full_exposure_min_score"]
                        and full >= local * policy["full_exposure_local_ratio"]):
                    measured.append((clause, full))
            return measured
        except Exception as error:
            print(f"[ImgEditor] Alcance corporal no confirmado: {error}", flush=True)
            return []

    def measured_full_body_exposure(self, text: str) -> bool:
        """A compound instruction only has full scope if a clause measures it,
        or several uncover clauses together ask for full-body exposure."""
        if self._full_body_exposure_clauses(text):
            return True
        return self._multi_clause_uncover_is_full_body(text)

    def is_true_full_body_exposure(self, text: str) -> bool:
        """True when the instruction directly asks for full-body exposure
        (e.g., 'naked', 'sin ropa', 'desnuda') via vocabulary match,
        not via multi-clause heuristic."""
        return bool(self._full_body_exposure_clauses(text))

    def measured_uncover_is_whole_person(self, instruction: str,
                                         person_pixels: int,
                                         garment_pixels: int) -> bool:
        """Whether an uncover must be written on the person, not a garment bit.

        ``measured_full_body_exposure`` reads the vocabulary: «naked» is the
        whole body, «topless» a part. A request the vocabulary does not cover
        («sin pantalón, sin blusa» scores 0 on both) is decided by the photo:
        a garment zone covering less than half the measured person cannot
        remove the clothing (medido 2026-10-23: 21568 px de ropa, el chaleco
        se volvió camiseta y el pantalón quedó). Also the reason this is
        limited to the body/uncover regime: «quitar la chaqueta» no entra
        ahí (structural_remove), así que su zona de prenda sigue local.
        """
        if self.measured_full_body_exposure(instruction):
            return True
        if not self._has_unmeasured_clause(instruction):
            # A coordinated body request can name two measured local states.
            # The clothing mask may cover just one of them, so the model needs
            # the selected person's full support to apply both instructions.
            clauses = [part.strip() for part in re.split(
                r"\s*(?:[,;]|\b(?:and|y)\b)\s*", instruction or "", flags=re.I,
            ) if part.strip()]
            try:
                scorer = self._get_semantic_analyzer(full_ai=False)
                minimum = self._body_scope_policy()["full_exposure_min_score"]
                body_scopes = []
                for clause in clauses:
                    scope = self._requested_change_scope(clause) or clause
                    scores = scorer.score_concepts(scope)
                    body_scopes.append((
                        max(float(scores.get("body_exposure_local", 0.0)),
                            float(scores.get("body_exposure_full", 0.0))) >= minimum,
                        str(scorer.get_body_direction(scope)).lower(),
                    ))
                coordinated = (
                    sum(is_body for is_body, _ in body_scopes) >= 2
                    and any(direction == "uncover" for _, direction in body_scopes)
                )
            except Exception:
                coordinated = False
            if not coordinated:
                return False
        return 0 < int(garment_pixels) < 0.5 * max(1, int(person_pixels))

    def _has_unmeasured_clause(self, text: str) -> bool:
        """True when one clause asks for a removal the analyzer cannot name.

        v5.1127 already treats zero signal as signal: the concept analyzer is
        a token↔concept overlapper, so an empty score means the request is
        outside its vocabulary, not that the request is weak. «without
        pants» measures direction «uncover» with every concept at zero, while
        «barefoot» measures local exposure; the sentence as a whole is a body
        uncover, so the change goes beyond the fragment the analyzer could
        measure.

        v5.1248 — the clause is split exactly as the rest of the editor
        splits an instruction (commas OR «and»/«y»). The user's live phrasing
        («debe ir descalza y sin pantalones», log 12:06 y 12:13) is a
        conjunction without a comma, so the comma-only split never saw
        «without pants» and the zone stayed on the garment fragment (21 568
        px, the trousers outside).

        A clause only counts when it reads as a REMOVAL with nothing
        measured: a subject fragment («the woman», «her») measures direction
        «change», so naming two people does not widen a local request, and
        «remove the lamp» is structural_remove, already measured by other
        means.
        """
        # Measure coordinated removal predicates independently even when the
        # dispatch parser keeps them as one instruction for the same subject.
        # This widens the editable support without promoting the request to
        # complete nudity (controlled separately by instruction_scope).
        clauses = [c.strip() for c in re.split(
            r"\s*(?:[,;]|\b(?:and|y)\b)\s*", text or "", flags=re.I,
        ) if c.strip()]
        if len(clauses) < 2:
            return False
        try:
            scorer = self._get_semantic_analyzer(full_ai=False)
        except Exception:
            return False
        for clause in clauses:
            try:
                facts = self._prompt_authority_facts(clause, clause)
            except Exception:
                continue
            if (
                facts.get("body") or facts.get("pose") or facts.get("scenario")
                or facts.get("local_region") or facts.get("local_appearance")
                or facts.get("structural_remove") or facts.get("authority")
            ):
                continue
            scope = self._requested_change_scope(clause) or clause
            try:
                direction = str(scorer.get_body_direction(scope)).lower()
            except Exception:
                continue
            if direction == "uncover":
                return True
        return False

    @staticmethod
    def _load_instruction_scope() -> Dict:
        """Read instruction_scope limits from config (no hardcode defaults)."""
        from roop.img_editor.element_selection import load_settings
        return load_settings().get("instruction_scope", {})

    def _clothing_zone_min_ratio(self) -> float:
        """Minimum fraction of the measured person that clothing must cover
        for the generation zone to be the clothing instead of the whole body.

        Read from config; falls back to 0.5 (same threshold used by
        ``measured_uncover_is_whole_person``).
        """
        try:
            scope = self._load_instruction_scope()
            value = float(scope.get("clothing_zone_min_ratio", 0.5))
            if 0.0 < value <= 1.0:
                return value
        except Exception:
            pass
        return 0.5

    def _multi_clause_uncover_is_full_body(self, text: str) -> bool:
        """True when several uncover clauses together ask full-body exposure.

        A single clause like «without pants» scores 0 on body_exposure_full,
        so _full_body_exposure_clauses returns [] and no end-state sentence is
        written. But two or more uncover clauses («without shoes», «without
        trousers») are a compound request to undress: the model needs the
        strong state sentence to obey. Guarded by config so a single local
        request is never promoted to full exposure.
        """
        try:
            policy = self._body_scope_policy()
            scope_cfg = self._load_instruction_scope()
            if not scope_cfg.get("multi_clause_uncover_enabled", False):
                return False
            min_clauses = int(scope_cfg.get("multi_clause_uncover_min_clauses", 2))
            if min_clauses < 2:
                return False
        except Exception:
            return False
        clauses = self._split_compound_instruction(text or "")
        if len(clauses) < 2:
            clauses = [c.strip() for c in re.split(r"\s*[,;]\s*", text or "") if c.strip()]
        if len(clauses) < min_clauses:
            return False
        try:
            scorer = self._get_semantic_analyzer(full_ai=False)
        except Exception:
            return False
        relevant_count = 0
        uncover_count = 0
        for clause in clauses:
            try:
                facts = self._prompt_authority_facts(clause, clause)
            except Exception:
                continue
            if (
                facts.get("pose") or facts.get("scenario")
                or facts.get("local_region") or facts.get("local_appearance")
                or facts.get("structural_remove")
            ):
                continue
            scope = self._requested_change_scope(clause) or clause
            try:
                scores = scorer.score_concepts(scope)
                cover_score = float(scores.get("attribute_cover", 0.0))
                direction = str(scorer.get_body_direction(scope)).lower()
                intensity = float(scorer.get_body_transform_intensity(scope))
            except Exception:
                return False
            if not np.isfinite(cover_score):
                return False
            # A clause can measure as "uncover" because it names a minimal
            # garment, while also explicitly retaining coverage (e.g. "only
            # in a thong"). Do not infer total exposure from that mixture.
            if cover_score > 0.03:
                return False
            # v5.1256 (2026-10-30, log 12:19): la cláusula que solo DESCRIBE
            # al sujeto (scope igual a la cláusula entera, dirección medida
            # «change») no es un segundo «quitar»: «the woman with red shoes,
            # she must go without shoes» contaba 2 cláusulas y se promovía a
            # exposición completa, con el sufijo «fully nude» y la zona local
            # del objetivo inalcanzable. Medido en
            # diagnostics/measure_clause_facts_20261030.py: el guard solo
            # excluye dirección «change», así que «sin pantalones» (scope igual
            # a la cláusula pero dirección «uncover») sigue contando, y
            # «debe ir descalza» además separa el predicado (scope
            # «ir descalza»).
            if scope.strip() == clause.strip() and direction == "change":
                continue
            relevant_count += 1
            if (
                direction == "uncover"
                and np.isfinite(intensity)
                and intensity >= policy["body_state_min_intensity"]
            ):
                uncover_count += 1
        return relevant_count >= min_clauses and uncover_count >= 1

    def _first_uncover_subject(self, text: str) -> str:
        """Visual subject of the first uncover clause, if any.

        Used to name the person in the end-state sentence of a multi-clause
        uncover request. Never borrows the first subject of a compound
        instruction about something else (v5.1216 sofa/woman lesson).
        """
        clauses = self._split_compound_instruction(text or "")
        if len(clauses) < 2:
            clauses = [c.strip() for c in re.split(r"\s*[,;]\s*", text or "") if c.strip()]
        try:
            scorer = self._get_semantic_analyzer(full_ai=False)
            minimum_intensity = self._body_scope_policy()["body_state_min_intensity"]
        except Exception:
            return ""
        for clause in clauses:
            try:
                facts = self._prompt_authority_facts(clause, clause)
            except Exception:
                continue
            if (
                facts.get("pose") or facts.get("scenario")
                or facts.get("local_region") or facts.get("local_appearance")
                or facts.get("structural_remove")
            ):
                continue
            scope = self._requested_change_scope(clause) or clause
            try:
                direction = str(scorer.get_body_direction(scope)).lower()
                intensity = float(scorer.get_body_transform_intensity(scope))
            except Exception:
                continue
            if (
                direction == "uncover"
                and np.isfinite(intensity)
                and intensity >= minimum_intensity
            ):
                subject = self._visual_subject_description(clause) or ""
                if subject:
                    return subject.strip(" ,.;")
        return ""

    def measured_body_regime(self, raw_prompt: str, translated_prompt: str,
                              *, engine: str = "kontext") -> Dict:
        """Measured regime for one instruction, shared by both edit routes.

        The explicit-selection route used to ignore the instruction and
        always run the same engine recipe, so a request to remove the
        clothing was answered with a copy of the photo. Both routes now
        read ONE measurement: the concept analyzer decides the direction
        and the intensity, and the measured direction chooses the engine
        regime, the negative and the end-state sentence. No user word list
        is involved.
        """
        facts = self._prompt_authority_facts(raw_prompt, translated_prompt)
        direction = str(facts.get("body_direction", "change")).lower()
        body = bool(facts.get("body"))
        intensity = float(facts.get("body_intensity", 0.0))
        regime = {
            "body": body,
            "direction": direction,
            "intensity": intensity,
            "magnitude": 0.0,
            "state_suffix": "",
            "negative_prompt": "",
            "enforce_clause": "",
            "engine": {},
        }
        if not body:
            return regime
        scorer = self._get_semantic_analyzer(full_ai=False)
        try:
            magnitude = float(scorer.get_magnitude(translated_prompt))
        except Exception:
            magnitude = 0.5
        regime["magnitude"] = magnitude
        regime["state_suffix"] = self._body_state_clause(
            translated_prompt, direction, intensity)
        regime["negative_prompt"] = self._body_negative_prompt(direction)
        # The global route enforces a measured change with this sentence
        # (magnitude, uncover or a multi-region edit). The selected region is
        # edited with the same measured regime, so it is enforced the same way.
        if magnitude >= 0.70 or direction == "uncover":
            regime["enforce_clause"] = self._change_enforce_clause()
        regime["engine"]["reference_latents_method"] = (
            self._resolve_reference_latents_method(
                {"body_direction": direction, "structural_bias": "neutral"},
                background_focus=False,
                structural_inpaint=False,
                engine=engine,
                body_transform=True,
            )
        )
        if engine == "kontext":
            # v5.1228 — el motor lo decide la arquitectura de cada ruta. La
            # ruta global regenera el marco entero (img2img puro). La ruta de
            # selección no puede: su exterior es píxel a píxel. Medido sobre
            # la foto real, el img2img puro en un recorte genera OTRA escena
            # (registro 0,625 y desplazamiento 24 px) y el resultado no encaja
            # con la foto; con la zona medida como máscara, el muestreador
            # conserva la foto de alrededor y el modelo solo repinta lo medido.
            regime["engine"]["measured_zone_mask"] = True
            # El cliente acota el img2img puro a 0,80-0,90; acotarlo aquí deja
            # el régimen medido con el valor que se ejecuta de verdad.
            regime["engine"]["img2img_denoise"] = max(0.80, min(0.90, float(
                self.auto_detect_params(
                    {"magnitude": magnitude, "quality_only": False}, engine
                ).get("denoise", 1.0))))
        return regime

    def _has_cover_clause(self, text: str) -> bool:
        """True if any and/y-split part of the instruction measures cover.

        Shared by the global body-state suffix and the local target prompt
        so both obey the same measured mixed-direction decision (v5.1559:
        the local prompt added bare-skin wording even when another clause
        asked to cover, measured in the real log 2026-12-13 «sin zapatos y
        en ropa interior»). The analyzer already installed measures each
        part; no vocabulary list decides this.
        """
        try:
            scorer = self._get_semantic_analyzer(full_ai=False)
        except Exception:
            return False
        if scorer is None:
            return False
        parts = []
        for clause_text in self._instruction_clauses(text or ""):
            parts.extend(
                part.strip()
                for part in re.split(r"\s+(?:and|y)\s+", clause_text, flags=re.I)
                if part.strip()
            )
        for scope in parts:
            try:
                if (
                    str(scorer.get_body_direction(scope)) == "cover"
                    and float(scorer.get_body_transform_intensity(scope)) > 0
                ):
                    return True
            except Exception:
                continue
        return False

    def _body_state_clause(self, raw: str, body_direction: str,
                           body_intensity: float,
                           partial_removal: bool = False) -> str:
        """Measured final-state sentence for a body change.

        img2img models obey a state description ("is fully nude") better
        than an action ("must undress"): the Klein 4B with ReferenceLatent
        kept the same dress without it (log 11:27, 2 runs still dressed).

        The scope is measured per clause with the installed analyzer: only a
        clause whose full exposure dominates the local one gets the strong
        sentence. A compound names the subject of the strongest body clause,
        never the first subject of the text (v5.1216: "the sofa must be
        grey, the walls grey, the woman naked" wrote "The sofa is fully
        nude" — the sofa was never painted and the area came out damaged).

        Shared by the global route and the explicit-selection route so both
        obey the same measured decision.
        """
        try:
            minimum_intensity = self._body_scope_policy()["body_state_min_intensity"]
            intensity = float(body_intensity)
            if not np.isfinite(intensity):
                raise ValueError("intensidad de alcance no finita")
        except Exception as error:
            print(f"[ImgEditor] Estado corporal no confirmado: {error}", flush=True)
            return ""
        if body_direction == "uncover" and intensity >= minimum_intensity:
            if partial_removal:
                if self._has_cover_clause(raw):
                    print(
                        "[ImgEditor] Sufijo parcial omitido: otra "
                        "cláusula mide cover (direcciones mezcladas); "
                        "manda el texto del usuario",
                        flush=True,
                    )
                    return ""
                print(
                    "[ImgEditor] Sufijo de estado parcial: la prenda se "
                    "quita casi toda dejando tela visible",
                    flush=True,
                )
                return (
                    " The garment is mostly removed, but a visible portion "
                    "of the fabric remains. The remaining fabric must look "
                    "natural and coherent with the scene and the rest of the person."
                )
            # v5.1530 — direcciones mezcladas: «sin blusa y con sujetador»
            # mide uncover por la cláusula fuerte, pero otra cláusula
            # pide cubrirse. El sufijo «ninguna prenda puede quedar»
            # contradice la petición (log 2026-12-10 21:03, prompt
            # enviado con la contradicción literal). Medido por
            # cláusula con el mismo analizador: si alguna mide cover
            # sobre el mínimo, no se añade sufijo y manda el texto.
            # «and»/«y» reparten la petición en subcláusulas que el divisor
            # principal no separa («go without a blouse and wear a bra» es
            # una sola cláusula para él, pero la segunda mitad mide cover
            # por sí sola). La forma elíptica («y con sujetador») no mide
            # nada en el analizador: ahí el sufijo sigue saliendo (límite
            # de medición conocido, sin inventar vocabulario).
            if self._has_cover_clause(raw):
                print(
                    "[ImgEditor] Sufijo de desnudez omitido: otra "
                    "cláusula mide cover (direcciones mezcladas); "
                    "manda el texto del usuario",
                    flush=True,
                )
                return ""
            measured_clauses = self._full_body_exposure_clauses(raw)
            if measured_clauses:
                _suffix_clause = max(measured_clauses, key=lambda item: item[1])[0]
                _subject = (
                    self._visual_subject_description(_suffix_clause) or ""
                ).strip(" ,.;")
                if _subject:
                    # Name the person: "The person" with two people in
                    # the frame is read as any of them.
                    return (
                        f" {_subject[0].upper()}{_subject[1:]} is fully nude, "
                        "bare skin, no clothing at all."
                    )
                # No subject in the measured clause: do not borrow an unrelated
                # subject from the rest of a compound instruction.
                return ""
            if self._multi_clause_uncover_is_full_body(raw):
                # Multi-clause uncover (e.g. «without shoes, without pants»):
                # write the strong end-state sentence so the model obeys.
                _subject = self._first_uncover_subject(raw) or "The person"
                return (
                    f" {_subject[0].upper()}{_subject[1:]} is fully nude, "
                    "bare skin, no clothing at all."
                )
                        # Local uncover/removal: describir estado final sin asumir "piel".
            # El usuario puede pedir cualquier cambio; el prompt debe exigir que
            # el objetivo desaparezca y la zona quede coherente, sin imponer piel.
            print(
                "[ImgEditor] Sufijo de estado local: el objetivo debe desaparecer y la zona quedar coherente",
                flush=True,
            )
            return (
                " The requested change must be fully applied in that measured area. "
                "The removed or changed target must not remain visible. "
                "Reconstruct the area naturally and consistently with the request and surrounding context."
            )
        print("[ImgEditor] Sufijo de estado omitido...", flush=True)
        return ""
        if body_direction == "cover" and intensity >= minimum_intensity:
            # v5.1284 — el sufijo no puede inventar la prenda. Medido el
            # 2026-11-03: «el hombre debe vestir con un tanga» mide cover con
            # intensidad 0,306 (justo por encima del umbral) y la frase
            # anterior le añadía «warm clothing» al pedido de un tanga, justo
            # lo contrario de lo pedido. El estado final se escribe con lo que
            # el usuario pidió, sin nombrar prendas que no están en el texto.
            return (" The person is dressed in the requested clothing, "
                    "covering the body.")
        print(f"[ImgEditor] Sufijo de estado omitido (dirección={body_direction}, intensity={float(body_intensity):.2f} — sin estado medido que describir; el texto del usuario manda)", flush=True)
        return ""
    def _measured_body_state_facts(self, raw_prompt: str, translated_prompt: str,
                                   fallback_direction: str,
                                   fallback_intensity: float):
        """Body direction and intensity measured PER CLAUSE.

        The whole sentence dilutes one clause: «la mujer esta desnuda, sin
        zapatos» measures 0.20 flat and 0.745 per clause. With the flat
        value the final-state sentence is not written (its threshold is
        0.30) and the model answers with swimwear instead of the measured
        state (measured in the global route: skin 0.2101 against 0.5299 in
        the selection route, which measures per clause).

        The enroute keeps its own measured guards: this only decides the
        end-state sentence and the engine of a measured body change.
        """
        try:
            facts = self._prompt_authority_facts(raw_prompt, translated_prompt)
        except Exception:
            facts = {}
        if not facts.get("body"):
            return fallback_direction, fallback_intensity
        return (
            str(facts.get("body_direction", fallback_direction)),
            max(float(fallback_intensity),
                float(facts.get("body_intensity", 0.0))),
        )

    def _compose_generation_prompt(
        self,
        user_prompt: str,
        img_context: str = "",
        engine: str = "",
        magnitude: float = 0.5,
        quality_only: bool = False,
        has_quality_request: bool = False,
        enhance_tier: str = "hd",
        high_structural: bool = False,
        structural_bias: str = "neutral",
        body_transform: bool = False,
        multi_region_edit: bool = False,
        mask_target: str = "subject",
        quality_hybrid: bool = False,
        detected_age: int = None,
        shot_type: str = "unknown",
        body_direction: str = "change",
        body_intensity: float = 0.0,
        angle_change: bool = False,
        pose_change: bool = False,
        body_reframe: bool = False,
        global_edit: bool = False,
        partial_removal: bool = False,
    ) -> str:
        user_prompt = (user_prompt or "").strip()
        img_context = (img_context or "").strip()

        is_longcat = engine in ("longcat", "longcat_full", "imagine", "kontext", "qwen_edit") or "longcat" in engine.lower()
        # Alias legacy: longcat/imagine/longcat_full → Kontext (motor del Editor).
        is_hart = engine == "hart"
        mask_target = (mask_target or "subject").lower()
        if is_longcat:
            raw = (user_prompt or img_context or "").strip()
            if quality_only:
                tier = (enhance_tier or "hd").lower()
                base = (
                    f"Quality enhance tier={tier} (classical pipeline — no generative edit)"
                )
                print(f"[ImgEditor] Modo mejora tier={tier}: sin prompt generativo (preserva foto)")
                return base
            if body_transform:
                # Para body_transform, umbral bajo para que cambios fuertes se apliquen aún con mag < 0.80.
                # mag=0.78 → usa el template "strongest" en lugar de "medium".
                # v5.1093 — preferencia usuario: la cara PUEDE cambiar, lo que importa
                # es que se cumpla el prompt. Sin "same face/person/age" que ate al modelo.
                # v5.1119 — RÉGIMEN BYPASS (mag>=0.75 + longcat-family): sin ancla de
                # latentes, el TEXTO es la única autoridad. El wrapper antiguo
                # ("Keep the same background and composition... clothing change",
                # v5.1096 para kontext EDIT anclado) prohíbe LITERALMENTE el cambio
                # de postura/composición pedido (log 07:53: pose+acción → "keep
                # composition" ganó → sin cambio). Además "clothing change" es
                # falso para pedidos de pose/acción. En bypass: preservar personas/
                # identidad/ubicación, NUNCA la composición (el contenido destino
                # no existe en la fuente). En régimen anclado (mag<0.75) el wrapper
                # antiguo se queda (ahí la composición SÍ se mantiene).
                _bypass_compose = magnitude >= 0.75 and is_longcat
                if _bypass_compose:
                    # v5.1122 — el framing SOLO puede cambiar si el analyzer detectó
                    # señal estructural de vista/postura (flag, no vocabulario).
                    # Log 08:41 ('EL CHICO ES CALVO'): el wrapper antiguo permitía
                    # framing libre en TODO bypass → el modelo reencuadró/zoom una
                    # petición que no lo pedía. Sin ancla de latentes el texto es
                    # la única autoridad: si el pedido no exige pose, se ancla.
                    # 2026-10-08: la cara puede cambiar. El cuarto, los objetos
                    # y la luz se quedan. Sin pose, también el encuadre.
                    if body_reframe:
                        from roop.img_editor.element_selection import load_settings
                        base = load_settings()["edit"]["body_frame_policy"]["prompt_template"].format(instruction=raw)
                    elif angle_change or pose_change:
                        base = f"Instruction: {raw}. Keep the same room, objects and lighting. The pose, framing and appearance may change as required by the instruction. The face of the edited person may change. Apply the requested change as completely, strongly and obviously as possible."
                    else:
                        base = f"Instruction: {raw}. Keep the same room, objects, lighting and the exact same framing, composition and camera. The face of the edited person may change. Apply the requested change as completely, strongly and obviously as possible."
                else:
                    base = f"Instruction: {raw}. Keep the same background and composition. Apply the requested change as completely, strongly and obviously as possible."
                # v5.1096 — sufijo de ESTADO final por dirección: los modelos img2img
                # obedecen mejor descripciones de estado ("está desnuda") que acciones
                # ("debe desnudarse"). El Klein 4B con ReferenceLatent conserva tanto
                # que sin esto regenera el mismo vestido (log 11:27, 2 runs vestida).
                # Una señal corporal fuerte también puede describir una región
                # local (p. ej. pies). Solo reforzar la desnudez total cuando el
                # concepto de exposición completa domina al local en una cláusula.
                # v5.1227 — el mismo texto medido lo reutiliza ahora la ruta de
                # selección regional: antes esa ruta usaba un régimen fijo y por
                # eso un cambio corporal fuerte no se ejecutaba.
                base += self._body_state_clause(
                    raw, body_direction, body_intensity,
                    partial_removal=partial_removal,
                )
            # v5.1131 — CADENA DE WRAPPERS: el body-branch de arriba es la AUTORIDAD
            # para body_transform (incluye el sufijo por dirección uncover/cover).
            # Antes esta cadena corría SIEMPRE después y SOBREESCRIBÍA el wrapper
            # body (el sufijo nude/dressed se perdía desde v5.1122b), y además
            # tenía una asignación duplicada que dejaba el fix v5.1126 de mid-tier
            # en CÓDIGO MUERTO (el "identity unchanged" viejo ganaba contra el
            # "strong likeness" desbloqueado en el rango 0.62-0.80).
            _free_framing = angle_change or pose_change
            if body_transform:
                pass  # wrapper body ya asignado arriba (autoridad, con sufijo por dirección)
            elif _free_framing:
                # v5.1571 — la postura/vista medida gana a la magnitud: antes
                # «magnitude < 0.62» atrapaba el pedido en el wrapper de
                # preservación («keep composition unchanged») y pose/body no
                # se ejecutaban en qwen_edit (medido 14/12, A/B con wrapper
                # libre: body resuelto y sin envejecer).
                # La vista o la postura pedida no existen en la foto. La escena sí.
                # v5.1575 — el color de la escena sí existe y se queda: medido
                # 15/12, la regeneración global devolvió paredes y alfombra un
                # 10 % menos saturadas (sat 0,82) y más frías. El modelo
                # re-tiñe las superficies grandes al recomponer; nombrarlas es
                # lo único que el texto puede hacer antes de la medida.
                base = f"Instruction: Edit this exact photo: {raw}. Keep the same room, objects and lighting. Keep the colours of the room, walls and floor exactly as they are. The pose, framing and appearance may change as required by the instruction. The face of the edited person may change. Apply the requested change as completely, strongly and obviously as possible."
            elif magnitude < 0.62:
                base = f"Instruction: Edit this exact photo: {raw}. Keep the face, identity, composition, background and style unchanged. Only apply the requested adjustment."
            elif magnitude < 0.75:
                # v5.1131: eliminado el duplicado muerto — gana el wrapper
                # desbloqueado de v5.1126 (la apariencia puede cambiar, la
                # composición se preserva; el lock de identidad peleaba contra
                # cambios de pelo/gafas/atributos en el rango anclado).
                base = f"Instruction: Edit this exact photo: {raw}. Keep the same people present with a strong likeness to them, and preserve the overall composition. The appearance may change as required by the instruction. Apply the change as completely as possible."
            else:
                # A local edit may address any visible element. Reuse the
                # measured-region template without inventing a person/face.
                # v5.1574 — el wrapper de región solo es cierto cuando hay una
                # zona medida. En una edición GLOBAL sin máscara (señal cero,
                # cuerpo, postura…) el modelo regenera la foto entera y el
                # texto le decía «this exact image region» / «selected element»:
                # no existe tal región ni tal selección (log real 15/12 08:10,
                # «LA MUJER ESTA A CUATRO PATAS» con mag 0,90 global). El
                # wrapper global conserva la misma preservación y cambia solo
                # la geometría que nombra.
                if global_edit:
                    # v5.1575 — misma razón que en el wrapper libre: la foto se
                    # regenera entera y las superficies grandes se re-tiñen.
                    base = (
                        f"Instruction: Edit this exact photo: {raw}. Keep the "
                        "same room, objects, lighting and composition. Keep the "
                        "colours of the room, walls and floor exactly as they "
                        "are. Apply "
                        "the requested change to the subject as completely, "
                        "strongly and obviously as possible."
                    )
                else:
                    from roop.img_editor.element_selection import load_settings
                    base = load_settings()["edit"]["prompt_template"].format(instruction=raw)
            # Bypass sin ancla: el cambio pedido manda sobre el estado anterior.
            # Genérico, sin vocabulario (vale para pelo, ropa, pose, fondo...).
            # Sin esto, "strong likeness" hace que el modelo conserve justo el
            # atributo a cambiar (log 19:15: calvo no ejecutado, pelo conservado
            # por likeness con prompt corto "THE BOY IS BALD").
            # El uncover corporal siempre va en bypass (manager, sin umbral de
            # mag) → el enforcement aplica aunque mag<0.75 (log 20:46: mag=0.65
            # con wrapper anclado débil). La cláusula de "los demás intactos"
            # desambigua en fotos multi-cara (log 20:46: calva al otro personaje
            # con 2 caras y referente singular); con 1 cara es no-op.
            # 0.70 ya es una instrucción fuerte según el analizador visual. Dejar
            # la barrera en 0.75 dejaba fuera precisamente cambios de apariencia
            # inequívocos (p. ej. pelo) con mag=0.70: el wrapper de parecido
            # terminaba preservando el estado que se pidió cambiar.
            _bypass_enforce = (
                magnitude >= 0.70
                or (body_transform and body_direction == "uncover")
                or multi_region_edit
                or _free_framing
            )
            if _bypass_enforce and is_longcat and not quality_only:
                base += (
                    self._partial_change_enforce_clause()
                    if partial_removal
                    else self._change_enforce_clause()
                )
            # Receta «calvo» medida (log real 21:51, edit_1792180391): ver
            # _bald_recipe_tail — pelo fuera, diadema conservada y cuero
            # cabelludo gris = «gorrito».
            if is_longcat and engine != "kontext":
                base += self._bald_recipe_tail(raw)
            print(f"[ImgEditor] Kontext Prompt: {base}")
            age_hint = ""
            # Solo si claramente madura (InsightFace se equivoca ±10) y NUNCA en
            # body_transform (el hint de arrugas + edición corporal = envejecido).
            # v5.1571 — tampoco fuera del régimen anclado de preservación
            # (< 0.62): en los wrappers libre/similarity el hint envejecía la
            # cara en cambios globales (medido 14/12: «around 63 years old»
            # sobre una persona joven, con la estimación además errónea).
            if (detected_age is not None and detected_age >= 55 and not body_transform
                    and magnitude < 0.62 and not _free_framing):
                age_hint = (
                    " The person appears to be around "
                    + str(detected_age)
                    + " years old. Preserve all natural age characteristics: "
                    "wrinkles, fine lines, skin texture, age spots, and mature appearance. "
                    "Do not smooth or remove any aging features."
                )
                print(f"[ImgEditor] Auto age-preservation (age={detected_age})")
            composition_hint = ""
            # v5.1119 — en bypass (mag>=0.75 + longcat) el framing puede cambiar
            # (poses/ángulos pedidos): el hint de composición prohíbe literalmente
            # el cambio (log 07:22: 'Maintain the same full-body framing' + pose →
            # sin cambio). El hint solo aplica en régimen anclado.
            if not body_transform and not (magnitude >= 0.75 and is_longcat):
                if shot_type == "closeup":
                    composition_hint = " This is a close-up photo. Maintain the same tight framing and composition."
                elif shot_type == "portrait":
                    composition_hint = " This is a portrait photo. Maintain the same framing and head/shoulders composition."
                elif shot_type == "fullbody":
                    composition_hint = " This is a full-body photo. Maintain the same full-body framing."
            return base + age_hint + composition_hint
        elif is_hart:
            # HART autoregressive - prompt as provided (user or context)
            base = user_prompt if user_prompt else img_context
            print(f"[ImgEditor] HART Autoregressive Prompt: {base}")
            return base
        elif img_context:
            base = f"{img_context}. {user_prompt}"
        else:
            base = user_prompt

        if base and not base.lower().startswith(("photo", "a photo", "a picture")):
            # Eliminado prefijo hardcoded 'Photo of' para mayor fidelidad al prompt del LLM
            pass

        return base

    def _compose_local_target_prompt(
        self, instruction: str, target: str, lower_body: bool = False,
        body_transform: bool = True, partial_removal: bool = False,
    ) -> str:
        """Measured text for a LOCAL removal, written in its own crop.

        v5.1255 — the crop of a local removal teaches the zone only, so the
        sentence cannot name the subject: «the woman» inside a crop that
        showed the feet made the engine invent a whole person in the frame
        (log 2026-10-29 23:41). The text describes the RESULT measured in
        that zone instead — the object leaves, and the state of the measured
        area once it has left.

        ``target`` is the object ``_requested_removal_target`` extracted by
        grammar and ``lower_body`` is the measured position of that zone
        inside the person, so no list of garments decides this wording
        (AGENTS.md: no hand-written vocabulary routes an edit).
        """
        object_name = (target or "").strip()
        instruction = (instruction or "").strip()
        if not object_name:
            # Without a named object there is nothing local to describe: the
            # caller keeps the global wording rather than an empty prompt.
            return self._compose_generation_prompt(
                instruction, engine="kontext", magnitude=0.75,
                body_transform=True, body_direction="uncover",
                body_intensity=0.0,
            )
        if partial_removal:
            from roop.img_editor import partial_removal

            policy = partial_removal.load_policy()
            parts = [
                policy["prompt_template"].format(
                    object=object_name,
                    leave_fraction=f"{policy['leave_fraction']:.0%}",
                )
            ]
            parts.append(
                "Naturally reconstruct the remaining fabric and the rest of "
                "the person so the area looks continuous and coherent."
            )
            parts.append(self._partial_change_enforce_clause().strip())
            text = " ".join(parts)
            print(f"[ImgEditor] Prompt local parcial del objetivo: {text}", flush=True)
            return text
        # v5.1285 — el objetivo se nombra UNA vez y después manda el estado
        # final de la zona medida. Medido en la foto real (log 2026-11-03
        # 13:47, «sin medias y sin zapatos»): la frase repetía el objeto tres
        # veces («Remove the stockings and shoes…», «No part of the stockings
        # and shoes…») y en el recorte a denoise 1.00 —sin ancla— el motor
        # volvió a pintar lo que nombraba: el resultado conservó las medias de
        # rejilla (edit_1793710149.png).
        # v5.1559 — direcciones mezcladas: el prompt global ya omite el
        # sufijo de desnudez si otra cláusula mide cover, pero este prompt
        # local añadía «bare skin with nothing covering it» siempre. Log
        # real 2026-12-13 («sin zapatos y en ropa interior»): el prompt
        # local ordenó piel descubierta mientras la petición pedía ropa
        # interior. Misma medición compartida; si hay cover, la zona se
        # reconstruye sin ese estado (rama de reconstrucción neutra).
        mixed_cover = bool(body_transform and self._has_cover_clause(instruction))
        if mixed_cover:
            print(
                "[ImgEditor] Prompt local sin estado de piel descubierta: "
                "otra cláusula mide cover (direcciones mezcladas)",
                flush=True,
            )
        effective_body_transform = bool(body_transform and not mixed_cover)
        parts = [f"Remove the {object_name} completely; nothing of it may remain."]
        if effective_body_transform:
            parts.append(
                "Naturally reconstruct the area it occupied to match the requested "
                "end state. The removed target must not remain visible, not even as "
                "a translucent, faded or darkened remnant."
            )
        else:
            from roop.img_editor.element_selection import load_settings

            parts.append(load_settings()["edit"]["removal_reconstruction_prompt"])
        if lower_body and effective_body_transform:
            # Zona baja: describir el estado final pedido de forma genérica,
            # sin imponer "piel" (el cambio puede ser cualquiera).
            parts.append(
                "The lower area must clearly show the requested end state, "
                "consistent with the rest of the person and scene."
            )
        # This prompt replaces the generic wrapper, so keep its enforcement.
        parts.append(self._change_enforce_clause().strip())
        text = " ".join(parts)
        print(f"[ImgEditor] Prompt local del objetivo: {text}", flush=True)
        return text

    def _apply_skin_tone_match(self, original: Image.Image, generated: Image.Image, mask: Image.Image) -> Image.Image:
        """Ajusta el tono de la piel generada para que coincida con la original"""
        orig_arr = np.array(original.convert("RGB"))
        gen_arr = np.array(generated.convert("RGB"))
        mask_arr = np.array(mask.convert("L")) / 255.0

        if mask_arr.shape[:2] != gen_arr.shape[:2]:
            import cv2
            mask_arr = cv2.resize(mask_arr, (gen_arr.shape[1], gen_arr.shape[0]), interpolation=cv2.INTER_LINEAR)

        orig_arr_comp = orig_arr
        if orig_arr.shape[:2] != gen_arr.shape[:2]:
            import cv2
            orig_arr_comp = cv2.resize(orig_arr, (gen_arr.shape[1], gen_arr.shape[0]), interpolation=cv2.INTER_LINEAR)

        mask_center = mask_arr > 0.8
        if not np.any(mask_center):
            mask_center = mask_arr > 0.5

        if np.any(mask_center):
            avg_orig = orig_arr_comp[mask_center].mean(axis=0)
            avg_gen = gen_arr[mask_center].mean(axis=0)

            correction = avg_orig / (avg_gen + 1e-6)
            correction = np.clip(correction, 0.8, 1.2)

            for i in range(3):
                gen_arr[:,:,i] = np.clip(gen_arr[:,:,i] * correction[i], 0, 255)

            return Image.fromarray(gen_arr.astype(np.uint8))
        return generated

    def _realign_global_surfaces(
        self, original: Image.Image, generated: Image.Image, strength: float = 0.8,
    ):
        """Devuelve el color de las superficies que NO cambiaron (v5.1575).

        Medido el 15/12 sobre `edit_1797318710.png` («LA MUJER ESTA A CUATRO
        PATAS», Qwen global): el vigilante de color imprimió «Color OK vs
        original (sat ratio 0.82, color equilibrado)» porque su umbral es 35 %.
        Aunque se bajara el umbral tampoco dispararía: exige que el desvío sea
        uniforme por baldosas y un cambio de postura mueve el cuerpo de baldosa
        (dispersión medida 0,53-1,20), así que toda regeneración global se
        queda sin corrección. Sobre el 37,6 % del cuadro que quedó intacto la
        entrega había perdido 10 % de saturación, 2,4 de L y ganado 1,0 de b
        (paredes y alfombra hacia gris-verde).

        Este realineado mide SOLO esa superficie intacta —diferencia por píxel
        menor que 10, erosionada 5×5 para no rozar bordes— y aplica un ajuste
        difuminado de L, b y saturación con límites estrechos (±6 L, ±4 b,
        saturación dentro de 0,80-1,25). La zona cambiada queda fuera por
        construcción: el sujeto editado no se toca. En la foto medida devuelve
        las superficies intactas a la saturación del original (38,2 → 42,6
        frente a 42,1) y elimina el tinte frío (b +1,01 → +0,02) sin costura
        visible. Se omite si hay poca superficie intacta, si el resultado ya es
        casi monocromo (un blanco y negro pedido) o si el color ya es fiel.
        Solo se llama en ediciones globales SIN máscara.
        """
        try:
            import cv2

            src = np.asarray(original.convert("RGB"), dtype=np.float32)
            dst_img = generated.convert("RGB")
            if dst_img.size != original.size:
                return generated, "omitido: tamaños distintos"
            dst = np.asarray(dst_img, dtype=np.float32)
            diff = np.abs(src - dst).mean(axis=2)
            stable = cv2.erode(
                (diff < 10.0).astype(np.uint8), np.ones((5, 5), np.uint8),
            ).astype(bool)
            share = float(stable.mean())
            if share < 0.15:
                return generated, f"omitido: superficie intacta {share:.1%}"
            src_lab = cv2.cvtColor(src.astype(np.uint8), cv2.COLOR_RGB2LAB).astype(np.float32)
            dst_lab = cv2.cvtColor(dst.astype(np.uint8), cv2.COLOR_RGB2LAB).astype(np.float32)
            d_l = float(np.clip(
                np.median(dst_lab[:, :, 0][stable] - src_lab[:, :, 0][stable]), -6.0, 6.0,
            ))
            d_b = float(np.clip(
                np.median(dst_lab[:, :, 2][stable] - src_lab[:, :, 2][stable]), -4.0, 4.0,
            ))
            src_hsv = cv2.cvtColor(src.astype(np.uint8), cv2.COLOR_RGB2HSV).astype(np.float32)
            dst_hsv = cv2.cvtColor(dst.astype(np.uint8), cv2.COLOR_RGB2HSV).astype(np.float32)
            chroma = stable & (src_hsv[:, :, 1] >= 8.0)
            if int(chroma.sum()) < 500:
                return generated, "omitido: sin superficie con color"
            sat_ratio = float(dst_hsv[:, :, 1][chroma].mean()) / max(
                1.0, float(src_hsv[:, :, 1][chroma].mean()),
            )
            if not 0.80 <= sat_ratio <= 1.25:
                return generated, f"omitido: saturación {sat_ratio:.2f} fuera de rango"
            if float(dst_hsv[:, :, 1].mean()) < 12.0:
                return generated, "omitido: resultado casi monocromo"
            if abs(d_l) < 0.5 and abs(d_b) < 0.5 and abs(sat_ratio - 1.0) < 0.02:
                return generated, "omitido: color ya fiel"
            weight = np.clip(
                cv2.GaussianBlur(stable.astype(np.float32), (0, 0), 9), 0.0, 1.0,
            )
            lab = dst_lab.copy()
            lab[:, :, 0] -= d_l * strength * weight
            lab[:, :, 2] -= d_b * strength * weight
            rgb = cv2.cvtColor(
                np.clip(lab, 0, 255).astype(np.uint8), cv2.COLOR_LAB2RGB,
            )
            hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV).astype(np.float32)
            hsv[:, :, 1] = np.clip(
                hsv[:, :, 1] * (
                    1.0 + (1.0 / max(0.5, sat_ratio) - 1.0) * strength * weight
                ),
                0, 255,
            )
            out = Image.fromarray(cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2RGB))
            return out, (
                f"aplicado dL={d_l:+.2f} dB={d_b:+.2f} sat={sat_ratio:.3f} "
                f"superficie intacta={share:.1%}"
            )
        except Exception as exc:  # noqa: BLE001 - nunca debe romper una edición
            return generated, f"omitido: {exc}"

    def _feather_mask(self, mask: Image.Image, amount: int = 15) -> Image.Image:
        """Aplica un borde suave a la máscara"""
        from PIL import ImageFilter
        return mask.filter(ImageFilter.GaussianBlur(radius=amount))

    @staticmethod
    def _soften_generation_edge(
        mask: Image.Image, fraction: float = 0.08, max_px: int = 48,
    ) -> Image.Image:
        """Borde gradual en la máscara que recibe el modelo.

        El agujero binario (cabeza menos rectángulo de la cara) hace que el
        modelo pinte el cuero cabelludo hasta el borde y corte en seco contra
        la frente: esa costura sale en la foto final (log 00:08) aunque el
        pegado no escriba fuera. Un borde con valores intermedios deja que
        SetLatentNoiseMask mezcle el cambio con lo que queda fuera, así que
        la transición nace suave en la generación y el pegado puede seguir
        siendo exacto (sin atenuar mechones finos ni crear halo).
        Solo se usa en ediciones de apariencia; las de región/objeto siguen
        con la máscara binaria para no dejar el objeto a medio quitar.
        """
        if mask is None:
            return None
        arr = np.asarray(mask.convert("L"))
        if arr.size == 0:
            return mask
        amount = max(2, min(int(max_px), int(round(
            min(mask.size) * float(fraction)
        ))))
        soft = cv2.GaussianBlur(arr, (0, 0), max(1.0, amount / 2.0))
        print(
            f"[ImgEditor] Máscara de generación con borde suave ({amount}px): "
            "el modelo mezcla el cambio con lo que queda fuera",
            flush=True,
        )
        return Image.fromarray(soft.astype(np.uint8), "L")

    def _mask_coverage(self, mask: Image.Image) -> float:
        arr = np.array(mask.convert("L"))
        return float((arr > 128).sum()) / float(arr.size)

    def _mask_from_face_bboxes(
        self,
        image: Image.Image,
        faces,
        width_mult: float = 4.0,
        height_mult: float = 6.0,
        head_pad: float = 0.5,
    ) -> Optional[Image.Image]:
        w, h = image.size
        union = np.zeros((h, w), dtype=np.uint8)
        for face_obj in faces:
            x1, y1, x2, y2 = [int(v) for v in face_obj.bbox]
            fw, fh = max(1, x2 - x1), max(1, y2 - y1)
            cx = (x1 + x2) // 2
            bw = int(fw * width_mult)
            top = max(0, y1 - int(fh * head_pad))
            bottom = min(h, top + int(fh * height_mult))
            left = max(0, cx - bw // 2)
            right = min(w, cx + bw // 2)
            union[top:bottom, left:right] = 255
        if union.max() == 0:
            return None
        union = cv2.GaussianBlur(union, (31, 31), 0)
        return Image.fromarray(union).convert("L")

    def _create_mask_from_face_detection(
        self,
        image: Image.Image,
        target: str = "subject",
    ) -> Optional[Image.Image]:
        """Genera una máscara geométrica a partir de detección facial real.
        No depende del prompt; usa solo la geometría de la imagen detectada.
        """
        try:
            import roop.face_util as face_util
        except Exception:
            return None
        try:
            img_np = np.array(image)
            if img_np.ndim == 3 and img_np.shape[2] == 4:
                img_np = img_np[:, :, :3]
            faces_data = face_util.extract_face_images(
                img_np,
                target_face_detection=True,
            )
            if not faces_data:
                return None
            faces = [fd.get("face") for fd in faces_data if fd.get("face") is not None]
            if not faces:
                return None

            w, h = image.size
            if target == "face":
                return self._mask_from_face_bboxes(
                    image, faces, width_mult=2.2, height_mult=3.0, head_pad=0.35
                )
            if target == "hair":
                return self._mask_from_face_bboxes(
                    image, faces, width_mult=2.8, height_mult=4.0, head_pad=1.35
                )
            if target == "clothes":
                return self._mask_from_face_bboxes(
                    image, faces, width_mult=3.2, height_mult=6.5, head_pad=0.45
                )
            # subject/fallback
            return self._mask_from_face_bboxes(
                image, faces, width_mult=3.0, height_mult=5.5, head_pad=0.5
            )
        except Exception:
            return None

    @staticmethod
    def _focus_on_measured_subject(
        focus: Image.Image, region: np.ndarray,
    ) -> Optional[Image.Image]:
        """Keep focus pixels that sit on the subject already measured."""
        focal = np.asarray(focus.convert("L"))
        subject = region
        if subject.shape[:2] != focal.shape[:2]:
            subject = cv2.resize(
                subject, (focal.shape[1], focal.shape[0]), interpolation=cv2.INTER_LINEAR,
            )
        if getattr(subject, "ndim", 2) == 3:
            subject = subject[:, :, 0]
        kept = np.where(subject >= 96, focal, 0).astype(np.uint8)
        if int((kept >= 160).sum()) < 16:
            return None
        return Image.fromarray(kept, "L")

    def _head_mask_from_region_plan(
        self, image: Image.Image, faces, region_mask: Image.Image,
        continue_region: bool = True,
        return_protection: bool = False,
        protection_faces=None,
        eligible_faces=None,
    ):
        """Reduce una región visual de persona a la cabeza que le corresponde.

        El rewriter identifica una región textual y CLIPSeg la mide en la foto;
        este paso usa solo la superposición medida con las caras detectadas para
        seleccionar UNA cabeza. No interpreta palabras, sexo ni posiciones.
        """
        no_selection = (None, None) if return_protection else None
        try:
            if not faces or region_mask is None:
                return no_selection
            # v5.1583 — cortes en config (antes literales 0,08/0,12 en
            # esta función); misma medición, sin valores nuevos.
            from roop.img_editor.element_selection import load_settings

            _edit_cfg = load_settings()["edit"]

            def _fraction(key):
                value = _edit_cfg[key]
                if (isinstance(value, bool)
                        or not isinstance(value, (int, float))
                        or not 0 <= float(value) <= 1):
                    raise ValueError(f"edit.{key} fuera de [0, 1]")
                return float(value)

            _min_overlap = _fraction("focal_head_min_overlap")
            _min_separation = _fraction("focal_head_min_separation")
            region = np.asarray(region_mask.convert("L"))
            h, w = region.shape[:2]
            best_face, best_score, second_score = None, 0.0, 0.0
            measured_candidates = []
            for face_obj in faces:
                x1, y1, x2, y2 = [int(round(float(v))) for v in face_obj.bbox]
                fw, fh = max(1, x2 - x1), max(1, y2 - y1)
                px, py = int(fw * 0.25), int(fh * 0.65)
                ax1, ay1 = max(0, x1 - px), max(0, y1 - py)
                ax2, ay2 = min(w, x2 + px), min(h, y2 + int(fh * 0.15))
                patch = region[ay1:ay2, ax1:ax2]
                score = float((patch > 128).mean()) if patch.size else 0.0
                measured_candidates.append(f"bbox=({x1},{y1},{x2},{y2}) solape={score:.3f}")
                if score > best_score:
                    second_score = best_score
                    best_face, best_score = face_obj, score
                elif score > second_score:
                    second_score = score
            print("[ImgEditor] Candidatos de cabeza: " + "; ".join(measured_candidates), flush=True)
            if best_face is None or best_score < _min_overlap:
                print(f"[ImgEditor] Región focal sin cabeza asociable (score={best_score:.2f})", flush=True)
                return no_selection
            # Con varias caras, seleccionar la mejor sin una separación medible
            # cambia personas al azar cuando la consulta no quedó bien grounded.
            # La decisión usa solo la diferencia de cobertura visual.
            if len(faces) > 1 and (best_score - second_score) < _min_separation:
                print(
                    f"[ImgEditor] Región focal ambigua entre caras (mejor={best_score:.2f}, segunda={second_score:.2f})",
                    flush=True,
                )
                return no_selection
            if eligible_faces is not None and not any(
                    self._same_face(best_face, face) for face in eligible_faces):
                # v5.1582 — veto con salida medida: una cara detectada no
                # creíble puede ser el referente si ganó por solape
                # decisivo (los cortes de arriba, ya en config) Y su
                # área es comparable a la mayor
                # candidata. Medido 2026-12-15 (edit_1797344063): perfil
                # en primer plano det 0,40 bajo el suelo 0,43, área 9,6×
                # la creíble y solape 0,861 frente a 0,000 — con el veto
                # absoluto la edición cayó sobre la otra persona. Una
                # detección diminuta (la «cara» de los dedos, H-EDIT-003)
                # no alcanza la fracción de área: el veto se mantiene.
                # Geometría medida, sin palabras: vale para todo cambio
                # focal de cabeza.
                def _face_area(face_obj):
                    _x1, _y1, _x2, _y2 = [float(v) for v in face_obj.bbox]
                    return max(0.0, _x2 - _x1) * max(0.0, _y2 - _y1)

                try:
                    _min_area_fraction = _edit_cfg[
                        "focal_head_min_area_fraction"]
                    if (isinstance(_min_area_fraction, bool)
                            or not isinstance(_min_area_fraction, (int, float))
                            or not 0 < float(_min_area_fraction) <= 1):
                        raise ValueError(
                            "focal_head_min_area_fraction fuera de (0, 1]")
                    _min_area_fraction = float(_min_area_fraction)
                except Exception as _config_error:
                    print(
                        "[ImgEditor] El referente medido es una detección "
                        f"descartada; no se sustituye por otra cara ({_config_error})",
                        flush=True,
                    )
                    return no_selection
                _largest_area = max((_face_area(f) for f in faces), default=0.0)
                _winner_area = _face_area(best_face)
                if (_largest_area <= 0
                        or _winner_area < _min_area_fraction * _largest_area):
                    print("[ImgEditor] El referente medido es una detección descartada; no se sustituye por otra cara", flush=True)
                    return no_selection
                print(
                    "[ImgEditor] Cara detectada aceptada por solape "
                    f"decisivo (área {_winner_area / _largest_area:.0%} "
                    "de la mayor candidata)",
                    flush=True,
                )
            print(f"[ImgEditor] Región focal por solape medido (score={best_score:.2f})", flush=True)

            focus = self._head_mask_from_faces(image, [best_face])
            if focus is None:
                return no_selection
            # A close portrait makes half the focus span cover the body and
            # the person beside it. That mask no longer fits the local window,
            # and sampling it replaces the photo. Keep the widest continuation
            # that still fits; otherwise edit only the focus already measured.
            if continue_region:
                focus = self._fit_measured_focus(image, focus, region)
            if return_protection:
                # Una cara poco fiable no puede decidir a quién editar, pero
                # sí exige proteger su zona si ya fue detectada en la entrada.
                protected_candidates = faces if protection_faces is None else protection_faces
                others = [face for face in protected_candidates
                          if face is not best_face and not np.array_equal(face.bbox, best_face.bbox)]
                protection = self._head_mask_from_faces(image, others) if others else None
                return focus, protection
            return focus
        except Exception as exc:
            print(f"[ImgEditor] Máscara de cabeza focal omitida: {exc}", flush=True)
            return no_selection

    @staticmethod
    def _complete_localized_region_mask(
        seed_mask: Image.Image, region_mask: Optional[Image.Image] = None,
        protected_mask: Optional[Image.Image] = None,
    ) -> Image.Image:
        """Cover the complete measured region before pasting a localized edit.

        A tight segmentation or face geometry can cut through the edited object.
        Keep only semantic components touching the grounded seed, then give their
        outline a small image-scaled margin. This depends on the visual masks,
        not the requested attribute or wording.

        ``protected_mask`` holds other measured heads. The semantic completion
        must not re-open them even when the region shares pixels with the
        selected one, so they are removed after completion.
        """
        seed = np.asarray(seed_mask.convert("L")) >= 128
        if not seed.any():
            return seed_mask.convert("L")
        selected = seed.copy()
        if region_mask is not None:
            region = np.asarray(region_mask.convert("L").resize(
                seed_mask.size, Image.Resampling.BILINEAR,
            )) >= 96
            # v5.1636: en primeros planos inclinados la elipse geométrica de
            # una cara puede abarcar cuello, mano y torso (medido 2026-12-26:
            # 36% de la foto y 28% final, con el recorte Qwen al 89% del
            # cuadro). La segmentación visual "head/hair" mide la cabeza real;
            # la geometría solo elige a la persona. Si la región visual cubre
            # parte sustancial del seed, se recorta el seed a esa intersección
            # (los componentes completos se añaden debajo). Si la región no
            # cubre el seed (segmentador débil), se conserva la geometría.
            refined = seed & region
            refined_frac = float(refined.sum()) / max(1, int(seed.sum()))
            if refined_frac >= 0.15:
                selected = refined
            count, labels, stats, _ = cv2.connectedComponentsWithStats(
                region.astype(np.uint8), connectivity=8,
            )
            for index in range(1, count):
                component = labels == index
                area = int(stats[index, cv2.CC_STAT_AREA])
                overlap = int((component & selected).sum())
                if (area >= 12 and overlap >= max(12, int(area * 0.05))
                        and area <= max(int(selected.sum() * 4), int(seed.size * 0.01))):
                    selected |= component
        ys, xs = np.where(selected)
        height = int(ys.max() - ys.min() + 1)
        width = int(xs.max() - xs.min() + 1)
        radius = max(2, min(
            int(round(min(width, height) * 0.15)),
            int(round(min(seed_mask.size) * 0.028)),
        ))
        kernel = cv2.getStructuringElement(
            cv2.MORPH_ELLIPSE, (radius * 2 + 1, radius * 2 + 1),
        )
        completed = cv2.dilate(selected.astype(np.uint8), kernel) * 255
        completed = cv2.GaussianBlur(completed, (0, 0), sigmaX=max(2, radius * 0.4))
        if protected_mask is not None:
            protected = np.asarray(
                protected_mask.convert("L").resize(
                    seed_mask.size, Image.Resampling.NEAREST,
                )
            )
            if protected.shape[:2] == completed.shape[:2]:
                completed = completed.copy()
                completed[protected > 0] = 0
        return Image.fromarray(completed, "L")

    @staticmethod
    def _continue_measured_region(
        focal: Optional[Image.Image], region: np.ndarray,
        pad_fraction: float = 0.5, report: bool = True,
    ) -> Optional[Image.Image]:
        """Include the measured region that continues past a tight focus.

        The focus is whatever was already measured. A face box, a partial
        object, or any other seed can cut that region. The extra pixels are
        the same region within a fraction of the focus's own span, in every
        direction, and connected to the focus. Farther pixels of that region
        stay out. No edit-type word list.
        """
        if focal is None:
            return None
        focal_arr = np.asarray(focal.convert("L"))
        core = focal_arr >= 160
        ys, xs = np.where(core)
        if not len(ys):
            return focal
        if region.shape[:2] != core.shape[:2]:
            return focal
        # A full-resolution ellipse whose span is hundreds of pixels makes
        # cv2.dilate sit there with no further log. The same geometry on a
        # long side of 768 is the continuation the editor already uses.
        height, width = core.shape[:2]
        long_side = max(height, width)
        scale = 1.0 if long_side <= 768 else 768.0 / float(long_side)
        if scale < 1.0:
            work_w = max(1, int(round(width * scale)))
            work_h = max(1, int(round(height * scale)))
            core_work = cv2.resize(
                core.astype(np.uint8) * 255, (work_w, work_h),
                interpolation=cv2.INTER_NEAREST,
            ) >= 128
            region_work = cv2.resize(
                (region >= 96).astype(np.uint8) * 255, (work_w, work_h),
                interpolation=cv2.INTER_NEAREST,
            ) >= 128
        else:
            core_work = core
            region_work = region >= 96
        ys, xs = np.where(core_work)
        if not len(ys):
            return focal
        span = max(
            1,
            int(ys.max() - ys.min() + 1),
            int(xs.max() - xs.min() + 1),
        )
        pad = max(2, int(span * pad_fraction))
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (pad * 2 + 1, pad * 2 + 1))
        near = cv2.dilate(core_work.astype(np.uint8), kernel) > 0
        extra = near & region_work & ~core_work
        if not extra.any():
            return focal
        count, labels = cv2.connectedComponents((extra | core_work).astype(np.uint8), connectivity=8)
        keep = np.zeros(core_work.shape, dtype=bool)
        for label in set(int(v) for v in labels[core_work] if v):
            keep |= labels == label
        if scale < 1.0:
            keep = cv2.resize(
                keep.astype(np.uint8) * 255, (width, height),
                interpolation=cv2.INTER_NEAREST,
            ) >= 128
        merged = np.where(keep, 255, 0).astype(np.uint8)
        merged = cv2.GaussianBlur(merged, (31, 31), 0)
        if report:
            added = int((keep & ~core).sum())
            print(
                f"[ImgEditor] La zona medida sigue a la región (+{added} px); el resto queda fuera",
                flush=True,
            )
        return Image.fromarray(merged, "L")

    def _fit_measured_focus(
        self, image: Image.Image, focus: Image.Image, region: np.ndarray,
    ) -> Image.Image:
        """Widest continuation of an already measured focus that still fits."""
        for fraction in (0.5, 0.25, 0.12):
            trial = self._continue_measured_region(
                focus, region, pad_fraction=fraction, report=False,
            )
            if trial is None:
                return focus
            if self._crop_focal_context(image, trial, report=False) is None:
                continue
            kept = self._continue_measured_region(
                focus, region, pad_fraction=fraction, report=True,
            )
            if fraction < 0.5:
                print(
                    "[ImgEditor] La continuación medida se recorta a la ventana local; "
                    "el resto de la foto se conserva",
                    flush=True,
                )
            return kept if kept is not None else focus
        print(
            "[ImgEditor] La continuación medida no cabe en la ventana local; "
            "se edita solo el foco medido",
            flush=True,
        )
        return focus

    def _visual_request_queries(self, texts) -> list:
        """Visual remainder of each clause, after the grammatical predicate.

        The segmenter is asked this text. It is not an edit-type list: a
        different instruction produces a different query, and pixels decide
        whether that query exists in the photo.
        """
        queries = []
        seen = set()
        copula = re.compile(
            r"^(?:be|being|been|have|having|has|ser|estar|tener)\b\s*", re.I,
        )
        article = re.compile(r"^(?:a|an|the|el|la|los|las|un|una|unos|unas)\b\s*", re.I)
        for text in texts:
            if not text or not str(text).strip():
                continue
            scope = self._requested_change_scope(str(text))
            pieces = [part.strip() for part in re.split(r"\s*[,;]\s*", scope) if part.strip()]
            for piece in pieces:
                cleaned = copula.sub("", piece).strip(" .,!?;:\"'")
                cleaned = article.sub("", cleaned)
                cleaned = re.sub(r"\s+", " ", cleaned)
                key = cleaned.casefold()
                if len(cleaned) < 2 or key in seen:
                    continue
                seen.add(key)
                queries.append(cleaned)
        return queries

    @staticmethod
    def _singular_surface_query(query: str) -> str:
        """Singular de una frase de superficie con artículo (solo morfología).

        CLIPSeg responde muy distinto al plural y al singular sobre la MISMA
        foto: 'the walls' midió 2,0 % y 'the wall' 13,1 % (pared del 15/10).
        Solo se transforma la última palabra detrás de un artículo; frases
        sin artículo ('de color gris', 'grey') quedan intactas.
        """
        match = re.match(
            r"^((?:the|a|an|el|la|los|las|un|una|unos|unas)\s+)(.+)$",
            query.strip(),
            re.I,
        )
        if not match:
            return query
        article, rest = match.group(1), match.group(2)
        words = rest.split()
        if not words:
            return query
        last = words[-1]
        if article.strip().casefold() in ("the", "a", "an"):
            if (len(last) > 3 and last.endswith("s")
                    and not last.endswith(("ss", "us", "is"))):
                words[-1] = last[:-1]
        else:
            lowered = article.strip().casefold()
            if lowered in ("los", "las"):
                article = "el " if lowered == "los" else "la "
            if len(last) > 4 and last.endswith("es"):
                words[-1] = last[:-2]
            elif len(last) > 3 and last.endswith("s"):
                words[-1] = last[:-1]
        singular = article + " ".join(words)
        return query if singular.casefold() == query.strip().casefold() else singular

    @staticmethod
    def _determiner_phrases(text: str) -> list:
        """Determiner-led noun phrases of a clause (grammar, no vocabulary).

        An imperative carries its subject after the verb ("pinta LAS PAREDES
        de gris") and has no copula for the subject extractor to split, so
        only the full sentence reached CLIPSeg (1,33 % vs 13,1 % de "the
        wall" sobre la misma foto del 15/10).
        """
        return list(dict.fromkeys(
            f"{match.group(1)}{match.group(2)}"
            for match in re.finditer(
                r"\b((?:the|a|an|el|la|los|las|un|una)\s+)(\w+)",
                text or "",
                flags=re.I,
            )
        ))

    @staticmethod
    def _imperative_change(text: str) -> str:
        """Trailing complement after a mid-clause noun phrase (grammar only).

        "pinta las paredes de gris" has no copula for the scope splitter, so
        the full sentence reached the request measurement (1,33 % on the
        15/10 wall photo) and the repaint got a sliver of the wall. The words
        after the determiner-led phrase are the requested change; function
        words are dropped and the user's own content words stay.
        """
        clause = (text or "").strip()
        phrase = None
        for match in re.finditer(
            r"\b((?:the|a|an|el|la|los|las|un|una)\s+)(\w+)", clause, flags=re.I,
        ):
            phrase = match
        if phrase is None or phrase.start() == 0:
            return ""
        tail = clause[phrase.end():].strip(" ,.;:!?")
        tail = re.sub(
            r"^(?:de|del|en|in|into|to|with|a|an|of|on|por|para)\b\s*",
            "", tail, flags=re.I,
        )
        return tail.strip(" ,.;:!?")

    @staticmethod
    def _is_whole_instruction(query: str, text: str) -> bool:
        """Whether this query is the whole instruction (and not a zone).

        A sentence is not a place in the photo: CLIPSeg spreads it over
        everything and returns a diffuse speck («Change the astronaut suit
        to blue» midió 5,0 % y el modelo repintó una esquirla del cuello).
        The instruction that HAS a predicate keeps its change («la mujer
        debe ir sin medias» → «ir sin medias» es la parte que cambia).
        """
        def words(value):
            return {
                word for word in re.findall(r"[\w']+", (value or "").lower())
                if len(word) > 2
            }

        query_words = words(query)
        text_words = words(text)
        return bool(text_words) and text_words <= query_words

    def _request_change_queries(self, texts) -> list:
        """The zone that changes, measured with phrases the segmenter can draw.

        v5.1357: a whole instruction is not a zone. The change is measured
        with the predicate when the sentence has one («ir sin medias» → las
        medias) and with the subject phrase when it has none («Change the
        astronaut suit to blue» → «astronaut suit», el traje entero). When
        the phrase covers the measured subject it IS the subject, not a part
        of it, and the caller repaints that whole surface.
        """
        queries = []
        seen = set()
        for text in texts:
            if not text or not str(text).strip():
                continue
            for query in self._visual_request_queries([text]):
                if self._is_whole_instruction(query, text):
                    continue
                key = query.casefold()
                if len(query) < 3 or key in seen:
                    continue
                seen.add(key)
                queries.append(query)
            for description in self._visual_subject_descriptions(str(text)):
                key = description.casefold()
                if len(description) < 3 or key in seen:
                    continue
                seen.add(key)
                queries.append(description)
        return queries

    def _request_region_on_subject(
        self, image: Image.Image, subject_mask: Image.Image, texts,
        queries: Optional[list] = None,
    ) -> Optional[Image.Image]:
        """Region the segmenter assigns to the request, on this subject.

        The same measurement serves any instruction. A query that lights up
        the whole subject is the person, not the part. A shoe or any other
        object sticks out of the body silhouette: the component that touches
        the person is kept whole. Clipping it to the silhouette left the
        skin overlap and dropped the object (2026-10-08, dark shoe luma 38,
        sent mask 62% skin).
        """
        explicit_queries = queries is not None
        if queries is None:
            queries = self._visual_request_queries(texts)
        if not queries or subject_mask is None:
            return None
        try:
            masker = self._get_clipseg_masker()
        except Exception:
            return None
        if masker is None or not hasattr(masker, "generate_mask"):
            return None
        subject = np.asarray(subject_mask.convert("L"))
        if subject.shape[:2] != (image.height, image.width):
            subject = cv2.resize(
                subject, image.size, interpolation=cv2.INTER_LINEAR,
            )
        subject_on = subject >= 96
        subject_area = int(subject_on.sum())
        if subject_area < 48:
            return None
        best = None
        best_score = -1.0
        best_query = ""
        image_area = max(1, image.width * image.height)
        photo_rgb = np.asarray(image.convert("RGB"))
        if photo_rgb.shape[:2] != subject_on.shape:
            photo_rgb = cv2.resize(
                photo_rgb, (subject_on.shape[1], subject_on.shape[0]),
                interpolation=cv2.INTER_LINEAR,
            )
        skin = _skin_pixels(photo_rgb)
        for query in queries:
            try:
                candidate = masker.generate_mask(image, query)
            except Exception:
                continue
            if candidate is None:
                continue
            raw = np.asarray(candidate.convert("L"))
            if raw.shape[:2] != subject_on.shape:
                raw = cv2.resize(raw, image.size, interpolation=cv2.INTER_LINEAR)
            found = raw >= 96
            overlap_area = int((found & subject_on).sum())
            # v5.1639: para un objetivo nombrado explícito (shoes/helmet/etc.)
            # el solape con la silueta del sujeto puede ser pequeño si el
            # objeto sobresale (zapatos bajo los pies). El umbral 0.5% del
            # sujeto descartaba la máscara completa y forzaba fallback a
            # "piel del sujeto" (zona equivocada). Con query explícita basta
            # un contacto real mínimo; el filtro por componentes mantiene
            # la precisión.
            min_overlap = 48 if explicit_queries else max(48, int(subject_area * 0.005))
            if overlap_area < min_overlap:
                continue
            count, labels = cv2.connectedComponents(
                found.astype(np.uint8), connectivity=8,
            )
            keep = np.zeros(found.shape, dtype=bool)
            for label in range(1, count):
                component = labels == label
                touched = int((component & subject_on).sum())
                if touched < 48:
                    continue
                coverage = int(component.sum()) / image_area
                part = touched / subject_area
                if coverage > 0.35 or part > 0.55:
                    continue
                keep |= component
            area = int(keep.sum())
            if area < 48:
                continue
            # A skin-colored speck is the person, not a separate object.
            # The 2026-10-08 shoe hit kept that speck (62% skin) and dropped
            # the dark object outside the silhouette.
            skin_share = float((keep & skin).sum()) / float(area)
            part = int((keep & subject_on).sum()) / subject_area
            if skin_share >= 0.50 and part < 0.08:
                print(
                    f"[ImgEditor] '{query}' cae en piel del sujeto "
                    f"({skin_share:.0%}, {part:.1%} de la persona); no es una parte",
                    flush=True,
                )
                continue
            score = (1.0 - skin_share) + min(area / image_area, 0.2)
            if score > best_score:
                best_score = score
                best = keep
                best_query = query
        if best is None:
            return None
        ys, xs = np.where(best)
        span = max(int(ys.max() - ys.min() + 1), int(xs.max() - xs.min() + 1))
        radius = max(1, int(round(span * 0.02)))
        kernel = cv2.getStructuringElement(
            cv2.MORPH_ELLIPSE, (radius * 2 + 1, radius * 2 + 1),
        )
        grown = cv2.dilate(best.astype(np.uint8), kernel) > 0
        if int(grown.sum()) < 48:
            return None
        outside = int((grown & ~subject_on).sum())
        print(
            f"[ImgEditor] Zona pedida '{best_query}' medida "
            f"({grown.mean():.1%}, {outside} px fuera de la silueta)",
            flush=True,
        )
        return Image.fromarray(grown.astype(np.uint8) * 255, "L")

    @staticmethod
    def _complete_hair_surface(image: Image.Image, seed: np.ndarray,
                               subject: np.ndarray, faces) -> np.ndarray:
        """Rest of the hair of the head the measured peak already belongs to.

        The segmenter lights the lit scalp. The hair behind and under it sits
        in shadow at another tone, so the same-color continuation never reaches
        it and the sample leaves dark patches beside the ear and at the nape.
        The rest of that hair is measured, not drawn: the peak must carry two
        tones itself, and the darker half of the head around it is the hair.
        Only pieces touching the peak are kept, the face the peak belongs to
        stays out below the eye line, and a face the peak never touched keeps
        whatever is closer to itself than to the peak.
        """
        empty = np.zeros(seed.shape, dtype=bool)
        if subject is None or int(seed.sum()) < 48 or int(subject.sum()) < 48:
            return empty
        ys, xs = np.where(seed)
        span = max(int(ys.max() - ys.min() + 1), int(xs.max() - xs.min() + 1))
        photo = np.asarray(image.convert("RGB"), dtype=np.float32)
        height, width = seed.shape
        # v5.1446: el alcance anterior (span*0.35) dejaba la mayor parte de
        # la cabeza fuera del alcance, así que el pelo de las sienes y la nuca
        # no entraba en la zona y sobrevivía al pegado. El alcance ahora cubre
        # la cabeza medida (span*0.85) y el pelo se queda o se va por completo.
        hood_r = max(40, int(round(span * 0.85)))
        hood = cv2.dilate(
            seed.astype(np.uint8),
            cv2.getStructuringElement(
                cv2.MORPH_ELLIPSE, (hood_r * 2 + 1, hood_r * 2 + 1)
            ),
        ) > 0
        region = hood & subject
        if int(region.sum()) < 48:
            return empty
        luma = np.clip(photo @ np.array([0.299, 0.584, 0.114], dtype=np.float32), 0, 255)
        luma = luma.astype(np.uint8)
        # The peak has to carry two tones itself: the lit surface and the hair
        # lying on it. A peak painted in one flat colour has no second surface
        # to complete, and following the darker half of the frame around it
        # would pull in a dark background that was never hair.
        seed_tone = float(cv2.threshold(
            np.ascontiguousarray(luma[seed]), 0, 255,
            cv2.THRESH_BINARY + cv2.THRESH_OTSU,
        )[0])
        hair_seed = seed & (luma <= seed_tone)
        lit_seed = seed & ~hair_seed
        # v5.1266: umbral pelo 0.08 (vs 0.15) + tolerancia +4 para restos.
        if int(hair_seed.sum()) < max(48, int(seed.sum()) * 0.08) or int(lit_seed.sum()) < 48:
            return empty
        # The head around the peak is split by tone measured on the hood
        # itself: first the lit surface of the hood, then the dark half of
        # that surface. The peak decides which side of that split its own
        # hair lies on: a dark head keeps the dark half as the limit, and a
        # light head points at the next split above, so hair of any colour
        # stays inside while the room around the head stops at the colour
        # change. That limit also caps the region's own split: a geometric
        # subject carries the room inside its ellipse and would pass that
        # room as hair. The face below the eye line and the nearest other
        # person are cut afterwards.
        hood_tone = float(cv2.threshold(
            np.ascontiguousarray(luma[hood]), 0, 255,
            cv2.THRESH_BINARY + cv2.THRESH_OTSU,
        )[0])
        dark_hood = hood & (luma <= hood_tone)
        hair_limit = None
        if int(dark_hood.sum()) >= 48:
            dark_limit = float(cv2.threshold(
                np.ascontiguousarray(luma[dark_hood]), 0, 255,
                cv2.THRESH_BINARY + cv2.THRESH_OTSU,
            )[0])
            hair_tone = float(np.median(luma[hair_seed]))
            # An Otsu edge is an integer and the peak's tone is a float
            # median: a gap of less than one level is the same tone, not
            # a lighter head, or a hand in the same frame would count.
            # A dark half split at zero is one flat colour: there is no
            # second surface in the hood to follow, and forcing a split
            # there would open the flood to whatever the dark buries.
            if dark_limit <= 0.0:
                hair_limit = dark_limit
            elif hair_tone <= dark_limit + 4.0:
                hair_limit = dark_limit
            else:
                light_hood = hood & (luma > dark_limit)
                if int(light_hood.sum()) >= 48:
                    hair_limit = float(cv2.threshold(
                        np.ascontiguousarray(luma[light_hood]), 0, 255,
                        cv2.THRESH_BINARY + cv2.THRESH_OTSU,
                    )[0])
        threshold = float(cv2.threshold(
            np.ascontiguousarray(luma[region]), 0, 255,
            cv2.THRESH_BINARY + cv2.THRESH_OTSU,
        )[0])
        if hair_limit is not None:
            threshold = min(threshold, hair_limit)
        dark = region & (luma <= threshold)
        if int(dark.sum()) < 48:
            return empty
        # The strands the split left between them are still hair: they are
        # surrounded by the hair itself, and the edit has to cover them or
        # the original strands show through the new surface. Inside the peak
        # the measured surface already decided what stays.
        gaps = (~dark).astype(np.uint8)
        frame = np.zeros((height + 2, width + 2), dtype=np.uint8)
        gaps[0, 0] = 1
        cv2.floodFill(gaps, frame, (0, 0), 0)
        dark |= gaps.astype(bool) & ~seed
        dark &= region
        # A geometric subject stops at the hairline and would cut the back
        # hair, so the hood carries that hair as long as it keeps that same
        # measured split; what the split rejects stays out of the region too.
        if hair_limit is not None:
            grown = hood & (luma <= hair_limit) & ~seed
            if int(grown.sum()) >= 48:
                dark |= grown
                # Strands brighter than the split but closed in by the hair
                # around them are that hair too: nothing open reaches the
                # frame through them, while the room around the head stays
                # connected to the border and out.
                gaps = (~dark).astype(np.uint8)
                frame = np.zeros((height + 2, width + 2), dtype=np.uint8)
                gaps[0, 0] = 1
                cv2.floodFill(gaps, frame, (0, 0), 0)
                dark |= gaps.astype(bool) & ~seed
                dark &= hood
        # Skin the shadow caught with the hair: a hand resting on the neck
        # and the neck itself are not hair, and painting them repaints
        # somebody else or leaves a mark where nothing was asked for.
        for face in faces or []:
            x1, y1, x2, y2 = [int(round(float(value))) for value in face.bbox]
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(width, x2), min(height, y2)
            if x2 <= x1 or y2 <= y1:
                continue
            strip = photo[y1:y1 + max(1, (y2 - y1) // 3), x1:x2].reshape(-1, 3)
            if not strip.size:
                continue
            strip_luma = strip @ np.array([0.299, 0.584, 0.114], dtype=np.float32)
            # A box lying in shadow carries no skin colour to learn from.
            if float(np.median(strip_luma)) < 80.0:
                continue
            lit = strip[strip_luma >= np.percentile(strip_luma, 40)]
            skin_tone = np.median(lit if len(lit) else strip, axis=0)
            dark &= np.linalg.norm(photo - skin_tone, axis=2) > 40.0
            if int(dark.sum()) < 48:
                return empty
        if int(dark.sum()) < 48:
            return empty
        # A face the peak never touched owns its own hair: those pixels stay
        # with whoever is closer to that face than to the measured peak.
        foreign = np.zeros(seed.shape, dtype=bool)
        for face in faces or []:
            x1, y1, x2, y2 = [int(round(float(value))) for value in face.bbox]
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(width, x2), min(height, y2)
            if x2 <= x1 or y2 <= y1:
                continue
            if not int(seed[y1:y2, x1:x2].sum()):
                foreign[y1:y2, x1:x2] = True
        if int(foreign.sum()):
            to_peak = cv2.distanceTransform((~seed).astype(np.uint8), cv2.DIST_L2, 5)
            to_other = cv2.distanceTransform((~foreign).astype(np.uint8), cv2.DIST_L2, 5)
            dark &= to_peak <= to_other
            if int(dark.sum()) < 48:
                return empty
        near_r = max(3, int(round(span * 0.02)))
        near = cv2.dilate(
            seed.astype(np.uint8),
            cv2.getStructuringElement(
                cv2.MORPH_ELLIPSE, (near_r * 2 + 1, near_r * 2 + 1)
            ),
        ) > 0
        _count, labels = cv2.connectedComponents(dark.astype(np.uint8), connectivity=8)
        touch = set(int(value) for value in labels[near & dark] if value)
        if not touch:
            return empty
        keep = np.isin(labels, sorted(touch))
        protect = np.zeros(seed.shape, dtype=bool)
        for face in faces or []:
            x1, y1, x2, y2 = [int(round(float(value))) for value in face.bbox]
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(width, x2), min(height, y2)
            if x2 <= x1 or y2 <= y1:
                continue
            if int(seed[y1:y2, x1:x2].sum()):
                # This is the head being edited: its own face keeps the skin
                # below the eye line, where brows, eyes and beard live.
                eye_y = None
                try:
                    kps = np.asarray(getattr(face, "kps", None), dtype=np.float32)
                    if kps.shape[0] >= 3 and kps.shape[1] >= 2:
                        eye_y = float((kps[0, 1] + kps[1, 1]) * 0.5)
                except Exception:
                    eye_y = None
                face_top = y1 if eye_y is None else max(y1, int(round(eye_y)))
                protect[face_top:y2, x1:x2] = True
            else:
                protect[y1:y2, x1:x2] = True
        keep &= ~protect
        if int(keep.sum()) < 48:
            return empty
        return keep
    @staticmethod
    def _expand_seed_to_head(image: Image.Image, seed: np.ndarray,
                              subject: np.ndarray, faces) -> np.ndarray:
        """Expand a thin seed into the full head of the subject.

        CLIPSeg reports only the lit scalp for 'bald'/'calvo', so the seed
        is a small bright patch. This helper grows the seed to cover the
        whole head region: the subject silhouette above the eye line, with
        the measured hair of the same head attached. The face below the eye
        line is protected and never enters the expanded seed.
        """
        if subject is None or int(subject.sum()) < 48:
            return seed
        if faces is None:
            return seed
        expanded = seed.copy()
        # Fallback geométrico: si CLIPSeg devolvió semilla vacía o casi vacía
        # (p. ej. "calvo"/"bald" mide 0%), construir máscara de cabeza desde
        # los landmarks faciales: de la parte superior de la cara hasta la
        # línea de ojos, dentro del silueta del sujeto.
        if int(seed.sum()) < 48:
            photo = np.asarray(image.convert("RGB"), dtype=np.float32)
            height, width = seed.shape
            for face in faces:
                try:
                    x1, y1, x2, y2 = [int(round(float(value))) for value in face.bbox]
                except (TypeError, ValueError, AttributeError):
                    continue
                if x2 <= x1 or y2 <= y1:
                    continue
                kps = getattr(face, "kps", None)
                eye_y = None
                if kps is not None and kps.shape[0] >= 3 and kps.shape[1] >= 2:
                    try:
                        eye_y = int(round(float((kps[0, 1] + kps[1, 1]) * 0.5)))
                    except (TypeError, ValueError):
                        eye_y = None
                face_top = y1
                face_bottom = eye_y if eye_y is not None else y2
                if face_bottom <= face_top:
                    continue
                band = np.zeros(seed.shape, dtype=bool)
                band[face_top:face_bottom, x1:x2] = True
                band &= subject
                if int(band.sum()) >= 48:
                    expanded |= band
            return expanded
        # Una semilla que ya cubre el 15% o más del sujeto no se expande: el
        # resto de casos sigue a la expansión por cabeza de abajo. Aquí había
        # un if/else con las dos ramas en `pass` que solo servía para leer
        # `hood` antes de asignarlo (UnboundLocalError con semillas del 10-15%
        # del sujeto, log 11:25 «Ruta rápida falló: local variable 'hood'
        # referenced before assignment»).
        seed_px = int(seed.sum())
        subject_px = int(subject.sum())
        if subject_px > 0 and seed_px >= subject_px * 0.15:
            return expanded
        photo = np.asarray(image.convert("RGB"), dtype=np.float32)
        height, width = seed.shape
        for face in faces:
            # v5.1292: el límite de tono es de ESTA cabeza. Sin reiniciarlo,
            # la segunda cara heredaba el límite calculado para la primera
            # (o se leía antes de asignarlo) y su pelo entraba/salía del
            # agujero por el tono de otra persona.
            hair_limit = None
            try:
                x1, y1, x2, y2 = [int(round(float(value))) for value in face.bbox]
            except (TypeError, ValueError, AttributeError):
                continue
            if x2 <= x1 or y2 <= y1:
                continue
            kps = getattr(face, "kps", None)
            eye_y = None
            if kps is not None and kps.shape[0] >= 3 and kps.shape[1] >= 2:
                try:
                    eye_y = int(round(float((kps[0, 1] + kps[1, 1]) * 0.5)))
                except (TypeError, ValueError):
                    eye_y = None
            face_top = y1
            face_bottom = eye_y if eye_y is not None else y2
            if face_bottom <= face_top:
                continue
            # The head band of this face: above the eye line, inside the
            # subject silhouette, but outside the facial region itself.
            head_band = np.zeros(seed.shape, dtype=bool)
            head_band[face_top:face_bottom, x1:x2] = True
            head_band &= subject
            if int(head_band.sum()) < 48:
                # Si head_band quedó vacío después de intersectar con el sujeto,
                # intenta con el band full-face (todo el rectángulo de la cara) para
                # no dejar fuera caras donde el masker sujeto no cubre exactamente.
                raw_band = np.zeros(seed.shape, dtype=bool)
                raw_band[face_top:face_bottom, x1:x2] = True
                if int(raw_band.sum()) >= 20:
                    head_band = raw_band
                else:
                    continue
            # Add the hair of this head: use tone segmentation, not color
            # distance, because hair sits in shadow next to the lit scalp.
            luma = np.clip(
                photo @ np.array([0.299, 0.584, 0.114], dtype=np.float32), 0, 255
            ).astype(np.uint8)
            hood = cv2.dilate(
                head_band.astype(np.uint8),
                cv2.getStructuringElement(
                    cv2.MORPH_ELLIPSE,
                    (int(round(max(4, (face_bottom - face_top) * 0.3))) * 2 + 1,
                     int(round(max(4, (face_bottom - face_top) * 0.3))) * 2 + 1),
                ),
            ) > 0
            hood &= subject
            if int(hood.sum()) < 48:
                continue
            hood_tone = float(cv2.threshold(
                np.ascontiguousarray(luma[hood]), 0, 255,
                cv2.THRESH_BINARY + cv2.THRESH_OTSU,
            )[0])
            dark_hood = hood & (luma <= hood_tone)
            if int(dark_hood.sum()) < 48:
                continue
            dark_limit = float(cv2.threshold(
                np.ascontiguousarray(luma[dark_hood]), 0, 255,
                cv2.THRESH_BINARY + cv2.THRESH_OTSU,
            )[0])
            hair_tone = float(np.median(luma[head_band & (luma <= hood_tone)]))
            if hair_tone <= dark_limit + 4.0:
                hair_limit = dark_limit
            else:
                light_hood = hood & (luma > dark_limit)
                if int(light_hood.sum()) >= 48:
                    hair_limit = float(cv2.threshold(
                        np.ascontiguousarray(luma[light_hood]), 0, 255,
                        cv2.THRESH_BINARY + cv2.THRESH_OTSU,
                    )[0])
            if hair_limit is None:
                continue
            # The hair region: darker than the split, inside the head band.
            hair_region = head_band & (luma <= hair_limit)
            if int(hair_region.sum()) < 48:
                continue
            connected = hair_region
            # Keep pixels closest to this face or the seed;/
            to_seed = cv2.distanceTransform(
                (seed.astype(np.uint8) == 0).astype(np.uint8), cv2.DIST_L2, 5
            )
            # Pixels on the hair side of the head, not outside it.
            dist_limit = max(
                4, int(round(max(4, (face_bottom - face_top) * 0.15)))
            )
            near = to_seed <= dist_limit
            connected = hair_region & near
            if int(connected.sum()) < 48:
                continue
            expanded = expanded | connected
        return expanded
    def _complete_request_surface(
        self,
        image: Image.Image, seed_mask: Image.Image,
        subject_mask: Image.Image, faces,
        masker=None,
        negative_query=None,
        positive_query=None,
        complete_hair: bool = True,
    ) -> Optional[Image.Image]:
        """Extend a thin measured peak through pixels of the same color.

        The segmenter often lights only the strongest part of a surface.
        Editing that peak alone leaves the rest, and the sample paints a
        patch that still matches what was left around it. The rest of the
        surface is whatever shares that color, lighter or darker, and stays
        connected to the peak inside the subject. The zone stops where the
        color changes. A peak that already covers the surface, or a subject
        that is all one color, stays as measured.

        The hair of that same head is completed apart from the color
        (_complete_hair_surface): it sits in another tone, so following color
        alone leaves dark patches beside the ear and at the nape.
        """
        if seed_mask is None or subject_mask is None:
            return None
        # Color distance and connected components on a 43 MP frame stall the
        # edit. The same 768 px work size used by the other mask math is
        # enough; the mask is scaled back. Probes under that size are unchanged.
        long_side = max(image.size)
        if long_side > 768:
            scale = 768.0 / float(long_side)
            work_size = (
                max(1, int(round(image.width * scale))),
                max(1, int(round(image.height * scale))),
            )
            small_faces = []
            for face in faces or []:
                box = tuple(float(value) * scale for value in face.bbox)
                scaled = SimpleNamespace(bbox=box)
                landmarks = getattr(face, "kps", None)
                if landmarks is not None:
                    scaled.kps = np.asarray(landmarks, dtype=np.float32) * scale
                small_faces.append(scaled)
            found = self._complete_request_surface(
                image.resize(work_size, Image.Resampling.BOX),
                seed_mask.resize(work_size, Image.Resampling.NEAREST),
                subject_mask.resize(work_size, Image.Resampling.NEAREST),
                small_faces,
                masker=masker,
                negative_query=negative_query,
                positive_query=positive_query,
                complete_hair=complete_hair,
            )
            if found is None:
                return None
            return found.resize(image.size, Image.Resampling.NEAREST)
        seed = np.asarray(seed_mask.convert("L").resize(image.size, Image.Resampling.NEAREST)) >= 128
        subject = np.asarray(subject_mask.convert("L").resize(image.size, Image.Resampling.NEAREST)) >= 96
        if int(seed.sum()) < 48 or int(subject.sum()) < 48:
            return None

        # CLIPSeg reports only the lit scalp for 'bald'/'calvo', so the
        # seed is a small bright patch. Expand it to cover the full head of
        # the subject: the subject silhouette above the eye line, with the
        # hair of the same head attached. The face below the eye line is
        # protected and never enters the expanded seed.
        seed = ImgEditorManager._expand_seed_to_head(
            image, seed, subject, faces,
        )

        def finish(base, peak):
            """The measured continuation plus the hair of the same head."""
            hair = (
                ImgEditorManager._complete_hair_surface(image, peak, subject, faces)
                if complete_hair else np.zeros(peak.shape, dtype=bool)
            )
            zone = base | hair
            if int(zone.sum()) <= int(peak.sum()):
                print(
                    "[ImgEditor] El segmentador no midió color ni pelo que "
                    "añadir a la zona; se queda como midió",
                    flush=True,
                )
                return None
            grown_color = int((base & ~peak).sum())
            if grown_color:
                print(
                    f"[ImgEditor] La zona pedida sigue por la misma superficie (+{grown_color} px); "
                    "donde el color cambia queda fuera",
                    flush=True,
                )
            grown_hair = int((hair & ~peak).sum())
            if grown_hair:
                print(
                    f"[ImgEditor] El pelo de la misma cabeza entra en la zona (+{grown_hair} px); "
                    "la cara bajo la línea de ojos y las caras ajenas quedan fuera",
                    flush=True,
                )
            return Image.fromarray(zone.astype(np.uint8) * 255, "L")

        # A peak that already covers much of the person is the requested
        # region; growing it by color would replace the person. The hair of
        # the same head still has to be measured, or a bald edit keeps every
        # strand behind the peak (2026-10-08: peak 55.8% of the head ellipse
        # and the back hair never reached the zone).
        if int(seed.sum()) > int(subject.sum()) * 0.45:
            print(
                "[ImgEditor] El pico medido cubre casi todo el sujeto; "
                "sin crecimiento por color, solo entra el pelo medido",
                flush=True,
            )
            # v5.1268: el pico expandido ya cubre la cabeza; se queda como pico.
            return finish(seed.copy(), seed)
        photo = np.asarray(image.convert("RGB"), dtype=np.float32)
        # The bright rim of a peak is the edge, or something lying on the
        # surface. The surface itself is the core tone. Extending the rim
        # paints over that occluder.
        ys, xs = np.where(seed)
        span = max(int(ys.max() - ys.min() + 1), int(xs.max() - xs.min() + 1))
        # v5.1266: menos erosión (0.03 vs 0.06) para conservar el contorno
        erode_r = max(2, int(round(0.03 * span)))
        # v5.1519: erosión por distancia (dist. al fondo > r), sin kernel.
        core = cv2.distanceTransform(
            seed.astype(np.uint8), cv2.DIST_L2, 5,
        ) > float(erode_r)
        if int(core.sum()) < 48:
            core = seed
        median_color = np.median(photo[core], axis=0)
        color_distance = np.linalg.norm(photo - median_color, axis=2)
        # v5.1266: percentil 60 para incluir más borde en la máscara (contorno).
        color_limit = max(float(np.percentile(color_distance[core], 60)), 28.0)
        surface = seed & (color_distance <= color_limit)
        if int(surface.sum()) < max(48, int(seed.sum()) * 0.40):
            surface = seed
        # Halfway to the next color, in either direction. No radius and no
        # face cut: a long surface is followed to its end, and skin stays out
        # only when its color differs. Another person's skin is removed
        # before the connection, so their hand cannot bridge into the zone.
        limit = _same_color_limit(color_distance, surface, subject)
        if limit is None:
            # One color over the subject: only this head's hair may join.
            return finish(seed.copy(), seed)
        # The locator can be smaller than the surface. On edit_1790893724 the
        # head ellipse stopped at the front hair and the same dark hair
        # continued behind it. The zone follows that color, connected to the
        # peak, and stops where the color changes.
        same = color_distance <= limit
        same |= surface
        # Halfway to the next color stays inside the subject, where it
        # completes a long surface. Outside, that halfway reached the wooden
        # headboard from a hair peak (fast_1791497310, limit 131, 22% of the
        # frame) and the model redrew the room. Out there only the peak's
        # own color joins; 18 is the flat separation this path already uses.
        outside = ~(subject | seed)
        if int((same & outside).sum()):
            close = color_distance <= 18.0
            dropped = int((same & outside & ~close).sum())
            same &= ~outside | close
            if dropped >= 48:
                print(
                    "[ImgEditor] Fuera de la persona el color a medias no entra "
                    f"(-{dropped} px); solo el color del pico",
                    flush=True,
                )
        same = ImgEditorManager._drop_other_person_contact(photo, same, subject, faces)
        same = ImgEditorManager._drop_measured_object(
            photo, same, subject, faces, masker, negative_query, positive_query,
        )
        touch = surface & same
        if int(touch.sum()) < 48:
            return finish(seed.copy(), seed)
        _count, labels = cv2.connectedComponents(same.astype(np.uint8), connectivity=8)
        keep = np.zeros(seed.shape, dtype=bool)
        for label in set(int(value) for value in labels[touch] if value):
            keep |= labels == label
        if int(keep.sum()) < int(surface.sum()) * 1.08:
            # v5.1268: el pico expandido ya cubre la cabeza; se queda como pico.
            return finish(seed.copy(), seed)
        keep = ImgEditorManager._drop_other_person_contact(photo, keep, subject, faces)
        keep = ImgEditorManager._drop_measured_object(
            photo, keep, subject, faces, masker, negative_query, positive_query,
        )
        # The continuation may not paint a face the measured peak never
        # touched. On a 1248x832 frame the hair peak grew into the other
        # person's face (26958 skin px added, 55.6% of her face box) and the
        # zone reached 68% of the frame, so the crop was rejected and the
        # whole photo went to the model: both faces repainted. A face the peak
        # already carries is the one being edited and may come along.
        skin = _skin_pixels(photo)
        added_px = keep & ~seed
        blocked = False
        for face in faces or []:
            x1, y1, x2, y2 = [int(round(float(value))) for value in face.bbox]
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(photo.shape[1], x2), min(photo.shape[0], y2)
            if x2 <= x1 or y2 <= y1:
                continue
            face_skin = skin[y1:y2, x1:x2]
            face_skin_count = int(face_skin.sum())
            if face_skin_count < 48 or int((seed[y1:y2, x1:x2] & face_skin).sum()):
                continue
            foreign = int((added_px[y1:y2, x1:x2] & face_skin).sum())
            if foreign < 48:
                continue
            # A few edge pixels are the wall meeting a cheek. Dropping the
            # whole surface left a 5.7% wall unpainted (2026-10-08, 124 px).
            # Swallowing most of a face the peak never touched is the other
            # failure: that continuation is discarded.
            share = foreign / float(face_skin_count)
            if share >= 0.15:
                print(
                    f"[ImgEditor] La superficie continuada entra {foreign} px de piel de "
                    "una cara que la zona medida no tocó; se queda en la zona medida",
                    flush=True,
                )
                blocked = True
                break
            keep[y1:y2, x1:x2] &= ~skin[y1:y2, x1:x2]
            print(
                f"[ImgEditor] La superficie continuada roza {foreign} px de otra cara; "
                "se recorta ese borde y la superficie sigue",
                flush=True,
            )
        if blocked:
            # The same-color continuation runs over skin of any tone, so on a
            # frame where two people touch it swallows the other one whole.
            # The measured peak stands; only the hair of its own head may
            # still join it.
            keep = seed.copy()
        # v5.1268: el pico expandido ya cubre la cabeza; se queda como pico.
        return finish(keep, seed)

    @staticmethod
    def _drop_other_person_contact(photo, keep, subject, faces):
        """Keep another person's skin out of a surface that is not theirs.

        A hand or arm lying on the measured peak shares its edge. Editing
        that edge repaints the other person. Their face is the one that
        sits outside the measured subject; the skin connected to that face
        is left as it was.
        """
        if keep is None or not faces or int(keep.sum()) < 48:
            return keep
        height, width = keep.shape
        others = []
        for face in faces:
            x1, y1, x2, y2 = [int(round(float(value))) for value in face.bbox]
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(width, x2), min(height, y2)
            if x2 <= x1 or y2 <= y1:
                continue
            box = subject[y1:y2, x1:x2]
            if box.size and float(box.mean()) < 0.25:
                others.append((x1, y1, x2, y2))
        if not others:
            return keep
        long_side = max(height, width)
        scale = 768.0 / long_side if long_side > 768 else 1.0
        small_w = max(1, int(round(width * scale)))
        small_h = max(1, int(round(height * scale)))
        small = photo if scale == 1.0 else cv2.resize(photo, (small_w, small_h), interpolation=cv2.INTER_AREA)
        skin = _skin_pixels(small)
        _count, labels = cv2.connectedComponents(skin.astype(np.uint8), connectivity=8)
        protect = np.zeros((small_h, small_w), np.uint8)
        for x1, y1, x2, y2 in others:
            sx1 = min(small_w - 1, int(x1 * scale))
            sy1 = min(small_h - 1, int(y1 * scale))
            sx2 = min(small_w, max(sx1 + 1, int(round(x2 * scale))))
            sy2 = min(small_h, max(sy1 + 1, int(round(y2 * scale))))
            touched = {int(value) for value in labels[sy1:sy2, sx1:sx2].ravel() if value}
            for label in touched:
                component = labels == label
                if int(component.sum()) < 200:
                    continue
                protect[component] = 255
        if not int(protect.sum()):
            return keep
        # Only the skin pixels themselves. A wide dilate eats the measured
        # surface where the other person touches it, and that surface is
        # then left unchanged.
        full = protect if scale == 1.0 else cv2.resize(protect, (width, height), interpolation=cv2.INTER_NEAREST)
        trimmed = keep & ~(full > 0)
        if int(trimmed.sum()) < max(48, int(keep.sum()) * 0.55):
            return keep
        return trimmed

    @staticmethod
    def _drop_measured_object(photo, keep, subject, faces, masker, negative_query, positive_query=None):
        """Keep a measured object (e.g. chair) out of a surface that is not the requested object.

        Similar to _drop_other_person_contact but uses CLIPSeg to extract masks for
        specific objects (e.g. "chair" as negative, "plant" as positive) instead of
        MediaPipe face detection. This allows excluding specific objects while preserving
        the requested object in the surface.
        """
        if (keep is None or masker is None or int(keep.sum()) < 48
                or not (negative_query or positive_query)):
            return keep
        subject_mask = subject if isinstance(subject, np.ndarray) else np.asarray(subject)
        
        # The color field is a float array. The segmenter expects an image;
        # a raw array raises "Unexpected type numpy.ndarray" and the
        # exclusion never runs (2026-10-08, chair and plant, twice each).
        if isinstance(photo, Image.Image):
            photo_image = photo
        else:
            array = np.asarray(photo)
            if array.dtype != np.uint8:
                array = np.clip(array, 0, 255).astype(np.uint8)
            photo_image = Image.fromarray(array[..., :3] if array.ndim == 3 else array)

        def _fit(mask_image):
            found = np.asarray(mask_image.convert("L")) >= 96
            if found.shape[:2] != keep.shape[:2]:
                found = cv2.resize(
                    found.astype(np.uint8),
                    (keep.shape[1], keep.shape[0]),
                    interpolation=cv2.INTER_NEAREST,
                ) > 0
            return found

        # Extract negative mask (e.g. chair)
        try:
            negative_mask = (
                masker.generate_mask(photo_image, negative_query)
                if negative_query else None
            )
        except Exception:
            negative_mask = None
        
        if negative_mask is not None:
            keep = keep & ~_fit(negative_mask)
        
        # A positive object joins only when the surface already touches it.
        # Unioning it on every recolor painted that object with the wall.
        if positive_query:
            try:
                positive_mask = masker.generate_mask(photo_image, positive_query)
            except Exception:
                positive_mask = None
            
            if positive_mask is not None:
                positive = _fit(positive_mask)
                if int((positive & keep).sum()) >= 48:
                    keep = keep | positive
        
        # Additional protection: ensure we don't leave isolated small patches
        if int(keep.sum()) < max(48, int(subject_mask.sum()) * 0.10):
            return keep
            
        return keep

    def _head_with_its_hair(
        self, image: Image.Image, head_zone: Image.Image,
        faces, masker, subject_mask: Optional[Image.Image] = None,
    ) -> Optional[Image.Image]:
        """Cabeza medida + el pelo que cuelga de ella (general).

        La elipse de la cara no llega a las sienes ni a la nuca. Para una
        edición de apariencia anclada a la cabeza el agujero tiene que cubrir
        el pelo real de ESA cabeza; si no, el pelo que sobresale queda fuera
        del agujero y del pegado y deja rastros (edit_1795544625, 19:23).
        El pelo se mide (CLIPSeg) y se queda solo el que pertenece a esta
        cabeza; las demás cabezas de la foto se restan siempre.
        """
        if head_zone is None or masker is None:
            return head_zone
        try:
            from roop.img_editor.element_selection import load_settings

            edit_config = load_settings()["edit"]
            head_config = edit_config["head_measurement"]
            silhouette_config = edit_config["measured_silhouette"]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"[ImgEditor] Configuración de silueta no disponible: {exc}", flush=True)
            return head_zone
        # Bound mask math on large photos; restore the mask at source size.
        long_side = max(image.size)
        work_side = int(silhouette_config["work_side"])
        if work_side <= 0:
            raise ValueError("edit.measured_silhouette.work_side must be positive")
        if long_side > work_side:
            scale = float(work_side) / float(long_side)
            work_size = (
                max(1, int(round(image.width * scale))),
                max(1, int(round(image.height * scale))),
            )
            small_faces = []
            for face in faces or []:
                box = tuple(float(value) * scale for value in face.bbox)
                scaled = SimpleNamespace(bbox=box)
                landmarks = getattr(face, "kps", None)
                if landmarks is not None:
                    scaled.kps = np.asarray(landmarks, dtype=np.float32) * scale
                if getattr(face, "det_score", None) is not None:
                    scaled.det_score = face.det_score
                small_faces.append(scaled)
            small_head_zone = head_zone.resize(work_size, Image.Resampling.NEAREST)
            small_image = image.resize(work_size, Image.Resampling.BOX)
            result = self._head_with_its_hair(
                small_image, small_head_zone, small_faces, masker,
                subject_mask.resize(work_size, Image.Resampling.NEAREST)
                if subject_mask is not None else None,
            )
            if result is None:
                return head_zone
            return result.resize(image.size, Image.Resampling.NEAREST)
        try:
            size = image.size
            head = np.asarray(
                head_zone.convert("L").resize(size, Image.Resampling.NEAREST)
            ) >= 96
            if int(head.sum()) < 48:
                return head_zone
            try:
                hair_img = masker.generate_mask(image, head_config["hair_query"])
            except Exception:
                hair_img = None
            hair = (
                np.asarray(hair_img.convert("L").resize(size, Image.Resampling.NEAREST)) >= 96
                if hair_img is not None else np.zeros_like(head)
            )
            ys, xs = np.where(head)
            span = max(
                int(ys.max() - ys.min() + 1), int(xs.max() - xs.min() + 1),
            )
            # Alcance: la cabeza medida. El pelo cuelga junto a ella.
            reach = cv2.dilate(
                head.astype(np.uint8),
                cv2.getStructuringElement(
                    cv2.MORPH_ELLIPSE,
                    (max(9, int(span * 0.45)) | 1,) * 2,
                ),
            ) > 0
            zone = hair & reach
            count, labels, stats, _ = cv2.connectedComponentsWithStats(
                zone.astype(np.uint8), connectivity=8,
            )
            # Los otros cabezas de la foto.
            other_heads = []
            for face in self._credible_faces(faces) if faces else []:
                om = self._head_mask_from_faces(image, [face])
                if om is None:
                    continue
                own = np.asarray(
                    om.convert("L").resize(size, Image.Resampling.NEAREST)
                ) >= 96
                if float((own & head).sum()) / max(1, int(own.sum())) >= head_config["own_head_overlap_fraction"]:
                    continue
                other_heads.append(own)
            kept = np.zeros(zone.shape, dtype=bool)
            for index in range(1, count):
                if int(stats[index, cv2.CC_STAT_AREA]) < 24:
                    continue
                piece = labels == index
                own_overlap = int((piece & head).sum())
                # Tiene que pertenecer a ESTA cabeza: al menos 15 % del
                # mechón cae sobre la elipse de la cabeza.
                if own_overlap / max(1, int(piece.sum())) < 0.15:
                    continue
                # Y no puede ser de otra cabeza.
                blocked = False
                for oh in other_heads:
                    if int((piece & oh).sum()) / max(1, int(piece.sum())) >= 0.15:
                        blocked = True
                        break
                if blocked:
                    continue
                kept |= piece
            print(
                "[ImgEditor] Cabeza + su pelo medido en la zona "
                f"(+{int(kept.sum())} px); las demás cabezas quedan fuera",
                flush=True,
            )
            measured = head | kept
            refined = self._refine_head_silhouette(
                image, measured, kept, head, faces, masker, head_config,
                silhouette_config, subject_mask,
            )
            return Image.fromarray(
                ((refined if refined is not None else measured).astype(np.uint8) * 255), "L",
            )
        except Exception as exc:
            print(f"[ImgEditor] Pelo de la cabeza no medido: {exc}", flush=True)
            return head_zone

    def _refine_head_silhouette(
        self, image: Image.Image, candidate: np.ndarray, hair: np.ndarray,
        head: np.ndarray, faces, masker, head_settings: dict,
        silhouette_settings: dict, subject_mask: Optional[Image.Image] = None,
    ) -> Optional[np.ndarray]:
        """Keep the visible head and hair, excluding room inside the ellipse.

        The face detector's broad ellipse is only a probable region. The
        segmenter's face and the selected person's hair anchor GrabCut to
        pixels in this photo; the model never receives the surrounding wall as
        an editable head. If the anchors fail, the caller keeps its old mask.
        """
        if not faces:
            return None
        height, width = candidate.shape
        try:
            face_mask = masker.generate_mask(image, head_settings["face_query"])
        except Exception:
            face_mask = None
        visible = (
            np.asarray(face_mask.convert("L").resize(
                (width, height), Image.Resampling.NEAREST,
            )) >= 96
            if face_mask is not None else np.zeros_like(candidate)
        )
        count, labels, stats, _ = cv2.connectedComponentsWithStats(
            visible.astype(np.uint8), connectivity=8,
        )
        matches = []
        for face in self._credible_faces(faces):
            own_mask = self._head_mask_from_faces(image, [face])
            if own_mask is None:
                continue
            own = np.asarray(own_mask.convert("L")) >= 96
            own_overlap = float((own & head).sum()) / max(1, int((own | head).sum()))
            if own_overlap < head_settings["own_head_overlap_fraction"]:
                continue
            matches.append((own_overlap, own))
        if not matches:
            return None
        _score, selected_head = max(matches, key=lambda item: item[0])
        face_seed = np.zeros_like(candidate)
        for index in range(1, count):
            if int(stats[index, cv2.CC_STAT_AREA]) < head_settings["min_face_seed_pixels"]:
                continue
            piece = labels == index
            overlap = int((piece & selected_head & head).sum())
            if overlap >= head_settings["min_face_seed_pixels"]:
                face_seed |= piece & selected_head & candidate
        if not face_seed.any() and subject_mask is not None:
            measured_subject = np.asarray(subject_mask.convert("L").resize(
                (width, height), Image.Resampling.NEAREST,
            )) >= 96
            face_seed = measured_subject & selected_head & head
        seed = face_seed | hair
        if not seed.any():
            return None
        return self._refine_measured_silhouette(
            image, candidate, seed, silhouette_settings,
        )

    @staticmethod
    def _refine_measured_silhouette(
        image: Image.Image, candidate: np.ndarray, seed: np.ndarray,
        settings: dict,
    ) -> Optional[np.ndarray]:
        """Constrain a broad candidate to the photographed surface it contains.

        The caller supplies the proposed editable region and actual measured
        foreground pixels. This operation knows no object type or edit words;
        callers must use it only when the requested change stays on the
        photographed surface. Pose, insertion and removal need their original
        structural region because new pixels may lie outside that surface.
        """
        if candidate.shape != seed.shape or not seed.any():
            return None
        seed_size = int(settings["seed_erosion_size"])
        sure = cv2.erode(
            seed.astype(np.uint8), np.ones((seed_size, seed_size), np.uint8),
        ) > 0
        if not sure.any():
            return None
        seed_ys, seed_xs = np.where(seed)
        seed_span = max(
            int(seed_xs.max() - seed_xs.min() + 1),
            int(seed_ys.max() - seed_ys.min() + 1),
        )
        hull = cv2.convexHull(
            np.column_stack((seed_xs, seed_ys)).astype(np.int32),
        )
        envelope = np.zeros(candidate.shape, dtype=np.uint8)
        cv2.fillConvexPoly(envelope, hull, 1)
        envelope_radius = max(1, int(round(
            seed_span * settings["seed_envelope_fraction"],
        )))
        envelope_kernel = cv2.getStructuringElement(
            cv2.MORPH_ELLIPSE,
            (envelope_radius * 2 + 1, envelope_radius * 2 + 1),
        )
        envelope = cv2.dilate(envelope, envelope_kernel) > 0
        reach = max(1, int(round(max(image.size) * settings["reach_fraction"])))
        kernel = cv2.getStructuringElement(
            cv2.MORPH_ELLIPSE, (reach * 2 + 1, reach * 2 + 1),
        )
        allowed = (cv2.dilate(candidate.astype(np.uint8), kernel) > 0) & envelope
        grab = np.full(candidate.shape, cv2.GC_PR_BGD, dtype=np.uint8)
        grab[allowed] = cv2.GC_PR_FGD
        grab[~allowed] = cv2.GC_BGD
        grab[sure] = cv2.GC_FGD
        bgr = cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2BGR)
        cv2.grabCut(
            bgr, grab, None, np.zeros((1, 65), np.float64),
            np.zeros((1, 65), np.float64),
            int(settings["grabcut_iterations"]), cv2.GC_INIT_WITH_MASK,
        )
        found = np.isin(grab, (cv2.GC_FGD, cv2.GC_PR_FGD)) | seed
        count, labels, _, _ = cv2.connectedComponentsWithStats(
            found.astype(np.uint8), connectivity=8,
        )
        keep = np.zeros_like(found)
        for index in range(1, count):
            piece = labels == index
            if (piece & seed).any():
                keep |= piece
        keep &= candidate | seed
        print(
            f"[ImgEditor] Silueta medida: {int(candidate.sum())}"
            f" -> {int(keep.sum())} px; fondo de la región excluido",
            flush=True,
        )
        return keep

    def _refine_measured_surface(
        self, image: Image.Image, candidate: Image.Image,
        measured: Image.Image,
    ) -> Optional[Image.Image]:
        """Refine an expanded region using the surface measured in this photo."""
        from roop.img_editor.element_selection import load_settings

        settings = load_settings()["edit"]["measured_silhouette"]
        work_side = int(settings["work_side"])
        if work_side <= 0:
            raise ValueError("edit.measured_silhouette.work_side must be positive")
        scale = min(1.0, float(work_side) / float(max(image.size)))
        work_size = (
            max(1, int(round(image.width * scale))),
            max(1, int(round(image.height * scale))),
        )
        small_image = image.resize(work_size, Image.Resampling.BOX)
        proposed = np.asarray(candidate.convert("L").resize(
            work_size, Image.Resampling.NEAREST,
        )) > 128
        seed = np.asarray(measured.convert("L").resize(
            work_size, Image.Resampling.NEAREST,
        )) > 128
        seed &= proposed
        if not seed.any():
            return None
        if not (proposed & ~seed).any():
            radius = max(1, int(round(max(work_size) * settings["reach_fraction"])))
            kernel = cv2.getStructuringElement(
                cv2.MORPH_ELLIPSE, (radius * 2 + 1, radius * 2 + 1),
            )
            proposed = cv2.dilate(seed.astype(np.uint8), kernel) > 0
        try:
            refined = self._refine_measured_silhouette(
                small_image, proposed, seed, settings,
            )
        except cv2.error as exc:
            print(f"[ImgEditor] Refinamiento visual no disponible: {exc}", flush=True)
            return None
        if refined is None:
            return None
        scaled = Image.fromarray(refined.astype(np.uint8) * 255, "L").resize(
            image.size, Image.Resampling.NEAREST,
        )
        sigma = float(settings["edge_feather_sigma"])
        if sigma <= 0:
            return scaled
        soft = cv2.GaussianBlur(np.asarray(scaled), (0, 0), sigma)
        return Image.fromarray(soft, "L")

    def _head_mask_from_faces(self, image: Image.Image, faces) -> Optional[Image.Image]:
        """Create a union of head-only masks from detected faces.

        This is a neutral visual candidate set: it does not decide *which*
        person the request names. The image-edit model receives the prompt and
        can choose among the editable heads, while the rest of the photo stays
        outside the inpaint region.
        """
        try:
            if not faces:
                return None
            w, h = image.size
            head = np.zeros((h, w), dtype=np.uint8)
            for face_obj in faces:
                x1, y1, x2, y2 = [float(v) for v in face_obj.bbox]
                fw, fh = max(1.0, x2 - x1), max(1.0, y2 - y1)
                cx = int(round((x1 + x2) * 0.5))
                # v5.1636: la elipse 0.88 x 1.35 centrada en y1+0.22fh
                # cubría la mitad de la foto en primeros planos y engullía
                # la cabeza vecina (medido 2026-12-26: 51,4% -> 60,9% del
                # cuadro; la mujer quedaba dentro de la máscara del hombre).
                # El ancho cubre sienes y orejas, el alto llega al pelo
                # superior y baja al cuello; la nuca sigue en su lóbulo
                # geométrico. La protección medida se resta de la máscara
                # editable en _complete_localized_region_mask.
                cy = int(round(y1 + fh * 0.27))
                rx = max(2, int(round(fw * 0.80)))
                ry = max(2, int(round(fh * 1.00)))
                cv2.ellipse(head, (cx, cy), (rx, ry), 0, 0, 360, 255, thickness=-1)

                # A frontal ellipse leaves the posterior hairline/nape out on
                # profiles.  Infer the back side from the face landmarks: the
                # nose shifts toward the visible/front side, so the opposite
                # side receives a small lateral lobe.  This is geometric only;
                # it has no dependency on the wording of the edit request.
                try:
                    kps = np.asarray(getattr(face_obj, "kps", None), dtype=np.float32)
                    if kps.shape[0] >= 3 and kps.shape[1] >= 2:
                        eye_center_x = float((kps[0, 0] + kps[1, 0]) * 0.5)
                        nose_offset = float(kps[2, 0] - eye_center_x)
                        if abs(nose_offset) >= fw * 0.04:
                            back_dir = -1 if nose_offset > 0 else 1
                            nape_cx = int(round(cx + back_dir * fw * 0.48))
                            nape_cy = int(round(y1 + fh * 0.42))
                            nape_rx = max(2, int(round(fw * 0.50)))
                            nape_ry = max(2, int(round(fh * 0.55)))
                            cv2.ellipse(
                                head,
                                (nape_cx, nape_cy),
                                (nape_rx, nape_ry),
                                0, 0, 360, 255,
                                thickness=-1,
                            )
                except Exception:
                    # Bboxes alone remain a valid fallback for detectors that
                    # do not provide five facial landmarks.
                    pass
            if not head.any():
                return None
            head = cv2.GaussianBlur(head, (31, 31), 0)
            return Image.fromarray(head).convert("L")
        except Exception as exc:
            print(f"[ImgEditor] Máscaras de cabezas candidatas omitidas: {exc}", flush=True)
            return None

    @staticmethod
    def _crop_focal_context(
        image: Image.Image, mask: Image.Image, max_area: float = 0.35, report: bool = True,
    ):
        """Return a padded local crop and its mask, or None when not measurable.

        The crop is derived only from non-zero mask geometry.  It lets an EDIT
        model work on a local visual region rather than regenerate the whole
        photo and then trying to put it back together afterwards.
        """
        try:
            arr = np.asarray(mask.convert("L"))
            # La máscara se difumina para componer sin costuras. Sus píxeles
            # débiles no son la región editable: al usarlos como bbox el crop
            # de una cabeza llegó a abarcar 553x533 de una foto 800x533.
            # Solo el núcleo opaco puede decidir los límites del trabajo local.
            ys, xs = np.where(arr >= 160)
            if not len(xs) or not len(ys):
                return None
            x1, x2 = int(xs.min()), int(xs.max()) + 1
            y1, y2 = int(ys.min()), int(ys.max()) + 1
            bw, bh = max(1, x2 - x1), max(1, y2 - y1)
            # Start with context, then shrink only the CONTEXT if a close-up
            # would exceed the local area cap. The opaque editable head stays
            # untouched; rejecting a valid close-up or expanding to the full
            # scene both lose the user's intended local edit.
            iw, ih = image.size
            for context in (0.35, 0.25, 0.15, 0.05, 0.0):
                pad_x = max(8, int(round(bw * context))) if context else 0
                pad_y = max(8, int(round(bh * context))) if context else 0
                box = (
                    max(0, x1 - pad_x), max(0, y1 - pad_y),
                    min(iw, x2 + pad_x), min(ih, y2 + pad_y),
                )
                if box[2] - box[0] < 8 or box[3] - box[1] < 8:
                    return None
                crop_area = (box[2] - box[0]) * (box[3] - box[1])
                if crop_area <= iw * ih * max_area:
                    if context < 0.35 and report:
                        print(
                            f"[ImgEditor] Contexto focal ajustado a {context:.0%} "
                            f"(crop={crop_area / (iw * ih):.1%} de la foto)", flush=True
                        )
                    return image.crop(box), mask.crop(box).convert("L"), box
            if report:
                print(
                    f"[ImgEditor] Crop focal rechazado: el núcleo ocupa más del {max_area:.0%} de la foto",
                    flush=True,
                )
            return None
        except Exception:
            return None

    @staticmethod
    def _scale_kontext_focal_reference(image: Image.Image) -> Image.Image:
        """Give a small measured crop the configured focal sampling budget."""
        from roop.img_editor.element_selection import load_settings
        maximum = int(load_settings()["edit"]["maximum_reference_side"])
        if maximum < 1:
            raise ValueError("La resolución focal de Kontext debe ser positiva")
        longest = max(image.size)
        if longest >= maximum:
            return image
        scale = maximum / longest
        return image.resize(
            (max(1, int(round(image.width * scale))),
             max(1, int(round(image.height * scale)))),
            Image.Resampling.LANCZOS,
        )

    def _appearance_work_region(
        self, image: Image.Image, mask: Optional[Image.Image],
        person: Optional[Image.Image] = None,
    ):
        """Sample around a measured region without letting the mask be the sample.

        LongCat paints an inpaint hole gray before sampling. On a 400x600 photo
        the measured head was a 101x161 crop, the gray hole was most of that
        crop, and the model left the disk (edit_1790788517.png, mean 126).
        The window keeps the photo around the mask. Its area follows the same
        1MP canvas LongCat already normalizes to, and the mask stays within the
        configured crop_max_area cap _crop_focal_context uses. The paste still writes
        only the measured mask.

        2026-10-03: cuando se pasa la persona, la ventana no puede recortarla.
        En fast_1790845644.png la persona medida ocupa el 99% del cuadro
        (bbox (0,8,1248,832)), asi que abrir solo un recorte deja la cabeza
        entera fuera de contexto y Turbo la recompone girada (bath_real3/4/5);
        con la foto completa como contexto la geometria se conserva con la
        misma mascara (bath_fw1/bath_fw2, 6.4% de pixeles cambiados). Lo que
        se escribe lo decide la mascara medida, no la ventana.
        """
        if mask is None:
            return image, mask, None
        from roop.img_editor.element_selection import load_settings
        max_area = float(load_settings()["edit"].get("crop_max_area", 0.35))
        focal = self._crop_focal_context(image, mask, max_area=max_area)
        if focal is None:
            return image, mask, None
        arr = np.asarray(mask.convert("L"))
        opaque = arr >= 160
        ys, xs = np.where(opaque)
        if not len(xs):
            return image, mask, None
        iw, ih = image.size
        photo_area = max(1, iw * ih)
        core_area = int(opaque.sum())
        area_cap = max_area
        # 2026-10-01: el suelo de 1 MP hacia que TODA foto por debajo de
        # 1048576 px abriera la foto entera y el pegado compusiera una escena
        # regenerada sobre el original (edit_1790845755). El suelo sigue
        # valiendo: da pixeles al sampler pero como mucho la mitad de la foto.
        # El límite de área usa crop_max_area de la configuración (default 0.35).
        sampler_area = min(1024 * 1024, int(photo_area * 0.5))
        person_box = None
        if person is not None:
            parr = np.asarray(person.convert("L"))
            pys, pxs = np.where(parr >= 160)
            if len(pxs):
                person_box = (
                    int(pxs.min()), int(pys.min()),
                    int(pxs.max()) + 1, int(pys.max()) + 1,
                )
                person_area = max(
                    1, (person_box[2] - person_box[0]) * (person_box[3] - person_box[1])
                )
                sampler_area = min(
                    1024 * 1024, max(sampler_area, person_area)
                )
        target_area = min(
            photo_area,
            max(sampler_area, int(core_area / area_cap)),
        )
        if target_area >= photo_area * 0.98:
            box = (0, 0, iw, ih)
        else:
            aspect = iw / float(ih)
            win_h = max(1.0, (target_area / aspect) ** 0.5)
            win_w = target_area / win_h
            cx = (float(xs.min()) + float(xs.max()) + 1.0) / 2.0
            cy = (float(ys.min()) + float(ys.max()) + 1.0) / 2.0
            x1 = int(round(cx - win_w / 2.0))
            y1 = int(round(cy - win_h / 2.0))
            x2 = int(round(x1 + win_w))
            y2 = int(round(y1 + win_h))
            if x1 < 0:
                x2 -= x1
                x1 = 0
            if y1 < 0:
                y2 -= y1
                y1 = 0
            if x2 > iw:
                x1 -= x2 - iw
                x2 = iw
            if y2 > ih:
                y1 -= y2 - ih
                y2 = ih
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(iw, x2), min(ih, y2)
            if person_box is not None:
                # La persona medida tiene que caber entera en la ventana.
                x1, y1 = min(x1, person_box[0]), min(y1, person_box[1])
                x2, y2 = max(x2, person_box[2]), max(y2, person_box[3])
            tx1, ty1, tx2, ty2 = [int(v) for v in focal[2]]
            x1, y1 = min(x1, tx1), min(y1, ty1)
            x2, y2 = max(x2, tx2), max(y2, ty2)
            box = (max(0, x1), max(0, y1), min(iw, x2), min(ih, y2))
        work = image.crop(box)
        work_mask = mask.crop(box).convert("L")
        covered = float((np.asarray(work_mask) >= 160).mean()) if work_mask.size else 1.0
        if box == (0, 0, iw, ih):
            print(
                f"[ImgEditor] Muestra la foto completa {iw}x{ih}; "
                f"la zona medida ocupa {covered:.1%} y el resto de la muestra es la foto",
                flush=True,
            )
        else:
            print(
                f"[ImgEditor] Región medida a {work.size[0]}x{work.size[1]} "
                f"con la foto alrededor ({covered:.1%} de máscara); "
                "fuera de esa ventana no entra",
                flush=True,
            )
        return work, work_mask, box

    def _changed_zone_on_subject(
        self,
        generated: Image.Image,
        original_crop: Image.Image,
        subject_mask: Image.Image,
    ) -> Optional[Image.Image]:
        try:
            gen = generated.convert("RGB")
            orig = original_crop.convert("RGB")
            if gen.size != orig.size:
                gen = gen.resize(orig.size, Image.Resampling.LANCZOS)
            gen_arr = np.asarray(gen, dtype=np.int16)
            orig_arr = np.asarray(orig, dtype=np.int16)
            # The strongest channel response is the most sensitive way to see
            # a change that is real in at least one band (dark hair on light
            # skin moves blue and green more than red).
            delta = np.abs(gen_arr - orig_arr).max(axis=2)
            subject = np.asarray(
                subject_mask.convert("L").resize(orig.size, Image.Resampling.BILINEAR)
            )
            # El umbral sale de la DISTRIBUCION REAL del cambio dentro del sujeto, no
            # de una constante. Un 8 fijo descartaba las ediciones sutiles
            # (el pelo que se aclara, la piel que se suaviza, un verde que
            # vira a gris) y las devolvia al pegado viejo con su elipse. Medir
            # el ruido FUERA del sujeto tampoco servia: cuando el modelo
            # reescribe el fondo, ese "ruido" es enorme y el umbral
            # inutilizable.
            # Dentro del sujeto la respuesta es una mezcla de dos grupos: el
            # repintado sin registrar (textura y sombreado, respuesta baja) y
            # la edicion pedida (respuesta alta). Otsu separa los dos sin
            # ningun parametro, asi que el mismo criterio sirve para pelo,
            # ropa, color u objeto anadido: lo unico que decide es la foto.
            inside_delta = delta[subject >= 96].astype(np.uint8)
            if inside_delta.size == 0:
                return None
            strong = float(np.percentile(inside_delta, 98.0))
            if strong < 4.0:
                print(
                    f"[ImgEditor] Cambio medido maximo {strong:.1f} niveles: "
                    "no hay edicion perceptible sobre el sujeto",
                    flush=True,
                )
                return None
            threshold = _otsu_threshold(inside_delta.reshape(-1))
            threshold = float(max(3.0, min(threshold, strong)))
            changed = (delta >= threshold) & (subject >= 96)
            share = float(changed.sum()) / max(1, int((subject >= 96).sum()))
            print(
                f"[ImgEditor] Cambio medido sobre el sujeto: maximo "
                f"{strong:.0f} niveles, umbral Otsu={threshold:.0f}, "
                f"respuesta en {share:.1%} del sujeto",
                flush=True,
            )
            if not changed.any():
                return None
            # A sampled face is never perfectly registered: the model moves
            # skin texture and shading across the whole crop. Keeping every
            # isolated responding pixel would feather the entire subject and
            # bring the translucent rectangle back, so only the connected
            # regions that carry a real edit are kept. The size filter is
            # relative to the measured subject, never an absolute shape.
            count, labels, stats, _ = cv2.connectedComponentsWithStats(
                changed.astype(np.uint8), connectivity=8,
            )
            subject_area = int((subject >= 96).sum())
            if count <= 1 or subject_area <= 0:
                return None
            # Un cambio de baja intensidad reparte su respuesta en manchas
            # pequenas (una piel que se suaviza responde pixel a pixel), y un
            # filtro de tamano las tiraria todas. El piso del filtro baja a
            # un|area del sujeto| cuando la respuesta es debil, para que una
            # edicion sutil se conserve completa en vez de pegar un parche
            # translucido.
            responding = delta[(subject >= 96) & changed]
            weak = float(np.percentile(responding, 50.0)) if responding.size else 0.0
            peak = float(np.percentile(responding, 98.0)) if responding.size else 0.0
            if peak > 0 and weak < 0.5 * peak:
                share = 0.004
            else:
                share = 0.02
            minimum = max(24, int(subject_area * share))
            selected = np.zeros(changed.shape, dtype=bool)
            kept = 0
            for index in range(1, count):
                area = int(stats[index, cv2.CC_STAT_AREA])
                if area >= minimum:
                    selected |= labels == index
                    kept += 1
            if not kept:
                return None
            # Cierra los huecos que abrio el sombreado del propio modelo, y
            # anade un margen pequeño medido sobre el sujeto. Sin este margen
            # el borde del cambio queda sin editar y se ve una orla del color
            # viejo. El margen es una fraccion del sujeto, no una forma.
            margin = max(2, int(round(min(selected.shape) * 0.02)))
            grow = cv2.getStructuringElement(
                cv2.MORPH_ELLIPSE, (margin * 2 + 1, margin * 2 + 1),
            )
            grown = cv2.dilate(selected.astype(np.uint8), grow) > 0
            # Close the gaps the model's own shading opened inside the edited
            # region, then feather over that outline. The dilation is a small
            # fraction of the measured zone itself.
            radius = max(2, int(round(min(selected.shape) * 0.012)))
            kernel = cv2.getStructuringElement(
                cv2.MORPH_ELLIPSE, (radius * 2 + 1, radius * 2 + 1),
            )
            closed = cv2.morphologyEx(
                selected.astype(np.uint8), cv2.MORPH_CLOSE, kernel,
            ) > 0
            # v5.1212 (Fix G): una eliminación se sale de la silueta. El pelo
            # que cuelga contra el fondo es de la persona pero el segmentador
            # lo deja fuera; la generación lo quita (calva) y un pegado
            # recortado al sujeto dejaba los mechones viejos dibujados sobre
            # el fondo (edit_1792096645 y edit_1792096853: arco de pelo sobre
            # la cortina). Esos píxeles entran en la zona cuando coinciden
            # tres hechos medidos: el mismo cambio Otsu, contacto con el
            # cambio ya retenido en el sujeto y un color ORIGINAL igual al
            # del material que la edición retiró (mediana del original bajo
            # el cambio retenido). Una pared reescrita conserva su propio
            # color original y queda fuera.
            subject_on = subject >= 96
            outside_change = (delta >= threshold) & ~subject_on
            base_zone = closed & grown & subject_on
            extension = np.zeros(changed.shape, dtype=bool)
            if outside_change.any() and int(base_zone.sum()) >= 48:
                removed = np.median(orig_arr[base_zone].reshape(-1, 3), axis=0)
                color_d = np.linalg.norm(
                    orig_arr.astype(np.float32) - removed.astype(np.float32),
                    axis=2,
                )
                # El alcance es la propia extensión del cambio medido (su
                # bbox), no una forma inventada: lo que cuelga de la cabeza
                # vive junto a ella.
                ys_b, xs_b = np.where(base_zone)
                span_b = max(
                    int(ys_b.max() - ys_b.min() + 1),
                    int(xs_b.max() - xs_b.min() + 1),
                )
                reach = cv2.distanceTransform(
                    (~base_zone).astype(np.uint8), cv2.DIST_L2, 3,
                )
                near = reach <= span_b
                # Dos hechos medidos, cada uno cobrando su caso (2026-10-15):
                # 1) el anillo exterior tiene que medir un «otro» grupo: si
                #    todo lo que rodea al cambio es del mismo tono que el
                #    material (escenas sin persona dibujada, blanco sobre
                #    blanco), no hay material colgado medible y no se extiende
                #    nada;
                # 2) para entrar se exige el tono EXACTO del material (misma
                #    separación plana de 18 que aplica «solo el color del pico»
                #    en _complete_request_surface): el limite a mitad de camino
                #    admite un fondo del mismo rango que el material cuando la
                #    zona medida ya contiene pixeles de fondo (24094 px de
                #    fondo entraban en el escenario del zapato). El pelo que
                #    cuelga de una cabeza comparte su tono píxel a píxel.
                ring = near & ~base_zone
                same_limit = _same_color_limit(color_d, base_zone, ring)
                if same_limit is not None:
                    close = color_d <= 18.0
                    count_e, labels_e = cv2.connectedComponents(
                        (base_zone | (outside_change & close & near)).astype(np.uint8),
                        connectivity=8,
                    )
                    inside_labels = labels_e[base_zone]
                    inside_labels = inside_labels[inside_labels > 0]
                    if count_e > 1 and inside_labels.size:
                        touching = np.isin(labels_e, np.unique(inside_labels))
                        extension = (
                            outside_change & close & touching & near
                        )
                        if int(extension.sum()) < 48:
                            extension = np.zeros(changed.shape, dtype=bool)
                        else:
                            print(
                                "[ImgEditor] Cambio medido fuera de la silueta: "
                                f"{int(extension.sum())} px del material retirado "
                                "entran en la zona; el fondo de otro color queda fuera",
                                flush=True,
                            )
            zone = np.where(base_zone | extension, 255, 0).astype(np.uint8)
            coverage = float((zone >= 160).mean())
            print(
                f"[ImgEditor] Zona pegada medida sobre el sujeto: "
                f"{coverage:.1%} del recorte ({kept} region(es) con cambio real)",
                flush=True,
            )
            return Image.fromarray(zone, "L")
        except Exception as exc:
            print(f"[ImgEditor] Zona de cambio no medida: {exc}", flush=True)
            return None

    def _integrate_local_generation(
        self, source: Image.Image, generated: Image.Image,
        mask: Image.Image, box, limit_mask: Optional[Image.Image] = None,
        keep_measured_mask: bool = False,
        exact_paste: bool = False,
        expand_head_support: bool = False, source_faces=(),
    ) -> Image.Image:
        """Paste the edited sample back onto the original photo.

        The generator still receives the full measured focus. Only the part
        that sits on the already measured subject is written back, so the
        photo behind that focus stays as it was. When the focus is already
        the region the segmenter assigned to the request, that region is
        pasted whole: the strongest pixel spike is not a substitute for it.
        """
        x1, y1, x2, y2 = [int(v) for v in box]
        crop_w, crop_h = x2 - x1, y2 - y1
        if crop_w < 2 or crop_h < 2:
            return source.convert("RGB")
        edited = generated.convert("RGB")
        # La máscara se necesita ANTES de medir nitidez: el déficit del parche
        # se mide dentro de la zona que se va a pegar, no en todo el recorte.
        # En un recorte 2774x2293 dominado por pared lisa, la varianza global
        # daba parche 5 vs original 9 y el «120 % de fuente» ocultaba que la
        # cabeza iba a una fracción de la textura real de la cara.
        local_mask = mask.convert("L")
        if local_mask.size != source.size:
            local_mask = local_mask.resize(source.size, Image.Resampling.BILINEAR)
        protected_heads = None
        head_feather_px = None
        if expand_head_support:
            from roop.img_editor.element_selection import load_settings

            settings = load_settings()["edit"]["head_measurement"]
            growth = float(settings["paste_support_growth_fraction"])
            feather = float(settings["paste_edge_feather_fraction"])
            if not (0.0 < growth < 0.5 and 0.0 < feather < 0.5):
                raise ValueError("head paste growth and feather fractions must be between 0 and 0.5")
            measured = np.asarray(local_mask) >= 96
            if measured.any():
                ys, xs = np.where(measured)
                span = max(int(np.ptp(xs)) + 1, int(np.ptp(ys)) + 1)
                radius = max(1, int(round(span * growth)))
                kernel = cv2.getStructuringElement(
                    cv2.MORPH_ELLIPSE, (radius * 2 + 1, radius * 2 + 1),
                )
                x0 = max(0, int(xs.min()) - radius)
                y0 = max(0, int(ys.min()) - radius)
                x3 = min(source.width, int(xs.max()) + radius + 1)
                y3 = min(source.height, int(ys.max()) + radius + 1)
                grown = np.zeros_like(measured)
                grown[y0:y3, x0:x3] = cv2.dilate(
                    measured[y0:y3, x0:x3].astype(np.uint8), kernel,
                ) > 0
                protected_heads = np.zeros_like(grown)
                face_regions = []
                for face in source_faces or ():
                    other = self._head_mask_from_faces(source, [face])
                    if other is None:
                        continue
                    other_arr = np.asarray(other.convert("L")) >= 96
                    face_regions.append((int((other_arr & measured).sum()), other_arr))
                if face_regions:
                    chosen_index = max(
                        range(len(face_regions)),
                        key=lambda index: face_regions[index][0],
                    )
                    if face_regions[chosen_index][0] > 0:
                        chosen = face_regions[chosen_index][1]
                        same_head_iou = float(settings["paste_same_head_iou_fraction"])
                        if not 0.0 < same_head_iou <= 1.0:
                            raise ValueError("head paste same-head IoU must be in (0, 1]")
                        for index, (_, other_arr) in enumerate(face_regions):
                            if index == chosen_index:
                                continue
                            iou = float((chosen & other_arr).sum()) / max(
                                1, int((chosen | other_arr).sum()),
                            )
                            if iou < same_head_iou:
                                protected_heads |= other_arr
                        if limit_mask is not None:
                            # A measured head silhouette can omit an attached
                            # upper accessory. Follow the photographed person
                            # above the face, bounded by this head's geometry,
                            # so the model's removal can cover the old outline.
                            upper_fraction = float(settings["paste_upper_subject_fraction"])
                            subject_growth = float(settings["paste_upper_subject_growth_fraction"])
                            if not (0.0 < upper_fraction < 0.5 and 0.0 < subject_growth < 0.2):
                                raise ValueError("head upper support fractions out of range")
                            upper_radius = max(1, int(round(span * subject_growth)))
                            upper_kernel = cv2.getStructuringElement(
                                cv2.MORPH_ELLIPSE,
                                (upper_radius * 2 + 1, upper_radius * 2 + 1),
                            )
                            ceiling = int(ys.min() + (ys.max() - ys.min()) * upper_fraction)
                            ux0 = max(0, int(xs.min()) - upper_radius)
                            ux3 = min(source.width, int(xs.max()) + upper_radius + 1)
                            uy0 = max(0, int(ys.min()) - upper_radius)
                            uy3 = min(source.height, ceiling + 1)
                            # Dilate only around this head. Full-frame int64
                            # coordinate grids and dilation were expensive on
                            # multi-megapixel photos without improving the ROI.
                            wx0 = max(0, ux0 - upper_radius)
                            wx3 = min(source.width, ux3 + upper_radius)
                            wy0 = max(0, uy0 - upper_radius)
                            wy3 = min(source.height, uy3 + upper_radius)
                            person_image = limit_mask.convert("L")
                            if person_image.size != source.size:
                                person_image = person_image.resize(
                                    source.size, Image.Resampling.NEAREST,
                                )
                            person_roi = np.asarray(person_image.crop(
                                (wx0, wy0, wx3, wy3),
                            )) >= 96
                            person_roi = cv2.dilate(
                                person_roi.astype(np.uint8), upper_kernel,
                            ) > 0
                            person_upper = person_roi[
                                uy0 - wy0:uy3 - wy0, ux0 - wx0:ux3 - wx0,
                            ]
                            upper = chosen[uy0:uy3, ux0:ux3] & person_upper
                            grown_roi = grown[uy0:uy3, ux0:ux3]
                            added_upper = int((upper & ~grown_roi).sum())
                            grown_roi |= upper
                            if added_upper:
                                print(
                                    "[ImgEditor] Apariencia de cabeza: silueta superior "
                                    f"del sujeto añadida (+{added_upper} px)",
                                    flush=True,
                                )
                grown &= ~protected_heads
                local_mask = Image.fromarray(grown.astype(np.uint8) * 255, "L")
                head_feather_px = max(1, int(round(span * feather)))
                print(
                    f"[ImgEditor] Apariencia de cabeza: soporte de pegado "
                    f"{int(measured.sum())} -> {int(grown.sum())} px "
                    f"(radio {radius}px); otras cabezas protegidas",
                    flush=True,
                )
        local_mask = local_mask.crop((x1, y1, x2, y2))
        if edited.size != (crop_w, crop_h):
            scale_up = max(crop_w / max(1, edited.width), crop_h / max(1, edited.height))
            edited = edited.resize((crop_w, crop_h), Image.Resampling.LANCZOS)
            # 2026-10-01: en fotos grandes la generación llega a ~1 MP y el paste
            # la interpola (medido ×3,38 en 6503x4263): dentro de la máscara la
            # nitidez cae a 0,40x la de la foto de alrededor y la cabeza queda
            # borrosa frente al resto nítido. Compensación medida: igualar la
            # nitidez del parche al recorte original con unsharp, solo con
            # interpolación >1,5x y solo si hay déficit real.
            # 2026-10-10: una sola pasada de sigma 1,5 con tope 0,90 subía
            # 7->16 frente a 402 del recorte (4% de la fuente): el parche
            # seguía tan blando como la ventana translucida que se ve al
            # rededor de la cabeza. El escalado ×3,5 reparte el déficit por
            # bandas (fina, media y gruesa), así que se compensa por bandas
            # con tope por pasada, hasta 70% de la nitidez fuente o 2 rondas.
            # Validado en diagnostics/test_sharpness_fix.py sobre foto real:
            # 8->268 de 424 (63%) con desvío en zonas planas p99=21,6.
            from roop.img_editor.config.editor_selection import load_settings

            sharp_cfg = load_settings()["edit"]["paste_sharpness"]
            if scale_up > float(sharp_cfg["minimum_scale"]):
                try:
                    import cv2 as _cv2

                    region = np.asarray(local_mask) >= int(sharp_cfg["mask_threshold"])
                    if int(region.sum()) < int(sharp_cfg["minimum_region_pixels"]):
                        region = np.ones((crop_h, crop_w), dtype=bool)

                    def measured_sharpness(rgb):
                        gray = _cv2.cvtColor(
                            np.rint(np.clip(rgb, 0, 255)).astype(np.uint8), _cv2.COLOR_RGB2GRAY,
                        )
                        return float(_cv2.Laplacian(gray, _cv2.CV_64F)[region].var())

                    src_sharp = measured_sharpness(np.asarray(source.convert("RGB").crop((x1, y1, x2, y2))))
                    arr = np.asarray(edited, dtype=np.float32)
                    ed_sharp = measured_sharpness(arr)
                    if (src_sharp > float(sharp_cfg["minimum_source_variance"])
                            and ed_sharp < src_sharp * float(sharp_cfg["trigger_ratio"])):
                        ed_initial = ed_sharp
                        target = src_sharp * float(sharp_cfg["target_ratio"])
                        passes_used = 0
                        for _round in range(int(sharp_cfg["rounds"])):
                            for sigma, cap in sharp_cfg["bands"]:
                                if ed_sharp >= target:
                                    break
                                deficit = src_sharp / max(1.0, ed_sharp) - 1.0
                                strength = min(float(cap), float(sharp_cfg["deficit_gain"]) * deficit)
                                if strength < float(sharp_cfg["minimum_strength"]):
                                    continue
                                blur = _cv2.GaussianBlur(arr, (0, 0), float(sigma))
                                candidate = np.clip(arr + strength * (arr - blur), 0, 255)
                                candidate_sharp = measured_sharpness(candidate)
                                if candidate_sharp > target:
                                    # Search using the same quantized gray ROI metric;
                                    # never accept a pass that overshoots its target.
                                    low, high = 0.0, 1.0
                                    delta = candidate - arr
                                    for _ in range(int(sharp_cfg["backtrack_steps"])):
                                        mid = (low + high) / 2.0
                                        if measured_sharpness(arr + mid * delta) <= target:
                                            low = mid
                                        else:
                                            high = mid
                                    candidate = arr + low * delta
                                    candidate_sharp = measured_sharpness(candidate)
                                if candidate_sharp > ed_sharp:
                                    arr, ed_sharp = candidate, candidate_sharp
                                    passes_used += 1
                        edited = Image.fromarray(np.rint(np.clip(arr, 0, 255)).astype(np.uint8))
                        print(
                            f"[ImgEditor] Paste x{scale_up:.2f}: nitidez parche "
                            f"{ed_initial:.0f} -> {ed_sharp:.0f} (original "
                            f"{src_sharp:.0f}, {ed_sharp / max(1.0, src_sharp):.0%} "
                            f"de fuente, {passes_used} pasadas multi; gris/ROI)",
                            flush=True,
                        )
                except Exception as sharp_err:
                    print(f"[ImgEditor] Compensación de nitidez omitida: {sharp_err}", flush=True)
        # A measured request is already the zone to paste. The person locator
        # can be smaller than that zone once the same color continues past it.
        if limit_mask is not None and not keep_measured_mask:
            limit = limit_mask.convert("L")
            if limit.size != source.size:
                limit = limit.resize(source.size, Image.Resampling.BILINEAR)
            limit = limit.crop((x1, y1, x2, y2))
            limited = self._focus_on_measured_subject(local_mask, np.asarray(limit))
            if limited is None:
                return source.convert("RGB")
            local_mask = limited
        else:
            limit = None
        # 2026-10-01 (edit_1790852880.png): componer la elipse de cabeza hacia
        # un parche que el modelo regenero entero produce el rectangulo
        # translucido y la doble cabeza. Un umbral de altura lo tapaba
        # (0,60) devolviendo la foto sin editar, que es el mismo hardcode de
        # forma que el problema.
        # La zona que se pega sale de MEDIR el cambio: los pixeles que el
        # modelo cambio de verdad, recortados al sujeto ya medido. El borde
        # del feather cae sobre el contorno real del cambio (pelo, ropa,
        # gafas), no sobre una elipse inventada. Sirve para cualquier tipo de
        # edicion porque no mira la forma de nada: mira la diferencia entre
        # la generacion y la foto, y donde cae respecto del sujeto medido.
        # Lo que el modelo reescribio fuera del sujeto no entra, asi que el
        # fondo no puede componer un parche translucido.
        subject_arr = np.asarray(local_mask, dtype=np.uint8)
        measured_zone = None
        # v5.1292: aqui habia un atajo `_large_zone` (zona >=15% del recorte
        # -> pegar la mascara entera). Contradice la doctrina v5.1211 del
        # agujero de cabeza («pega el cambio medido, no la mascara entera»),
        # devolvia el parche plano del modelo en toda la cabeza y perdia el
        # material retirado que se sale de la silueta. La medicion ya conserva
        # los cambios grandes y dispersos por si misma (probe [8]).
        if not keep_measured_mask:
            measured_zone = self._changed_zone_on_subject(
                edited, source.crop((x1, y1, x2, y2)), local_mask,
            )
            if measured_zone is not None:
                local_mask = measured_zone
                
        # 2026-10-10: 6px de feather sobre un recorte de 3428px deja el borde
        # del parche durisimo (nitidez 15 pegada contra foto 402) y se ve el
        # rectangulo translucido alrededor de la cabeza. El feather escala con
        # el recorte para que la transicion sea suave en fotos grandes.
        # v5.1263: el feather se basa en el AREA REAL DEL CAMBIO, no en el
        # tamano del recorte. Un recorte grande con un cambio pequeno (cabeza
        # calva, una prenda local) dejaba un halo de 6px alrededor de la zona
        # pegada: el feather mezclaba el borde de la mascara con el fondo
        # original y el resultado tenia un contorno visible. Para cambios
        # pequenos el feather se reduce a 1-2px; para cambios estructurales
        # (cuerpo completo, ropa nueva, fondo) se mantiene la transicion suave.
        local_mask_arr = np.asarray(local_mask.convert("L"))
        change_area = int((local_mask_arr > 0).sum())
        change_ratio = (
            change_area / float(crop_w * crop_h) if crop_w * crop_h > 0 else 0.0
        )
        if head_feather_px is not None:
            soft = self._feather_mask(local_mask, amount=head_feather_px)
            print(
                f"[ImgEditor] Apariencia de cabeza: transición exterior "
                f"{head_feather_px}px sobre el soporte medido",
                flush=True,
            )
        elif exact_paste or change_ratio < 0.25:
            # v5.1264 apagó el feather a 0px para no dejar el halo exterior.
            # v5.1345 — medido 2026-11-13 («ir sin sujetador», la edición que
            # el usuario vio con el pegote): con 0px el borde del cambio es una
            # línea dura sobre la espalda y la costura se nota. Un feather de
            # 1-2 px, proporcional al cambio y no al recorte, suaviza SOLO el
            # contorno sin atenuar los mechones finos del interior (que era el
            # motivo para apagarlo del todo).
            feather_px = max(1, min(2, int(round(min(crop_w, crop_h) * 0.002))))
            soft = self._feather_mask(local_mask, amount=feather_px)
            print(
                f"[ImgEditor] Pegado con borde suave: {feather_px}px de feather "
                f"({change_ratio:.1%} del recorte); transición mínima en el contorno",
                flush=True,
            )
        else:
            feather_px = max(6, int(min(crop_w, crop_h) * 0.02))
            soft = self._feather_mask(local_mask, amount=feather_px)
            print(
                f"[ImgEditor] Feather paste: {feather_px}px sobre recorte "
                f"{crop_w}x{crop_h}",
                flush=True,
            )
        # The feather is applied around the measured change, so it bleeds a few
        # pixels past it. Those pixels still have to stay inside the subject
        # already located on the photo: an edit that did not ask for a new
        # pose may not write outside the region it was measured on.
        soft_arr = np.asarray(soft)
        keep = subject_arr if limit is None else np.minimum(subject_arr, np.asarray(limit))
        # v5.1212 (Fix G): la zona medida ya incluye el material retirado que
        # se sale de la silueta (delta + contacto + color original medido).
        # Este clip existia para que el feather no escribiera fuera del sujeto;
        # si recorta la zona medida, vuelve a dejar el pelo viejo dibujado
        # sobre el fondo. Lo que la medicion admitio no lo recorta el clip.
        if measured_zone is not None:
            measured_arr = np.asarray(measured_zone, dtype=np.uint8)
            if measured_arr.shape == keep.shape:
                keep = np.maximum(keep, measured_arr)
        if head_feather_px is not None and protected_heads is not None:
            other_crop = protected_heads[y1:y2, x1:x2]
            soft = Image.fromarray(
                np.where(other_crop, 0, soft_arr).astype(np.uint8), "L",
            )
        elif keep.shape[:2] == soft_arr.shape[:2]:
            # This is a paste boundary, not another object segmentation.
            # Otsu separates measured support from its weak rim; zero always
            # remains outside, including when the measured threshold is zero.
            subject_thresh = 0.0
            if keep.size and not np.all(keep == keep[0, 0]):
                subject_thresh, _ = cv2.threshold(
                    keep, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU,
                )
            soft = Image.fromarray(
                np.where(keep > subject_thresh, soft_arr, 0).astype(np.uint8), "L",
            )
        blended = Image.composite(
            edited, source.convert("RGB").crop((x1, y1, x2, y2)), soft,
        )
        full = source.convert("RGB").copy()
        full.paste(blended, (x1, y1))
        return full

    def _degenerate_faces_mask(
        self, source: Image.Image, generated: Image.Image, faces,
    ) -> Optional[Image.Image]:
        """Faces the generation collapsed into a black (or blown) blob.

        A pass that regenerates a person sometimes delivers a solid black
        mask over the face (edit_1792086220, 15/10: the woman's face pasted
        at median luma 6 against the source's 193 in the same pixels). The
        zone paste cannot tell a face from any other measured pixel, so a
        collapsed face is detected by its own pixels and excluded from the
        paste; the original face stays. The collapse is measured RELATIVE to
        the source face (the generated median falls below a quarter of the
        source's own luma), so any skin tone is protected by the same rule;
        a face that merely shifted, aged or was restyled keeps its own luma
        and is not touched.
        """
        if source is None or generated is None or not faces:
            return None
        try:
            comparison = generated.convert("RGB")
            if comparison.size != source.size:
                comparison = comparison.resize(source.size, Image.Resampling.LANCZOS)
            src = np.asarray(source.convert("RGB"), dtype=np.int16)
            gen = np.asarray(comparison, dtype=np.int16)
        except Exception:
            return None
        bad = np.zeros((source.height, source.width), dtype=np.uint8)
        found = False
        soft_sigma = 3.0
        for face in faces:
            try:
                x1, y1, x2, y2 = [float(v) for v in face.bbox]
            except (TypeError, ValueError, AttributeError):
                continue
            w, h = x2 - x1, y2 - y1
            if w < 8 or h < 8:
                continue
            cx1 = max(0, int(x1 + w * 0.25))
            cy1 = max(0, int(y1 + h * 0.25))
            cx2 = min(source.width, int(x2 - w * 0.25))
            cy2 = min(source.height, int(y2 - h * 0.25))
            if cx2 - cx1 < 4 or cy2 - cy1 < 4:
                continue
            src_luma = float(np.median(src[cy1:cy2, cx1:cx2]))
            gen_luma = float(np.median(gen[cy1:cy2, cx1:cx2]))
            if src_luma < 24 or gen_luma > 0.25 * src_luma:
                continue
            radius = max(6, int(round(0.20 * max(w, h))))
            bx1 = max(0, int(x1) - radius)
            by1 = max(0, int(y1) - radius)
            bx2 = min(source.width, int(x2) + radius)
            by2 = min(source.height, int(y2) + radius)
            bad[by1:by2, bx1:bx2] = 255
            found = True
            soft_sigma = max(soft_sigma, radius / 3.0)
            print(
                f"[ImgEditor] Cara degenerada en el generado "
                f"(luma {gen_luma:.0f} vs fuente {src_luma:.0f}); "
                "esa cara se conserva de la foto original",
                flush=True,
            )
        if not found:
            return None
        soft = cv2.GaussianBlur(bad, (0, 0), soft_sigma)
        soft = np.clip(soft.astype(np.int32) * 2, 0, 255).astype(np.uint8)
        return Image.fromarray(soft, "L")

    def _second_focused_pass(
        self, fast_client, edited: Image.Image, original: Image.Image,
        subject_mask: Image.Image, local_box, gen_size,
        prompt: str, negative_prompt, seed, prompt_authority,
        preserve_frame, vision_reference, lora_name, lora_strength,
        appearance_sample: dict, progress_callback, cancel_check,
    ) -> Optional[Image.Image]:
        """Regenerate the already pasted zone at its own zoom.

        A wide window normalized to the 1MP LongCat canvas delivers the
        measured zone upscaled (measured 2026-10-07: 1674x3733 -> 688x1536,
        head of 94 px, patch texture at 32-45% of the photo), and that soft
        patch is what reads as "se ve el parche". When the paste upscales by
        more than the same 1.5 threshold the sharpness compensation already
        uses, the measured zone is generated once more on a local crop of
        the already edited photo, so its content arrives at native pixels.

        The second paste is limited to the measured subject within the work
        window. Its complete texture is kept, while the sampler retains the
        photo latent and the caller's configured reference recipe.
        """
        crop_w = int(local_box[2]) - int(local_box[0])
        crop_h = int(local_box[3]) - int(local_box[1])
        if crop_w < 2 or crop_h < 2 or not gen_size:
            print(
                f"[ImgEditor] Refino focal omitido: ventana de trabajo "
                f"{crop_w}x{crop_h} sin tamaño de generación usable",
                flush=True,
            )
            return None
        scale_up = max(crop_w / max(1, int(gen_size[0])),
                       crop_h / max(1, int(gen_size[1])))
        if scale_up <= 1.5:
            return None
        try:
            bx, by = int(local_box[0]), int(local_box[1])
            subject_crop = subject_mask.crop((bx, by, bx + crop_w, by + crop_h))
            # El delta solo decide si hay algo que refinar; no recorta la
            # textura del segundo pase. Sin cambio real no se gasta otra pasada.
            changed = self._changed_zone_on_subject(
                edited.crop((bx, by, bx + crop_w, by + crop_h)),
                original.crop((bx, by, bx + crop_w, by + crop_h)),
                subject_crop,
            )
            if changed is None:
                print("[ImgEditor] Refino focal omitido: sin cambio medible", flush=True)
                return None
            zone = subject_crop
            zone_full = Image.new("L", original.size, 0)
            zone_full.paste(zone, (bx, by))
            focal = self._crop_focal_context(edited, zone_full, report=False)
            if focal is None:
                # Sin esta marca el refino desaparecía sin explicación (log
                # real 01:21: pegado x3.34 y ni «Refino focal» ni motivo).
                print(
                    f"[ImgEditor] Refino focal omitido: el cambio medido no "
                    f"abre una ventana focal (escala {scale_up:.2f}x sin "
                    "aprovechar)",
                    flush=True,
                )
                return None
            zoom_image, zoom_mask, zoom_box = focal
            zoom_w = zoom_box[2] - zoom_box[0]
            zoom_h = zoom_box[3] - zoom_box[1]
            # The cover belongs to the work window. Stretching it onto the
            # zoom warps the surface the sampler is supposed to replace.
            zoom_reference = vision_reference
            if zoom_reference is not None and zoom_reference.size != zoom_image.size:
                zoom_reference = None
            # Por debajo de ~128 px un recorte no trae estructura de la escena:
            # el modelo regeneraría la zona desde texto y esa sí sería una
            # recomposición. El refino solo tiene sentido con estructura real.
            if min(zoom_w, zoom_h) < 128:
                print(
                    f"[ImgEditor] Refino focal omitido: ventana zoom "
                    f"{zoom_w}x{zoom_h} sin estructura aprovechable",
                    flush=True,
                )
                return None
            # v5.1517: el refino también descuenta del presupuesto global
            # de la petición (antes nunca contaba: era la pasada invisible).
            _budget = getattr(self, "_active_pass_budget", None)
            if isinstance(_budget, dict):
                try:
                    _used = int(_budget.get("used", 0))
                    _limit = int(_budget.get("max", 0))
                except (TypeError, ValueError):
                    _used, _limit = 0, 0
                if _limit and _used >= _limit:
                    print(
                        f"[ImgEditor] Refino focal omitido: presupuesto "
                        f"de pasadas agotado ({_used}/{_limit})",
                        flush=True,
                    )
                    return None
            print(
                f"[ImgEditor] Refino focal: ventana {zoom_box[2]-zoom_box[0]}x"
                f"{zoom_box[3]-zoom_box[1]} sobre zona de "
                f"{int((np.asarray(zone) >= 160).sum())} px (escala previa "
                f"{scale_up:.2f}x)",
                flush=True,
            )
            result, msg = self._generate_after_gpu_release(fast_client,
                image=zoom_image, prompt=prompt,
                negative_prompt=negative_prompt,
                guidance_scale=1.0,
                seed=seed,
                prompt_authority=prompt_authority,
                preserve_frame=preserve_frame,
                mask_image=zoom_mask,
                keep_source_pixels=True,
                reference_image=zoom_reference,
                lora_name=lora_name, lora_strength=lora_strength,
                progress_callback=progress_callback,
                cancel_check=cancel_check,
                **appearance_sample,
            )
            if result is None:
                print(
                    f"[ImgEditor] Refino focal sin generación: {msg}",
                    flush=True,
                )
                return None
            if isinstance(_budget, dict):
                try:
                    _budget["used"] = int(_budget.get("used", 0)) + 1
                except (TypeError, ValueError):
                    _budget["used"] = 1
            # El refino ya regeneró la ventana a resolución nativa: se pega la
            # zona medida ENTERA (la que midió el pase 1), no solo la
            # diferencia que el segundo pase deja contra el primero. Filtrar
            # por diferencia mezclaba textura refinada con parche blando y
            # devolvía el «se ve el parche». zone_full contiene la región
            # medida recortada a la ventana de trabajo; el resto queda fuera.
            refined = self._integrate_local_generation(
                edited, result.image.convert("RGB"), zone_full, zoom_box,
                keep_measured_mask=True,
                exact_paste=True,
            )
            # El refino puede recomponer la ventana y pintar contenido que
            # nadie pidió (log 23:37: ojo/ceja/frente duplicados sobre la
            # cabeza calva). Una cara que la entrada de este pase no tenía,
            # o una cara colapsada, invalida el refino entero: se conserva
            # el resultado del pase 1.
            reference_faces = self._detect_edit_faces(edited)
            if reference_faces:
                added_face = self._added_face_mask(
                    edited, refined, reference_faces,
                )
                collapsed = self._degenerate_faces_mask(
                    edited, refined, reference_faces,
                )
                if added_face is not None or collapsed is not None:
                    print(
                        "[ImgEditor] Refino focal rechazado: el segundo pase "
                        "pinta una cara nueva o degenera una existente; se "
                        "conserva el pase anterior",
                        flush=True,
                    )
                    return None
            print(
                "[ImgEditor] Zona medida refinada en su propio zoom; "
                "se pega entera y el resto de la foto no entra",
                flush=True,
            )
            return refined
        except Exception as refine_err:
            print(f"[ImgEditor] Refino focal omitido: {refine_err}", flush=True)
            return None

    @staticmethod
    def _split_compound_instruction(prompt: str, region_count: int = 0) -> list:
        """Extract independent edit clauses, including comma-separated ones."""
        # Punctuation has priority: a conjunction inside one clause can join
        # attributes of the same subject ("barefoot and without stockings").
        # Splitting it there would turn one requested edit into two subjects.
        text = prompt or ""
        boundary_re = r"[,;\n]|\.(?=\s+|$)"
        if not re.search(boundary_re + r"|\s+(?:and|y)\s+", text, flags=re.IGNORECASE):
            return []
        from roop.img_editor.nlp.semantic_analyzer import LightLocalIntentAnalyzer

        analyzer = LightLocalIntentAnalyzer()
        addition_request = analyzer.get_structural_bias(text) == "add"
        keep_single_addition = False
        if addition_request and not re.search(boundary_re, text):
            # Keep one addition for coordinated noun lists ("add hat and glasses"),
            # but not when another fragment is an independent remove/change.
            raw_and_parts = re.split(r"\s+(?:and|y)\s+", text, flags=re.IGNORECASE)
            independent_change = False
            for frag in raw_and_parts[1:]:
                stripped_frag = re.sub(r"^(?:and|y)\s+", "", frag.strip(" .,!?"), flags=re.I)
                if not stripped_frag:
                    continue
                frag_has_subject = bool(re.search(
                    r"\b(?:the|a|an|this|that|he|she|it|they|we|you|"
                    r"el|la|los|las|un|una|unos|unas|"
                    r"\w+\s+(?:must|should|has|have|is|are|was|were|"
                    r"debe|deben|tiene|tienen|va|van|"
                    r"es|son|est[aá]|est[aá]n))\b",
                    stripped_frag, flags=re.I,
                ))
                frag_has_predicate = bool(ImgEditorManager._PREDICATE_RE.search(stripped_frag))
                try:
                    frag_bias = analyzer.get_structural_bias(stripped_frag)
                    frag_axes = analyzer.get_axis_scores(stripped_frag)
                except Exception:
                    frag_bias, frag_axes = "neutral", {}
                frag_structural = frag_bias in ("add", "remove")
                if frag_bias == "remove" or frag_structural and frag_bias != "add":
                    independent_change = True
                    break
                if frag_has_predicate or (frag_has_subject and frag_has_predicate):
                    independent_change = True
                    break
                # Imperativo enclítico ("quítale", "sácale") = acción propia.
                # Exige vocal/r/d/n antes del pronombre para evitar "cable/people".
                if re.search(r"^\s*\w+[aeiouáéíóúrdn](?:lo|la|los|las|le|les|me|te|se|nos)\b", stripped_frag, flags=re.I):
                    independent_change = True
                    break
            keep_single_addition = not independent_change
        if keep_single_addition:
            parts = [text]
        elif re.search(boundary_re, text):
            clauses = ImgEditorManager._instruction_clauses(text)
            has_predicate = any(
                ImgEditorManager._PREDICATE_RE.search(clause)
                for clause in clauses
            )
            sentence_boundary = len([
                part for part in re.split(r"[;\n]|\.(?=\s+|$)", text)
                if part.strip()
            ]) > 1
            if not sentence_boundary:
                # v5.1577 — un fragmento sin predicado ni sesgo propio tras una
                # adición a la que le falta su objeto es ese objeto (o su
                # descripción), no una edición independiente: «adds behind the
                # man watching the scene, on his knees a bald man» (2026-12-15
                # 11:51) se partía en dos y la segunda subedición afeitaba al
                # hombre existente en vez de añadir al nuevo. La cláusula
                # anterior se considera incompleta cuando, siendo adición, no
                # nombra ningún NP indefinido (el objeto añadido); si ya lo
                # nombra («pon a la mujer una falda roja, al hombre una camisa
                # azul»), el fragmento conserva su independencia elíptica. El
                # sesgo de adición se exige por cláusula, no del texto completo:
                # en inglés el fragmento lo diluye a neutral (medido 2026-12-15).
                merged = []
                for clause in clauses:
                    if (merged
                            and not ImgEditorManager._PREDICATE_RE.search(clause)
                            and analyzer.get_structural_bias(clause) == "neutral"
                            and analyzer.get_structural_bias(merged[-1]) == "add"
                            and not re.search(
                                r"\b(?:a|an|un|una|unos|unas)\s+\w+",
                                merged[-1], flags=re.I)):
                        merged[-1] = f"{merged[-1]}, {clause}"
                    else:
                        merged.append(clause)
                clauses = merged
                has_predicate = any(
                    ImgEditorManager._PREDICATE_RE.search(clause)
                    for clause in clauses
                )
            # Coordinated noun lists belong to one addition. A different
            # measured operation in another clause remains an independent edit,
            # even when it is an imperative without a modal/copular predicate.
            independent_change = False
            if addition_request and not has_predicate and not sentence_boundary:
                for clause in clauses:
                    axes = analyzer.get_axis_scores(clause)
                    if (analyzer.get_structural_bias(clause) == "remove"
                            or axes["attribute"] > max(axes["structural"], axes["pose"])):
                        independent_change = True
                        break
            parts = (
                [text] if addition_request and not (
                    has_predicate or sentence_boundary or independent_change
                ) else clauses
            )
        else:
            # No punctuation boundary: split on "and"/"y" ONLY when the
            # fragment after the conjunction is an independent clause (has its
            # own subject + predicate). "the woman must go without stockings
            # and shoes" is one removal request with a coordinated object
            # list; splitting it there would treat "shoes" as a separate
            # subject and break the compound measurement (medido 2026-11-13:
            # cláusula 'shoes' sin sujeto → zona no medida → abort).
            raw_parts = re.split(r"\s+(?:and|y)\s+", text, flags=re.IGNORECASE)
            if len(raw_parts) <= 1:
                return []
            parts = []
            for part in raw_parts:
                stripped = re.sub(r"^(?:and|y)\s+", "", part.strip(" .,!?"), flags=re.I)
                if not stripped:
                    continue
                # A fragment is an independent clause when it contains a
                # subject (pronoun, article+noun) AND a predicate (modal,
                # copular, or action verb). A bare noun/object fragment
                # ("shoes", "SIN ZAPATOS") belongs to the previous clause's
                # coordinated object list, not a separate subject.
                has_subject = bool(re.search(
                    r"\b(?:the|a|an|this|that|he|she|it|they|we|you|"
                    r"his|her|their|its|su|sus|"
                    r"el|la|los|las|un|una|unos|unas|"
                    r"\w+\s+(?:must|should|has|have|is|are|was|were|"
                    r"debe|deben|tiene|tienen|va|van|"
                    r"es|son|est[aá]|est[aá]n))\b",
                    stripped, flags=re.I,
                ))
                # v5.1632: una cláusula puede compartir sujeto implícito con
                # la anterior ("calvo y debe ir sin camisa", "bald and go
                # without a shirt"). Si trae su propio predicado o una acción
                # estructural medida (add/remove) es una edición independiente,
                # no un objeto coordinado ("stockings and shoes").
                has_own_predicate = bool(ImgEditorManager._PREDICATE_RE.search(stripped))
                own_structural = False
                if not has_subject and not has_own_predicate:
                    try:
                        own_structural = analyzer.get_structural_bias(stripped) in ("add", "remove")
                    except Exception:
                        own_structural = False
                if has_subject or has_own_predicate or own_structural:
                    parts.append(stripped)
                else:
                    # Coordinated object: attach to the previous clause.
                    if parts:
                        parts[-1] = f"{parts[-1]} and {stripped}"
                    else:
                        parts.append(stripped)
            if len(parts) < 2:
                return []
        clauses = [re.sub(r"^(?:and|y)\s+", "", part.strip(" .,!?"), flags=re.I)
                   for part in parts]
        if (not 2 <= len(clauses) <= 6
                or (region_count and len(clauses) != region_count)
                or any(len(part.strip()) < 2 for part in clauses)):
            return []
        return clauses

    @staticmethod
    def _compound_change_list(prompt: str) -> str:
        """Repeat each compound clause once, separated by commas."""
        clauses = ImgEditorManager._split_compound_instruction(prompt)
        cleaned = [clause.strip(" .,!?;") for clause in clauses]
        return ", ".join(part for part in cleaned if part)

    @staticmethod
    def _is_scene_location_clause(clause: str) -> bool:
        """Recognize a requested location change, independent of place names."""
        text = re.sub(r"^(?:and|y)\s+", "", (clause or "").strip(), flags=re.I)
        return bool(re.search(
            r"(?:\b(?:am|is|are|was|were|be|being)\b|['’](?:m|s|re)\b)"
            r"\s+(?:in|at|inside)\s+(?:a|an|the)\s+\S+",
            text, flags=re.I,
        ))

    @staticmethod
    def _people_foreground(image: Image.Image, masker, faces: list) -> Optional[np.ndarray]:
        """The people of this photo, as a binary mask without dilation.

        v5.1357: the mask that protects the people and the mask that starts
        the repaint are not the same one. The repaint starts a few pixels
        AWAY from the silhouette (so the model does not eat the hair), but
        the people that go back over the new scenery are the silhouette
        itself: restoring the dilated ring put a rim of the old backdrop
        around the person (halo claro medido en la matriz P1).
        """
        foreground = np.zeros((image.height, image.width), dtype=np.uint8)
        for query in ("person", "human", "man", "woman"):
            part = masker.generate_mask(image, query)
            if part is None:
                continue
            if part.size != image.size:
                part = part.resize(image.size, Image.Resampling.BILINEAR)
            foreground = np.maximum(foreground, np.asarray(part.convert("L"), dtype=np.uint8))
        foreground = (foreground >= 96).astype(np.uint8)
        coverage = float(foreground.mean())
        if not 0.08 <= coverage <= 0.80 or not faces:
            return None
        for face in faces:
            try:
                x1, y1, x2, y2 = [float(v) for v in face.bbox]
                cx, cy = int((x1 + x2) / 2), int((y1 + y2) / 2)
                if not (0 <= cx < image.width and 0 <= cy < image.height and foreground[cy, cx]):
                    return None
            except (TypeError, ValueError, AttributeError):
                return None
        return foreground

    @staticmethod
    def _background_mask_from_people(image: Image.Image, masker, faces: list, gap: int = 7) -> Optional[Image.Image]:
        """Edit scenery only when the people can be protected reliably.

        `gap` es la banda SIN pintar que queda entre la silueta y el
        escenario. Las demás rutas mantienen 7 px para que el muestreador no
        toque nunca el borde de la persona. La ruta de escenario pasa 1 px:
        esa banda no se repinta y devolvía el fondo viejo como halo claro
        pegado al pelo (medido 2026-11-14 con la foto de astronauta: 2,27 px
        de franja con 7 px y 0,00 px con 1 px). Ahí la persona ya se devuelve
        encima del escenario, así que no hay borde que proteger.
        """
        foreground = ImgEditorManager._people_foreground(image, masker, faces)
        if foreground is None:
            return None
        band = max(1, int(gap)) | 1
        foreground = cv2.dilate(foreground, np.ones((band, band), np.uint8))
        background = (1 - foreground) * 255
        if float((background > 0).mean()) < 0.12:
            return None
        return Image.fromarray(background.astype(np.uint8), "L")

    def _measured_background_zone(
        self, image: Image.Image, faces: list,
    ) -> Optional[tuple]:
        """The scenery of this photo, with the people measured out of it.

        v5.1357: a new scenario used to regenerate the whole frame, and the
        model duplicated the person and changed both faces (matrix P1,
        category «background»: FAIL). The scenery is measurable: the people
        are the complement of the person mask, and the face check keeps the
        route honest. Returns (background zone, people silhouette) or None
        when the people cannot be located, so the caller falls back to the
        previous behaviour.
        """
        if not faces:
            return None
        try:
            masker = self._get_clipseg_masker()
        except Exception:
            return None
        if masker is None:
            return None
        try:
            zone = self._background_mask_from_people(
                image, masker, faces, gap=1,
            )
            foreground = self._people_foreground(image, masker, faces)
        except Exception:
            return None
        if zone is None or foreground is None:
            print(
                "[ImgEditor] Las personas no se pudieron medir; el escenario "
                "se regenera completo",
                flush=True,
            )
            return None
        coverage = float((np.asarray(zone.convert("L")) >= 96).mean())
        people = Image.fromarray(foreground * 255, "L")
        print(
            f"[ImgEditor] Fondo medido: {coverage:.1%} de la foto; las "
            "personas quedan fuera de la zona",
            flush=True,
        )
        return zone, people

    def _restore_measured_people(
        self, source: Image.Image, generated: Image.Image,
        people_mask: Image.Image,
    ) -> Image.Image:
        """The measured people over the new scenery, with a soft seam.

        The sampler only noises the measured background, so the people are
        already the photo's pixels. This pass guarantees it even if the model
        painted over the edge of the mask, and feathers the seam so the new
        scenery does not cut the person with a hard line. The mask is the
        silhouette itself (not the dilated ring that starts the repaint), so
        the old backdrop does not come back as a halo around the person.
        """
        from PIL import ImageFilter

        people = np.asarray(
            people_mask.convert("L").resize(source.size, Image.Resampling.BILINEAR),
            dtype=np.uint8,
        )
        # La silueta medida sobrecubre ~1 px de fondo en la mitad de su
        # contorno (45 % de los píxeles de borde ya son fondo claro, medido
        # 2026-11-14): devolverla tal cual repone ese filo como halo gris
        # sobre el escenario nuevo. Se entrega 1 px por dentro, con borde
        # suave, así el último píxel se funde con el escenario y no con el
        # fondo viejo.
        shrunk = cv2.erode(
            (people >= 96).astype(np.uint8), np.ones((3, 3), np.uint8),
        ) * 255
        keep = Image.fromarray(shrunk, "L").filter(ImageFilter.GaussianBlur(2))
        resized = generated.convert("RGB")
        if resized.size != source.size:
            resized = resized.resize(source.size, Image.Resampling.LANCZOS)
        return Image.composite(source.convert("RGB"), resized, keep)

    def _background_change_fraction(
        self, source: Image.Image, generated: Image.Image,
        background_zone: Image.Image,
    ) -> float:
        """How much of the measured scenery actually changed."""
        left = np.asarray(source.convert("RGB"), dtype=np.int16)
        right = np.asarray(
            generated.convert("RGB").resize(source.size, Image.Resampling.LANCZOS),
            dtype=np.int16,
        )
        zone = np.asarray(
            background_zone.convert("L").resize(source.size, Image.Resampling.BILINEAR),
        ) >= 96
        if not zone.any():
            return 0.0
        delta = np.max(np.abs(right - left), axis=2)
        return float((delta[zone] > 30).mean())

    @staticmethod
    def _measured_sampling(operation: str) -> dict:
        from roop.img_editor.element_selection import load_settings

        sample = dict(load_settings()["edit"]["measured_sampling"][operation])
        if (int(sample["num_inference_steps"]) < 1
                or not 0.0 < float(sample["denoise"]) <= 1.0
                or not isinstance(sample["no_kontext"], bool)):
            raise ValueError(f"Invalid measured sampling recipe: {operation}")
        return sample

    def _compose_background_prompt(self, instruction: str) -> str:
        """Prompt of a scenery change that must keep the measured people.

        The generic wrapper for a new scenario says «keep the same room» and
        «the face of the edited person may change»; both contradict a
        background replacement whose people are preserved pixel by pixel.
        """
        from roop.img_editor.element_selection import load_settings

        template = load_settings()["edit"].get(
            "background_template",
            "Instruction: {instruction}. Replace only the scenery behind the "
            "people. Keep every person exactly as in the photo: same face, "
            "same hair, same clothes, same pose, same position and size. Keep "
            "the same framing and camera. Apply the requested change to the "
            "background as completely, strongly and obviously as possible.",
        )
        prompt = template.format(instruction=(instruction or "").strip())
        print(f"[ImgEditor] Kontext Prompt: {prompt}")
        return prompt

    def _surface_without_people(
        self, image: Image.Image, mask: Optional[Image.Image], faces,
    ) -> Optional[Image.Image]:
        """Take people out of a large surface when they only overlap its edge.

        A wall or floor measured behind someone still includes a strip of
        their body. Painting that strip replaces the person. When the people
        are most of the measured region, the color change is on them and the
        mask stays.
        """
        if mask is None or not faces:
            return mask
        arr = np.asarray(mask.convert("L"))
        if arr.shape[:2] != (image.height, image.width):
            arr = cv2.resize(arr, image.size, interpolation=cv2.INTER_LINEAR)
        region = arr >= 96
        if float(region.mean()) < 0.12:
            return mask
        try:
            masker = self._get_clipseg_masker()
        except Exception:
            return mask
        if masker is None:
            return mask
        background = self._background_mask_from_people(image, masker, faces)
        if background is None:
            return mask
        people = np.asarray(
            background.convert("L").resize(image.size, Image.Resampling.BILINEAR)
        ) < 128
        overlap = float((region & people).sum()) / max(1, int(region.sum()))
        if overlap < 0.02 or overlap >= 0.55:
            return mask
        kept = arr.copy()
        kept[people] = 0
        if int((kept >= 96).sum()) < 16:
            return mask
        print(
            f"[ImgEditor] La superficie medida deja fuera a las personas "
            f"({overlap:.0%} de solape)",
            flush=True,
        )
        return Image.fromarray(kept, "L")

    def _close_recolor_halo(
        self, image: Image.Image, mask: Image.Image, faces,
    ) -> Optional[Image.Image]:
        """The wall gap that hugs a person is wall too.

        CLIPSeg leaves an unmeasured band between the person and the wall it
        lights, and the same-color continuation refuses it because the warm
        bounce light differs from the flat wall. That band survives the paste
        as the ORIGINAL warm wall inside a newly gray room, which reads as a
        glowing halo around the person (edit_1792086138 / edit_1792086220,
        15/10: the untouched pixels measured identical to the pre-edit photo
        while the rest of the wall moved from peach 223,157 to gray 137,138).
        The gap is an INTERIOR hole of the measured region enclosed by that
        same region, so it is filled — but only inside the neighbourhood of a
        measured person, and the people themselves stay out; a hole away from
        any person (a sconce, a picture frame) is an object and is not
        repainted.
        """
        if mask is None or not faces:
            return mask
        arr = np.asarray(mask.convert("L"))
        if arr.shape[:2] != (image.height, image.width):
            arr = cv2.resize(arr, image.size, interpolation=cv2.INTER_LINEAR)
        region = arr >= 96
        if float(region.mean()) < 0.12:
            return mask
        try:
            masker = self._get_clipseg_masker()
        except Exception:
            return mask
        if masker is None:
            return mask
        background = self._background_mask_from_people(image, masker, faces)
        if background is None:
            return mask
        people = np.asarray(
            background.convert("L").resize(image.size, Image.Resampling.BILINEAR)
        ) < 128
        if not people.any() or not region.any():
            return mask
        # Interior holes: non-region pixels whose connected component touches
        # no border. (Seeded floodFill lies when the top-left pixel IS region:
        # nothing propagates and the whole outside counts as a hole, sweeping
        # distant zones into the paste — probe compound, fondo lejano.)
        holes_src = (~region).astype(np.uint8)
        _, labels = cv2.connectedComponents(holes_src, connectivity=4)
        border = np.concatenate([
            labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1],
        ])
        exterior = np.unique(border)
        exterior = exterior[exterior != 0]
        holes = holes_src.astype(bool) & ~np.isin(labels, exterior)
        # Only the band within reach of a person: the bounce-light halo.
        ring_px = max(16, int(round(0.03 * max(image.height, image.width))))
        # v5.1519: distancia euclídea, no kernel proporcional gigante.
        ring = (
            cv2.distanceTransform(
                (~people).astype(np.uint8), cv2.DIST_L2, 5,
            ) <= float(ring_px)
        )
        filled = holes & ring & ~people
        added = int(filled.sum())
        if added < 48:
            return mask
        merged = region | filled
        coverage = float(merged.mean())
        # Same surface floor as the rest of the recolor: a speck is no zone.
        if coverage < 0.08 or coverage > 0.90:
            return mask
        print(
            f"[ImgEditor] El hueco junto a las personas es de la misma "
            f"superficie: +{added} px en la zona ({coverage:.1%}); "
            "las personas quedan fuera",
            flush=True,
        )
        return Image.fromarray(merged.astype(np.uint8) * 255, "L")

    def _closed_structural_zone(
        self, image: Image.Image, mask: Image.Image, faces,
    ) -> Optional[Image.Image]:
        """Close the measured target's box while protecting other people.

        The measured region authorizes the target itself, including a person
        requested for removal. People outside that region remain protected;
        box occupancy cannot identify which person the instruction names.
        """
        if mask is None:
            return None
        arr = np.asarray(mask.convert("L"))
        if arr.shape[:2] != (image.height, image.width):
            arr = cv2.resize(arr, image.size, interpolation=cv2.INTER_LINEAR)
        region = arr > 96
        if not region.any():
            return None
        ys, xs = np.nonzero(region)
        box = np.zeros_like(region, dtype=np.uint8)
        box[ys.min():ys.max() + 1, xs.min():xs.max() + 1] = 1
        if faces:
            try:
                masker = self._get_clipseg_masker()
                background = (
                    self._background_mask_from_people(image, masker, faces)
                    if masker is not None else None
                )
            except Exception:
                background = None
            if background is None:
                return mask
            people = np.asarray(
                background.convert("L").resize(image.size, Image.Resampling.BILINEAR)
            ) < 128
            region_pixels = float(region.sum())
            overlap_ratio = (
                float((people & region).sum()) / region_pixels
                if region_pixels > 0 else 0.0
            )
            # Una persona que domina la caja (>= 55 % del área medida) es el
            # objetivo de la eliminación: se conserva la zona medida tal cual.
            # Una persona que solo roza la zona es un transeúnte: se resta por
            # completo para que no entre en la máscara cerrada.
            if overlap_ratio >= 0.55:
                return mask
            box[people] = 0
        finished = Image.fromarray(box * 255, "L")
        coverage = float((np.asarray(finished) >= 96).mean())
        # Same surface floor as a recolor: a speck is not an object zone.
        if coverage < 0.08:
            return mask
        print(
            f"[ImgEditor] La eliminación toma la caja de la zona medida "
            f"({coverage:.1%}) protegiendo personas fuera del objetivo",
            flush=True,
        )
        return finished

    def _compose_scene_preserving_heads(
        self, source: Image.Image, generated: Image.Image,
        source_background_mask: Image.Image, faces: list, masker,
    ) -> Tuple[Optional[Image.Image], str, Optional[Image.Image]]:
        """Accept a scene change only if people stay aligned; retain original heads."""
        try:
            comparison = generated.convert("RGB").resize(source.size, Image.Resampling.LANCZOS)
            generated_background = self._background_mask_from_people(comparison, masker, faces)
            if generated_background is None:
                return None, "personas no localizables en el fondo generado", None
            source_fg = np.asarray(source_background_mask.convert("L")) < 128
            generated_fg = np.asarray(generated_background.convert("L")) < 128
            intersection = int((source_fg & generated_fg).sum())
            union = int((source_fg | generated_fg).sum())
            overlap = intersection / max(1, union)
            displaced = float((generated_fg & ~source_fg).mean())
            source_pixels = np.asarray(source.convert("RGB"), dtype=np.int16)
            generated_pixels = np.asarray(comparison, dtype=np.int16)
            background_change = float((
                np.max(np.abs(generated_pixels - source_pixels), axis=2)[~source_fg] > 30
            ).mean())
            print(
                f"[ImgEditor] Entorno: solape personas={overlap:.2f}, "
                f"desplazamiento={displaced:.1%}, fondo cambiado={background_change:.1%}",
                flush=True,
            )
            if overlap < 0.75 or displaced > 0.05 or background_change < 0.12:
                return None, "la generación desplazó personas o no cambió el entorno", None

            head_geometry = self._head_mask_from_faces(source, faces)
            if head_geometry is None:
                return None, "no se pudieron preservar las cabezas de la primera edición", None
            person_mask = masker.generate_mask(source, "person")
            hair_mask = masker.generate_mask(source, "hair")
            if person_mask is None:
                return None, "no se pudo separar la cabeza del fondo original", None
            person_fg = np.asarray(person_mask.convert("L")) >= 96
            if hair_mask is not None:
                person_fg |= np.asarray(hair_mask.convert("L")) >= 96
            head = (np.asarray(head_geometry.convert("L")) >= 128) & person_fg
            if float(head.mean()) < 0.005:
                return None, "máscara de cabezas insuficiente", None
            from PIL import ImageFilter
            head_mask = Image.fromarray((head * 255).astype(np.uint8), "L")
            head_mask = head_mask.filter(ImageFilter.GaussianBlur(4))
            if generated.size != source.size:
                head_mask = head_mask.resize(generated.size, Image.Resampling.BILINEAR)
                source = source.resize(generated.size, Image.Resampling.LANCZOS)
            return Image.composite(source.convert("RGB"), generated.convert("RGB"), head_mask), "", head_mask
        except Exception as exc:
            return None, f"composición del entorno falló: {exc}", None

    # Grammatical predicate, not an edit-type list. Longer auxiliaries stay
    # before the bare verb so "tiene que" and "has to" are not cut at "tiene"
    # or "has". Bare "tiene"/"has"/"have" are how Spanish and English assign
    # an attribute ("tiene el pelo negro", "has black hair").
    _PREDICATE_RE = re.compile(
        r"\b(?:debe(?:n)?|tiene(?:n)?\s+que|must|should|"
        r"has\s+to|have\s+to|is|are|was|were|goes|go|"
        r"es|son|est[aá](?:n)?|va|van|tiene(?:n)?|has|have)\b",
        re.I,
    )

    @staticmethod
    def _align_compound_regions(prompt: str, regions: list, subject_query: str = "") -> list:
        """Match each clause to one named visual region, without trusting LLM order."""
        if not isinstance(regions, list):
            return []
        named = [str(region or "").strip().lower() for region in regions]
        named = list(dict.fromkeys(region for region in named if region))
        clauses = ImgEditorManager._split_compound_instruction(prompt)
        if not clauses:
            return []
        subject = str(subject_query or "").strip().lower()
        if subject and not any(re.search(rf"\b{re.escape(subject)}\b", region)
                               for region in named):
            named.append(subject)

        function_words = {"the", "a", "an", "of", "in", "on", "with", "and",
                          "his", "her", "he", "she", "their", "him", "them",
                          "el", "la", "los", "las", "de", "del", "en", "y",
                          "su", "sus"}
        def words(value):
            parts = re.findall(r"\w+", value.casefold())
            return {part[:-1] if part.endswith("s") and len(part) > 4 else part
                    for part in parts if part not in function_words}

        def subject_words(region):
            predicate = ImgEditorManager._PREDICATE_RE.search(region)
            return words(region[:predicate.start()] if predicate else region)

        region_words = {region: subject_words(region) for region in named}
        aligned = []
        for clause in clauses:
            tokens = words(clause)
            hits = [region for region in named if region_words[region] & tokens]
            # A clause omitted by the small planner still gets an independent
            # grounding attempt instead of a destructive full-frame pass.
            if len(hits) == 1:
                region = hits[0]
            elif len(hits) > 1:
                # Shared descriptors such as a posture occur in several
                # regions. Use only a word unique to one region if it also
                # occurs in this clause; otherwise leave grounding unresolved.
                unique = {hit: region_words[hit].difference(
                    *(region_words[other] for other in hits if other != hit)
                ) & tokens for hit in hits}
                owners = [hit for hit, terms in unique.items() if terms]
                if len(owners) == 1:
                    owner = owners[0]
                    terms = unique[owner]
                    ordered = [part for part in re.findall(r"\w+", owner.casefold())
                               if part in terms]
                    # A planner sentence is an edit description, not a clean
                    # person mask. Keep it for attribute-level grounding (e.g.
                    # a garment); reducing it to the subject can regenerate
                    # that person's whole body and move their pose.
                    has_predicate = bool(ImgEditorManager._PREDICATE_RE.search(owner))
                    region = (ordered[0] if len(ordered) == 1 and not has_predicate
                              else owner)
                else:
                    region = clause
            else:
                region = clause
            aligned.append((clause, region))
        return aligned

    def _described_clause_plans(self, raw_prompt: str, instruction: str) -> list:
        """v5.1579 — plan por cláusulas: una pasada por cláusula cuando
        cada una mide intención propia con firma distinta.

        Medido 2026-12-15 13:41: los compuestos ejecutados en UNA zona
        con la instrucción completa perdían cláusulas (la ropa interior
        de 1797339052 nunca entró en el prompt local de los zapatos) o
        pegaban dos personas en un recorte (1797339778), mientras cada
        cláusula sola sí seguía su ruta natural (1797339293 global,
        1797340618 global). v5.1583 — elegibilidad genérica sin lista
        de categorías ni palabras del caso: vale cualquier cláusula con
        intención medida por el analizador (cambio, añadido, retirada,
        pose, escena…), igual que el router la enrutaría sola; solo
        queda fuera la cámara (ruta combinada propia). La firma es la
        medición por cláusula ya existente: sujeto visual
        (`_subject_queries`), objetivo gramatical de retirada o
        adición (`_requested_removal_target`, `_extract_addition_target`)
        y dirección corporal (`_prompt_authority_facts`). Dos cláusulas
        con la misma firma son la misma edición. Devuelve None cuando
        no hay composición que ejecutar.

        v5.1591 — un fragmento tras la conjunción que NO nombra sujeto
        propio (sin prefijo ante predicado ni determinante inicial; medido
        2026-12-15 22:42: «SIN MEDIAS EN LAS PIERNAS» medía de sujeto-basura
        «without stockings in her») comparte el sujeto de la cláusula
        anterior, como en la gramática de la propia instrucción: la firma
        usa ese sujeto y la pasada anidada recibe el fragmento con la
        persona adjunta (`_attach_subject`), en vez del fragmento pelado.
        Una cláusula con sujeto propio («y el hombre debe ir sin camisa»)
        nunca hereda.
        """
        en_clauses = self._split_compound_instruction(instruction or "")
        es_clauses = self._split_compound_instruction(raw_prompt or "")
        if len(en_clauses) == len(es_clauses) and len(es_clauses) >= 2:
            pairs = list(zip(es_clauses, en_clauses))
        elif len(es_clauses) >= 2:
            # v5.1639 — la traducción deshizo o cambió la separación: los
            # trozos del original siguen valiendo si miden intención (el
            # analizador juzga las dos lenguas) y la pasada anidada traduce
            # cada uno por su cuenta.
            pairs = [(clause, clause) for clause in es_clauses]
        else:
            return None
        _rows = []
        for raw_clause, en_clause in pairs:
            try:
                facts = self._prompt_authority_facts(raw_clause, en_clause)
            except Exception:
                return None
            _signals = {
                key for key, value in facts.items()
                if isinstance(value, bool) and value and key != "authority"
            }
            _max_score = 0.0
            for _text in (raw_clause, en_clause):
                try:
                    _scope = self._requested_change_scope(_text) or _text
                    _sc = self._get_semantic_analyzer(
                        full_ai=False).score_concepts(_scope)
                    _max_score = max(
                        _max_score, max(_sc.values()) if _sc else 0.0)
                except Exception:
                    pass
            _rows.append((raw_clause, en_clause, facts, _signals, _max_score))
        if not any(row[3] or row[4] >= 0.15 for row in _rows):
            return None
        plans = []
        seen = set()
        _prev_subject = ""
        _prev_en_display = ""
        _prev_raw_display = ""
        for raw_clause, en_clause, facts, _signals, _max_score in _rows:
            # v5.1583 — elegibilidad genérica medida, sin enumerar
            # categorías: la cláusula vale si las facts miden ALGUNA
            # intención (cualquier flag booleano salvo el meta
            # `authority`), sea cambio, añadido, retirada, pose o
            # escena. Exigir cuerpo vetaba compuestos enteros cuya
            # cláusula sola sí tenía ruta (calvo 15:03; sesión 15:50
            # conservó la foto dos veces). Una pose SOLA por keyword
            # sin score medido (basura «xyzzy plover»: pose=True con
            # score 0,000) exige la evidencia distintiva del propio
            # analizador — medido: real ≥0,425/evidencia ≥1, basura 0.
            # Cámara fuera: tiene su ruta combinada propia.
            # v5.1639 — una cláusula sin concepto medido («sudada») ya no
            # anula el compuesto entero: se admite abajo si nombra sujeto
            # y tiene predicado o señal de concepto; la basura se rechaza.
            if self._explicit_viewpoint_request(
                    raw_clause, en_clause):
                return None
            if _signals == {"pose"}:
                from roop.img_editor.nlp.semantic_analyzer import (
                    distinctive_concept_token_evidence,
                )
                if not (distinctive_concept_token_evidence(raw_clause, "pose")
                        or distinctive_concept_token_evidence(en_clause, "pose")):
                    return None
            subjects = self._subject_queries(raw_clause, en_clause)
            subject = subjects[0].casefold() if subjects else ""
            # v5.1591 — herencia gramatical del sujeto anterior cuando el
            # fragmento no nombra sujeto propio (sin prefijo ante el
            # predicado y sin determinante inicial). El sujeto medido en
            # ese caso es el respaldo de ≤4 tokens del propio fragmento
            # («without stockings in her»), no una persona.
            _preds = list(self._PREDICATE_RE.finditer(en_clause))
            _pred_prefix = en_clause[:_preds[0].start()].strip(" ,.;") if _preds else ""
            _lead = self._determiner_phrases(en_clause)
            _starts_det = bool(
                _lead and en_clause.strip().lower().startswith(_lead[0].lower()))
            _own_subject = bool(_pred_prefix) or _starts_det
            raw_pass, en_pass = raw_clause, en_clause
            if not _own_subject and _prev_subject:
                subject = _prev_subject
                # v5.1591 — prefijo neutro: solo anteponer el sujeto
                # nombrado. Evita "must without..." / mezcla ES-EN que
                # producía _attach_subject sobre un fragmento sin verbo.
                _en_name = _prev_en_display or _prev_subject
                _raw_name = _prev_raw_display or _prev_subject
                en_pass = f"{_en_name} {en_clause}".strip()
                raw_pass = f"{_raw_name} {raw_clause}".strip()
            if not _signals:
                if not subject:
                    return None
                _has_predicate = bool(
                    self._PREDICATE_RE.search(en_clause)
                    or self._PREDICATE_RE.search(raw_clause)
                )
                if not (_has_predicate or _max_score >= 0.15):
                    return None
            target = (self._requested_removal_target(raw_clause, en_clause)
                      or self._extract_addition_target(en_clause)
                      or self._extract_addition_target(raw_clause)).casefold()
            direction = str(facts.get("body_direction") or "").strip().lower()
            # v5.1639 — misma firma de sujeto/objetivo/dirección pero texto
            # distinto son dos ediciones («sudada» + «semen por el cuerpo»);
            # solo se descarta la repetida palabra por palabra.
            _clause_words = tuple(
                re.findall(r"[a-záéíóúüñ0-9]+", raw_pass.casefold()))
            signature = (subject, target, direction, _clause_words)
            if signature in seen:
                continue
            seen.add(signature)
            plans.append({
                "raw": raw_pass, "en": en_pass,
                "subject": subject, "target": target,
                "direction": direction,
            })
            if _own_subject and subject:
                _prev_subject = subject
                _prev_en_display = subjects[0] if subjects else subject
                _raw_subjects = self._visual_subject_descriptions(raw_clause)
                _prev_raw_display = _raw_subjects[0] if _raw_subjects else ""
        if len(plans) < 2:
            return None
        return plans

    @staticmethod
    def _head_only_plan(analysis: Dict, mask_target: str, body_transform: bool,
                        cloth_mask_rejected: bool, high_structural: bool,
                        body_direction: str = "change") -> bool:
        """A person query is not enough to confine a multi-part edit to a head.

        Clothing/body direction (cover/uncover) is excluded: it targets torso or
        body surface, so a head focal mask would edit the wrong anatomy.
        Only face/hair targets use the head-crop route; a generic subject
        region can refer to body/clothing and must not be collapsed to head.

        v5.1636: an appearance predicate whose ONLY measured axis is the
        attribute itself (measured concepts: no pose, structural, recolor,
        body or camera signal) has no surface in the photo yet ("calvo",
        "barba"). The head of the one measured person is its spatial anchor,
        even when the analyzer labels the target as the whole subject. A
        subject with any competing measured axis keeps its own region.
        """
        regions = analysis.get("affected_regions", [])
        direction = str(body_direction or "change").strip().lower()
        appearance_score = float(analysis.get("appearance_score", 0.0))
        axes = analysis.get("axis_scores")
        if not isinstance(axes, dict):
            axes = {}
        measured_axes = {
            str(key): float(value)
            for key, value in axes.items()
            if not isinstance(value, bool)
            and isinstance(value, (int, float))
            and float(value) >= 0.08
        }
        appearance_only_subject = bool(
            mask_target == "subject"
            and appearance_score >= 0.08
            and measured_axes.get("attribute", 0.0) >= 0.08
            and all(key == "attribute" for key in measured_axes)
        )
        return bool(
            not body_transform
            and not cloth_mask_rejected
            and not high_structural
            and direction not in ("cover", "uncover")
            and (mask_target in ("face", "hair") or appearance_only_subject)
            and appearance_score >= 0.08
            and isinstance(regions, list)
            and len(regions) == 1
        )

    @staticmethod
    def _instruction_clauses(instruction: str) -> list:
        """Keep a subject's relative clause attached to its main predicate.

        A comma in "the person who is standing, must have blue hair" is a
        pause inside one instruction, not an independent request to stand.
        Independent subjects and semicolon-separated edits remain separate.
        Only grammatical relative markers and the existing predicate parser
        are used; this does not interpret a posture or an object category.
        """
        relative = re.compile(r"\b(?:who|that|which|que)\b", re.I)
        pieces = re.split(r"([,;\n]|\.(?=\s+|$))", (instruction or "").strip())
        clauses = []
        separator = ""
        for piece in pieces:
            if piece in (",", ";", "\n", "."):
                separator = piece
                continue
            part = piece.strip()
            if not part:
                continue
            if clauses and separator == ",":
                previous = clauses[-1]
                predicates = list(ImgEditorManager._PREDICATE_RE.finditer(previous))
                appositive = relative.match(part) and not predicates
                continuation = (
                    len(predicates) == 1
                    and relative.search(previous[:predicates[0].start()])
                    and ImgEditorManager._PREDICATE_RE.match(part)
                )
                if appositive or continuation:
                    clauses[-1] = f"{previous} {part}"
                    continue
            clauses.append(part)
        return clauses

    @staticmethod
    def _requested_change_scope(instruction: str) -> str:
        """Separate a subject description from a requested predicate.

        A posture or camera angle in the subject phrase describes who to edit;
        the requested change is after the modal predicate. Imperative prompts
        have no such boundary and retain their full text.
        """
        predicates = []
        for clause in ImgEditorManager._instruction_clauses(instruction):
            matches = list(ImgEditorManager._PREDICATE_RE.finditer(clause))
            match = matches[0] if matches else None
            # A relative clause describes which subject is in the photo:
            # "the man who is kneeling is bald" requests baldness, not a
            # posture change. Use the next predicate after that description.
            if match and len(matches) > 1 and re.search(
                r"\b(?:who|that|which|que)\b", clause[:match.start()], flags=re.I
            ):
                match = matches[1]
            predicates.append(clause[match.end():].strip() if match else clause.strip())
        return ", ".join(part for part in predicates if part)

    def _explicit_viewpoint_request(self, raw_prompt: str, translated_prompt: str) -> bool:
        """Detect a requested camera change by measured camera concepts.

        v5.1349: a clause that already measures a pose is a posture request, not
        a camera request. «cambiar de postura … mostrando el culo a la cámara»
        activated Qwen Cámara by the token "cámara" (240 s, score=0.00). The
        pose measurement of that same clause wins; a genuine camera clause
        measures no pose of its own.
        """
        from roop.img_editor.nlp.semantic_analyzer import is_camera_view_request

        cache = _SCOPE_HINT_MEASURED.get()
        key = ("pov", raw_prompt or "", translated_prompt or "")
        if cache is not None and key in cache:
            return cache[key]
        detected = False
        for text in (raw_prompt, translated_prompt):
            if not text:
                continue
            for clause in re.split(
                r"\s*(?:[,;]|\band\b|\by\b|\bwhile\b|\bmientras\b)\s*",
                text, flags=re.I,
            ):
                scope = self._requested_change_scope(clause)
                if not scope:
                    continue
                pose_facts = self._prompt_authority_facts(
                    clause, clause, camera_counts_as_pose=False,
                )
                if pose_facts.get("pose"):
                    continue
                if is_camera_view_request(scope):
                    detected = True
                    break
            if detected:
                break
        if cache is not None:
            cache[key] = detected
        return detected

    def _strong_prompt_axis(
        self, facts: dict, raw_prompt: str, translated_prompt: str,
    ) -> str:
        """Measured axis strong enough to override the editor category."""
        cache = _SCOPE_HINT_MEASURED.get()
        key = ("strong", raw_prompt or "", translated_prompt or "")
        if cache is not None and key in cache:
            return cache[key]
        token = _SCOPE_HINT_EVALUATING.set(True)
        try:
            point_of_view = self._explicit_viewpoint_request(
                raw_prompt, translated_prompt,
            )
            # `facts["pose"]` also counts a measured camera clause as pose. Only
            # a posture measured on its own wins over the camera axis.
            posture_alone = bool(
                facts.get("pose")
                and self._prompt_authority_facts(
                    raw_prompt, translated_prompt, camera_counts_as_pose=False,
                ).get("pose")
            )
        finally:
            _SCOPE_HINT_EVALUATING.reset(token)
        if posture_alone:
            axis = "pose"
        elif float(facts.get("body_intensity") or 0.0) >= _SCOPE_HINT_STRONG_INTENSITY:
            axis = "body"
        elif float(facts.get("scenario_strength") or 0.0) >= _SCOPE_HINT_STRONG_INTENSITY:
            axis = "scenario"
        # v5.1509: una apariencia o una región YA medidas ganan a una categoría
        # de otro eje. Antes solo postura/cuerpo/escenario/POV podían hacerlo y
        # la categoría borraba, por ejemplo, «calvo», «pelo rojo» o «vestido
        # rojo» medidos. Se usan los hechos booleanos de la competición (eje
        # líder de la cláusula), no un umbral nuevo: el analizador asigna los
        # scores y la categoría solo puede mandar cuando el prompt no midió el
        # eje (v5.1353). `region_ambiguous` NO entra: «hazlo más musculoso» lo
        # mide y la categoría cuerpo debe seguir mandando.
        elif facts.get("local_appearance"):
            axis = "local_appearance"
        elif facts.get("local_region"):
            axis = "region"
        elif point_of_view:
            axis = "camera"
        else:
            axis = ""
        if cache is not None:
            cache[key] = axis
        return axis

    def _apply_scope_hint(
        self, facts: dict, hint: str, raw_prompt: str, translated_prompt: str,
    ) -> dict:
        """Elevate the axis chosen in the editor's category selector.

        Precedence: the selector commands unless the prompt already leads with
        another axis (pose, very strong body/scenario, measured local
        appearance/region, or POV). The result keeps the existing mutual
        exclusion of facts (pose > body > scenario > appearance > region), so
        a hint only promotes its axis and never invents a region. An explicit
        structural category (add/remove/people) is not displaced by a local
        descriptor of the same request.
        """
        hint = (hint or "auto").strip().lower()
        base_effect = _SCOPE_HINT_EFFECTS.get(hint)
        if not base_effect:
            _SCOPE_HINT_APPLIED.set(False)
            return facts
        axis = base_effect["axis"]
        logged = _SCOPE_HINT_LOGGED.get()

        def _log_once(key, text):
            if logged is None:
                print(text, flush=True)
            elif key not in logged:
                logged.add(key)
                print(text, flush=True)

        strong = self._strong_prompt_axis(facts, raw_prompt, translated_prompt)
        # v5.1509: una categoría estructural explícita (añadir, quitar,
        # personas) no se pisa con un descriptor local del mismo pedido:
        # «añade una persona con pelo rojo» mide el pelo, pero la operación
        # pedida es añadir. Decide el verbo medido (suelo 0,20 ya usado por
        # `structural_remove`), no una lista de palabras.
        structural_request = bool(
            (hint == "add" and facts.get("structural_add_present"))
            or (hint == "remove" and facts.get("structural_remove"))
            or (hint == "people" and (
                facts.get("structural_add_present")
                or facts.get("structural_remove")))
        )
        if structural_request and strong in ("local_appearance", "region"):
            strong = ""
        # A background request can name one measured scenery region inside a
        # photo, not necessarily a replacement scene. Keep the already-measured
        # localized recolor when no separate scenario or stronger axis wins.
        localized_recolor_candidate = bool(
            hint == "background"
            and facts.get("surface_recolor")
            and not facts.get("scenario")
        )
        if localized_recolor_candidate and strong != "scenario":
            effect = {
                "axis": "region",
                "facts": {"local_region": True, "surface_recolor": True},
            }
            axis = "region"
        else:
            effect = base_effect
        if strong and strong != axis:
            _SCOPE_HINT_APPLIED.set(False)
            _log_once(
                ("ignored", hint, strong),
                f"[ImgEditor] Selector ignorado: medición fuerte de «{strong}» "
                f"frente a la categoría «{hint}»",
            )
            return facts
        hinted = dict(facts)
        # El selector manda sobre lo medido débil: un eje que el prompt midió
        # por debajo del umbral fuerte no puede borrar el eje elegido. Antes,
        # un `body` débil limpiaba `local_appearance`/`scenario` en la cadena
        # de precedencia y el «eje elevado» del log era mentira (la categoría
        # no cambiaba nada). Las señales fuertes ya devolvieron arriba.
        for key in (
            "pose", "body", "scenario", "local_appearance", "local_region",
            "region_ambiguous", "surface_recolor",
        ):
            hinted[key] = False
        hinted.update(effect["facts"])
        if hint == "people":
            if not (hinted.get("structural_add")
                    or hinted.get("structural_remove")):
                hinted["scenario"] = True
        elif axis == "body":
            # La categoría eleva el eje; la DIRECCIÓN y la intensidad salen
            # siempre de la medición del prompt. No se inventa «quitar ropa»:
            # una frase neutra conserva «change» (antes la categoría forzaba
            # uncover y desnudaba con «hazlo bonito»).
            hinted["body_intensity"] = max(
                float(hinted.get("body_intensity") or 0.0), 0.45,
            )
        hinted["authority"] = bool(hinted.get("pose") or hinted.get("body"))
        _SCOPE_HINT_APPLIED.set(True)
        _log_once(
            ("applied", hint, strong),
            f"[ImgEditor] Selector «{hint}»: eje {axis} elevado"
            + (f" (medición fuerte de «{strong}» coincide)" if strong else ""),
        )
        return hinted

    def _facts_measure_axis(
        self, facts: dict, raw_prompt: str, translated_prompt: str,
    ) -> bool:
        """Whether these already-measured facts capture an edit axis."""
        return bool(
            facts.get("pose") or facts.get("body") or facts.get("scenario")
            or facts.get("local_appearance") or facts.get("local_region")
            or facts.get("region_ambiguous") or facts.get("surface_recolor")
            or facts.get("structural_add") or facts.get("structural_remove")
            or self._explicit_viewpoint_request(raw_prompt, translated_prompt)
        )

    def _prompt_measures_any_axis(
        self, raw_prompt: str, translated_prompt: str,
    ) -> bool:
        """Whether the prompt measures any edit axis at all."""
        return self._facts_measure_axis(
            self._prompt_authority_facts(raw_prompt, translated_prompt),
            raw_prompt, translated_prompt,
        )

    def _prompt_authority_facts(
        self, raw_prompt: str, translated_prompt: str,
        camera_counts_as_pose: bool = True,
    ) -> dict:
        """Separate a new pose from a body change.

        A whole sentence dilutes one clause: "bald, naked" scored like a weak
        clothing hint, so the nude state was never written and the pose wrapper
        redrew the room. Each clause is scored on its own. A removed object
        shares the token "remove" with clothing concepts, so body must lead.
        """
        facts = {
            "authority": False,
            "pose": False,
            "body": False,
            "body_direction": "change",
            "body_intensity": 0.0,
            "local_appearance": False,
            "local_region": False,
            "structural_add": False,
            # v5.1509: el verbo de añadir medido aunque no lidere la cláusula
            # (suelo 0,20). Permite que la categoría estructural no se pierda
            # ante un descriptor local del objeto añadido.
            "structural_add_present": False,
            # v5.1215: el usuario prima que la escena quede BIEN aunque la
            # cara original cambie («mientras me repintes la escenario al 95 %
            # me vale»). Un pedido de escenario NO es una región local: manda
            # la regeneración completa, sin ancla, como la postura.
            "scenario": False,
            # v5.1349: fuerza medida del escenario (solo lectura). Permite
            # decidir si el pedido de fondo es «señal muy alta» sin listas.
            "scenario_strength": 0.0,
            # v5.1209: la eliminación estructural que el caller usa para
            # cerrar la zona dentro de su propia caja (sin listas de tipos).
            "structural_remove": False,
        }
        texts = [text for text in (raw_prompt, translated_prompt) if text and text.strip()]
        if not texts:
            return facts
        try:
            scorer = self._get_semantic_analyzer(full_ai=False)
        except Exception:
            scorer = None
        # Each wording is judged on its own scores. Taking the maximum of
        # every concept across both languages let the English verb "removes"
        # raise the body score and cancel a removal that the Spanish clause
        # had already measured (2026-10-08: "elimina tatoo de la mujer").
        judged = []
        scenario_strength = 0.0
        for text in texts:
            clauses = self._instruction_clauses(text)
            clauses.append(text.strip())
            for clause in clauses:
                scope = self._requested_change_scope(clause) or clause
                pose_hit = False
                if scorer is None:
                    continue
                try:
                    intensity = float(scorer.get_body_transform_intensity(scope))
                    scores = scorer.score_concepts(scope)
                    direction = str(scorer.get_body_direction(scope))
                except Exception:
                    continue
                body_score = max(
                    float(scores.get("attribute_body", 0.0)),
                    float(scores.get("attribute_uncover", 0.0)),
                )
                remove_score = float(scores.get("structural_remove", 0.0))
                structural_add_score = float(scores.get("structural_add", 0.0))
                background_score = float(
                    scores.get("structural_background", 0.0),
                )
                scenario_strength = max(scenario_strength, background_score)
                structural_score = max(
                    remove_score,
                    structural_add_score,
                    background_score,
                )
                structural_operation = max(remove_score, structural_add_score)
                appearance_score = max(
                    float(scores.get("attribute_appearance", 0.0)),
                    float(scores.get("target_hair", 0.0)),
                )
                recolor_score = float(scores.get("attribute_recolor", 0.0))
                body_leads = bool(
                    intensity >= 0.08 and body_score >= 0.20
                    and body_score >= structural_score * 1.25
                )
                appearance_leads = bool(
                    not pose_hit and not body_leads
                    and appearance_score >= 0.20
                    and appearance_score >= max(
                        body_score, structural_score, recolor_score,
                    ) * 1.25
                )
                # v5.1215: un cambio de escenario pide regenerar la escena
                # completa («que esté en una playa»). La competición es el
                # resto de hechos de LA MISMA cláusula, igual que en cuerpo/
                # región: sin lista de palabras nueva, el score medido
                # structural_background ya existe. Gana sobre región local:
                # pintar una zona no es cambiar de escenario.
                # v5.1216: el hecho de postura salía SOLO de la lista de
                # palabras del analizador, pero el concepto medido ya
                # existía (CONCEPTS["pose"] describe «dance/bailando»):
                # «el gato está bailando» medía pose 0,289 (0,79 con el
                # alcance «bailando») y seguía en la ruta anclada de cuerpo
                # ("exact same framing") — el gato se vestía pero no
                # bailaba. Misma competición que el resto de hechos
                # (≥0,20 y ×1,25); las keywords siguen mandando sin
                # condición (pose_hit previo intacto, nada regresa).
                pose_score = float(scores.get("pose", 0.0))
                from roop.img_editor.nlp.semantic_analyzer import (
                    distinctive_concept_token_evidence,
                    is_camera_view_request,
                )

                camera_view_hit = is_camera_view_request(scope)
                pose_has_distinct_evidence = (
                    distinctive_concept_token_evidence(scope, "pose") > 0
                )
                structural_add_leads = bool(
                    structural_add_score >= 0.14
                    and structural_add_score >= remove_score
                    and structural_add_score >= max(
                        body_score,
                        appearance_score,
                        recolor_score,
                        background_score,
                        pose_score if pose_has_distinct_evidence else 0.0,
                        float(scores.get("camera_view", 0.0))
                        if camera_view_hit else 0.0,
                    ) * 1.10
                )
                if (camera_view_hit and camera_counts_as_pose) or (
                    pose_has_distinct_evidence and pose_score >= 0.20
                    and pose_score >= max(
                        body_score, appearance_score, recolor_score,
                        structural_score, background_score,
                    ) * 1.25
                ):
                    pose_hit = True
                    facts["pose"] = True
                scenario_leads = bool(
                    not pose_hit and not body_leads
                    and background_score >= 0.20
                    and background_score >= max(
                        body_score, appearance_score, recolor_score,
                        structural_operation,
                    ) * 1.25
                )
                local_candidate = max(structural_score, recolor_score)
                local_competition = max(body_score, appearance_score)
                region_leads = bool(
                    not structural_add_leads
                    and not pose_hit and not body_leads and not appearance_leads
                    and not scenario_leads
                    and local_candidate >= 0.20
                    and local_candidate >= local_competition * 1.25
                )
                judged.append({
                    "pose": pose_hit,
                    "body": body_leads,
                    # v5.1215: quién manda la cláusula — escenario vs región.
                    "scenario": scenario_leads,
                    "intensity": intensity,
                    "direction": direction,
                    "appearance": appearance_leads,
                    "region": region_leads,
                    "structural_add": structural_add_leads,
                    "structural_add_present": bool(structural_add_score >= 0.20),
                    "recolor": bool(
                        region_leads and recolor_score >= 0.20
                        # v5.1209: mismo factor 1,25 del resto de
                        # competiciones. El ancla de "pintar" acerca
                        # "quita la pintura" al recolor (0,285 vs 0,289); sin
                        # margen, un empate por ruido voltearía una
                        # eliminación a pintado.
                        and recolor_score >= structural_score * 1.25
                    ),
                    "ambiguous": bool(
                        structural_add_leads
                        or (
                            structural_operation >= 0.20
                            and not pose_hit and not body_leads
                            and not appearance_leads and not region_leads
                        )
                    ),
                    # v5.1209: solo ELIMINAR cierra la zona (añadir o
                    # colorear no debe tragarse los objetos medidos).
                    "structural_remove": bool(
                        remove_score >= 0.20
                        and remove_score >= max(
                            structural_add_score, background_score,
                            recolor_score,
                        ) * 1.25
                    ),
                })
        body_hits = [item for item in judged if item["body"]]
        if body_hits:
            # v5.1217: la dirección mide tokens, no fonética: un typo
            # («ddesnuda», log real 23:40) deja su cláusula en "change" con
            # intensity=0.70 y, al ganar esa cláusula por intensidad, el
            # sufijo de desnudez se caía aunque la otra grafía de la MISMA
            # petición ya medía uncover ("go naked" también 0,70). La
            # dirección pertenece a la petición, no a una sola grafía: si la
            # cláusula líder no midió dirección, gana la dirección medida de
            # la siguiente cláusula corporal más fuerte.
            ordered = sorted(
                body_hits, key=lambda item: item["intensity"], reverse=True,
            )
            leading = ordered[0]
            facts["body"] = True
            facts["body_intensity"] = leading["intensity"]
            direction = str(leading["direction"])
            if direction not in ("uncover", "cover"):
                direction = next(
                    (str(item["direction"]) for item in ordered[1:]
                     if str(item["direction"]) in ("uncover", "cover")),
                    direction,
                )
            facts["body_direction"] = direction
        facts["authority"] = bool(facts["pose"] or facts["body"])
        # v5.1215: el escenario medido manda sobre la región local. Un
        # cambio de escenario no es «pintar una zona»: pide escena nueva y
        # el usuario acepta que las caras cambien con ella (prioridad:
        # que quede bien). Si alguna cláusula pide escenario, el pass se
        # desancla entero.
        facts["scenario"] = bool(
            not facts["pose"] and not facts["body"]
            and any(item.get("scenario") for item in judged)
        )
        # Same score relation as the body decision above. No edit-type list.
        # A wording that already measured a region is not cancelled by a
        # translation whose shared verb only ties with body.
        facts["local_appearance"] = bool(
            not facts["pose"] and not facts["body"] and not facts["scenario"]
            and any(item["appearance"] for item in judged)
        )
        facts["local_region"] = bool(
            not facts["pose"] and not facts["body"] and not facts["scenario"]
            and not facts["local_appearance"]
            and any(item["region"] for item in judged)
        )
        facts["surface_recolor"] = bool(
            facts["local_region"]
            and any(item["recolor"] for item in judged if item["region"])
        )
        facts["region_ambiguous"] = bool(
            not facts["pose"] and not facts["body"] and not facts["scenario"]
            and not facts["local_appearance"] and not facts["local_region"]
            and any(item["ambiguous"] for item in judged)
        )
        # v5.1209: si alguna cláusula midió una eliminación estructural, la
        # ruta de región cierra la máscara dentro de su caja; el resto (pose
        # / cuerpo / apariencia) ni llega a esa compuerta.
        facts["structural_remove"] = bool(
            any(item["structural_remove"] for item in judged)
        )
        facts["structural_add"] = bool(
            any(item["structural_add"] for item in judged)
        )
        facts["structural_add_present"] = bool(
            any(item["structural_add_present"] for item in judged)
        )
        facts["scenario_strength"] = float(scenario_strength)
        hint = _SCOPE_HINT.get()
        # «camera» no eleva hechos: su efecto (POV forzado) vive en la ruta, así
        # que no se vuelve a medir aquí.
        if (hint and hint not in ("auto", "camera")
                and not _SCOPE_HINT_EVALUATING.get()):
            facts = self._apply_scope_hint(
                facts, hint, raw_prompt, translated_prompt,
            )
        return facts

    def analyze_prompt_structure(self, text, context="editor") -> list:
        """Live prompt advice from the measurements the editor routes on.

        v5.1527 — the chips under the prompt box reuse the existing
        machinery (`_prompt_authority_facts` axes, `_visual_subject_description`,
        `_determiner_phrases`, `_split_compound_instruction`): no new word
        lists decide anything, the advice only names what was measured and
        what was not. Pure text analysis (no image, no generation); any
        failure returns no chips and editing is unaffected. Messages and
        axis labels live in `prompt_help` (config/editor_selection.json).
        """
        try:
            import json

            root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
            with open(os.path.join(root, "config", "editor_selection.json"),
                      encoding="utf-8") as stream:
                help_cfg = json.load(stream)["prompt_help"]
            messages = dict(help_cfg["messages"])
            # v5.1527: Generate (sin foto) y Animate (video) comparten la
            # medición; solo cambian los textos que presuponen foto.
            context_cfg = help_cfg.get("contexts", {}).get(context, {})
            messages.update(context_cfg.get("messages", {}))
            axis_labels = help_cfg["axis_labels"]
        except Exception:
            return []
        raw = (text or "").strip()
        if not raw:
            return [{"level": "info", "text": messages["empty"]}]
        chips = []
        tokens = re.findall(r"[a-záéíóúñ]+", raw.casefold())
        subject = self._visual_subject_description(raw)
        subject_tokens = re.findall(r"[a-záéíóúñ]+", (subject or "").casefold())
        phrases = self._determiner_phrases(raw)
        plural_pronouns = {"they", "them", "themselves", "ellos", "ellas"}
        singular_pronouns = {"she", "he", "it", "him", "ella", "esto", "eso"}
        first = tokens[0] if tokens else ""
        # El sujeto gramatical manda sobre el resto de avisos de sujeto:
        # el pronombre decide si el referente es medible (v5.1526).
        bare_whole_clause = (
            bool(subject)
            and subject.casefold() == raw.casefold()
            and not phrases
        )
        if first in plural_pronouns:
            chips.append({"level": "info", "text": messages["plural_pronoun"]})
        elif first in singular_pronouns and not phrases:
            chips.append({"level": "warn", "text": messages["singular_pronoun"]})
        elif phrases:
            chips.append({
                "level": "ok",
                "text": messages["subject_ok"].format(subject=phrases[0]),
            })
        elif subject and not bare_whole_clause:
            chips.append({
                "level": "ok",
                "text": messages["subject_ok"].format(subject=subject),
            })
        elif subject and len(subject_tokens) <= 3:
            # Bare noun phrase («vestido rojo»): the whole clause IS the
            # named thing; longer bare clauses are verb phrases with no
            # named subject («más saturado y nítido»).
            chips.append({
                "level": "ok",
                "text": messages["subject_ok"].format(subject=subject),
            })
        else:
            chips.append({"level": "warn", "text": messages["no_subject"]})
        try:
            facts = self._prompt_authority_facts(raw, raw)
        except Exception:
            facts = {}
        measured = [
            axis_labels[key] for key in axis_labels if facts.get(key)
        ]
        if measured:
            chips.append({
                "level": "ok",
                "text": messages["axis_measured"].format(
                    axes=", ".join(measured)),
            })
        else:
            chips.append({"level": "warn", "text": messages["no_axis"]})
        try:
            clauses = self._split_compound_instruction(raw) or []
        except Exception:
            clauses = []
        if len(clauses) > 1:
            chips.append({"level": "info", "text": messages["multi_clause"]})
        return chips

    def _visual_subject_descriptions(self, text: str) -> list:
        """Visual subject phrases of one instruction, deduped by spelling."""
        if not text or not text.strip():
            return []
        pieces = self._instruction_clauses(text)
        pieces.append(text.strip())
        out, seen = [], set()
        for piece in pieces:
            description = self._visual_subject_description(piece)
            key = description.casefold()
            if description and key not in seen:
                seen.add(key)
                out.append(description)
        return out

    def _subject_queries(self, raw_prompt: str, translated_prompt: str) -> list:
        """Visual subject phrases, one entry per spelling regardless of case."""
        queries, seen = [], set()
        for text in (translated_prompt, raw_prompt):
            for description in self._visual_subject_descriptions(text):
                key = description.casefold()
                if key not in seen:
                    seen.add(key)
                    queries.append(description)
        return queries

    def _translated_subject_counterpart(
        self, query: str, raw_prompt: str, translated_prompt: str,
    ) -> str:
        """Same visual subject as `query` but spelled in the translated text.

        The measured mask can win with either spelling (log real 22:25,
        edit_1792182345: 'Man' midió 0,01% y 'el hombre' 6,6% → el grupo
        quedó con el texto en español y la instrucción despachada a LongCat
        viajó sin traducir; el cumplimiento fue casi nulo y el hombre siguió
        con pelo). El emparejamiento es por posición: ambos textos se
        parten en las mismas cláusulas y el traductor es fiel.
        """
        raw_descriptions = self._visual_subject_descriptions(raw_prompt)
        translated_descriptions = self._visual_subject_descriptions(translated_prompt)
        key = (query or "").casefold()
        for index, description in enumerate(raw_descriptions):
            if description.casefold() == key:
                if index < len(translated_descriptions):
                    return translated_descriptions[index]
                return ""
        return ""

    @staticmethod
    def _grow_measured_subject(region: np.ndarray, faces, width: int, height: int) -> Optional[np.ndarray]:
        """Soften the edge of a measured subject that already covers a face.

        A tall full-height band repaints the wall and cuts the person beside
        them. The margin stays a small fraction of the measured region. The
        work copy keeps the long side at or below 768 px.
        """
        long_side = max(int(width), int(height))
        scale = 1.0 if long_side <= 768 else 768.0 / float(long_side)
        work_w = max(1, int(round(width * scale)))
        work_h = max(1, int(round(height * scale)))
        if scale < 1.0:
            small = cv2.resize(region, (work_w, work_h), interpolation=cv2.INTER_AREA)
        else:
            small = region
        matched = False
        for face in faces:
            x1, y1, x2, y2 = [int(v) for v in face.bbox]
            if scale < 1.0:
                x1, y1 = int(x1 * scale), int(y1 * scale)
                x2, y2 = int(round(x2 * scale)), int(round(y2 * scale))
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(work_w, x2), min(work_h, y2)
            if x2 <= x1 or y2 <= y1:
                continue
            if float((small[y1:y2, x1:x2] > 96).mean()) >= 0.15:
                matched = True
                break
        if not matched:
            return None
        ys, xs = np.nonzero(small > 96)
        if ys.size == 0:
            return None
        blob_h = int(ys.max() - ys.min() + 1)
        blob_w = int(xs.max() - xs.min() + 1)
        margin = max(3, int(round(0.06 * max(blob_h, blob_w))))
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (margin * 2 + 1, margin * 2 + 1))
        grown = cv2.dilate((small > 96).astype(np.uint8) * 255, kernel, iterations=1)
        top = max(0, int(ys.min()) - margin)
        bottom = min(work_h, int(ys.max()) + margin + 1)
        left = max(0, int(xs.min()) - margin)
        right = min(work_w, int(xs.max()) + margin + 1)
        limited = np.zeros_like(grown)
        limited[top:bottom, left:right] = grown[top:bottom, left:right]
        soft = cv2.GaussianBlur(limited, (0, 0), 1.2)
        if scale < 1.0:
            soft = cv2.resize(soft, (width, height), interpolation=cv2.INTER_LINEAR)
        return soft

    @staticmethod
    def _region_contains_a_face(region: np.ndarray, faces, width: int, height: int) -> bool:
        """Whether the measured region IS a person: a whole face sits inside it.

        A recolor whose requested part is not measurable must not repaint a
        whole person, so the abstention fires when the measured region is a
        detected face's person. _grow_measured_subject only asks whether the
        region touches a face (15% of its bbox), which a surface mask that
        bleeds over a face edge also satisfies — and then a measured wall
        behind a full-body person was thrown away as «a person without its
        part» and was never painted (2026-10-16: wall measured 13.9% of the
        photo, grazed ~33% of a tiny face bbox, discarded). A person contains
        its face; a surface merely grazes it. Containment is definitional —
        every pixel of the face bbox lies inside the region — so there is no
        tuned share to hardcode.
        """
        binary = np.asarray(region) > 96
        if binary.shape[:2] != (height, width):
            binary = cv2.resize(
                binary.astype(np.uint8), (width, height),
                interpolation=cv2.INTER_NEAREST,
            ) > 0
        for face in faces:
            x1, y1, x2, y2 = [int(v) for v in face.bbox]
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(width, x2), min(height, y2)
            if x2 <= x1 or y2 <= y1:
                continue
            if bool(binary[y1:y2, x1:x2].all()):
                return True
        return False

    @staticmethod
    def _region_contained_face_count(region: np.ndarray, faces, width: int, height: int) -> int:
        """How many detected faces sit wholly inside the measured region.

        Same containment definition as `_region_contains_a_face`, counted:
        a region holding two or more whole faces is the group those faces
        belong to, not a surface fragment that grazes one face.
        """
        binary = np.asarray(region) > 96
        if binary.shape[:2] != (height, width):
            binary = cv2.resize(
                binary.astype(np.uint8), (width, height),
                interpolation=cv2.INTER_NEAREST,
            ) > 0
        count = 0
        for face in faces or ():
            x1, y1, x2, y2 = [int(v) for v in face.bbox]
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(width, x2), min(height, y2)
            if x2 <= x1 or y2 <= y1:
                continue
            if bool(binary[y1:y2, x1:x2].all()):
                count += 1
        return count

    @staticmethod
    def _masks_are_same_subject(first: np.ndarray, second: np.ndarray) -> bool:
        left = np.asarray(first) > 96
        right = np.asarray(second) > 96
        if left.shape != right.shape:
            return False
        smaller = int(min(left.sum(), right.sum()))
        if smaller <= 0:
            return False
        shared = int(np.logical_and(left, right).sum())
        return shared / float(smaller) >= 0.45

    def _clauses_with_subject(self, text: str) -> list:
        clauses = []
        current_subject = ""
        for piece in re.split(r"\s*[,;]\s*", text or ""):
            piece = piece.strip()
            if not piece:
                continue
            subject = self._visual_subject_description(piece)
            if subject:
                current_subject = subject.casefold()
                clauses.append((current_subject, piece))
            elif current_subject:
                clauses.append((current_subject, piece))
            else:
                clauses.append(("", piece))
        return clauses

    def _group_measured_subjects(self, measured: list, raw_prompt: str, translated_prompt: str) -> list:
        """One edit per person. The same person worded twice stays one edit."""
        if not measured:
            return []
        parent = list(range(len(measured)))

        def find(index):
            while parent[index] != index:
                parent[index] = parent[parent[index]]
                index = parent[index]
            return index

        for index, item in enumerate(measured):
            for earlier in range(index):
                if self._masks_are_same_subject(item["region"], measured[earlier]["region"]):
                    parent[find(index)] = find(earlier)
        clusters = {}
        for index, item in enumerate(measured):
            clusters.setdefault(find(index), []).append(item)
        english = self._clauses_with_subject(translated_prompt)
        original = self._clauses_with_subject(raw_prompt)
        groups = []
        for items in clusters.values():
            names = {item["query"].casefold() for item in items}
            # La máscara puede ganar con cualquiera de las dos grafías (log
            # 22:25: 'Man' midió 0,01% y 'el hombre' 6,6% → instrucción
            # despachada en español y cumplimiento casi nulo). El nombre se
            # empareja por posición con su traducción para que el TEXTO que
            # viaja al modelo sea el traducido aunque la consulta cruda
            # haya medido la máscara.
            for item in items:
                counterpart = self._translated_subject_counterpart(
                    item["query"], raw_prompt, translated_prompt,
                )
                if counterpart:
                    names.add(counterpart.casefold())
            chosen = [piece for subject, piece in english if subject in names or (not subject and len(clusters) == 1)]
            if not chosen:
                chosen = [piece for subject, piece in original if subject in names or (not subject and len(clusters) == 1)]
            parts = []
            seen = set()
            for piece in chosen:
                key = piece.casefold()
                if key not in seen:
                    seen.add(key)
                    parts.append(piece)
            if not parts and len(clusters) == 1:
                full_text = (translated_prompt or raw_prompt or "").strip()
                if full_text:
                    parts = [full_text]
            if not parts:
                continue
            union = items[0]["region"]
            for item in items[1:]:
                union = np.maximum(union, item["region"])
            groups.append({
                "text": ", ".join(parts),
                "mask": Image.fromarray(union).convert("L"),
                "coverage": float((union > 96).mean()),
            })
        return groups

    def _instruction_needs_prompt_authority(self, raw_prompt: str, translated_prompt: str) -> bool:
        """Pose or body instructions lose when the photo is also a latent anchor."""
        return self._prompt_authority_facts(raw_prompt, translated_prompt)["authority"]

    def _measured_edit_mask(
        self,
        image: Image.Image,
        raw_prompt: str,
        translated_prompt: str,
        faces,
    ) -> Optional[Image.Image]:
        """Locate the described subject on this photo and grow that region.

        The query is the grammatical subject of the instruction. No gender,
        garment, or edit-type list decides who is edited. Faces only expand
        a region that already overlaps the measured subject.
        """
        passes = self._measured_subject_passes(image, raw_prompt, translated_prompt, faces)
        if len(passes) == 1:
            return passes[0]["mask"]
        return None

    @staticmethod
    def _load_region_model(config: dict):
        """Load the explicitly configured local model without downloading."""
        from roop.img_editor import prompt_rewriter  # prepares Windows DLL path

        configured = config["model_path"]
        root = prompt_rewriter.get_project_root()
        model_path = os.path.join(root, configured)
        if not os.path.isfile(model_path):
            print(f"[ImgEditor] Modelo local de zonas ausente: {model_path}", flush=True)
            return None
        context_size = int(config["context_size"])
        gpu_layers = int(config["gpu_layers"])
        if context_size <= 0 or gpu_layers < 0:
            raise ValueError("Configuración no válida del modelo local de zonas")
        # prompt_rewriter prepares the installed Windows CUDA DLL path.
        from llama_cpp import Llama
        return Llama(model_path=model_path, n_ctx=context_size,
                     n_gpu_layers=gpu_layers, verbose=True)

    @staticmethod
    def _region_proposals(instruction: str, config: dict) -> list:
        """Load only the configured local planner and close it after inference."""
        from roop.img_editor.prompt_rewriter import PromptRewriter

        llm = ImgEditorManager._load_region_model(config)
        if llm is None:
            return []
        try:
            return PromptRewriter._classify_edit_support(instruction, llm)
        finally:
            llm.close()

    def _ambiguous_region_translation(self, instruction: str) -> Optional[str]:
        """Translate only a measured ambiguous edit, using the local planner."""
        from roop.img_editor.prompt_rewriter import PromptRewriter

        try:
            import json

            root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
            with open(os.path.join(root, "config", "model_configs.json"), encoding="utf-8") as stream:
                _region_cfg = json.load(stream)
                # LongCat retirado → bloque kontext; fallback legacy longcat.
                config = (_region_cfg.get("kontext") or _region_cfg.get("longcat") or {})["region_proposal"]
            translation = config["ambiguous_translation"]
            if translation["enabled"] is not True:
                return instruction
            llm = self._load_region_model(config)
            if llm is None:
                return None
            try:
                translated = PromptRewriter._translate_edit_instruction(instruction, llm, translation)
            finally:
                llm.close()
            if translated:
                print(f"[ImgEditor] Traducción local de la instrucción ambigua: {translated}", flush=True)
            return translated
        except Exception as exc:
            print(f"[ImgEditor] Traducción local no disponible: {exc}", flush=True)
            return None

    def _people_fallback_passes(
        self, image: Image.Image, instruction: str, masker, faces=(),
        query: str = "", max_coverage: float = 0.9,
    ) -> list:
        """People of the photo when the instruction names nobody concrete.

        v5.1526 — «They masturbate» (log 2026-12-10 18:56): the planner
        proposed the support «bed», the grammar subject is the whole
        clause («they masturbate» segments empty) and the edit died as
        «Región no medida» although the photo holds the people the
        pronoun refers to. The referent is measured, not guessed: the
        configured people query segments the photo and only components
        holding a detected face survive. Plural pronouns only (grammar,
        no edit vocabulary): a singular pronoun or an imperative keeps
        the previous abstention instead of editing everyone in frame.
        """
        tokens = re.findall(r"[a-z]+", (instruction or "").casefold())
        plural_pronouns = {"they", "them", "themselves", "ellos", "ellas"}
        if not tokens or tokens[0] not in plural_pronouns or not faces:
            return []
        try:
            measured = masker.generate_mask(image, query)
        except Exception:
            return []
        if measured is None:
            return []
        measured = measured.convert("L")
        if measured.size != image.size:
            measured = measured.resize(image.size, Image.Resampling.BILINEAR)
        coverage = self._mask_coverage(measured)
        if not 0.0 < coverage <= max_coverage:
            return []
        filtered = np.asarray(
            self._removal_face_component(np.asarray(measured), faces)
        )
        binary = filtered >= 128
        centers_inside = 0
        for face in faces or ():
            bbox = getattr(face, "bbox", None)
            if bbox is None or len(bbox) < 4:
                continue
            cx = int(min(max((float(bbox[0]) + float(bbox[2])) / 2.0, 0), image.width - 1))
            cy = int(min(max((float(bbox[1]) + float(bbox[3])) / 2.0, 0), image.height - 1))
            if bool(binary[cy, cx]):
                centers_inside += 1
        if not centers_inside:
            return []
        coverage = self._mask_coverage(Image.fromarray(filtered, "L"))
        if not 0.0 < coverage <= max_coverage:
            return []
        continued = self._continue_measured_region(
            Image.fromarray(filtered, "L"), filtered,
        )
        final_mask = continued if continued is not None else Image.fromarray(filtered, "L")
        print(
            f"[ImgEditor] Sin sujeto nombrado: las personas medidas con "
            f"cara ({centers_inside}) son la zona ({coverage:.1%})",
            flush=True,
        )
        return [{
            "text": instruction,
            "mask": final_mask,
            "coverage": coverage,
            "measured_request": True,
        }]

    def _proposed_region_passes(
        self, image: Image.Image, instruction: str, masker, faces=(),
        allow_multiple: bool = False,
    ) -> list:
        """Ground a local language model's region proposal in this photo.

        This fallback keeps the complete instruction. The model supplies only
        segmenter queries whose words already occur in the request.
        """
        if masker is None:
            return []
        try:
            import json

            root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
            with open(os.path.join(root, "config", "model_configs.json"), encoding="utf-8") as stream:
                _region_cfg = json.load(stream)
                # LongCat retirado → bloque kontext; fallback legacy longcat.
                config = (_region_cfg.get("kontext") or _region_cfg.get("longcat") or {})["region_proposal"]
            if config["enabled"] is not True:
                return []
            max_coverage = float(config["max_coverage"])
            if not 0.0 < max_coverage < 1.0:
                raise ValueError("region_proposal.max_coverage debe estar entre 0 y 1")
            people_query = config["people_fallback_query"]
            if not isinstance(people_query, str) or not people_query.strip():
                raise ValueError("region_proposal.people_fallback_query debe ser texto no vacío")
            proposals = self._region_proposals(instruction, config)
            tokens = set(re.findall(
                r"\w+", _strip_possessive(instruction.casefold())
            ))
            grounded = []
            seen_queries = set()
            for query in proposals:
                words = re.findall(
                    r"\w+", _strip_possessive(query.casefold())
                )
                projected = " ".join(
                    word for word in dict.fromkeys(
                        word for word in words if word in tokens
                    ) if len(word) > 1
                )
                if projected and projected not in seen_queries:
                    grounded.append(projected)
                    seen_queries.add(projected)
            if not grounded or (len(grounded) != 1 and not allow_multiple):
                # v5.1345 — la propuesta del modelo local puede nombrar algo
                # que NO está en la instrucción (medido 2026-11-13: «must go
                # topless» → propuso «chest» → sin coincidencia → se devolvía
                # la foto intacta). La decisión no puede ser abandonar: el
                # sujeto lo da la gramática de la instrucción (sintagma
                # determinante, sin vocabulario de prendas) y la región la
                # mide el segmentador en la foto. Si el segmentador no
                # encuentra una zona plausible, las compuertas de abajo siguen
                # rechazándola; nunca se repinta a ciegas.
                subject = self._visual_subject_description(instruction)
                if subject:
                    grounded = [subject]
                else:
                    print(
                        "[ImgEditor] La propuesta no identifica una sola zona "
                        "de la instrucción",
                        flush=True,
                    )
                    # v5.1526: sin sujeto gramatical, el pronombre plural
                    # refiere a las personas de la foto (medidas abajo).
                    return self._people_fallback_passes(
                        image, instruction, masker, faces,
                        people_query, max_coverage,
                    )
            best = None
            best_coverage = 0.0
            measured_regions = []
            for query in grounded:
                try:
                    measured = masker.generate_mask(image, query)
                except Exception:
                    continue
                if measured is None:
                    continue
                measured = measured.convert("L")
                if measured.size != image.size:
                    measured = measured.resize(image.size, Image.Resampling.BILINEAR)
                coverage = self._mask_coverage(measured)
                if faces and self._grow_measured_subject(
                    np.asarray(measured), faces, image.width, image.height,
                ) is not None:
                    continue
                if allow_multiple and 0.0 < coverage <= max_coverage:
                    measured_regions.append(measured)
                if best_coverage < coverage <= max_coverage:
                    best, best_coverage = measured, coverage
            if allow_multiple:
                if len(measured_regions) != len(grounded):
                    # v5.1526: nada medido con sujeto plural sin nombre
                    # («they masturbate») → las personas de la foto.
                    if not measured_regions:
                        return self._people_fallback_passes(
                            image, instruction, masker, faces,
                            people_query, max_coverage,
                        )
                    return []
                final = np.zeros((image.height, image.width), dtype=np.uint8)
                for measured in measured_regions:
                    pixels = np.asarray(measured.convert("L"), dtype=np.uint8)
                    continued = self._continue_measured_region(measured, pixels)
                    if continued is not None:
                        pixels = np.asarray(continued.convert("L"), dtype=np.uint8)
                    if pixels.shape[:2] != final.shape:
                        pixels = cv2.resize(
                            pixels, (image.width, image.height),
                            interpolation=cv2.INTER_LINEAR,
                        )
                    final = np.maximum(final, pixels)
                final_mask = Image.fromarray(final, "L")
                best_coverage = self._mask_coverage(final_mask)
                if best_coverage > max_coverage:
                    return []
            elif best is None:
                # v5.1526: sujeto gramatical sin medición y pronombre
                # plural → las personas medidas de la foto son la zona.
                return self._people_fallback_passes(
                    image, instruction, masker, faces,
                    people_query, max_coverage,
                )
            else:
                continued = self._continue_measured_region(best, np.asarray(best))
                final_mask = continued if continued is not None else best
            if faces and self._grow_measured_subject(
                np.asarray(final_mask), faces, image.width, image.height,
            ) is not None:
                return []
            print(
                f"[ImgEditor] Zona propuesta por modelo local y medida en la foto: {best_coverage:.1%}",
                flush=True,
            )
            return [{
                "text": instruction,
                "mask": final_mask,
                "coverage": best_coverage,
            }]
        except Exception as exc:
            print(f"[ImgEditor] Propuesta local de zona no disponible: {exc}", flush=True)
            return []

    def _measure_camera_followup_mask(
        self, image: Image.Image, instruction: str,
    ) -> Optional[Image.Image]:
        """Measure every local support before a post-camera edit."""
        clauses = self._split_compound_instruction(instruction) or [instruction]
        masker = self._get_clipseg_masker()
        if masker is None:
            return None
        height, width = image.height, image.width
        combined = np.zeros((height, width), dtype=np.uint8)
        for clause in clauses:
            passes = self._proposed_region_passes(
                image, clause, masker, allow_multiple=True,
            )
            if not passes:
                return None
            clause_mask = np.zeros_like(combined)
            for item in passes:
                mask = item.get("mask")
                if not isinstance(mask, Image.Image):
                    continue
                if mask.size != image.size:
                    mask = mask.resize(image.size, Image.Resampling.NEAREST)
                clause_mask = np.maximum(
                    clause_mask, np.asarray(mask.convert("L"), dtype=np.uint8),
                )
            if not clause_mask.any():
                return None
            combined = np.maximum(combined, clause_mask)
        if not combined.any():
            return None
        return Image.fromarray(combined, "L")

    def _grow_recolor_surface(
        self, image: Image.Image, region, faces=(), masker=None,
    ) -> Optional[Image.Image]:
        """Follow the measured color to the end of the surface.

        A recolor that names no distinct part requests the WHOLE surface
        («las paredes son de color gris» asks for the walls, not a patch of
        them). The segmenter lights only the fragment where its query is
        most visible — 5,8 % of the hotel photo (edit 22:39 of 17/10,
        ui_start_20261017_220140) — and `_continue_measured_region` only
        fills holes INSIDE that fragment, so the sampler hole and the paste
        covered a feathered patch and the rest of the wall kept its old
        color (edit_1792269760: the recurring patchy-walls defect, this
        time from coverage, not from routing — the v5.1209 recolor route
        did activate).

        The bound is the surface's own color envelope: the p90 spread of
        the measured fragment plus the same flat separation of 18 this path
        already uses. The surface's own shading stays in; the next surface
        (headboard, sheet, skin, curtain) lies past it and connectivity
        ends there. The person and measured-object guards run before the
        flood, the same guards the person path uses.
        """
        seed = np.asarray(region)
        if seed.ndim > 2:
            seed = seed[..., 0]
        seed = seed >= 96
        if int(seed.sum()) < 48:
            return None
        height, width = seed.shape
        photo = np.asarray(image.convert("RGB"), dtype=np.float32)
        if photo.shape[:2] != (height, width):
            photo = cv2.resize(
                photo, (width, height), interpolation=cv2.INTER_AREA,
            ).astype(np.float32)
        long_side = max(height, width)
        if long_side > 768:
            # The same work size as the other mask math: the color
            # distances of a 43 MP frame stall the edit before anything is
            # generated.
            scale = 768.0 / float(long_side)
            work_size = (
                max(1, int(round(width * scale))),
                max(1, int(round(height * scale))),
            )
            small_faces = []
            for face in faces or []:
                box = tuple(float(value) * scale for value in face.bbox)
                small_faces.append(SimpleNamespace(bbox=box))
            grown = self._grow_recolor_surface(
                image.resize(work_size, Image.Resampling.BOX),
                cv2.resize(
                    seed.astype(np.uint8) * 255, work_size,
                    interpolation=cv2.INTER_NEAREST,
                ),
                faces=small_faces, masker=masker,
            )
            if grown is None:
                return None
            return grown.resize((width, height), Image.Resampling.NEAREST)
        ys, xs = np.where(seed)
        span = max(
            int(ys.max() - ys.min() + 1), int(xs.max() - xs.min() + 1),
        )
        from roop.img_editor.element_selection import load_settings

        erode_r = max(2, int(round(
            span * float(load_settings()["edit"]["recolor_seed_erosion_fraction"])
        )))
        # v5.1519: erosión por distancia (dist. al fondo > r), sin kernel.
        core = cv2.distanceTransform(
            seed.astype(np.uint8), cv2.DIST_L2, 5,
        ) > float(erode_r)
        if int(core.sum()) < 48:
            core = seed
        median_color = np.median(photo[core], axis=0)
        color_distance = np.linalg.norm(photo - median_color, axis=2)
        spread = float(np.percentile(color_distance[core], 90))
        max_spread = float(
            load_settings()["edit"]["recolor_growth_max_seed_color_spread"]
        )
        if not 0.0 < max_spread < 255.0:
            raise ValueError(
                "edit.recolor_growth_max_seed_color_spread must be between 0 and 255"
            )
        if spread >= max_spread:
            fraction = float(
                load_settings()["edit"]["recolor_heterogeneous_seed_erosion_fraction"]
            )
            if not 0.0 < fraction < 0.5:
                raise ValueError(
                    "edit.recolor_heterogeneous_seed_erosion_fraction must be between 0 and 0.5"
                )
            radius = max(1, int(round(max(image.size) * fraction)))
            kernel = cv2.getStructuringElement(
                cv2.MORPH_ELLIPSE, (radius * 2 + 1, radius * 2 + 1),
            )
            core_seed = cv2.erode(seed.astype(np.uint8), kernel) > 0
            try:
                refined = self._refine_measured_silhouette(
                    image, seed, core_seed,
                    load_settings()["edit"]["measured_silhouette"],
                ) if core_seed.any() else None
            except cv2.error as exc:
                print(
                    f"[ImgEditor] Refinamiento visual no disponible; "
                    f"se conserva la región medida: {exc}",
                    flush=True,
                )
                refined = None
            print(
                f"[ImgEditor] Superficie de color heterogéneo "
                f"(dispersión={spread:.1f}); "
                "se perfila la región medida sin extender por color",
                flush=True,
            )
            return (
                Image.fromarray(refined.astype(np.uint8) * 255, "L")
                if refined is not None else None
            )
        limit = max(spread + 18.0, 18.0)
        same = color_distance <= limit
        same |= seed
        same = ImgEditorManager._drop_other_person_contact(
            photo, same, seed, faces or (),
        )
        same = ImgEditorManager._drop_measured_object(
            photo, same, seed, faces or (), masker, None, None,
        )
        touch = seed & same
        if int(touch.sum()) < 48:
            return None
        _count, labels = cv2.connectedComponents(
            same.astype(np.uint8), connectivity=8,
        )
        keep = np.zeros(seed.shape, dtype=bool)
        for label in np.unique(labels[touch]):
            label = int(label)
            if label:
                keep |= labels == label
        added = int((keep & ~seed).sum())
        if added < 48:
            return None
        print(
            f"[ImgEditor] La zona recolor sigue la superficie completa "
            f"(+{added} px); donde el color cambia queda fuera",
            flush=True,
        )
        merged = np.where(keep, 255, 0).astype(np.uint8)
        merged = cv2.GaussianBlur(merged, (31, 31), 0)
        return Image.fromarray(merged, "L")

    def _complete_surface_recolor(
        self, original: Image.Image, edited: Image.Image, surface: Image.Image,
        faces=(),
    ) -> Optional[Image.Image]:
        """Paint the surface's old-colour remnant with the colour it already got.

        The edit model recolours the surface and keeps the strip that touches
        people, furniture and blinds in the old colour: measured 2026-11-02 on a
        real edit, the raw generation (FastEdit_01057_.png) already carried the
        orange band beside the woman, the arm, the foot and the bed. The paste
        only writes the change it can measure, so that strip stayed orange and a
        repeated instruction could no longer find it (0,6 % < the 4 % floor).
        A repeat therefore returned the same photo, byte for byte.

        This is not another generation and no shape, colour or word list is
        involved: the old colour, the new colour, the seam and the shading all
        come from the pixels of the measured surface. Only the surface is
        touched, only pixels that still carry its old colour, and only where
        they are connected to the part the model did recolour — a same-colour
        object separated by another colour stays.
        """
        if surface is None:
            return None
        try:
            width, height = original.size
            mask = surface.convert("L")
            if mask.size != original.size:
                mask = mask.resize(original.size, Image.Resampling.NEAREST)
            source = original.convert("RGB")
            result = edited.convert("RGB")
            if result.size != source.size:
                result = result.resize(source.size, Image.Resampling.LANCZOS)
            long_side = max(width, height)
            scale = 768.0 / float(long_side) if long_side > 768 else 1.0
            work = (
                max(1, int(round(width * scale))),
                max(1, int(round(height * scale))),
            )
            small_source = (
                source if scale == 1.0
                else source.resize(work, Image.Resampling.BOX)
            )
            small_edit = (
                result if scale == 1.0
                else result.resize(work, Image.Resampling.BOX)
            )
            small_mask = (
                np.asarray(mask) if scale == 1.0
                else np.asarray(mask.resize(work, Image.Resampling.NEAREST))
            ) >= 96
            area = int(small_mask.sum())
            if area < 48:
                return None
            src_arr = np.asarray(small_source, dtype=np.int16)
            edit_arr = np.asarray(small_edit, dtype=np.int16)
            delta = np.abs(edit_arr - src_arr).max(axis=2)
            inside = delta[small_mask]
            if inside.size < 48:
                return None
            strong = float(np.percentile(inside, 98.0))
            if strong < 4.0:
                return None
            threshold = float(
                max(3.0, min(_otsu_threshold(inside.reshape(-1)), strong))
            )
            changed = (delta >= threshold) & small_mask
            new_px = changed
            old_px = small_mask & ~changed
            if int(old_px.sum()) < 48:
                return None
            # A pass that barely moved the surface is a no-op or a ghost and has
            # its own retry; here there is no new colour to copy from.
            if int(new_px.sum()) < max(48, int(round(area * 0.20))):
                return None
            lab_src = cv2.cvtColor(
                np.asarray(small_source), cv2.COLOR_RGB2LAB,
            )
            lab_edit = cv2.cvtColor(
                np.asarray(small_edit), cv2.COLOR_RGB2LAB,
            )
            target_a = float(np.median(lab_edit[..., 1][new_px]))
            target_b = float(np.median(lab_edit[..., 2][new_px]))
            l_new = float(np.median(lab_edit[..., 0][new_px]))
            old_ref = np.median(
                lab_src[small_mask].astype(np.float32), axis=0,
            )
            # The envelope is the surface's OWN colour cluster. A p90 over all
            # unchanged pixels is contaminated by whatever else the mask covers
            # (a picture frame, a dark object): measured in the contract, a 10 %
            # of foreign content pushed the limit from 20 to 170 and the whole
            # frame plus an isolated patch came in. A robust sigma (MAD) keeps
            # the surface's shading and leaves the foreign colours out.
            distance = np.linalg.norm(
                lab_src.astype(np.float32) - old_ref, axis=2,
            )
            surface_distance = distance[small_mask]
            median_distance = float(np.median(surface_distance))
            mad = float(np.median(np.abs(surface_distance - median_distance)))
            spread = 1.4826 * mad
            limit = max(median_distance + 4.0 * spread, 22.0)
            # v5.1264: mas flexible (4*sigma, piso 22) para que el resto del
            # color viejo (halo) entre en la reparacion sin inventar rellenos.
            # "Still old" is a property of what the edit shows, not of the
            # source: the source is old everywhere. Testing the source let a
            # second pass re-detect the pixels the first one had just painted,
            # because the endpoint threshold drifts with the new delta
            # distribution (measured: threshold 3 -> 96 and 40 % of the surface
            # repainted for no visible gain).
            remnant_distance = np.linalg.norm(
                lab_edit.astype(np.float32) - old_ref, axis=2,
            )
            residual = old_px & (remnant_distance <= limit)
            if int(residual.sum()) < 48:
                return None
            l_old = float(np.median(lab_src[..., 0][residual]))
            _count, labels = cv2.connectedComponents(
                (residual | new_px).astype(np.uint8), connectivity=8,
            )
            touching = {int(value) for value in np.unique(labels[new_px]) if value}
            keep = np.zeros(small_mask.shape, dtype=bool)
            for label in touching:
                keep |= labels == label
            keep &= residual
            if faces:
                small_faces = []
                for face in faces:
                    box = tuple(float(value) * scale for value in face.bbox)
                    small_faces.append(SimpleNamespace(bbox=box))
                keep = ImgEditorManager._drop_other_person_contact(
                    np.asarray(small_source, dtype=np.uint8),
                    keep, small_mask, small_faces,
                )
            painted = int(keep.sum())
            if painted < 48:
                return None
            # More than half of the surface still in the old colour is not a rim
            # left by the model but a surface that was not recoloured at all.
            if painted > int(area * 0.5):
                return None
            # The write is exact inside the remnant and stops at its border. A
            # feathered write leaves the border partially old, so a repeated
            # instruction repaints it again: measured in the contract, the second
            # pass rewrote 4096 px by up to 27 levels and never settled. The
            # continuity comes from the surface itself — the chroma is the one
            # the model already used and the luminance keeps the old shading —
            # so the border needs no synthetic gradient.
            alpha = cv2.resize(
                keep.astype(np.uint8) * 255, (width, height),
                interpolation=cv2.INTER_NEAREST,
            ).astype(np.float32) / 255.0
            ys, xs = np.where(alpha > 0.0)
            if not len(ys):
                return None
            x0, x1 = int(xs.min()), int(xs.max()) + 1
            y0, y1 = int(ys.min()), int(ys.max()) + 1
            # v5.1266: intensidad multiplicativa (`scale_l`) + eliminación reforzada (9x9 + 1.5x)
            # conserva el sombreado pero puede desajustar la intensidad cuando
            # la fuente y el destino tienen distancias luminosas distintas
            # (p. ej. pared gris oscura vs gris claro). Se usa escala
            # multiplicativa: L * (l_new / l_old) para que la intensidad
            # coincida exactamente con la medida y el sombreado local se
            # conserve proporcionalmente.
            # v5.1266: escala multiplicativa con límite conservador (clip 0.85-1.15)
            # para evitar desviaciones de color del modelo que dejen la foto distinta.
            scale_l_raw = float(l_new) / float(l_old) if l_old > 0 else 1.0
            scale_l = float(np.clip(scale_l_raw, 0.85, 1.15))
            out = np.array(result, dtype=np.uint8)
            tile = 1024
            for y in range(y0, y1, tile):
                for x in range(x0, x1, tile):
                    y2, x2 = min(y1, y + tile), min(x1, x + tile)
                    local_alpha = alpha[y:y2, x:x2]
                    if float(local_alpha.max()) <= 0.0:
                        continue
                    patch = out[y:y2, x:x2]
                    lab = cv2.cvtColor(patch, cv2.COLOR_RGB2LAB).astype(np.float32)
                    lab[..., 1] = target_a
                    lab[..., 2] = target_b
                    lab[..., 0] = np.clip(lab[..., 0] * scale_l, 0.0, 255.0)
                    recoloured = cv2.cvtColor(
                        np.clip(lab, 0, 255).astype(np.uint8),
                        cv2.COLOR_LAB2RGB,
                    )
                    blend = local_alpha[..., None]
                    out[y:y2, x:x2] = (
                        recoloured.astype(np.float32) * blend
                        + patch.astype(np.float32) * (1.0 - blend)
                    ).astype(np.uint8)
            print(
                f"[ImgEditor] Superficie completada: {painted} px del color viejo "
                f"({painted / float(area):.1%} de la zona) pasan al color medido",
                flush=True,
            )
            return Image.fromarray(out, "RGB")
        except Exception as completion_error:
            print(
                f"[ImgEditor] Superficie sin completar: {completion_error}",
                flush=True,
            )
            return None

    def _use_body_full_frame(self, image, facts, passes, request_region, faces):
        """Use the approved reframe only for a measured whole person."""
        from roop.img_editor.element_selection import load_settings

        settings = load_settings()["edit"]["body_frame_policy"]
        hint = (_SCOPE_HINT.get() or "auto").strip().lower()
        hint_applied = _SCOPE_HINT_APPLIED.get() is True
        if hint_applied and hint != "body":
            return False
        if (not (hint_applied and hint == "body")
                and float(facts.get("body_intensity") or 0.0) < _SCOPE_HINT_STRONG_INTENSITY):
            return False
        if (not settings["enabled"] or not facts.get("body")
                or facts.get("pose") or facts.get("body_direction") != "change"
                or request_region is not None or len(passes) != 1
                or len(faces or ()) != 1
                or passes[0].get("requested_part")
                or facts.get("local_appearance") or facts.get("local_region")
                or facts.get("structural_add") or facts.get("structural_remove")
                or facts.get("scenario")):
            return False
        mask = passes[0].get("mask")
        if mask is None:
            return False
        measured = np.asarray(mask.convert("L").resize(image.size, Image.Resampling.NEAREST))
        if not self._region_contains_a_face(measured, faces, *image.size):
            return False
        minimum = float(settings["min_person_retention"])
        if not np.isfinite(minimum) or not 0 < minimum <= 1:
            raise ValueError("Invalid body frame person retention")
        person = self._build_clipseg_person_mask(image)
        if person is None:
            return False
        person = np.asarray(person.convert("L").resize(image.size, Image.Resampling.NEAREST)) >= 96
        return bool(person.any() and ((measured >= 96) & person).sum() / person.sum() >= minimum)

    def _body_frame_has_one_face(self, output):
        """A moved face is allowed; an absent or extra detected face is not."""
        from roop.img_editor.element_selection import load_settings

        edit_settings = load_settings()["edit"]
        threshold = float(edit_settings["body_frame_policy"]["face_duplicate_iou"])
        minimum_side = float(edit_settings["regenerated_face_min_side_px"])
        if not np.isfinite(minimum_side) or minimum_side <= 0:
            raise ValueError("Invalid regenerated face minimum side")
        if not np.isfinite(threshold) or not 0 < threshold < 1:
            raise ValueError("Invalid body frame face overlap")
        faces = self._detect_edit_faces(output)
        boxes, scores = [], []
        for face in faces:
            x1, y1, x2, y2 = (float(value) for value in face.bbox)
            if not np.isfinite([x1, y1, x2, y2]).all() or x2 <= x1 or y2 <= y1:
                continue
            if min(x2-x1, y2-y1) < minimum_side:
                continue
            boxes.append([x1, y1, x2-x1, y2-y1])
            scores.append(float(getattr(face, "det_score", 1.0)))
        return bool(boxes and len(cv2.dnn.NMSBoxes(boxes, scores, 0.0, threshold)) == 1)

    def _body_surface_finish(self, source, generated, mask, texts, box, faces):
        """Paste the generated surface whole, preserving material and pattern too."""
        from roop.img_editor.element_selection import load_settings
        from roop.img_editor.measured_contour import measure_contour

        settings = load_settings()["edit"]["measured_contour"]
        if any(len(self._instruction_clauses(text)) != 1 for text in texts if text):
            return None
        facts = self._prompt_authority_facts(texts[0], texts[-1]) if texts else {}
        if facts.get("body_direction") in ("uncover", "cover"):
            return None
        try:
            masker = self._get_clipseg_masker()
            probability = getattr(masker, "probability", None)
            if not callable(probability):
                return None
            local_box = tuple(box) if box is not None else (0, 0, *source.size)
            sample = generated.convert("RGB").resize(
                (local_box[2] - local_box[0], local_box[3] - local_box[1]),
                Image.Resampling.LANCZOS,
            )
            updated = source.convert("RGB").copy()
            updated.paste(sample, local_box[:2])
            for query in self._request_change_queries(texts):
                original = measure_contour(source, mask, query, probability,
                                           settings, faces)
                if original is None:
                    continue
                surface, protected = original
                if faces and len(protected) != len(faces):
                    # A whole body/head remains on the geometry route. A
                    # surface finish cannot silently change its composition.
                    continue
                delivered = measure_contour(updated, surface, query, probability,
                                            settings, faces)
                if delivered is None:
                    continue
                support = np.maximum(np.asarray(surface), np.asarray(delivered[0]))
                seed = np.asarray(mask.convert("L").resize(source.size, Image.Resampling.NEAREST)) >= 96
                proposed = support >= 96
                if (int(proposed.sum()) > max(1, int(seed.sum())) * float(settings["max_growth_ratio"])
                        or proposed.mean() > float(settings["max_photo_coverage"])):
                    continue
                for face_box in set(protected + delivered[1]):
                    x1, y1, x2, y2 = face_box
                    support[y1:y2, x1:x2] = 0
                output = self._integrate_local_generation(
                    source, sample, Image.fromarray(support), local_box,
                    keep_measured_mask=True, exact_paste=True,
                )
                print("[ImgEditor] Superficie generada completa sobre contorno medido; material y patron conservados", flush=True)
                return output
        except (OSError, RuntimeError) as error:
            print(f"[ImgEditor] Contorno corporal no medido: {error}", flush=True)
        return None

    @staticmethod
    def _recolor_source_texture(
        original: Image.Image, generated: Image.Image, surface: Image.Image,
        local_box=None,
    ) -> Optional[Image.Image]:
        """Keep photographed geometry while transferring a generated colour edit.

        A multi-colour subject can be redrawn by the model at a new contour.
        Its chroma is still the requested edit; the photographed luminance and
        measured surface provide the original detail and boundary. Uniform
        surfaces retain the existing completion route.
        """
        from PIL import ImageFilter
        from roop.img_editor.element_selection import load_settings

        source = original.convert("RGB")
        measured = surface.convert("L")
        if measured.size != source.size:
            measured = measured.resize(source.size, Image.Resampling.NEAREST)
        global_box = (
            tuple(int(v) for v in local_box)
            if local_box is not None
            else (0, 0, source.width, source.height)
        )
        left, top, right, bottom = global_box
        if not (0 <= left < right <= source.width
                and 0 <= top < bottom <= source.height):
            raise ValueError("local recolor box lies outside the source photo")
        view = source.crop(global_box)
        measured = measured.crop(global_box)
        if measured.getbbox() is None:
            return None
        width, height = view.size
        settings = load_settings()["edit"]
        scale = min(
            1.0, float(settings["measured_silhouette"]["work_side"]) / max(width, height)
        )
        work = (max(1, round(width * scale)), max(1, round(height * scale)))
        photo = np.asarray(view.resize(work, Image.Resampling.BOX), dtype=np.float32)
        seed = np.asarray(measured.resize(work, Image.Resampling.NEAREST)) >= 96
        if int(seed.sum()) < 48:
            return None
        ys, xs = np.where(seed)
        span = max(int(np.ptp(ys)) + 1, int(np.ptp(xs)) + 1)
        radius = max(2, int(round(
            span * float(settings["recolor_seed_erosion_fraction"])
        )))
        kernel = cv2.getStructuringElement(
            cv2.MORPH_ELLIPSE, (radius * 2 + 1, radius * 2 + 1),
        )
        core = cv2.erode(seed.astype(np.uint8), kernel) > 0
        if int(core.sum()) < 48:
            core = seed
        median = np.median(photo[core], axis=0)
        spread = float(np.percentile(np.linalg.norm(photo[core] - median, axis=1), 90))
        cutoff = float(settings["recolor_growth_max_seed_color_spread"])
        if spread < cutoff:
            return None

        edited = generated.convert("RGB")
        feather = min(
            float(settings["recolor_texture_feather_max_px"]),
            max(
                float(settings["recolor_texture_feather_min_px"]),
                max(view.size) * float(settings["recolor_texture_feather_fraction"]),
            ),
        )
        alpha = measured.filter(ImageFilter.GaussianBlur(radius=feather))
        bounds = alpha.getbbox()
        if bounds is None:
            return None
        result = source.copy()
        src_small = cv2.cvtColor(photo.astype(np.uint8), cv2.COLOR_RGB2LAB).astype(np.float32)
        edit_small = cv2.cvtColor(np.asarray(edited.resize(work, Image.Resampling.BOX)), cv2.COLOR_RGB2LAB).astype(np.float32)
        light_delta = float(np.median((edit_small[..., 0] - src_small[..., 0])[seed]))
        luminance_delta = None
        if abs(light_delta) >= float(settings["recolor_texture_min_luminance_shift"]):
            sigma = max(1.0, span * float(settings["recolor_texture_luminance_sigma_fraction"]))
            # A bounded work map keeps large photographs tiled as before.
            delta = (cv2.GaussianBlur(edit_small[..., 0], (0, 0), sigma)
                     - cv2.GaussianBlur(src_small[..., 0], (0, 0), sigma))
            luminance_delta = Image.fromarray(delta, "F")
        tile = int(settings["recolor_texture_tile_px"])
        if tile < 64:
            raise ValueError("edit.recolor_texture_tile_px must be at least 64")
        for y in range(bounds[1], bounds[3], tile):
            for x in range(bounds[0], bounds[2], tile):
                x2, y2 = min(bounds[2], x + tile), min(bounds[3], y + tile)
                weight = np.asarray(alpha.crop((x, y, x2, y2)), dtype=np.float32) / 255.0
                if not weight.any():
                    continue
                src = np.asarray(view.crop((x, y, x2, y2)), dtype=np.uint8)
                sample = np.asarray(edited.resize(
                    (x2 - x, y2 - y), Image.Resampling.LANCZOS,
                    box=(
                        x * edited.width / width, y * edited.height / height,
                        x2 * edited.width / width, y2 * edited.height / height,
                    ),
                ), dtype=np.uint8)
                src_lab = cv2.cvtColor(src, cv2.COLOR_RGB2LAB)
                edit_lab = cv2.cvtColor(sample, cv2.COLOR_RGB2LAB)
                src_lab[..., 1:] = edit_lab[..., 1:]
                if luminance_delta is not None:
                    delta_tile = np.asarray(luminance_delta.resize(
                        (x2-x, y2-y), Image.Resampling.BILINEAR,
                        box=(x*work[0]/width, y*work[1]/height,
                             x2*work[0]/width, y2*work[1]/height)))
                    src_lab[..., 0] = np.clip(
                        src_lab[..., 0].astype(np.float32) + delta_tile, 0, 255,
                    ).astype(np.uint8)
                coloured = cv2.cvtColor(src_lab, cv2.COLOR_LAB2RGB)
                blended = (
                    coloured.astype(np.float32) * weight[..., None]
                    + src.astype(np.float32) * (1.0 - weight[..., None])
                ).astype(np.uint8)
                result.paste(Image.fromarray(blended, "RGB"), (left + x, top + y))
        print(
            f"[ImgEditor] Color generado sobre textura original "
            f"(dispersión={spread:.1f}, zona={int(seed.sum())} px); "
            "contorno y detalle fotográficos conservados",
            flush=True,
        )
        return result

    @staticmethod
    def _removal_face_component(mask_arr, faces):
        """Keep only removal-mask components that contain a detected face.

        v5.1522: CLIPSeg paint for «boy» can cover several people or stray
        fragments; the writable target is the component(s) holding a face
        (measured geometry, no word lists). With no face inside any
        component, preserve every measured component: the target can be an
        object, animal or disconnected parts without a human face.
        """
        arr = np.asarray(mask_arr)
        binary = (arr >= 128).astype(np.uint8)
        if not binary.any():
            return mask_arr
        num, labels = cv2.connectedComponents(binary, connectivity=8)
        if num <= 2:
            return mask_arr
        height, width = binary.shape[:2]
        keep = np.zeros(num, dtype=bool)
        from roop.img_editor.element_selection import load_settings
        face_coverage = float(load_settings()["segmenter"]["face_coverage"])
        for face in faces or ():
            bbox = getattr(face, "bbox", None)
            if bbox is None or len(bbox) < 4:
                continue
            x1,y1,x2,y2 = (int(value) for value in bbox)
            x1,y1,x2,y2 = max(0,x1),max(0,y1),min(width,x2),min(height,y2)
            if x2 <= x1 or y2 <= y1:
                continue
            counts = np.bincount(labels[y1:y2,x1:x2].ravel(), minlength=num)
            keep[1:] |= counts[1:] / float((x2-x1)*(y2-y1)) >= face_coverage
        if not keep[1:].any():
            # A mask without a measured human face can name any object,
            # animal or disconnected parts. Human-face evidence cannot
            # authorize discarding the other measured components.
            return mask_arr
        filtered = keep[labels]
        return np.where(filtered, arr, 0).astype(np.uint8)

    @staticmethod
    def _dilated_removal_mask(mask_image):
        """Grow a removal mask by a measured margin (edges + cast shadow)."""
        arr = np.asarray(mask_image.convert("L")) >= 128
        ys, xs = np.nonzero(arr)
        if not xs.size:
            return mask_image
        span = max(int(ys.max() - ys.min() + 1), int(xs.max() - xs.min() + 1))
        from roop.img_editor.element_selection import load_settings
        settings = load_settings()["edit"]
        radius = float(min(settings["removal_margin_max_pixels"], max(
            settings["removal_margin_min_pixels"],
            round(span * settings["removal_margin_fraction"]))))
        dilated = cv2.distanceTransform(
            (~arr).astype(np.uint8), cv2.DIST_L2, 5,
        ) <= radius
        return Image.fromarray((dilated.astype(np.uint8) * 255), "L")

    def _measured_region_passes(
        self, image: Image.Image, raw_prompt: str, translated_prompt: str,
        surface_recolor: bool = False, faces=(), structural_remove: bool = False,
    ) -> list:
        """One mask for a measured add, remove, or recolor.

        Direct measurement runs first. A structural request with no measured
        region may use a local model proposal checked by the same segmenter.
        Recolors never bypass their part selection through this fallback.
        """
        queries = self._subject_queries(raw_prompt, translated_prompt)
        if not queries:
            # A sentence is not a visible region. Ask for the predicate
            # remainder before falling back to the whole clause.
            queries = self._visual_request_queries([raw_prompt, translated_prompt])
        if not queries:
            text = (translated_prompt or raw_prompt or "").strip()
            if text:
                queries = [text]
        if not queries:
            return []
        if surface_recolor:
            # v5.1209: el recolor pregunta también el singular de cada frase
            # con artículo ('the walls' 2,0 % → 'the wall' 13,1 % en la misma
            # foto) y los sintagmas con artículo de la cláusula (el imperativo
            # no tiene predicado que dividir y solo llegaba la frase completa,
            # 1,33 %). Gana la cobertura con los mismos suelos y guards.
            variants = []
            article = re.compile(
                r"^(?:a|an|the|el|la|los|las|un|una|unos|unas)\s+",
                re.I,
            )
            for item in queries:
                singular = self._singular_surface_query(item)
                variants.append(item)
                if singular != item and singular not in variants:
                    variants.append(singular)
                # CLIPSeg measures the same surface differently with a leading
                # article. Keep both morphology, not a concept vocabulary.
                for candidate in (item, singular):
                    bare = article.sub("", candidate.strip(), count=1).strip()
                    if bare and bare not in variants:
                        variants.append(bare)
            for text in (raw_prompt, translated_prompt):
                for phrase in self._determiner_phrases(text):
                    for candidate in (phrase, self._singular_surface_query(phrase)):
                        if candidate and candidate not in variants:
                            variants.append(candidate)
            queries = variants
        try:
            masker = self._get_clipseg_masker()
        except Exception:
            return []
        if masker is None:
            return []
        from roop.img_editor.nlp.semantic_analyzer import LightLocalIntentAnalyzer
        from roop.img_editor.element_selection import load_settings
        segment_settings = load_settings()["segmenter"]

        removal_target = (
            self._extract_removal_target(translated_prompt)
            or self._extract_removal_target(raw_prompt)
        ) if structural_remove else ""
        best = None
        best_coverage = 0.0
        if removal_target:
            try:
                candidate = masker.generate_mask(image, removal_target)
            except Exception:
                candidate = None
            if candidate is not None:
                candidate = candidate.convert("L")
                if candidate.size != image.size:
                    candidate = candidate.resize(
                        image.size, Image.Resampling.BILINEAR,
                    )
                coverage = self._mask_coverage(candidate)
                if 0.0 < coverage <= 0.90:
                    best = np.asarray(candidate, dtype=np.uint8)
                    best_coverage = coverage
                    print(
                        f"[ImgEditor] Objetivo de eliminación medido: "
                        f"{removal_target!r}, cobertura={coverage:.1%}",
                        flush=True,
                    )
                    from roop.img_editor.element_selection import load_settings
                    from roop.img_editor.object_grounding import refine_target_mask
                    refined = refine_target_mask(
                        image, candidate, removal_target, masker,
                        load_settings()["edit"]["removal_grounding"],
                    )
                    best = np.asarray(refined, dtype=np.uint8)
                    best_coverage = self._mask_coverage(refined)

        allow_multiple_regions = (
            not surface_recolor and LightLocalIntentAnalyzer().get_structural_bias(
                (translated_prompt or raw_prompt or "").strip(),
            ) == "add"
        )
        if best is None and allow_multiple_regions:
            proposed = self._proposed_region_passes(
                image, (translated_prompt or raw_prompt or "").strip(),
                masker, faces, allow_multiple=True,
            )
            if proposed:
                return proposed
        width, height = image.size
        for query in (() if best is not None else queries):
            try:
                candidate = masker.generate_mask(image, query)
            except Exception:
                continue
            if candidate is None:
                continue
            coverage = self._mask_coverage(candidate)
            if (coverage < segment_settings["min_coverage"]
                    or coverage > segment_settings["max_coverage"]
                    or coverage <= best_coverage):
                continue
            region = np.asarray(candidate.convert("L"))
            if region.shape[:2] != (height, width):
                region = cv2.resize(region, (width, height), interpolation=cv2.INTER_LINEAR)
            best_coverage = coverage
            best = region
        if best is None:
            if surface_recolor:
                return []
            proposed = self._proposed_region_passes(
                image, (translated_prompt or raw_prompt or "").strip(), masker, faces,
                allow_multiple=allow_multiple_regions,
            )
            if structural_remove and faces:
                # v5.1522 (delta F4 revisor): la vía de propuestas también
                # filtra por componente con cara.
                filtered = []
                for item in proposed:
                    _item_mask = item.get("mask")
                    if _item_mask is not None:
                        _arr = (
                            np.asarray(_item_mask.convert("L"))
                            if hasattr(_item_mask, "convert")
                            else np.asarray(_item_mask)
                        )
                        item = {
                            **item,
                            "mask": Image.fromarray(
                                self._removal_face_component(_arr, faces)),
                        }
                    filtered.append(item)
                return [
                    {**item, "measured_request": True} for item in filtered
                ]
            return [
                {**item, "measured_request": True} for item in proposed
            ] if structural_remove else proposed
        print(
            f"[ImgEditor] Región medida, cobertura={best_coverage:.1%}",
            flush=True,
        )
        if structural_remove and faces:
            # v5.1522: solo componentes con cara (el objetivo correcto).
            _before_px = int((np.asarray(best) >= 128).sum())
            best = self._removal_face_component(best, faces)
            _after_px = int((np.asarray(best) >= 128).sum())
            if _after_px < _before_px:
                print(
                    "[ImgEditor] Eliminación: componentes sin cara "
                    f"descartados ({_before_px} → {_after_px} px)",
                    flush=True,
                )
        subject = Image.fromarray(best).convert("L")
        requested = None
        if surface_recolor:
            # v5.1209: el imperativo no tiene scope de cambio; sin el
            # complemento "de gris"/"in grey" la medición del request era la
            # frase completa (1,33 %) y su área le ganaba a "grey", dejando el
            # pintado en una esquirla de la pared. Con complemento solo se
            # mide ese (la copula ya medía 'de color gris'/'grey'); sin él,
            # el flujo de partes de persona queda intacto.
            requested = self._request_region_on_subject(
                image, subject,
                [raw_prompt, translated_prompt],
                queries=self._request_change_queries([raw_prompt, translated_prompt]),
            )
        if requested is not None:
            # A recolor can name a part of a subject. The subject locator
            # supplies context; it is not the region to repaint.
            return [{
                "text": (translated_prompt or raw_prompt or "").strip(),
                "mask": requested,
                "person": subject,
                "coverage": self._mask_coverage(requested),
                "measured_request": True,
                "requested_part": True,
            }]
        if (surface_recolor and faces
                and self._region_contains_a_face(best, faces, width, height)):
            # v5.1215: la coincidencia de cara era «cualquier solape» (15 %
            # del bbox en _grow_measured_subject), y la máscara de una
            # superficie que sangra sobre una cara diminta (pared detrás de
            # alguien de cuerpo entero) cumplía ese suelo: la pared medida
            # (13,9 %) se descartaba como «persona sin parte» y no se
            # pintaba. Una persona contiene su cara; una superficie solo la
            # roza — la contención de la cara dentro de la región separa las
            # dos medidas sin preguntar por palabras y sin umbral.
            contained = self._region_contained_face_count(
                best, faces, width, height,
            )
            if contained >= 2:
                # v5.1526 — una región que contiene DOS caras enteras no
                # es una superficie con una parte sin medir: es el grupo
                # medido, y una instrucción entre personas («la mujer de
                # bikini negro debe besar a la otra mujer», log
                # 2026-12-10 18:56: región de ambas al 53,3 % descartada
                # sin generar). `requested_part` la exime del completado
                # de superficie y de restar personas aguas abajo, que la
                # vaciarían. Con una sola cara la guarda sigue intacta.
                print(
                    f"[ImgEditor] Región medida contiene {contained} caras: "
                    "es el grupo pedido; se genera sobre él en vez de descartarlo",
                    flush=True,
                )
                continued = self._continue_measured_region(subject, best)
                zone = continued if continued is not None else subject
                return [{
                    "text": (translated_prompt or raw_prompt or "").strip(),
                    "mask": zone,
                    "person": subject,
                    "coverage": best_coverage,
                    "measured_request": True,
                    "requested_part": True,
                }]
            print(
                "[ImgEditor] Parte pedida no medida en la persona; no se sustituye la foto",
                flush=True,
            )
            return []
        zone = None
        if surface_recolor and requested is None:
            # A recolor that names no distinct part IS the whole surface
            # («las paredes son de color gris»); the segmenter fragment is
            # one patch of it. Follow the measured color to where the
            # surface ends instead of painting a feathered patch on an
            # otherwise untouched wall (edit_1792269760).
            zone = self._grow_recolor_surface(
                image, best, faces=faces, masker=masker,
            )
        if zone is None:
            mask = self._continue_measured_region(
                Image.fromarray(best).convert("L"), best,
            )
            zone = mask if mask is not None else Image.fromarray(best).convert("L")
        if not surface_recolor and not structural_remove and not allow_multiple_regions:
            refined = self._refine_measured_surface(image, zone, subject)
            if refined is not None:
                zone = refined
        if surface_recolor:
            zone = self._close_recolor_halo(image, zone, faces) or zone
        protected = None
        if structural_remove and removal_target:
            from roop.img_editor.element_selection import load_settings
            from roop.img_editor.object_grounding import target_occlusion
            protected = target_occlusion(
                image, zone, removal_target, masker,
                load_settings()["edit"]["removal_occlusion"], faces,
            )
        return [{
            "text": (translated_prompt or raw_prompt or "").strip(),
            "mask": zone,
            "coverage": best_coverage,
            # Removal already measured its writable target. Filtering that
            # support again by pixel delta restores low-contrast source remnants.
            "measured_request": bool(structural_remove),
            "protected": protected,
        }]

    def _measured_subject_passes(
        self,
        image: Image.Image,
        raw_prompt: str,
        translated_prompt: str,
        faces,
        detected_faces=None,
        refine_existing_surface: bool = False,
    ) -> list:
        """One tight mask per person named in the instruction.

        The face-overlap gate accepts every DETECTED face, not only the
        credible ones (log real 22:51, edit_1792184313): el hombre a cuatro
        patas se detectó con det 0.31 frente al 0.89 de la mujer, el suelo
        de credibilidad descartó SU cara y la máscara 'Man' (que cubría su
        cabeza al 93,9%) no encontró cara que la confirmara → «Sujeto no
        medido» y la foto salió SIN EDITAR. Aquí la corroboración es la
        propia máscara de la consulta del sujeto cubriendo una caja
        detectada; el suelo de credibilidad sigue vigente para los anclajes
        de calor/head, donde nada más corrobora la detección (el speck del
        pie de 27×22 px en fast_1792015141).
        """
        gate_faces = detected_faces if detected_faces is not None else faces
        queries = self._subject_queries(raw_prompt, translated_prompt)
        if not queries:
            return []
        try:
            masker = self._get_clipseg_masker()
        except Exception:
            return []
        if masker is None:
            return []
        subject_measure = getattr(masker, "generate_subject_mask", None)
        subject_template = None
        if callable(subject_measure):
            try:
                from roop.img_editor.element_selection import load_settings
                subject_template = load_settings()["segmenter"]["subject_prompt_template"]
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
                raise SubjectPromptConfigError(
                    "No se puede leer segmenter.subject_prompt_template"
                ) from error
        measured = []
        width, height = image.size
        for query in queries:
            try:
                candidate = (
                    subject_measure(image, query, subject_template)
                    if callable(subject_measure)
                    else masker.generate_mask(image, query)
                )
            except SubjectPromptConfigError:
                raise
            except Exception:
                continue
            if candidate is None:
                continue
            coverage = self._mask_coverage(candidate)
            if coverage <= 0.0 or coverage > 0.90:
                continue
            region = np.asarray(candidate.convert("L"))
            if region.shape[:2] != (height, width):
                region = cv2.resize(region, (width, height), interpolation=cv2.INTER_LINEAR)
            limited = self._grow_measured_subject(region, gate_faces, width, height)
            if limited is None:
                # The photo-conditioned subject mask is already visual
                # evidence. A missed/tiny face must not veto an identified
                # full-body subject; keep the exact mask local and do not
                # expand it to a guessed person box.
                limited = region
                print(
                    f"[ImgEditor] '{query}' medido por máscara semántica "
                    f"({coverage:.1%}); se conserva la zona sin exigir solape facial",
                    flush=True,
                )
            grown_coverage = float((limited > 128).mean())
            # A mask with fewer than 48 pixels is still a speck.
            if int((limited > 128).sum()) < 48 or grown_coverage > 0.85:
                continue
            if refine_existing_surface:
                refined = self._refine_measured_surface(
                    image, Image.fromarray(limited).convert("L"),
                    Image.fromarray(region).convert("L"),
                )
                if refined is not None:
                    limited = np.asarray(refined.convert("L"), dtype=np.uint8)
            if coverage < 0.04:
                print(
                    f"[ImgEditor] '{query}' cubre {coverage:.1%} de la foto y coincide con una cara; "
                    "se mide esa persona",
                    flush=True,
                )
            measured.append({"query": query, "region": limited})
        if not measured and gate_faces and len(gate_faces) == 1:
            # v5.1356: el sujeto nombrado puede no ser segmentable por
            # CLIPSeg («astronaut» en la matriz P1: cobertura 0 %). Con UNA
            # sola cara, la persona que la lleva es el sujeto; se mide con el
            # segmentador genérico de persona ya usado en
            # _background_mask_from_people y en la protección de add. El
            # sujeto sigue siendo el del prompt; solo cambia el medio de
            # segmentación. La compuerta de solape facial sigue vigente.
            person_mask = self._build_clipseg_person_mask(image)
            if person_mask is not None:
                region = np.asarray(person_mask.convert("L"))
                if region.shape[:2] != (height, width):
                    region = cv2.resize(
                        region, (width, height), interpolation=cv2.INTER_LINEAR
                    )
                limited = self._grow_measured_subject(region, gate_faces, width, height)
                if limited is not None:
                    grown_coverage = float((limited > 96).mean())
                    if int((limited > 96).sum()) >= 48 and 0.04 <= grown_coverage <= 0.85:
                        measured.append({"query": queries[0], "region": limited})
                        print(
                            f"[ImgEditor] '{queries[0]}' medido por máscara genérica "
                            f"de persona (1 cara); cobertura={grown_coverage:.1%}",
                            flush=True,
                        )
        groups = self._group_measured_subjects(measured, raw_prompt, translated_prompt)
        for index, group in enumerate(groups, start=1):
            print(
                f"[ImgEditor] Sujeto {index}/{len(groups)} medido, "
                f"cobertura={group['coverage']:.1%}: {group['text']}",
                flush=True,
            )
        return groups

    def _compound_clause_zone(
        self, image: Image.Image, clause: str, source: str, facts: dict, faces,
        detected_faces=None,
    ) -> Optional[Image.Image]:
        """Paste zone of one compound clause, measured without generating.

        The compound route is ONE generation of the full instruction. The
        prompt is still split, but only to measure where each clause lands
        on this photo: a measured surface is its own zone, and a body, pose
        or appearance clause edits a person, so that person is the zone.
        The generation is full-frame, so a 2% request patch would miss a
        limb the model placed a few pixels away. A clause that measures
        nothing returns None and is reported, never guessed.
        """
        raw = (source or clause).strip()
        translated = clause
        if ((facts.get("local_region") or facts.get("region_ambiguous")
             or facts.get("structural_add") or facts.get("structural_remove"))
                and not facts.get("local_appearance")):
            passes = self._measured_region_passes(
                image, raw, translated,
                surface_recolor=bool(facts.get("surface_recolor")),
                faces=faces,
                structural_remove=bool(facts.get("structural_remove")),
            )
        else:
            passes = self._measured_subject_passes(
                image, raw, translated, faces, detected_faces=detected_faces,
                refine_existing_surface=bool(
                    facts.get("local_appearance")
                    and not facts.get("structural_add")
                    and not facts.get("structural_remove")
                    and not facts.get("pose")
                    and not facts.get("body")
                ),
            )
            if not passes and facts.get("local_appearance"):
                recovered = self._appearance_head_pass(image, raw, translated, faces)
                if recovered is not None:
                    passes = [recovered]
        zone = None
        for item in passes:
            mask = item.get("mask")
            if mask is not None:
                measured = np.asarray(
                    mask.convert("L").resize(image.size, Image.Resampling.NEAREST),
                    dtype=np.uint8,
                )
                protected = item.get("protected")
                if protected is not None:
                    veto = np.asarray(protected.convert("L").resize(image.size,Image.Resampling.NEAREST)) >= 128
                    measured = np.where(veto,0,measured).astype(np.uint8)
                zone = measured if zone is None else np.maximum(zone, measured)
        return Image.fromarray(zone, "L") if zone is not None else None

    def _narrow_appearance_passes(
        self, image, passes, score_raw, prompt_raw, prompt, faces,
    ) -> list:
        """Keep the segmenter zone of the request inside each named person.

        A finer part is used only when the segmenter lights it. Otherwise
        the person already measured is the edit. A head shape or the
        strongest pixel spike is not a stand-in for the next instruction.
        """
        narrowed = []
        for item in passes:
            person_mask = item["mask"]
            requested = self._request_region_on_subject(
                image, person_mask,
                [score_raw, prompt_raw, prompt, item.get("text", "")],
            )
            deliver_region = False
            if requested is not None:
                completed = self._complete_request_surface(
                    image, requested, person_mask, faces,
                    masker=self._get_clipseg_masker(),
                )
                local_mask = completed if completed is not None else requested
                measured_request = True
            else:
                local_mask = self._measured_clause_region(person_mask)
                measured_request = False
                deliver_region = local_mask is not None
            if local_mask is None:
                print(
                    "[ImgEditor] Zona no medida en el sujeto; no se sustituye la foto",
                    flush=True,
                )
                continue
            narrowed.append({
                **item,
                "mask": local_mask,
                "request_seed": requested,
                "person": person_mask,
                "measured_request": measured_request,
                "deliver_region": deliver_region,
            })
        return narrowed

    def _body_part_queries(self, texts) -> list:
        """A whole grammatical subject is not a distinct body part."""
        subjects = {
            query.strip().casefold()
            for text in texts for query in self._visual_subject_descriptions(text)
        }
        return [
            query for query in self._request_change_queries(texts)
            if query.strip().casefold() not in subjects
        ]

    def _body_paste_zone(
        self, source, generated, subject_mask, request_region, texts, box,
        queries: Optional[list] = None, faces=(),
    ) -> Optional[Image.Image]:
        """Measure a body's requested change in source and generated coordinates.

        A requested new state may not exist in the source. Measure it in the
        generated photo too. Collateral change elsewhere does not count.

        When the segmenter already measured a distinct request region, that
        region is the paste zone whole (doctrine 2026-10-08 / versatilidad):
        intersecting only Otsu peaks used to drop clothing edits to ~3 % of
        the crop while the measured request covered most of the subject.
        Without a distinct part, keep person ∩ measured change.
        """
        box = tuple(int(value) for value in box)
        original_crop = source.convert("RGB").crop(box)
        updated_crop = generated.convert("RGB").resize(
            original_crop.size, Image.Resampling.LANCZOS,
        )
        updated_photo = source.convert("RGB").copy()
        updated_photo.paste(updated_crop, box[:2])
        state_region = self._request_region_on_subject(
            updated_photo, subject_mask, texts, queries=queries,
        )
        # v5.1204: sin parte distinta, la persona medida ES la zona (el
        # llamador ya decidió arriba: «Cuerpo sin parte distinta: la
        # persona medida es la zona»). La medida sobre el estado generado
        # solo puede AÑADIR a esa base: en la foto ya pegada, el falso
        # «parte» de piel deja de ser piel (el modelo la cambió) y pasaba
        # el guard de piel, degradando la zona de la persona entera a ese
        # speck (probe_editor_compound_fast_dispatch: 480 px y el píxel
        # (40,60) intacto; con la base correcta la zona vuelve a ser la
        # persona cambiada).
        allowed = None
        if request_region is None:
            allowed = np.asarray(
                subject_mask.convert("L").resize(source.size, Image.Resampling.NEAREST),
                dtype=np.uint8,
            )
        for region in (request_region, state_region):
            if region is not None:
                measured = np.asarray(
                    region.convert("L").resize(source.size, Image.Resampling.NEAREST),
                    dtype=np.uint8,
                )
                allowed = measured if allowed is None else np.maximum(allowed, measured)
        if allowed is None:
            allowed = np.asarray(
                subject_mask.convert("L").resize(source.size, Image.Resampling.NEAREST),
                dtype=np.uint8,
            )
        allowed = np.array(allowed, dtype=np.uint8, copy=True)
        geometry_measured = False
        geometry_facts = self._prompt_authority_facts(texts[0], texts[-1]) if texts else {}
        if request_region is None and geometry_facts.get("body_direction") != "uncover":
            from roop.img_editor.element_selection import load_settings
            settings = load_settings()
            minimum = float(settings["edit"]["body_geometry_min_seed_overlap"])
            max_growth = float(settings["edit"]["body_geometry_max_growth_ratio"])
            max_coverage = float(settings["edit"]["body_geometry_max_photo_coverage"])
            containment = float(settings["segmenter"]["face_coverage"])
            if not (0 < minimum <= 1 and max_growth >= 1 and 0 < max_coverage < 1):
                raise ValueError("Invalid measured body geometry limits")
            masker = self._get_clipseg_masker()
            if masker is not None:
                base = allowed >= 96
                protected_faces = []
                for face in faces or ():
                    x1, y1, x2, y2 = (int(value) for value in face.bbox)
                    x1, y1 = max(0, x1), max(0, y1)
                    x2, y2 = min(source.width, x2), min(source.height, y2)
                    patch = base[y1:y2, x1:x2]
                    if patch.size and float(patch.mean()) < containment:
                        protected_faces.append((x1, y1, x2, y2))
                for text in texts:
                    for query in self._visual_subject_descriptions(text):
                        for photo in (source, updated_photo):
                            measured = masker.generate_mask(photo, query)
                            if measured is None:
                                continue
                            candidate = np.asarray(measured.convert("L").resize(source.size, Image.Resampling.NEAREST)) >= 96
                            if candidate.mean() > max_coverage:
                                continue
                            count, labels = cv2.connectedComponents(candidate.astype(np.uint8))
                            for label in range(1, count):
                                component = labels == label
                                if any(float(component[y1:y2, x1:x2].mean()) >= containment
                                       for x1, y1, x2, y2 in protected_faces):
                                    continue
                                united = (allowed >= 96) | component
                                if united.sum() > max(1, int(base.sum())) * max_growth or united.mean() > max_coverage:
                                    continue
                                if (component & base).sum() / max(1, int(component.sum())) >= minimum:
                                    allowed[component] = 255
                                    geometry_measured = True
                if not geometry_measured and len(faces or ()) == 1 and not protected_faces:
                    # Use the same single-person fallback that located this
                    # subject before generation. An unsegmentable grammatical
                    # description must not amputate its new face/body.
                    before_person = self._build_clipseg_person_mask(source)
                    after_person = self._build_clipseg_person_mask(updated_photo)
                    if before_person is not None and after_person is not None:
                        before_on = np.asarray(before_person.convert("L").resize(source.size, Image.Resampling.NEAREST)) >= 96
                        after_on = np.asarray(after_person.convert("L").resize(source.size, Image.Resampling.NEAREST)) >= 96
                        union = base | before_on | after_on
                        generated_faces = self._detect_edit_faces(updated_photo)
                        if (before_on.any() and after_on.any()
                                and int((before_on & base).sum()) / max(1, int(before_on.sum())) >= minimum
                                and union.mean() <= max_coverage
                                and int(union.sum()) <= max(1, int(base.sum())) * max_growth
                                and len(generated_faces) == len(faces)):
                            allowed = union.astype(np.uint8) * 255
                            geometry_measured = True
                            print("[ImgEditor] Cuerpo completo: siluetas medidas antes/después, incluida la cabeza; sin pegado por fragmentos", flush=True)
        local_allowed = Image.fromarray(allowed, "L").crop(box)
        changed = self._changed_zone_on_subject(
            updated_crop, original_crop, local_allowed,
        )
        if changed is None:
            return None
        zone = Image.new("L", source.size, 0)
        if request_region is not None or geometry_measured:
            # Región pedida medida → se pega entera (el cambio Otsu solo
            # acredita que el motor respondió; no sustituye la zona).
            zone.paste(local_allowed, box[:2])
            print(
                "[ImgEditor] Cuerpo: zona pedida medida se pega entera "
                f"({int((np.asarray(local_allowed) >= 160).sum())} px); "
                "el resto de la persona se conserva",
                flush=True,
            )
        else:
            zone.paste(changed, box[:2])
        return zone

    def _apply_subject_passes(
        self, client, image, passes, seed, negative_prompt,
        lora_name, lora_strength, progress_callback, cancel_check,
        localize=False, faces=None,
    ):
        """Edit each measured person with only the sentence that names them."""
        current = image
        messages = []
        produced = False
        for index, item in enumerate(passes, start=1):
            if cancel_check and cancel_check():
                return None, "Cancelado", False
            facts = self._prompt_authority_facts(item["text"], item["text"])
            body_pass = bool(facts["body"] and not facts["pose"])
            job_prompt = self._compose_generation_prompt(
                item["text"], engine="longcat", magnitude=0.85,
                pose_change=False,
                body_transform=bool(facts["body"]),
                body_direction=str(facts["body_direction"]),
                body_intensity=float(facts["body_intensity"]),
            )
            if negative_prompt:
                job_prompt += f" Avoid: {negative_prompt}."
            print(
                f"[ImgEditor] Frase {index}/{len(passes)}: solo esta frase, sin cambiar la postura",
                flush=True,
            )
            before = current
            pass_mask = item["mask"]
            pass_limit = pass_mask if facts["local_appearance"] and faces else None
            pass_localize = localize
            measured_request = False
            request_region = None
            deliver_region = False
            if body_pass:
                request_region = self._request_region_on_subject(
                    current, pass_mask, [item.get("text", "")],
                    queries=self._body_part_queries([item.get("text", "")]),
                )
                if request_region is not None:
                    request_region = self._continue_body_part(
                        current, request_region, pass_mask, faces,
                    )
            if facts["local_appearance"] and faces:
                requested = self._request_region_on_subject(
                    current, pass_mask, [item.get("text", "")],
                )
                if requested is not None:
                    # The segmenter already returned the requested part; the
                    # same completion as the single pass keeps the measured
                    # surface and the hair of this head instead of dropping
                    # everything the geometric head cut off.
                    completed = self._complete_request_surface(
                        current, requested, pass_mask, faces,
                        masker=self._get_clipseg_masker(),
                    )
                    focused = completed if completed is not None else requested
                    measured_request = True
                else:
                    focused = self._measured_clause_region(pass_mask)
                    measured_request = False
                    deliver_region = focused is not None
                if focused is None:
                    messages.append("zona de apariencia no asociable a una sola cara")
                    continue
                pass_mask = focused
                pass_localize = True
            work_image, work_mask, local_box = current, pass_mask, None
            if body_pass:
                # The requested state can be absent in the original photo.
                # Sample the measured person and verify the requested region
                # in both frames before pasting any change.
                work_image, work_mask, local_box = self._appearance_work_region(
                    current, pass_mask, item.get("person"),
                )
                if local_box is None:
                    local_box = (0, 0, current.size[0], current.size[1])
                    work_mask = pass_mask
            elif pass_localize:
                work_image, work_mask, local_box = self._appearance_work_region(
                    current, pass_mask, item.get("person"),
                )
                if local_box is None and deliver_region:
                    local_box = (0, 0, current.size[0], current.size[1])
                    work_mask = pass_mask
            # v5.1292: mismo borde gradual que la ruta principal para que el
            # agujero de la cabeza no corte en seco contra la frente. Solo se
            # suaviza la máscara de generación; el pegado usa pass_mask.
            if facts["local_appearance"] and work_mask is not None:
                work_mask = self._soften_generation_edge(work_mask)
            appearance_steps, max_work_side = self._local_appearance_quality()
            # v5.1444 (Fase 2): el codificador Qwen VL procesa la imagen de
            # trabajo antes de muestrear. En el calvo del 24/11 (recorte
            # 3480x2901) se quedó 5 min sin eventos WS. El cliente ya baja a
            # ~1 MP para muestrear y el pegado reescala al recorte original,
            # así que acotar el lado largo aquí no cambia la zona editada.
            if (facts["local_appearance"] and max_work_side > 0
                    and work_image is not None and max(work_image.size) > max_work_side):
                scale = float(max_work_side) / float(max(work_image.size))
                bounded = (
                    max(1, int(round(work_image.width * scale))),
                    max(1, int(round(work_image.height * scale))),
                )
                print(
                    "[ImgEditor] Imagen de trabajo acotada "
                    f"{work_image.size[0]}x{work_image.size[1]} -> "
                    f"{bounded[0]}x{bounded[1]} antes de ComfyUI",
                    flush=True,
                )
                work_image = work_image.resize(bounded, Image.Resampling.LANCZOS)
                if work_mask is not None and work_mask.size != bounded:
                    work_mask = work_mask.resize(bounded, Image.Resampling.BILINEAR)
            from roop.img_editor.flux_edit_comfy_client import measured_appearance_sample, measured_region_sample
            sample = (
                measured_appearance_sample(work_mask is not None)
                if facts["local_appearance"] or facts.get("surface_recolor")
                else measured_region_sample(True) if pass_localize and work_mask is not None
                else {
                    "num_inference_steps": 12, "denoise": 1.0,
                    "no_kontext": work_mask is None,
                }
            )
            # Más pasos para ediciones de apariencia: el modelo conserva menos el original
            # y aplica el cambio (calva, pelo, edad, piel) de forma más completa.
            if (facts["local_appearance"] or facts.get("surface_recolor")) and isinstance(sample, dict):
                sample["num_inference_steps"] = max(
                    int(sample.get("num_inference_steps", 8)), appearance_steps,
                )
                sample["step_cap"] = sample["num_inference_steps"]
            vision_reference = None
            if facts["local_appearance"] and work_mask is not None and not deliver_region:
                sample, vision_reference = self._with_covered_reference(
                    sample, work_image, work_mask, item.get("person"), local_box,
                )
                print(
                    "[ImgEditor] Apariencia: una pasada, "
                    f"{sample['num_inference_steps']} pasos, fuerza {sample['denoise']:.2f}",
                    flush=True,
                )
            if not self._active_budget_left():
                messages.append("presupuesto de pasadas agotado")
                print(
                    "[ImgEditor] Pase de sujeto omitido: presupuesto de "
                    "pasadas agotado",
                    flush=True,
                )
                continue
            try:
                result, msg = self._generate_after_gpu_release(client,
                    image=work_image, prompt=job_prompt,
                    negative_prompt=negative_prompt,
                    guidance_scale=1.0,
                    seed=seed,
                    prompt_authority=True, preserve_frame=True,
                    mask_image=work_mask,
                    keep_source_pixels=bool(pass_localize or body_pass),
                    reference_image=vision_reference,
                    lora_name=lora_name, lora_strength=lora_strength,
                    progress_callback=progress_callback,
                    cancel_check=cancel_check,
                    **sample,
                )
            except Exception as error:
                messages.append(str(error))
                continue
            messages.append(msg or "")
            if result is None:
                continue
            produced = True
            self._spend_active_pass()
            updated = result.image.convert("RGB")
            # Appearance already sampled the measured surface. The surrounding
            # fill does not apply the instruction and leaves the previous
            # surface. Region edits can still use it when they insert a face.
            if (pass_localize and work_mask is not None
                    and not facts["local_appearance"] and not body_pass):
                updated, repair_msg = self._repair_inserted_surface(
                    client, work_image, work_mask, updated, faces, local_box,
                    job_prompt, seed, negative_prompt, lora_name, lora_strength,
                    progress_callback, cancel_check,
                )
                if repair_msg:
                    messages.append(repair_msg)
            body_zone = None
            if body_pass and pass_mask is not None:
                zone_box = (
                    local_box
                    if local_box is not None
                    else (0, 0, before.size[0], before.size[1])
                )
                body_zone = self._body_paste_zone(
                    before, updated, pass_mask, request_region,
                    [item.get("text", "")], zone_box,
                    faces=faces,
                )
                surface_finished = self._body_surface_finish(
                    before, updated, pass_mask, [item.get("text", "")],
                    zone_box, faces,
                )
                if surface_finished is not None:
                    updated = surface_finished
                    body_zone = pass_mask
                else:
                    updated = (
                        self._integrate_local_generation(
                            before, updated, body_zone, zone_box,
                            keep_measured_mask=True,
                        ) if body_zone is not None else before
                    )
            elif local_box is not None:
                updated = self._integrate_local_generation(
                    current, updated, pass_mask, local_box,
                    limit_mask=pass_limit,
                    keep_measured_mask=bool(measured_request or deliver_region),
                )
            elif updated.size != current.size:
                updated = updated.resize(current.size, Image.Resampling.LANCZOS)
            # Compare full-photo coordinates only, against the current input to
            # this pass. An earlier subject may already have been edited.
            face_guard = bool(
                pass_mask is not None and faces
                and self._instruction_preserves_face_layout(item["text"])
            )
            reference_faces = (self._detect_edit_faces(before) or faces) if face_guard else []
            added_face = self._added_face_mask(before, updated, reference_faces) if face_guard else None
            scope_missing = body_pass and body_zone is None
            if ((self._edit_is_nearly_unchanged(before, updated) or scope_missing
                 or added_face is not None)
                    and self._active_budget_left()
                    and not (cancel_check and cancel_check())):
                print(
                    "[ImgEditor] Cara añadida por el modelo; segundo intento con las mismas personas"
                    if added_face is not None else
                    "[ImgEditor] Cambio casi nulo en la zona; segundo intento Turbo con la instrucción de refuerzo",
                    flush=True,
                )
                retry_prompt = (
                    f"The input photo has not yet been changed. Do this visible edit now: {item['text']}. "
                    "Keep the pose and the framing. "
                    "Do not keep the previous state of what was asked to change. "
                    "Leave every other person as they are."
                )
                if added_face is not None:
                    retry_prompt = self._same_people_retry_prompt(item["text"])
                if negative_prompt:
                    retry_prompt += f" Avoid: {negative_prompt}."
                retry_prompt += self._bald_recipe_tail(item["text"])
                try:
                    retry, retry_msg = self._generate_after_gpu_release(client,
                        image=work_image, prompt=retry_prompt,
                        negative_prompt=negative_prompt,
                        guidance_scale=1.0,
                        seed=seed,
                        prompt_authority=True, preserve_frame=True,
                        mask_image=work_mask,
                        keep_source_pixels=bool(pass_localize or body_pass),
                        reference_image=vision_reference,
                        lora_name=lora_name, lora_strength=lora_strength,
                        progress_callback=progress_callback,
                        cancel_check=cancel_check,
                        **sample,
                    )
                except Exception as error:
                    retry, retry_msg = None, str(error)
                if retry is not None:
                    self._spend_active_pass()
                    updated = retry.image.convert("RGB")
                    if body_pass and pass_mask is not None:
                        zone_box = (
                            local_box
                            if local_box is not None
                            else (0, 0, before.size[0], before.size[1])
                        )
                        body_zone = self._body_paste_zone(
                            before, updated, pass_mask, request_region,
                            [item.get("text", "")], zone_box,
                            faces=faces,
                        )
                        surface_finished = self._body_surface_finish(
                            before, updated, pass_mask, [item.get("text", "")],
                            zone_box, faces,
                        )
                        if surface_finished is not None:
                            updated = surface_finished
                            body_zone = pass_mask
                        else:
                            updated = (
                                self._integrate_local_generation(
                                    before, updated, body_zone, zone_box,
                                    keep_measured_mask=True,
                                ) if body_zone is not None else before
                            )
                    elif local_box is not None:
                        updated = self._integrate_local_generation(
                            before, updated, pass_mask, local_box,
                            limit_mask=pass_limit,
                            keep_measured_mask=bool(measured_request or deliver_region),
                        )
                    elif updated.size != current.size:
                        updated = updated.resize(current.size, Image.Resampling.LANCZOS)
                    print(f"[ImgEditor] Segundo intento aplicado: {retry_msg}", flush=True)
                    messages.append(f"segundo intento: {retry_msg}")
                else:
                    print(f"[ImgEditor] Segundo intento falló: {retry_msg}", flush=True)
                    messages.append(f"segundo intento falló: {retry_msg}")
            if cancel_check and cancel_check():
                return None, "Cancelado", False
            if face_guard:
                leftover = self._added_face_mask(before, updated, reference_faces)
                if leftover is not None:
                    updated = Image.composite(before, updated, leftover)
                    messages.append("cara añadida restaurada de la entrada de este pase")
                    print("[ImgEditor] Cara añadida persistente; esa región se restaura de la entrada de este pase", flush=True)
            if body_pass and pass_mask is not None:
                if body_zone is None:
                    messages.append(
                        f"«{str(item.get('text', '')).strip()}» sin cambio "
                        "medido en la zona pedida"
                    )
                    print(
                        "[ImgEditor] Cuerpo: sin cambio medido en la zona "
                        "pedida; la foto se conserva",
                        flush=True,
                    )
                elif request_region is None:
                    print(
                        "[ImgEditor] El predicado no tiene zona; se pega "
                        "la región ya medida",
                        flush=True,
                    )
                else:
                    print(
                        "[ImgEditor] Cuerpo: solo el cambio medido dentro de "
                        "la petición; el resto de la foto se conserva",
                        flush=True,
                    )
            elif local_box is not None:
                print("[ImgEditor] Región integrada sobre la foto original", flush=True)
            current = updated
        if not produced:
            return None, "; ".join(messages), False
        return current, "; ".join(messages), True

    @staticmethod
    def _visual_subject_description(clause: str) -> str:
        """Keep the visible subject description, including pose and location.

        The predicate describes the edit. The prefix is only a visual query;
        its meaning is checked against pixels by the segmenter before use.
        """
        text = (clause or "").strip()
        matches = list(ImgEditorManager._PREDICATE_RE.finditer(text))
        match = matches[0] if matches else None
        if match and len(matches) > 1 and re.search(
            r"\b(?:who|that|which|que)\b", text[:match.start()], flags=re.I
        ):
            match = matches[1]
        if match:
            subject = text[:match.start()].strip(" ,.;")
            # El modal queda pegado al sujeto cuando hay doble predicado
            # («The woman who stands must go...» cortaba en «go» y dejaba
            # «...stands must» como query CLIPSeg, log 2026-10-31 00:04).
            # Solo auxiliares de gramatica, sin vocabulario de edicion.
            subject = re.sub(
                r"\s+(?:must|should|shall|can|will|have|has|debe|deben|tiene|tienen|haya|sea)\s*$",
                "", subject, flags=re.I,
            ).strip(" ,.;")
            return subject
        # v5.1221: una cláusula que ABRE con sintagma determinante nombra a
        # su sujeto aunque el verbo posterior no esté en el patrón («the
        # woman wears no stockings»: wears no casa con is/has/go/tiene; sin
        # sujeto la cláusula no midió persona ni zona — log real 13:47:
        # «zonas medidas=0», foto entera regenerada sin verificación y la
        # pierna que cruza hacia el hombre salió con apariencia de media).
        # Solo gramática, sin lista de prendas: el primer sintagma inicial
        # es la propuesta; el segmentador y la compuerta de cara siguen        # decidiendo si esa persona existe en la foto.
        lead = ImgEditorManager._determiner_phrases(text)
        if lead and text.lower().startswith(lead[0].lower()):
            return lead[0]
        # v5.1356: imperativo en inglés sin determinante («Change the astronaut
        # suit to blue», «Make the astronaut taller»): _PREDICATE_RE no casa
        # «change»/«make» y _determiner_phrases exige sintagma inicial. Sin
        # sujeto la edición de ropa/cuerpo aborta con «cuerpo no medido; se
        # conserva la foto» (matriz P1, diagnostics/out/editor_categories_
        # _20261114). Fallback gramatical: _leading_visual_subject recorta
        # auxiliares y devuelve el sujeto nombrado; el segmentador y la
        # compuerta de cara siguen decidiendo.
        return ImgEditorManager._leading_visual_subject(text)

    @staticmethod
    def _attach_subject(clause: str, subject: str) -> str:
        """Give a stripped predicate back the person the whole instruction names.

        Splitting "Man must be bald and go naked" on the conjunction leaves
        "go naked" with no person, and the global body pass then edits
        whoever the model picks instead of the named one (log 20:49: both
        people nude from a request for the man only). The subject is the
        user's own phrase, so no edit vocabulary is introduced.
        """
        text = (clause or "").strip()
        subject = (subject or "").strip(" ,.;")
        if not text or not subject:
            return clause
        if re.match(r"(?:is|are|was|were)\b", text, flags=re.I):
            return f"{subject} {text}"
        return f"{subject} must {text}"

    @staticmethod
    def _leading_visual_subject(prompt: str, llm_subject: str = "") -> str:
        """Recover an explicitly named subject when the small planner omits regions.

        This only proposes a CLIPSeg query. The face-overlap check must still
        identify one head before any focal crop is allowed.
        """
        tokens = re.findall(r"[a-z]+(?:['-][a-z]+)?", (prompt or "").lower())
        if not tokens:
            return ""
        lead_words = {"please", "make", "turn", "change", "edit", "set", "render",
                      "give", "let", "the", "a", "an"}
        while tokens and tokens[0] in lead_words:
            tokens.pop(0)
        stop_verbs = {
            "must", "should", "shall", "will", "would", "can", "could",
            "may", "might", "is", "are", "was", "were", "be", "being",
            "been", "has", "have", "had", "needs", "need", "to"
        }
        # A bare instruction such as "be bald" does not name a person.
        if not tokens or tokens[0] in stop_verbs:
            return ""
        phrase_tokens = []
        for t in tokens:
            if t in stop_verbs:
                break
            phrase_tokens.append(t)
            if len(phrase_tokens) >= 4:
                break
        phrase = " ".join(phrase_tokens).strip() if phrase_tokens else ""
        if llm_subject:
            s = llm_subject.strip().lower()
            if s and s in phrase and len(s) >= len(phrase):
                return s
        return phrase if len(phrase) >= 3 else ""

    @staticmethod
    def _is_hair_edit(prompt: str) -> bool:
        """Keep hair edits on the scalp when a local model changes the face too."""
        return bool(re.search(
            r"\b(?:bald|balding|hair|hairstyle|shaved|shave|wig|calvo|calva|pelo|cabello)\b",
            (prompt or "").lower(),
        ))

    @staticmethod
    def _is_bald_request(prompt: str) -> bool:
        return bool(re.search(r"\b(?:bald|balding|calvo|calva)\b", prompt or "", flags=re.I))

    @staticmethod
    def _bald_recipe_tail(text: str) -> str:
        """Definición del estado calvo en los prompts despachados.

        Log real 21:51 (edit_1792180391): el modelo quitó el pelo pero
        conservó la diadema con pompones sobre la cabeza y pintó el cuero
        cabelludo gris — la cabeza salió como un «gorrito» blanco. Toda
        plantilla que despacha una cláusula calvo define el estado pedido:
        cuero cabelludo pelado, sin cubierta y con el tono natural de la
        piel de esa persona.
        """
        if not ImgEditorManager._is_bald_request(text):
            return ""
        return (
            " A bald head means a completely shaved scalp: no hair and no"
            " headband, hat or any headwear on the head; the bare scalp"
            " keeps the person's natural skin tone and texture."
        )

    @staticmethod
    def _bald_hair_coverage(source: Image.Image, result: Image.Image,
                            head_mask: Image.Image, masker) -> Optional[Tuple[float, float]]:
        """Measure residual hair on the named head, excluding its beard and neck."""
        size = source.size
        head = np.asarray(head_mask.convert("L").resize(size, Image.Resampling.NEAREST)) >= 128
        ys = np.flatnonzero(head.any(axis=1))
        if ys.size == 0:
            # v5.1445 — antes volvia None sin traza y el calvo del 24/11 se
            # entrego con pelo sin que el log dijera que la medicion no se
            # hizo (edit_1795521434).
            print(
                "[ImgEditor] Pelo residual no medido: la mascara de cabeza "
                "quedo vacia al reescalar",
                flush=True,
            )
            return None
        top, bottom = int(ys[0]), int(ys[-1])
        head[int(top + 0.60 * (bottom - top)) + 1:, :] = False
        if float(head.mean()) < 0.005:
            print(
                "[ImgEditor] Pelo residual no medido: la zona de cuero "
                f"cabelludo es {float(head.mean()):.2%} de la foto (minimo 0,5%)",
                flush=True,
            )
            return None
        source_hair = masker.generate_mask(source, "hair")
        if source_hair is None:
            print(
                "[ImgEditor] Pelo residual no medido: el segmentador no "
                "encontro pelo en la foto de entrada",
                flush=True,
            )
            return None
        result_hair = masker.generate_mask(result.resize(size, Image.Resampling.LANCZOS), "hair")
        before = float((np.asarray(source_hair.convert("L").resize(size)) >= 96)[head].mean())
        after = (float((np.asarray(result_hair.convert("L").resize(size)) >= 96)[head].mean())
                 if result_hair is not None else 0.0)
        if result_hair is None:
            print(
                "[ImgEditor] Pelo residual en el resultado no encontrado por "
                "el segmentador; se mide 0% (sin veredicto de pelo)",
                flush=True,
            )
        return before, after

    @staticmethod
    def _unique_subject_hair_mask(image: Image.Image, subject_mask: Image.Image,
                                  hair_mask: Image.Image) -> Optional[Image.Image]:
        """Find one visible hair region inside a grounded subject silhouette.

        A profile can have visible hair while its face is missed by the face
        detector. Multiple hair regions are ambiguous and must not select a
        person arbitrarily.
        """
        if subject_mask is None or hair_mask is None:
            return None
        subject = np.asarray(subject_mask.convert("L")) >= 80
        hair = np.asarray(hair_mask.convert("L")) >= 96
        count, labels, stats, _ = cv2.connectedComponentsWithStats(
            hair.astype(np.uint8), connectivity=8,
        )
        candidates = []
        minimum_area = max(60, int(image.width * image.height * 0.001))
        for idx in range(1, count):
            area = int(stats[idx, cv2.CC_STAT_AREA])
            if area < minimum_area:
                continue
            component = labels == idx
            if float((component & subject).sum()) / area >= 0.65:
                candidates.append(component)
        if len(candidates) != 1:
            return None
        radius = max(8, int(round(min(image.size) * 0.03)))
        # v5.1519: distancia euclídea, no kernel proporcional gigante.
        editable = (
            cv2.distanceTransform(
                (~candidates[0]).astype(np.uint8), cv2.DIST_L2, 5,
            ) <= float(radius)
        ).astype(np.uint8)
        near_subject = cv2.dilate(
            subject.astype(np.uint8),
            cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)),
        )
        editable &= near_subject
        return Image.fromarray(editable * 255, "L")

    @staticmethod
    def _grounded_hair_mask(image: Image.Image, head_mask: Image.Image,
                            subject_mask: Image.Image, hair_mask: Image.Image) -> Optional[Image.Image]:
        """Select only the named person's hair, with room for its outer edge."""
        if head_mask is None or subject_mask is None or hair_mask is None:
            return None
        head = np.asarray(head_mask.convert("L")) > 80
        core = np.asarray(head_mask.convert("L")) >= 160
        subject = np.asarray(subject_mask.convert("L")) > 80
        hair = np.asarray(hair_mask.convert("L")) > 80
        ys = np.where(core)[0]
        if ys.size == 0:
            return None
        scalp_end = int(ys.min() + 0.56 * (ys.max() - ys.min()))
        above_face = np.arange(head.shape[0])[:, None] <= scalp_end
        radius = max(8, int(round(min(image.size) * 0.045)))
        near = cv2.dilate(head.astype(np.uint8), np.ones((radius * 2 + 1, radius * 2 + 1), np.uint8)) > 0
        visible_hair = hair & subject & near
        # CLIPSeg can see the entire hair mass in some photos and only a thin
        # strip in others. Use its tight mask when it is substantial; otherwise
        # include the upper head geometry to avoid leaving a hairy ring.
        hair_to_head = float(visible_hair.sum()) / max(1, int(head.sum()))
        selected = visible_hair if hair_to_head >= 0.18 else (((head & above_face) | visible_hair) & subject)
        coverage = float(selected.mean())
        if coverage < 0.003 or coverage > 0.20:
            return None
        border_share = 0.012 if hair_to_head >= 0.18 else 0.020
        border = max(4, int(round(min(image.size) * border_share)))
        expanded = cv2.dilate(selected.astype(np.uint8), np.ones((border * 2 + 1, border * 2 + 1), np.uint8))
        return Image.fromarray((expanded * 255).astype(np.uint8), "L")

    @staticmethod
    def _measured_clause_region(person_mask: Optional[Image.Image]) -> Optional[Image.Image]:
        """Region already measured for the clause, when the predicate lights nothing.

        The predicate is the change. It is often not in the photo yet, so
        the segmenter cannot draw it. The clause already measured who or
        what it is about. That region is the edit for any instruction. A
        head, a torso cut, or the strongest pixel spike only fits the
        request that happened to look like it.
        """
        if person_mask is None:
            return None
        subject = np.asarray(person_mask.convert("L"))
        if int((subject >= 96).sum()) < 48:
            return None
        print(
            "[ImgEditor] El predicado no tiene zona; entra la región ya medida "
            "y se pega entera",
            flush=True,
        )
        return person_mask

    def _head_zone_for_subject(
        self, image: Image.Image, subject_mask: Image.Image, faces,
        announce: bool = True,
        raw_prompt: Optional[str] = None,
        translated_prompt: Optional[str] = None,
        request_mask: Optional[Image.Image] = None,
    ) -> Optional[Image.Image]:
        """Head of ONE measured person, for appearance edits without a part.

        "bald" or "beard" are often not in the photo yet, so the segmenter
        cannot draw them and the clause falls back to the whole person. The
        head is the spatial anchor for those changes. The subject mask can
        cover several people (CLIPSeg «Man» lights every man in the frame),
        so intersecting the mask with the union of ALL detected heads edited
        another person (2026-11-24, «el hombre debe ser calvo», two faces).
        The person is chosen with the same measured margin used everywhere
        else (_leading_face, 1.25x) and every other detected head is cut out
        before the zone is sent to the sampler and to the paste.
        """
        if subject_mask is None or not faces:
            return None
        credible = self._credible_faces(faces)
        if not credible:
            return None
        person = np.asarray(subject_mask.convert("L")) >= 128
        if int(person.sum()) < 48:
            return None

        chosen_head = None
        chosen_label = ""
        grounded = False
        # A measured requested part can separate people when the broad
        # subject query lights several of them. Use the existing face margin.
        if request_mask is not None:
            requested = np.asarray(
                request_mask.convert("L").resize(image.size, Image.Resampling.NEAREST),
                dtype=np.float32,
            )
            face, score, second = self._leading_face(requested, credible)
            if face is not None:
                head = self._head_mask_from_faces(image, [face])
                if head is not None:
                    chosen_head = np.asarray(head.convert("L")) >= 96
                    chosen_label = f"parte pedida ({score:.1f} vs {second:.1f})"
                    grounded = True
        # Phrase-grounded measurement. Same rule as _appearance_head_pass:
        # the wording must light one face 1.25x above the rest, no word lists.
        if chosen_head is None and (raw_prompt or translated_prompt):
            recovered = self._appearance_head_pass(
                image, raw_prompt or "", translated_prompt or "", credible,
            )
            if recovered is not None and recovered.get("mask") is not None:
                chosen_head = np.asarray(recovered["mask"].convert("L")) >= 96
                chosen_label = "frase medida"
                grounded = True
        # 2) Otherwise measure the subject mask itself. _leading_face applies
        # the same separation; a flat/ambiguous mask never picks a face.
        if chosen_head is None:
            face, score, second = self._leading_face(
                person.astype(np.float32) * 255.0, credible,
            )
            if face is not None:
                head = self._head_mask_from_faces(image, [face])
                if head is not None:
                    chosen_head = np.asarray(head.convert("L")) >= 96
                    chosen_label = f"máscara del sujeto ({score:.1f} vs {second:.1f})"
            else:
                # El desempate por confianza solo considera caras que caen
                # sobre el sujeto medido. En una foto con varios hombres la
                # detección más segura puede pertenecer a otra persona.
                candidates = []
                for candidate in credible:
                    head = self._head_mask_from_faces(image, [candidate])
                    if head is None:
                        continue
                    candidate_head = np.asarray(head.convert("L")) >= 96
                    if int((candidate_head & person).sum()) >= 48:
                        candidates.append((candidate, candidate_head))
                if candidates:
                    face, chosen_head = max(
                        candidates,
                        key=lambda pair: float(getattr(pair[0], "det_score", 0.0) or 0.0),
                    )
                    chosen_label = "desempate dentro del sujeto medido"
        if chosen_head is None:
            print(
                "[ImgEditor] Varias personas y la medición no separa cuál; "
                "no se elige una cabeza al azar",
                flush=True,
            )
            return None
        # Every other detected head stays out of both the generation hole and
        # the paste. A head sharing most pixels with the chosen one is the
        # same person seen twice by the detector, not a rival.
        protection = np.zeros(person.shape, dtype=bool)
        for face in credible:
            head = self._head_mask_from_faces(image, [face])
            if head is None:
                continue
            own = np.asarray(head.convert("L")) >= 96
            if float((own & chosen_head).sum()) / max(1, int(own.sum())) >= 0.55:
                continue
            protection |= own
        zone = chosen_head & ~protection
        if not grounded:
            zone &= person
        if int(zone.sum()) < 48:
            return None
        if announce:
            print(
                "[ImgEditor] Cabeza del sujeto medida para la edición de apariencia "
                f"({chosen_label}); las demás cabezas quedan fuera",
                flush=True,
            )
        return Image.fromarray((zone.astype(np.uint8)) * 255, "L")

    def _covered_surface_view(
        self, image: Image.Image, mask: Image.Image,
        person: Optional[Image.Image] = None,
    ) -> Optional[Image.Image]:
        """Photo with the measured surface painted in the color around it.

        Qwen copies a surface it can still see (a hair mask left the hair).
        The fill is the median of the person ring that is a different color
        from that surface. Pixels of the same color, and pixels outside the
        person, are not the fill. Only the pixels that actually differ are
        painted, so a face that shares the ring color stays. A flat zone has
        nothing to cover and is not sent.
        """
        if image is None or mask is None:
            return None
        photo = np.asarray(image.convert("RGB"), dtype=np.float32)
        zone = np.asarray(
            mask.convert("L").resize(image.size, Image.Resampling.NEAREST)
        ) >= 160
        if int(zone.sum()) < 48:
            return None
        if person is None:
            return None
        subject = np.asarray(
            person.convert("L").resize(image.size, Image.Resampling.NEAREST)
        ) >= 96
        span = 1
        ys, xs = np.where(zone)
        if len(ys):
            span = max(int(ys.max() - ys.min() + 1), int(xs.max() - xs.min() + 1), 1)
        radius = max(3, int(round(span * 0.12)))
        # v5.1519: distancia euclídea, no kernel proporcional gigante.
        _zone_dist = cv2.distanceTransform(
            (~zone).astype(np.uint8), cv2.DIST_L2, 5,
        )
        ring = (_zone_dist <= float(radius)) & ~zone & subject
        surface = np.median(photo[zone], axis=0)
        distance = np.linalg.norm(photo - surface, axis=2)
        usable = ring & (distance > 18.0)
        if int(usable.sum()) >= 48:
            fill = np.median(photo[usable], axis=0)
        else:
            fill = surface
        covered_px = zone & (np.linalg.norm(photo - fill, axis=2) > 18.0)
        if int(covered_px.sum()) < 48:
            return None
        # v5.1323 — una superficie «cubierta» de este tamaño no es una
        # prenda ni pelo: es la pierna o el cuerpo entero. En la ruta de
        # «la mujer debe ir descalza» (log 2026-11-10 00:10) el placeholder
        # «objeto» midió el 42 % del recorte y esta vista pintó las piernas
        # de beige; con el objetivo real ya no llega, pero la guarda impide
        # que cualquier máscara grande vuelva a destruir la foto.
        subject_px = int(subject.sum())
        share_person = float(covered_px.sum()) / max(1, subject_px)
        share_photo = float(covered_px.sum()) / float(covered_px.size)
        # v5.1535 — los topes salen a config. Una zona objetivo grande
        # (zapatos+medias: 37 % de la persona medido el 2026-12-11) ya
        # no se descarta si el relleno sale de un anillo mayoritariamente
        # de piel: ahí ocultar el objetivo es exactamente la vista que
        # la remoción necesita. Sin relleno de piel (el desastre de
        # v5.1323: piernas pintadas de beige desde un anillo de ropa),
        # la guarda sigue descartando igual.
        from roop.img_editor.element_selection import load_settings

        _cover_cfg = load_settings()["edit"]
        _max_person = float(_cover_cfg["covered_surface_max_person_share"])
        _max_photo = float(_cover_cfg["covered_surface_max_photo_share"])
        _skin_fill_min = float(_cover_cfg["covered_surface_skin_fill_min_share"])
        _skin_fill_share = 0.0
        if int(usable.sum()) >= 48:
            try:
                _skin_fill_share = float(
                    (_skin_pixels(np.clip(photo, 0, 255).astype(np.uint8))
                     & usable).sum()
                ) / float(usable.sum())
            except Exception:
                _skin_fill_share = 0.0
        _oversize_allowed = (
            share_photo <= _max_photo
            and _skin_fill_share >= _skin_fill_min
        )
        if (share_person > _max_person or share_photo > _max_photo) \
                and not _oversize_allowed:
            print(
                f"[ImgEditor] Cubierta descartada: {int(covered_px.sum())} px "
                f"({share_person:.0%} de la persona, {share_photo:.0%} de la "
                "foto) — pintar esa superficie destruiría la foto",
                flush=True,
            )
            return None
        painted = photo.copy()
        painted[covered_px] = fill
        print(
            f"[ImgEditor] Superficie cubierta para Qwen: {int(covered_px.sum())} px "
            "con el color de alrededor; el resto de la foto sigue",
            flush=True,
        )
        return Image.fromarray(np.clip(painted, 0, 255).astype(np.uint8), "RGB")

    def _reference_for_work(
        self, image: Image.Image, mask: Image.Image,
        person: Optional[Image.Image], local_box,
    ) -> Optional[Image.Image]:
        """Cover aligned to the crop that is about to be sampled.

        The person mask is still the full photo. Cropping it to the work
        window keeps the ring on the same pixels as the zone. A cover that
        does not match the crop is not sent.
        """
        if image is None or mask is None or person is None:
            return None
        person_view = person
        if person_view.size != image.size and local_box is not None:
            person_view = person_view.crop(tuple(int(value) for value in local_box))
        if person_view.size != image.size:
            person_view = person_view.resize(image.size, Image.Resampling.NEAREST)
        return self._covered_surface_view(image, mask, person_view)

    def _with_covered_reference(self, sample: dict, image, mask, person, local_box):
        """Drop the spatial photo anchor only when a cover actually exists.

        no_kontext without that cover removes the photo the sampler was
        anchored to. Body and region edits never reach this.

        When the recipe already anchors the photo spatially
        (no_kontext=False), the cover is NOT sent: the flat fill hides
        the very surface the model must edit, and the bald head came out
        pale and plasticky (2026-10-12, edit_1791758193.png). The
        original photo plus the spatial anchor is the versatile recipe
        for any appearance change.
        """
        if sample.get("no_kontext") is False:
            return sample, None
        reference = self._reference_for_work(image, mask, person, local_box)
        if reference is None:
            return sample, None
        covered = dict(sample)
        covered["no_kontext"] = True
        return covered, reference

    def _continue_body_part(
        self, image: Image.Image, part: Image.Image,
        subject: Image.Image, faces,
    ) -> Image.Image:
        """Same-color rest of a measured body part.

        The segmenter often lights only the start of a long surface. The
        rest is the same color. Hair is not part of this request. A
        continuation that covers the person is the person, and the part
        already measured stays. Pixels of that part outside the silhouette
        stay too: clipping them off drops the object and keeps the skin.
        """
        if part is None or subject is None:
            return part
        try:
            masker = self._get_clipseg_masker()
        except Exception:
            masker = None
        extended = self._complete_request_surface(
            image, part, subject, faces,
            masker=masker,
            complete_hair=True,
        )
        if extended is None:
            return part
        subject_on = np.asarray(
            subject.convert("L").resize(image.size, Image.Resampling.NEAREST)
        ) >= 96
        part_on = np.asarray(
            part.convert("L").resize(image.size, Image.Resampling.NEAREST)
        ) >= 128
        zone = np.asarray(
            extended.convert("L").resize(image.size, Image.Resampling.NEAREST)
        ) >= 128
        zone = (zone & subject_on) | part_on
        area = int(zone.sum())
        original = int(part_on.sum())
        if area <= original:
            return part
        image_area = max(1, image.width * image.height)
        subject_area = max(1, int(subject_on.sum()))
        if area / image_area > 0.35 or area / subject_area > 0.55:
            print(
                "[ImgEditor] La superficie del cuerpo cubre a la persona; "
                "se queda la zona medida",
                flush=True,
            )
            return part
        print(
            f"[ImgEditor] La zona del cuerpo sigue por la misma superficie "
            f"({area} px); la persona no entra entera",
            flush=True,
        )
        return Image.fromarray(zone.astype(np.uint8) * 255, "L")

    def _local_appearance_mask(
        self, image: Image.Image, subject_mask: Image.Image, faces,
        continue_region: bool = True,
    ) -> Optional[Image.Image]:
        """Measured focus that overlaps the subject already found on this photo."""
        return self._head_mask_from_region_plan(
            image, faces, subject_mask, continue_region=continue_region,
        )

    @staticmethod
    def _leading_face(heat: np.ndarray, faces):
        """Face whose box the segmenter scores above the others.

        The margin is the same 1.25 relation used when one measured concept
        leads the rest. A flat map does not choose a face.
        """
        if heat is None or not len(faces):
            return None, 0.0, 0.0
        height, width = heat.shape[:2]
        scores = []
        for face in faces:
            x1, y1, x2, y2 = [int(round(float(v))) for v in face.bbox]
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(width, x2), min(height, y2)
            patch = heat[y1:y2, x1:x2] if x2 > x1 and y2 > y1 else None
            scores.append(float(patch.mean()) if patch is not None and patch.size else 0.0)
        order = sorted(range(len(scores)), key=lambda index: scores[index], reverse=True)
        best = scores[order[0]]
        second = scores[order[1]] if len(order) > 1 else 0.0
        baseline = float(np.mean(heat))
        if best < baseline * 1.25:
            return None, best, second
        if len(order) > 1 and best < second * 1.25:
            return None, best, second
        return faces[order[0]], best, second

    @staticmethod
    def _same_face(first, second) -> bool:
        if first is second:
            return True
        left = [float(value) for value in first.bbox]
        right = [float(value) for value in second.bbox]
        return all(abs(a - b) < 2.0 for a, b in zip(left, right))

    @staticmethod
    def _faces_in_work(faces, local_box, work_size):
        """Source faces moved into the crop the sampler just edited."""
        if not faces:
            return []
        origin_x, origin_y = (0, 0) if not local_box else (int(local_box[0]), int(local_box[1]))
        width, height = work_size
        shifted = []
        for face in faces:
            box = [float(value) for value in face.bbox]
            moved = [
                box[0] - origin_x, box[1] - origin_y,
                box[2] - origin_x, box[3] - origin_y,
            ]
            center_x = (moved[0] + moved[2]) / 2.0
            center_y = (moved[1] + moved[3]) / 2.0
            if 0.0 <= center_x < width and 0.0 <= center_y < height:
                shifted.append(type("WorkFace", (), {"bbox": moved}))
        return shifted

    @staticmethod
    def _inserted_face_in_mask(source_faces, result_faces, mask) -> bool:
        """A result face sitting in the measured zone and on none of the source faces.

        The zone can redraw the person already there. It cannot gain another one.
        """
        if mask is None or not result_faces:
            return False
        mask_px = np.asarray(mask.convert("L"))
        height, width = mask_px.shape[:2]

        def center(face):
            x1, y1, x2, y2 = [float(value) for value in face.bbox]
            return (x1 + x2) / 2.0, (y1 + y2) / 2.0, max(x2 - x1, y2 - y1)

        known = [center(face) for face in source_faces or []]
        for face in result_faces:
            center_x, center_y, size = center(face)
            pixel_x, pixel_y = int(round(center_x)), int(round(center_y))
            if not (0 <= pixel_x < width and 0 <= pixel_y < height):
                continue
            if int(mask_px[pixel_y, pixel_x]) < 96:
                continue
            limit = max(12.0, size * 0.45)
            if any(
                (center_x - known_x) ** 2 + (center_y - known_y) ** 2 <= limit ** 2
                for known_x, known_y, _known_size in known
            ):
                continue
            return True
        return False

    @staticmethod
    def _continue_measured_surface(image: Image.Image, mask: Image.Image) -> Image.Image:
        """Fill the measured hole from the pixels around it.

        An empty noise hole is a blank canvas, so the sampler paints a new
        picture there. The surrounding photo already has the surface that
        should continue.
        """
        import cv2
        rgb = np.asarray(image.convert("RGB"))
        mask_px = np.asarray(
            mask.convert("L").resize((rgb.shape[1], rgb.shape[0]), Image.Resampling.NEAREST)
        )
        hole = (mask_px >= 96).astype(np.uint8) * 255
        if int(hole.max()) == 0 or int((hole > 0).sum()) < 16:
            return image
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
        hole = cv2.dilate(hole, kernel)
        filled = cv2.inpaint(
            cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), hole, 12, cv2.INPAINT_NS,
        )
        return Image.fromarray(cv2.cvtColor(filled, cv2.COLOR_BGR2RGB))

    def _repair_inserted_surface(
        self, client, work_image, work_mask, result_image, source_faces, local_box,
        prompt, seed, negative_prompt, lora_name, lora_strength,
        progress_callback, cancel_check,
    ):
        """Redo a measured zone when the sample drew a new face into it."""
        if work_image is None or work_mask is None or result_image is None:
            return result_image, None
        if result_image.size != work_image.size:
            result_image = result_image.resize(work_image.size, Image.Resampling.LANCZOS)
        try:
            from roop.face_util import detect_faces_robust, get_face_analyser
            analyser = get_face_analyser()
            if analyser is None:
                return result_image, None
            found = detect_faces_robust(
                np.asarray(result_image.convert("RGB")), analyser, 0.30,
            ) or []
        except Exception as error:
            print(f"[ImgEditor] No se pudo medir si la zona insertó una cara: {error}", flush=True)
            return result_image, None
        known = self._faces_in_work(source_faces, local_box, work_image.size)
        if not self._inserted_face_in_mask(known, found, work_mask):
            return result_image, None
        print(
            "[ImgEditor] La zona medida contenía otra cara; se rehace desde la superficie de alrededor",
            flush=True,
        )
        if not self._active_budget_left():
            print(
                "[ImgEditor] Reparación omitida: presupuesto de pasadas "
                "agotado",
                flush=True,
            )
            return result_image, None
        from roop.img_editor.flux_edit_comfy_client import SURFACE_CONTINUATION_DENOISE
        filled = self._continue_measured_surface(work_image, work_mask)
        try:
            repaired, message = self._generate_after_gpu_release(client,
                image=filled, prompt=prompt,
                negative_prompt=negative_prompt,
                num_inference_steps=12, guidance_scale=1.0,
                denoise=SURFACE_CONTINUATION_DENOISE, seed=seed, no_kontext=True,
                prompt_authority=True, preserve_frame=True,
                mask_image=work_mask, keep_source_pixels=True,
                lora_name=lora_name, lora_strength=lora_strength,
                progress_callback=progress_callback,
                cancel_check=cancel_check,
            )
        except Exception as error:
            print(f"[ImgEditor] La superficie continuada falló: {error}", flush=True)
            return result_image, None
        if repaired is None or getattr(repaired, "image", None) is None:
            return result_image, None
        self._spend_active_pass()
        repaired_image = repaired.image.convert("RGB")
        if repaired_image.size != work_image.size:
            repaired_image = repaired_image.resize(work_image.size, Image.Resampling.LANCZOS)
        return repaired_image, f"superficie continuada: {message}"

    @staticmethod
    def _credible_faces(faces):
        """Keep the detections that can anchor an edit (medido 2026-10-16).

        On fast_1792015141.png («Man must be bald») the detector returned the
        man (det 0.69, 100×137 px) plus a 27×22 px false face on his foot (det
        0.30); the subject heat lit the foot skin (0.225) over the real face
        (0.097) and the whole edit anchored to the toes
        (probe_editor_bald_backhair_20261016). Real second people measured on
        the fixture photos stay at 0.57× or more of the strongest face
        (office 0.84, fast_1791410285 0.82, fast_1791415803 0.83,
        fast_1791420497 0.57) while the speck sits at 0.43×; a detection
        below half of the best score is skin noise, not a person. Faces
        without det_score (probe fixtures) and photos whose only detection is
        itself noise keep every face, since a relative floor has nothing
        stronger to compare against.
        """
        if not faces:
            return list(faces)
        best = max(float(getattr(face, "det_score", 0.0) or 0.0) for face in faces)
        if best <= 0.0:
            return list(faces)
        kept = [
            face for face in faces
            if float(getattr(face, "det_score", 0.0) or 0.0) >= 0.5 * best
        ]
        return kept if kept else list(faces)

    def _appearance_head_pass(self, image: Image.Image, raw_prompt: str, translated_prompt: str, faces):
        """Head of the face the subject query lights, when the binary mask is empty."""
        if not faces:
            return None
        queries = self._subject_queries(raw_prompt, translated_prompt)
        if not queries:
            return None
        try:
            masker = self._get_clipseg_masker()
        except Exception:
            return None
        if masker is None or not hasattr(masker, "probability"):
            return None
        hits = []
        for query in queries:
            try:
                heat = masker.probability(image, query)
            except Exception:
                continue
            face, score, runner = self._leading_face(heat, faces)
            if face is None:
                continue
            hits.append((query, face, score, runner))
        if not hits:
            return None
        # The words before "debe" / "must" are how one person is told from
        # the others. One wording that lights a face more strongly than the
        # rest is enough. A translation that lights a different face does not
        # cancel it. Two wordings that light different faces with similar
        # strength do not say which person was asked for.
        _query, chosen, best_score, second_score = max(hits, key=lambda item: item[2])
        rivals = [item for item in hits if not self._same_face(item[1], chosen)]
        rival_score = max((item[2] for item in rivals), default=0.0)
        if rivals and best_score < rival_score * 1.25:
            print(
                "[ImgEditor] Hay varias personas y la frase no separa cuál; "
                "no se sustituye la foto",
                flush=True,
            )
            return None
        if rivals:
            print(
                f"[ImgEditor] La frase señala una cara "
                f"({best_score:.3f} frente a {rival_score:.3f}); "
                "las demás quedan fuera",
                flush=True,
            )
        head = self._head_mask_from_faces(image, [chosen])
        if head is None:
            return None
        print(
            f"[ImgEditor] Zona por respuesta del segmentador "
            f"({best_score:.3f} frente a {second_score:.3f})",
            flush=True,
        )
        return {
            "text": translated_prompt or raw_prompt,
            "mask": head,
            "coverage": float((np.asarray(head) > 96).mean()),
        }

    @staticmethod
    def _refine_flat_region_color(
        source: Image.Image,
        edited: Image.Image,
        region_mask: Image.Image,
        foreground_mask: Optional[Image.Image] = None,
        generated_reference: Optional[Image.Image] = None,
        measurement_mask: Optional[Image.Image] = None,
        strict_foreground_mask: Optional[Image.Image] = None,
    ) -> Tuple[Image.Image, bool]:
        """Complete a measured color change over a flat surface, without prompt keywords.

        A segmentation mask often omits thin borders. Only a low-texture source
        region with a coherent generated color shift qualifies; textured or
        structural edits are left untouched. The shift is learned from the
        generated pixels, not from a named color or object class.
        """
        try:
            import cv2

            size = edited.size
            src = np.asarray(source.convert("RGB").resize(size, Image.Resampling.LANCZOS))
            out = np.asarray(edited.convert("RGB"))
            measured = np.asarray(
                (generated_reference or edited).convert("RGB").resize(size, Image.Resampling.LANCZOS)
            )
            mask = np.asarray(region_mask.convert("L").resize(size, Image.Resampling.BILINEAR))
            core = mask >= 180
            coverage = float(core.mean())
            if not 0.005 <= coverage <= 0.60:
                return edited, False

            sample = np.asarray(
                (measurement_mask or region_mask).convert("L").resize(size, Image.Resampling.BILINEAR)
            ) >= 180
            if float(sample.mean()) < 0.005:
                return edited, False

            src_lab = cv2.cvtColor(src, cv2.COLOR_RGB2LAB).astype(np.int16)
            out_lab = cv2.cvtColor(measured, cv2.COLOR_RGB2LAB).astype(np.int16)
            source_median = np.median(src_lab[sample], axis=0)
            source_mad = np.median(np.abs(src_lab[sample] - source_median), axis=0)
            shift = np.median(out_lab[sample] - src_lab[sample], axis=0)
            shift_mad = np.median(np.abs((out_lab[sample] - src_lab[sample]) - shift), axis=0)
            target_median = np.median(out_lab[sample], axis=0)
            target_mad = np.median(np.abs(out_lab[sample] - target_median), axis=0)
            gray_source = cv2.cvtColor(src, cv2.COLOR_RGB2GRAY)
            edge_strength = cv2.magnitude(
                cv2.Sobel(gray_source, cv2.CV_32F, 1, 0, ksize=3),
                cv2.Sobel(gray_source, cv2.CV_32F, 0, 1, ksize=3),
            )
            texture_median = float(np.median(edge_strength[sample]))
            texture_p75 = float(np.percentile(edge_strength[sample], 75))
            # A wall can have a broad lighting gradient while its chroma stays
            # consistent. Allow that luminance spread, but retain the narrow
            # chroma and generated-shift checks that reject textured objects.
            if (source_mad[0] > 25 or max(source_mad[1:]) > 6
                    or texture_median > 6.5 or texture_p75 > 10.5
                    or np.linalg.norm(shift) < 12
                    or shift_mad[0] > 35 or max(shift_mad[1:]) > 12):
                return edited, False

            # Expand only near the measured region and onto source pixels with
            # similar intrinsic surface color. Skin and textured objects do not
            # normally share this narrow Lab chroma band.
            # Small CLIPSeg islands can sit well inside a larger surface. Grow
            # far enough to reach its edges; source color and person protection
            # still decide which pixels may actually change.
            color_median = np.median(src_lab[core], axis=0)
            radius = max(8, int(round(min(size) * 0.22)))
            # v5.1519: distancia euclídea, no kernel gigante (ver v5.1518).
            nearby = cv2.distanceTransform(
                (~(mask >= 100)).astype(np.uint8), cv2.DIST_L2, 5,
            ) <= float(radius)
            color_match = (
                (src_lab[:, :, 0] >= color_median[0] - 70)
                & (np.abs(src_lab[:, :, 1] - color_median[1]) < 10)
                & (np.abs(src_lab[:, :, 2] - color_median[2]) < 18)
            )
            region = nearby & color_match
            protected_nonfringe = None
            if foreground_mask is not None:
                foreground = np.asarray(
                    foreground_mask.convert("L").resize(size, Image.Resampling.BILINEAR)
                )
                # A person mask is a safety guard only when it is separate from
                # the requested region; never block a subject edit with it.
                if float(((foreground >= 96) & core).sum()) < 0.02 * float(core.sum()):
                    clear_background = region & (foreground < 96)
                    # CLIPSeg includes a few pixels of bright wall in the person
                    # silhouette at hair edges. Recolor only those near an already
                    # accepted wall pixel and still close to the wall's source
                    # luminance/chroma. Dark hair and skin stay protected.
                    fringe_radius = max(3, int(round(min(size) * 0.02)))
                    fringe_kernel = cv2.getStructuringElement(
                        cv2.MORPH_ELLIPSE,
                        (fringe_radius * 2 + 1, fringe_radius * 2 + 1),
                    )
                    near_clear_background = cv2.dilate(
                        clear_background.astype(np.uint8), fringe_kernel
                    ) > 0
                    bright_fringe = (
                        (src_lab[:, :, 0] >= source_median[0] - 22)
                        & (np.abs(src_lab[:, :, 1] - source_median[1]) <= 6)
                        & (np.abs(src_lab[:, :, 2] - source_median[2]) <= 6)
                    )
                    protected_nonfringe = (foreground >= 96) & ~bright_fringe
                    region = clear_background | (
                        region & (foreground >= 96)
                        & near_clear_background & bright_fringe
                    )
            if float(region.mean()) < coverage * 0.65:
                return edited, False

            transformed_lab = np.clip(src_lab + shift, 0, 255).astype(np.uint8)
            # When the model produced a nearly constant target chroma, carry
            # that chroma across the surface while retaining source lighting.
            # A relative chroma shift turns darker warm areas blue.
            if max(target_mad[1:]) <= 8:
                transformed_lab[:, :, 1] = np.uint8(target_median[1])
                transformed_lab[:, :, 2] = np.uint8(target_median[2])
            transformed = cv2.cvtColor(transformed_lab, cv2.COLOR_LAB2RGB)
            alpha = cv2.GaussianBlur(region.astype(np.float32), (0, 0), 1.5)[:, :, None]
            if protected_nonfringe is not None:
                alpha[protected_nonfringe] = 0.0
            if strict_foreground_mask is not None:
                strict = np.asarray(
                    strict_foreground_mask.convert("L").resize(size, Image.Resampling.BILINEAR)
                ) >= 96
                alpha[strict] = 0.0
            result = (transformed * alpha + out * (1.0 - alpha)).clip(0, 255).astype(np.uint8)
            print(
                f"[ImgEditor] Superficie uniforme refinada: núcleo={coverage:.1%}, "
                f"área final={float(region.mean()):.1%}, cambio Lab={tuple(shift.astype(int))}",
                flush=True,
            )
            return Image.fromarray(result, "RGB"), True
        except Exception as exc:
            print(f"[ImgEditor] Refinado de superficie omitido: {exc}", flush=True)
            return edited, False

    def _release_local_gpu_before_comfy(self):
        """Libera VRAM local (InsightFace/CLIPSeg/rewriter) antes de que ComfyUI use la GPU."""
        try:
            from roop.face_util import release_face_analyser
            release_face_analyser()
        except Exception:
            pass
        try:
            seg = self.clothing_segmenter
            if seg is not None and getattr(seg, "is_loaded", lambda: False)():
                seg.unload()
        except Exception:
            pass
        try:
            # CLIPSeg solo localiza la máscara antes de generar. En una RTX de
            # 8 GB no puede quedarse junto a LongCat: incluso cuando la máscara
            # se rechaza como vacía, su ViT permanecía residente y DynamicVRAM
            # acababa intercambiando pesos en cada paso de ComfyUI.
            masker = self.clip_masker
            if masker is not None and getattr(masker, "_initialized", False):
                masker.unload()
        except Exception:
            pass
        try:
            # v5.1096: el rewriter (llama.cpp, 32 capas en GPU) se quedaba residente
            # (~0.5-1GB VRAM) durante TODA la generación ComfyUI → thrash de offload
            # (2º edit seguido: 158s vs 29s). Se descarga acá; se recarga solo en el
            # próximo edit que lo pida (singleton, pocos segundos).
            import roop.img_editor.prompt_rewriter as _pr_mod
            _rw = getattr(_pr_mod, "_rewriter", None)
            if _rw is not None:
                _rw.unload()
                print("[ImgEditor] Rewriter descargado de VRAM (se recarga bajo demanda)")
        except Exception:
            pass
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
                torch.cuda.synchronize()
        except Exception:
            pass
        # v5.1133d — sesiones ONNX cacheadas del proceso principal (ESRGAN/LSDIR
        # del finisher, CodeFormer del top_tier, CodeFormer del manager): ocupan
        # VRAM durante la carga ComfyUI de la siguiente petición (2ª lenta).
        try:
            from roop.img_editor.image_quality_pipeline import get_quality_finisher
            get_quality_finisher().release_gpu_caches()
        except Exception:
            pass
        try:
            import roop.img_editor.top_tier_finish as _ttf
            _cf = getattr(_ttf._preserve_faces, "_cf", None)
            if _cf is not None:
                _ttf._preserve_faces._cf = None
                del _cf
                print("[TopTier] Sesión CodeFormer liberada (se recarga bajo demanda)", flush=True)
        except Exception:
            pass
        try:
            if self._codeformer is not None:
                self._codeformer = None
                print("[ImgEditor] CodeFormer del manager liberado (se recarga bajo demanda)", flush=True)
        except Exception:
            pass
        import gc
        gc.collect()
        try:
            import torch
            free_bytes, total_bytes = torch.cuda.mem_get_info()
            local_reserved = torch.cuda.memory_reserved()
            print(
                f"[ImgEditor] VRAM antes de ComfyUI: libre={free_bytes / 1024**2:.0f}MB "
                f"de {total_bytes / 1024**2:.0f}MB, "
                f"reservada por PyTorch local={local_reserved / 1024**2:.0f}MB",
                flush=True,
            )
        except Exception:
            pass
        print("[ImgEditor] VRAM local liberada — ComfyUI puede usar la GPU")

    def _union_grayscale_masks(self, *masks: Image.Image) -> Optional[Image.Image]:
        arrays = []
        w, h = None, None
        for mask in masks:
            if mask is None:
                continue
            arr = np.array(mask.convert("L"))
            if w is None:
                w, h = mask.size
            elif arr.shape[:2] != (h, w):
                arr = cv2.resize(arr, (w, h), interpolation=cv2.INTER_LINEAR)
            arrays.append(arr)
        if not arrays:
            return None
        union = arrays[0].copy()
        for arr in arrays[1:]:
            union = np.maximum(union, arr)
        return Image.fromarray(union).convert("L") if union.max() > 0 else None

    def _build_clipseg_person_mask(
        self, image: Image.Image, dilation: Optional[int] = None,
    ) -> Optional[Image.Image]:
        """Measure the generic person once at the configured threshold.

        All previous thresholds used the same deterministic probability map.
        Dilation/blur preserve inclusion, so the smallest threshold always
        supplied the largest mask. Repeating inference five times was redundant.
        """
        from roop.img_editor.element_selection import load_settings

        settings = load_settings()["segmenter"]["person_mask"]
        prompts = settings["queries"]
        threshold = float(settings["threshold"])
        dilation = int(settings["dilation"] if dilation is None else dilation)
        if (not prompts or any(not isinstance(q, str) or not q.strip() for q in prompts)
                or not 0.0 < threshold < 1.0 or dilation < 0):
            raise ValueError("Invalid segmenter.person_mask configuration")
        previous_device = None
        seg = None
        try:
            import torch
            seg = self._get_clothing_segmenter()
            if not seg or not seg.is_available():
                return None
            previous_device = getattr(seg, "device", None)
            seg.device = torch.device("cpu")
            if seg.model is not None:
                seg.model.to(seg.device)
            mask, _ = seg.segment_with_prompt(
                image, prompts, threshold=threshold, dilation=dilation,
            )
            if mask is not None:
                coverage = self._mask_coverage(mask)
                if coverage > float(settings["min_coverage"]):
                    print(f"[ImgEditor] CLIPSeg persona: cov={coverage:.1%} (una inferencia)", flush=True)
                    return mask
            return None
        except Exception as error:
            print(f"[ImgEditor] CLIPSeg persona falló: {error}", flush=True)
            return None
        finally:
            if seg is not None and previous_device is not None:
                try:
                    seg.device = previous_device
                    if seg.model is not None:
                        seg.model.to(previous_device)
                except Exception as error:
                    print(f"[ImgEditor] Dispositivo del segmentador no restaurado: {error}", flush=True)


    def _build_object_removal_mask(
        self, image: Image.Image, target: Optional[str] = None, faces=(),
    ) -> Optional[Image.Image]:
        """Measure only the requested removal target, without generic substitutes."""
        if not target or not str(target).strip():
            return None
        try:
            from roop.img_editor.element_selection import load_settings

            masker = self._get_clipseg_masker()
            if masker is None:
                return None
            from roop.img_editor.element_selection import load_settings
            settings = load_settings()["segmenter"]
            target_text = str(target).strip()
            candidates = [target_text]
            from roop.img_editor.nlp.semantic_analyzer import LightLocalIntentAnalyzer
            stop = LightLocalIntentAnalyzer._STOPWORDS
            for word in reversed(re.findall(r"[A-Za-zÀ-ÿ0-9']+", target_text)):
                word = re.sub(r"'s$", "", word, flags=re.I).strip("'")
                if (len(word) >= 3 and word.lower() not in stop
                        and word not in candidates):
                    candidates.append(word)
            mask_img = None
            measured_query = target_text
            for query in candidates:
                candidate = masker.generate_mask(image, query)
                if candidate is None:
                    continue
                candidate = candidate.convert("L")
                if candidate.size != image.size:
                    candidate = candidate.resize(
                        image.size, Image.Resampling.NEAREST,
                    )
                cov = self._mask_coverage(candidate)
                if settings["min_coverage"] <= cov <= settings["max_coverage"]:
                    mask_img = candidate
                    measured_query = query
                    if query != target_text:
                        print(
                            f"[ImgEditor] Objetivo {target_text!r} medido con "
                            f"su componente {query!r} (cov={cov:.1%})",
                            flush=True,
                        )
                    break
            if mask_img is None:
                return None
            from roop.img_editor.object_grounding import refine_target_mask
            mask_img = refine_target_mask(
                image, mask_img, measured_query, masker,
                load_settings()["edit"]["removal_grounding"],
            )
            from roop.img_editor.object_grounding import target_occlusion
            protected = target_occlusion(
                image, mask_img, measured_query, masker,
                load_settings()["edit"]["removal_occlusion"], faces,
            )
            if protected is not None:
                mask_img = Image.fromarray(np.where(np.asarray(protected)>=128,
                    0,np.asarray(mask_img)).astype(np.uint8),"L")
            coverage = self._mask_coverage(mask_img)
            if settings["min_coverage"] <= coverage <= settings["max_coverage"]:
                print(
                    f"[ImgEditor] Máscara objetivo: cov={coverage:.1%} "
                    f"target={target!r}", flush=True,
                )
                return mask_img
        except Exception as e:
            print(f"[ImgEditor] Máscara objeto falló: {e}")
        return None

    def _build_person_removal_mask(self, image: Image.Image) -> Optional[Image.Image]:
        """Máscara cuerpo/persona para inpaint remove. CLIPSeg + caras + dilatación agresiva + fallback full-frame."""
        faces = []
        face_count = 0
        try:
            from roop.face_util import get_face_analyser, preprocess_image_for_detection
            img_bgr = cv2.cvtColor(np.array(image.convert("RGB")), cv2.COLOR_RGB2BGR)
            analyser = get_face_analyser()
            faces = analyser.get(img_bgr) or []
            if len(faces) < 2:
                enhanced = preprocess_image_for_detection(img_bgr)
                extra = analyser.get(enhanced) or []
                seen = {tuple(int(v) for v in f.bbox) for f in faces}
                for f in extra:
                    key = tuple(int(v) for v in f.bbox)
                    if key not in seen:
                        faces.append(f)
                        seen.add(key)
            face_count = len(faces)
        except Exception as e:
            print(f"[ImgEditor] InsightFace persona falló: {e}")

        clipseg_mask = self._build_clipseg_person_mask(image)
        face_mask = None
        if faces:
            face_mask = self._mask_from_face_bboxes(
                image, faces, width_mult=4.0, height_mult=6.0, head_pad=0.5,
            )

        merged = None
        parts = []
        if clipseg_mask is not None:
            merged = clipseg_mask
            parts.append("CLIPSeg")
            if face_mask is not None:
                clip_arr = np.array(clipseg_mask.convert("L"))
                face_arr = np.array(face_mask.convert("L"))
                supplement = np.where((face_arr > 128) & (clip_arr <= 128), 255, 0).astype(np.uint8)
                if supplement.max() > 0:
                    merged = Image.fromarray(np.maximum(clip_arr, supplement)).convert("L")
                    parts.append(f"InsightFace({face_count})")
        elif face_mask is not None:
            merged = face_mask
            parts.append(f"InsightFace({face_count})")

        if merged is not None:
            arr = np.array(merged.convert("L"))
            h, w = arr.shape

            close_k = max(7, min(h, w) // 40)
            arr = cv2.morphologyEx(arr, cv2.MORPH_CLOSE, np.ones((close_k, close_k), np.uint8))

            dilate_k = max(15, min(h, w) // 20)
            arr = cv2.dilate(arr, np.ones((dilate_k, dilate_k), np.uint8), iterations=1)

            cov = (arr > 128).sum() / float(arr.size)
            if cov < 0.30:
                arr = cv2.dilate(arr, np.ones((31, 31), np.uint8), iterations=1)
                cov = (arr > 128).sum() / float(arr.size)

            merged = Image.fromarray(arr).convert("L")
            print(
                f"[ImgEditor] Máscara persona vía {' + '.join(parts)} "
                f"(cov={cov*100:.1f}%)"
            )
            return merged

        if face_count > 0:
            h, w = np.array(image.convert("L")).shape
            full = np.ones((h, w), dtype=np.uint8) * 255
            margin_x, margin_y = w // 20, h // 20
            full[:margin_y, :] = 0
            full[-margin_y:, :] = 0
            full[:, :margin_x] = 0
            full[:, -margin_x:] = 0
            print(f"[ImgEditor] Fallback full-frame mask ({face_count} caras detectadas)")
            return Image.fromarray(full).convert("L")

        return None

    def _build_person_addition_mask(self, image: Image.Image) -> Optional[Image.Image]:
        """
        Máscara INVERSA para ADD person.
        Protege (negro) las áreas con personas existentes (caras + CLIPSeg cuerpo).
        Deja blanco (editables) las áreas libres donde se puede añadir gente nueva.
        Usa CLIPSeg persona + InsightFace + dilatación generosa + feathering suave.
        """
        faces = []
        face_count = 0
        try:
            from roop.face_util import get_face_analyser, preprocess_image_for_detection
            img_bgr = cv2.cvtColor(np.array(image.convert("RGB")), cv2.COLOR_RGB2BGR)
            analyser = get_face_analyser()
            faces = analyser.get(img_bgr) or []
            if len(faces) < 2:
                enhanced = preprocess_image_for_detection(img_bgr)
                extra = analyser.get(enhanced) or []
                seen = {tuple(int(v) for v in f.bbox) for f in faces}
                for f in extra:
                    key = tuple(int(v) for v in f.bbox)
                    if key not in seen:
                        faces.append(f)
                        seen.add(key)
            face_count = len(faces)
        except Exception as e:
            print(f"[ImgEditor] InsightFace para add falló: {e}")

        clipseg_mask = self._build_clipseg_person_mask(image, dilation=15)
        face_mask = None
        if faces:
            face_mask = self._mask_from_face_bboxes(
                image, faces, width_mult=4.0, height_mult=5.0, head_pad=0.4,
            )

        # Unir CLIPSeg + caras en una sola máscara de protección (negro = proteger)
        protection = None
        parts = []

        if clipseg_mask is not None and face_mask is not None:
            clip_arr = np.array(clipseg_mask.convert("L"))
            face_arr = np.array(face_mask.convert("L"))
            # Unión de protección
            protection = np.maximum(clip_arr, face_arr)
            parts.append("CLIPSeg+InsightFace")
        elif clipseg_mask is not None:
            protection = np.array(clipseg_mask.convert("L"))
            parts.append("CLIPSeg")
        elif face_mask is not None:
            protection = np.array(face_mask.convert("L"))
            parts.append(f"InsightFace({face_count})")

        if protection is not None:
            h, w = protection.shape[:2]

            # Dilatar protección para dejar espacio alrededor
            dilate_k = max(25, min(h, w) // 15)
            protection = cv2.dilate(protection, np.ones((dilate_k, dilate_k), np.uint8), iterations=1)

            # Feathering en bordes para transición suave
            blur_k = max(15, min(h, w) // 30)
            if blur_k % 2 == 0:
                blur_k += 1
            protection = cv2.GaussianBlur(protection, (blur_k, blur_k), 0)

            # INVERTIR: lo que estaba blanco (persona) ahora es negro (protegido)
            # y lo que estaba negro (fondo) ahora es blanco (área editable)
            invert = 255 - protection

            # Margen mínimo editable alrededor de bordes de imagen
            invert[:max(3, h//40), :] = 0
            invert[-max(3, h//40):, :] = 0
            invert[:, :max(3, w//40)] = 0
            invert[:, -max(3, w//40):] = 0

            cov = (invert > 128).sum() / float(invert.size)
            if cov < 0.15:
                print(f"[ImgEditor] ADD mask cov={cov*100:.1f}% — muy poca área libre, reduciendo protección")
                # Reducir dilatación para dejar más área
                protection = protection.astype(np.float32)
                protection = cv2.GaussianBlur(protection, (blur_k, blur_k), sigmaX=blur_k*0.3)
                invert = (255 - protection).astype(np.uint8)
                cov = (invert > 128).sum() / float(invert.size)

            if face_count > 0:
                print(
                    f"[ImgEditor] Máscara ADD vía {' + '.join(parts)} "
                    f"(area_libre={cov*100:.1f}%, caras={face_count})"
                )
            else:
                print(
                    f"[ImgEditor] Máscara ADD vía {' + '.join(parts)} "
                    f"(area_libre={cov*100:.1f}%)"
                )
            return Image.fromarray(invert).convert("L")

        # Sin detección: máscara global (todo editable)
        print("[ImgEditor] ADD mask: sin detección → todo editable (global)")
        return None

    def _get_codeformer(self):
        if self._codeformer is None:
            from roop.processors.Enhance_CodeFormer import Enhance_CodeFormer
            model_path = resolve_relative_path('../models/CodeFormer/CodeFormerv0.1.onnx')
            if os.path.exists(model_path):
                try:
                    cf = Enhance_CodeFormer()
                    opts = {"devicename": "cuda"}
                    cf.Initialize(opts)
                    self._codeformer = cf
                    print("[ImgEditor] CodeFormer listo para enhancement facial")
                except Exception as e:
                    print(f"[ImgEditor] CodeFormer no disponible: {e}")
            else:
                print(f"[ImgEditor] CodeFormer model not found at {model_path}")
        return self._codeformer

    def _enhance_faces(
        self,
        image: Image.Image,
        progress_callback=None,
        quality_mode: bool = False,
        face_enhance_cap: float = None,
    ) -> Image.Image:
        """Mejora rostros en la imagen usando CodeFormer. Sin hardcoding."""
        cf = self._get_codeformer()
        if cf is None:
            return image

        try:
            if progress_callback:
                progress_callback({"phase": "Mejorando caras", "progress": 0.94, "detail": "CodeFormer"})
            import roop.face_util as face_util
            img_np = cv2.cvtColor(np.array(image.convert("RGB")), cv2.COLOR_RGB2BGR)
            faces_data = face_util.extract_face_images(img_np, target_face_detection=True)
            if not faces_data:
                return image

            h, w = img_np.shape[:2]
            result = img_np.copy()

            for face_obj, _crop in faces_data:
                bbox = face_obj.bbox
                x1, y1, x2, y2 = [int(v) for v in bbox]
                margin = int(max(x2 - x1, y2 - y1) * 0.3)
                x1 = max(0, x1 - margin)
                y1 = max(0, y1 - margin)
                x2 = min(w, x2 + margin)
                y2 = min(h, y2 + margin)

                face_crop = img_np[y1:y2, x1:x2]
                if face_crop.size == 0:
                    continue

                enhanced_bgr, _ = cf.Run(None, None, face_crop)
                if enhanced_bgr.shape[:2] != face_crop.shape[:2]:
                    enhanced_bgr = cv2.resize(
                        enhanced_bgr, (face_crop.shape[1], face_crop.shape[0]),
                        cv2.INTER_LANCZOS4
                    )

                det_score = float(getattr(face_obj, "det_score", 0.9) or 0.9)
                cap = float(face_enhance_cap) if face_enhance_cap is not None else (0.32 if quality_mode else 0.30)
                if quality_mode:
                    blend = float(np.clip(det_score * 0.20, 0.08, cap))
                else:
                    blend = float(np.clip(det_score * 0.15, 0.05, min(cap, 0.30)))

                fh, fw = face_crop.shape[:2]
                cx, cy = fw // 2, fh // 2
                axes = (max(8, int(fw * 0.46)), max(8, int(fh * 0.52)))
                mask = np.zeros((fh, fw), dtype=np.float32)
                cv2.ellipse(mask, (cx, cy), axes, 0, 0, 360, 1.0, -1)
                mask = cv2.GaussianBlur(mask, (0, 0), max(6.0, min(fh, fw) * 0.08))
                mask *= float(blend)
                mask3 = mask[..., None]
                roi = result[y1:y2, x1:x2].astype(np.float32)
                result[y1:y2, x1:x2] = (
                    roi * (1.0 - mask3) + enhanced_bgr.astype(np.float32) * mask3
                ).astype(np.uint8)

            print(f"[ImgEditor] Enhancement aplicado a {len(faces_data)} rostro(s)")
            return Image.fromarray(cv2.cvtColor(result, cv2.COLOR_BGR2RGB))

        except Exception as e:
            print(f"[ImgEditor] Face enhancement error: {e}")
            return image

    @staticmethod
    def _max_generation_passes() -> int:
        """How many generation passes one request may spend (config, not a magic number)."""
        try:
            from roop.img_editor.element_selection import load_settings

            value = int(load_settings()["edit"].get("max_passes", 3))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return 3
        return max(1, value)

    def _active_budget_left(self) -> bool:
        """True if the shared per-request pass budget still has room."""
        budget = getattr(self, "_active_pass_budget", None)
        if not isinstance(budget, dict):
            return True
        try:
            return int(budget.get("used", 0)) < int(budget.get("max", 0))
        except (TypeError, ValueError):
            return True

    def _spend_active_pass(self) -> None:
        """Count one generation against the shared per-request budget."""
        budget = getattr(self, "_active_pass_budget", None)
        if isinstance(budget, dict):
            try:
                budget["used"] = int(budget.get("used", 0)) + 1
            except (TypeError, ValueError):
                budget["used"] = 1

    def _generate_after_gpu_release(self, client, *args, **kwargs):
        """Late masks/face checks may reload CUDA models between passes."""
        self._release_local_gpu_before_comfy()
        return client.generate(*args, **kwargs)

    @staticmethod
    def _local_appearance_quality() -> Tuple[int, int]:
        """Steps and maximum work-image side for local appearance edits.

        Both come from config so quality and the VRAM/stall guard can be
        tuned without a code edit. Defaults keep the previous behaviour for
        steps (20) and disable the size guard (0) if the config is unreadable.
        """
        steps, max_side = 20, 0
        try:
            from roop.img_editor.element_selection import load_settings

            edit = load_settings()["edit"]
            steps = max(1, int(edit.get("local_appearance_min_steps", 20)))
            max_side = max(0, int(edit.get("local_appearance_max_work_side", 0)))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        return steps, max_side

    def generate_intelligent(self, *args, **kwargs):
        """Public entry: scopes the editor category hint to this request only.

        The ContextVar carries the «Tipo de edición» selected in the editor to
        every measured decision (facts, routes, region selection). Resetting in
        `finally` keeps the next request on «auto» even if this one fails.
        """
        scope_hint = kwargs.pop("scope_hint", "auto")
        token = _SCOPE_HINT.set(scope_hint or "auto")
        logged_token = _SCOPE_HINT_LOGGED.set(set())
        measured_token = _SCOPE_HINT_MEASURED.set({})
        applied_token = _SCOPE_HINT_APPLIED.set(None)
        # v5.1517 (delta F3 revisor): nested calls (camera follow-up,
        # per-clause loop) SHARE the outer request budget instead of
        # resetting it; restore the previous one on exit.
        _prev_budget = getattr(self, "_active_pass_budget", None)
        # Marca de la ruta descrita que devuelve None por >=2 caras en el
        # sujeto: la guarda de cuerpo sin selección debe ceder a la ruta
        # por sujetos/pasadas en la misma petición.
        self._last_described_subject_skip = None
        try:
            return self._generate_intelligent(*args, **kwargs)
        finally:
            self._active_pass_budget = _prev_budget
            _SCOPE_HINT_APPLIED.reset(applied_token)
            _SCOPE_HINT_MEASURED.reset(measured_token)
            _SCOPE_HINT_LOGGED.reset(logged_token)
            _SCOPE_HINT.reset(token)

    def _generate_intelligent(
        self,
        image,
        prompt: str,
        negative_prompt: str = "",
        num_inference_steps: int = None,
        guidance_scale: float = None,
        seed: int = None,
        use_rewriter: bool = False,
        use_semantic: bool = True,
        ref_metadata: dict = None,
        engine: str = "imagine",
        mask_image: Optional[Image.Image] = None,
        mask_mode: str = "global",
        mask_prompt: str = "",
        enhance_faces: bool = True,
        lora_name: str = None,
        lora_strength: float = 1.0,
        denoise: float = None,
        progress_callback=None,
        auto_upscale: bool = False,
        quality_mode: bool = False,
        enhance_tier: str = "hd",
        quality_enhance_style: str = "auto",
        quality_use_generative: Optional[bool] = None,
        quality_preserve_faces: bool = True,
        quality_steps: Optional[dict] = None,
        face_preserve: bool = True,
        cancel_check=None,
        _compound_depth: int = 0,
        _compound_region_hint: str = "",
        _composed_clause: bool = False,
        _source_clause: str = "",
        selection_analysis=None,
        selected_region_ids=None,
    ) -> Tuple[Optional[Image.Image], str, Optional[Image.Image]]:

        self._last_instruction_compliance = None
        auto_requested = engine == "auto"
        # v5.1357 (P3): tope de PASADAS de generación por petición. Medido
        # 2026-11-14: cada pasada de LongCat cuesta 35-215 s y una petición
        # que no cumplía encadenaba ruta descrita + ruta directa + reintento
        # (4-7 min). Con dos pasadas el resultado se entrega y se dice que
        # no se verificó, en vez de alargar la espera sin garantía.
        passes_used = 0
        max_passes = self._max_generation_passes()
        # v5.1517 (delta F3 revisor): nested calls reuse the outer request's
        # budget dict (shared cap per user request, not per invocation).
        _outer_budget = getattr(self, "_active_pass_budget", None)
        # v5.1630 - solo la peticion top-level libera VRAM de ComfyUI
        # antes del verificador VLM; las pasadas anidadas de la misma
        # peticion comparten el presupuesto y no disparan /free.
        _is_top_request = not isinstance(_outer_budget, dict)
        pass_budget = (
            _outer_budget if isinstance(_outer_budget, dict)
            else {"used": 0, "max": max_passes}
        )
        if isinstance(_outer_budget, dict):
            passes_used = int(pass_budget.get("used", 0))
        # v5.1517: presupuesto activo del manager para el refino focal
        # (sin pasar el dict por las 4 llamadas).
        self._active_pass_budget = pass_budget
        # Auto usa la misma configuración de ruta documentada en spec/00.
        # _auto_route_engine también alimenta el respaldo de cámara.
        _auto_route_engine = None
        if auto_requested:
            _auto_default = get_route_editor_config()["default_engine"]
            engine = _auto_default
            _auto_route_engine = _auto_default
            print(
                f"[ImgEditor] Auto: {engine} como ruta general; "
                "los conceptos de cámara medidos pueden activar Qwen Cámara",
                flush=True,
            )
        elif engine in ("longcat_full", "imagine"):
            print(f"[ImgEditor] Alias legacy {engine} → kontext", flush=True)
            engine = "kontext"
        # v5.1349: la categoría del selector fija el MODELO, no la ruta. Se
        # aplica solo con Auto para no desactivar `auto_requested`, del que
        # dependen las rutas de sujeto descrito y de apariencia.
        scope_hint = (_SCOPE_HINT.get() or "auto").strip().lower()
        pinned_engine = _PINNED_ENGINE_BY_HINT.get(scope_hint)
        engine_for_model = (
            pinned_engine if (pinned_engine and auto_requested) else engine
        )
        hint_camera = scope_hint == "camera"
        if pinned_engine and pinned_engine != engine:
            print(
                f"[ImgEditor] Selector «{scope_hint}»: modelo {pinned_engine} "
                f"(ruta {engine})",
                flush=True,
            )
        manual_mask_requested = (
            mask_image is not None and str(mask_mode).lower() == "manual"
        )
        regional_finish_only = bool(engine == "qwen_edit" and quality_mode and (
            (quality_steps or {}).get("only_finish") or quality_enhance_style == "solo_mejora"
            or not (prompt or "").strip()))
        if manual_mask_requested and engine not in ("longcat", "qwen_edit"):
            return None, (
                "Omitida: la máscara pintada requiere Auto o LongCat, "
                "que respetan la zona seleccionada; el motor elegido no admite "
                "esta edición localizada"
            ), mask_image
        if cancel_check and cancel_check():
            return None, "Cancelado", None

        if isinstance(image, Image.Image):
            img = image.copy().convert("RGB")
        else:
            img = Image.open(image.name).copy().convert("RGB")

        if manual_mask_requested and engine == "qwen_edit":
            if selection_analysis is not None or selected_region_ids:
                return None, "Usa la máscara pintada o las zonas detectadas, no ambas", None
            from roop.img_editor.selected_region_edit import edit_painted_qwen_region
            return edit_painted_qwen_region(
                self, img, prompt, mask_image, seed=seed, progress_callback=progress_callback,
                cancel_check=cancel_check, quality_mode=quality_mode, auto_upscale=auto_upscale,
                enhance_tier=enhance_tier, quality_preserve_faces=quality_preserve_faces,
                quality_steps=quality_steps,
                finish_only=regional_finish_only,
            )

        # Explicit visual intent precedes quality, face/NLP preflight, camera,
        # body routing and rewriter recursion. Invalid selection must abstain.
        print(f"[ImgEditor] DEBUG generate_intelligent: selection_analysis={selection_analysis is not None}, selected_region_ids={selected_region_ids}", flush=True)
        if selection_analysis is not None or selected_region_ids:
            print("[ImgEditor] DEBUG: Taking selected_region_edit path", flush=True)
            from roop.img_editor.selected_region_edit import edit_selected_region
            return edit_selected_region(
                self, img, prompt, selection_analysis, selected_region_ids,
                engine=engine,
                negative_prompt=negative_prompt,
                num_inference_steps=num_inference_steps, guidance_scale=guidance_scale,
                seed=seed, progress_callback=progress_callback,
                quality_mode=quality_mode, auto_upscale=auto_upscale,
                enhance_tier=enhance_tier, quality_preserve_faces=quality_preserve_faces,
                quality_steps=quality_steps, cancel_check=cancel_check,
                finish_only=regional_finish_only,
            )

        # Calidad sin prompt usa restauración/upscale local y no necesita ComfyUI.
        # v5.1349: «Solo acabado» dentro de Modo Calidad aplica únicamente los
        # pasos marcados; el prompt no edita nada y se ignora en la generación.
        only_finish = bool((quality_steps or {}).get("only_finish"))
        pure_quality_request = bool(
            quality_mode and (only_finish or not (prompt or "").strip())
        )
        if only_finish and quality_mode:
            print(
                "[ImgEditor] Solo acabado: el prompt no edita; se aplican los "
                "pasos de calidad marcados",
                flush=True,
            )
        if pure_quality_request:
            # This request has no semantic edit to plan, translate or verify.
            # Running FaceAnalysis and the full edit router first loaded five
            # models and delayed even an already sharp, full-size photo.
            from roop.img_editor.top_tier_finish import run_top_tier_quality
            result, note, quality_analysis = run_top_tier_quality(
                img,
                enhance_tier=enhance_tier,
                use_generative=False,
                preserve_faces=bool(quality_preserve_faces),
                progress_callback=progress_callback,
                cancel_check=cancel_check,
                quality_steps=quality_steps,
            )
            self._last_quality_analysis = quality_analysis
            if cancel_check and cancel_check():
                return None, "Cancelado", None
            return result, f"Mejora TOP tier={(enhance_tier or 'hd').lower()} | {note}", None

        # Una edición nueva requiere que el backend de generación esté vivo.
        # Si fue detenido entre el arranque de la UI y el click Editar, reiniciar
        # aquí evita analizar/maskar durante segundos y después reintentar contra
        # un puerto muerto sin explicar la causa.
        if not pure_quality_request:
            try:
                from ui.tabs.comfy_launcher import is_comfyui_running, start as start_comfyui
                if not is_comfyui_running():
                    print("[ImgEditor] ComfyUI no estaba activo; arrancando backend para esta edición...", flush=True)
                    _comfy_ok, _comfy_msg, _ = start_comfyui(directly_run=True)
                    if not _comfy_ok:
                        return None, f"ComfyUI no disponible: {_comfy_msg}", None
                    print("[ImgEditor] ComfyUI listo para la edición", flush=True)
            except Exception as _comfy_start_error:
                return None, f"ComfyUI no disponible: {_comfy_start_error}", None

        detected_age = None
        shot_type = "unknown"
        source_faces = []
        # Detected list, no credibility floor: only the subject-mask gate
        # uses it (the credibility floor stays for heat/head anchors).
        detected_faces = []
        # The camera route does not use age, composition or face embeddings.
        # FaceAnalysis reserves GPU memory before Qwen loads on 8 GB cards.
        skip_face_preflight = bool(
            _compound_depth == 0 and mask_image is None
            and engine in ("longcat", "imagine", "qwen_camera", "kontext")
            and self._explicit_viewpoint_request(prompt, prompt)
        )
        if skip_face_preflight:
            print("[ImgEditor] FaceAnalysis omitido para cambio de cámara", flush=True)
        try:
            if skip_face_preflight:
                raise StopIteration
            import cv2
            from roop.face_util import get_face_analyser, detect_faces_robust
            img_arr = np.array(img)
            img_h, img_w = img_arr.shape[:2]
            if len(img_arr.shape) == 3 and img_arr.shape[2] == 3:
                img_bgr = cv2.cvtColor(img_arr, cv2.COLOR_RGB2BGR)
                analyser = get_face_analyser()
                if analyser is not None:
                    faces = detect_faces_robust(img_bgr, analyser, 0.20)
                    if faces:
                        detected_faces = list(faces)
                        source_faces = self._credible_faces(faces)
                        ages = [getattr(f, 'age', None) for f in faces if getattr(f, 'age', None) is not None]
                        if ages:
                            detected_age = int(sum(ages) / len(ages))
                            print(f"[ImgEditor] Edad detectada: {detected_age} años ({len(ages)} cara(s))")
                        best = max(faces, key=lambda f: float(getattr(f, 'det_score', 0.0) or 0.0))
                        bx1, by1, bx2, by2 = best.bbox
                        face_w = bx2 - bx1
                        face_h = by2 - by1
                        face_ratio = (face_w * face_h) / (img_w * img_h)
                        face_top_ratio = by1 / img_h
                        if face_ratio > 0.25:
                            shot_type = "closeup"
                        elif face_ratio > 0.06 and face_top_ratio < 0.35:
                            shot_type = "portrait"
                        elif face_ratio < 0.02 or face_top_ratio > 0.5:
                            shot_type = "fullbody"
                        else:
                            shot_type = "midshot"
                        print(f"[ImgEditor] Composición: {shot_type} (face_ratio={face_ratio:.3f}, top={face_top_ratio:.2f})")
        except StopIteration:
            pass
        except Exception as e:
            print(f"[ImgEditor] Análisis de imagen no disponible: {e}")

        from roop.img_editor.prompt_translator import translate_prompt
        # The translator normalizes whitespace. Preserve instruction boundaries
        # before it can turn two newline-separated requests into one clause.
        prompt_raw = re.sub(r"[\r\n]+", "; ", (prompt or "").strip())
        # NOTA: se probó corrector LLM local (fix_typos en prompt_rewriter) y
        # el 0.5B no da la talla ('DD RODILLAS'→'DROIDS', trunca frases). El
        # método queda para modelos 1B+. La tolerancia a typos se logra abajo
        # con matching por subconjunto de tokens (listas existentes) + aviso.
        quality_enhance = bool(quality_mode)
        quality_only = quality_enhance and not prompt_raw
        quality_hybrid = quality_enhance and bool(prompt_raw)
        quality_style = (quality_enhance_style or "auto").lower()
        if quality_style not in ("auto", "solo_mejora", "hibrido"):
            quality_style = "auto"
        enhance_tier = (enhance_tier or "hd").lower()
        if enhance_tier not in ("hd", "4k", "8k"):
            enhance_tier = "hd"
        if quality_only:
            prompt = ""
            use_rewriter = False
            print(f"[ImgEditor] Modo mejora imagen (UI tier={enhance_tier}) — sin instrucción de prompt")
        elif quality_hybrid:
            prompt = translate_prompt(prompt_raw)
            use_rewriter = False
            short = prompt_raw if len(prompt_raw) <= 64 else prompt_raw[:64] + "…"
            print(
                f"[ImgEditor] Modo híbrido tier={enhance_tier} — "
                f"edit: «{short}» + mejora TOP después"
            )
        elif _compound_depth > 0:
            # The parent already translated the sentence and split it.
            # The original clause stays available for concept scores: the
            # translator can drop the token that made a color change measurable.
            prompt = prompt_raw
        else:
            prompt = translate_prompt(prompt_raw)
        source_clause = (_source_clause or "").strip()
        score_raw = source_clause or prompt_raw
        # Entrada con basura sin traducir (typos/inventos): el rewriter 0.5B
        # alucina con ella (log 13:33: 'naked and barefoot' desde 'SUJERA/
        # CADSERAS/LZA') y su mag inflada NO debe secuestrar a body.
        try:
            from roop.img_editor.prompt_translator import _is_english, translation_suspect_tokens
            translation_suspect = bool(translation_suspect_tokens(prompt_raw, prompt))
            translation_unavailable = bool(
                prompt_raw and not _is_english(prompt_raw) and not _is_english(prompt)
            )
        except Exception:
            translation_suspect = False
            translation_unavailable = False
        if translation_unavailable:
            # El rewriter pequeño es un planificador EN; si el traductor no
            # produjo inglés, dejarlo reformular el texto crudo puede sustituir
            # el pedido por una invención. Se conserva la orden original y el
            # modelo recibe el texto sin una reinterpretación generativa.
            use_rewriter = False
            print(
                "[ImgEditor] Traducción no confirmada: rewriter omitido para preservar la instrucción original",
                flush=True,
            )
        prompt = self._strip_instruction_prefix(prompt)
        negative_prompt = (negative_prompt or "").strip()

        # A requested camera change is not reliably solved by the current
        # single-image models. Detect it early so the result can say so.
        measured_viewpoint_request = self._explicit_viewpoint_request(prompt_raw, prompt)
        # El selector «camera» fuerza el POV, salvo que el prompt mida una señal
        # muy alta de otro eje: entonces el selector se ignora (misma regla que
        # en los hechos) y manda la medición.
        hint_camera_wins = False
        if hint_camera and prompt:
            measured_facts = self._prompt_authority_facts(prompt_raw, prompt)
            strong_axis = self._strong_prompt_axis(
                measured_facts, prompt_raw, prompt,
            )
            hint_camera_wins = not strong_axis or strong_axis == "camera"
            if hint_camera_wins and not measured_viewpoint_request:
                print(
                    "[ImgEditor] Selector «camera»: POV explícito forzado por la categoría",
                    flush=True,
                )
            elif not hint_camera_wins:
                print(
                    f"[ImgEditor] Selector ignorado: medición fuerte de "
                    f"«{strong_axis}» frente a la categoría «camera»",
                    flush=True,
                )
        explicit_viewpoint_request = (
            hint_camera_wins and bool(prompt)
        ) or measured_viewpoint_request
        if explicit_viewpoint_request:
            print("[ImgEditor] Cambio de cámara solicitado; cumplimiento visual no verificado", flush=True)
        # v5.1349: la zona sigue midiéndose; con Modo Calidad y un prompt que no
        # mide ningún eje se aplica el acabado en vez de devolver la foto con
        # «Zona local no medida» (logs «MEJORA LA IMAGEN…»: no hacía nada).
        if (quality_hybrid and quality_style != "solo_mejora"
                and mask_image is None
                and not explicit_viewpoint_request
                and not self._prompt_measures_any_axis(prompt_raw, prompt)):
            from roop.img_editor.top_tier_finish import run_top_tier_quality
            print(
                "[ImgEditor] Modo Calidad sin eje medido en el prompt: "
                "se aplica acabado en vez de una zona inexistente",
                flush=True,
            )
            result, note, quality_analysis = run_top_tier_quality(
                img,
                enhance_tier=enhance_tier,
                use_generative=False,
                preserve_faces=bool(quality_preserve_faces),
                progress_callback=progress_callback,
                cancel_check=cancel_check,
                quality_steps=quality_steps,
            )
            self._last_quality_analysis = quality_analysis
            if cancel_check and cancel_check():
                return None, "Cancelado", None
            return result, (
                f"Sin eje medido en el prompt: acabado {enhance_tier} | {note}"
            ), None
        if engine_for_model == "qwen_camera" and (
                not explicit_viewpoint_request or mask_image is not None
                or quality_style == "solo_mejora"
                or (quality_hybrid and quality_use_generative is True)
                or get_vram_gb() <= 0):
            # v5.1451: el respaldo es el motor por defecto de Auto (config),
            # no un motor fijo.
            _camera_fallback = _auto_route_engine or "longcat"
            print(
                f"[ImgEditor] Qwen Cámara no aplica a esta solicitud; usando {_camera_fallback}",
                flush=True,
            )
            engine = _camera_fallback

        # A camera move gets its dedicated pass. Independent edits follow only
        # on regions measured in that new view; never regenerate the full frame.
        if (explicit_viewpoint_request and prompt and _compound_depth == 0
                and mask_image is None and quality_style != "solo_mejora"
                and not (quality_hybrid and quality_use_generative is True)
                and engine in ("longcat", "imagine", "qwen_camera", "kontext", "qwen_edit")
                and get_vram_gb() > 0):
            camera_message = "Qwen Camera no terminó"
            try:
                from roop.img_editor.qwen_camera_comfy_client import (
                    QwenCameraComfyClient, camera_instruction, camera_pose, remaining_edit,
                )
                if auto_requested:
                    from roop.img_editor.edit_execution import permit_automatic_model
                    from roop.img_editor.qwen_camera_comfy_client import UNET
                    permit_automatic_model(UNET)
                self._release_local_gpu_before_comfy()
                pose = camera_pose(prompt_raw, prompt)
                extra_edit = remaining_edit(prompt_raw, prompt)
                extra_facts = (
                    self._prompt_authority_facts(extra_edit, extra_edit)
                    if extra_edit else {}
                )
                if (hint_camera_wins and extra_edit
                        and not self._facts_measure_axis(
                            extra_facts, extra_edit, extra_edit,
                        )):
                    # El usuario eligió «Cámara»: una frase genérica que no mide
                    # ningún eje no debe convertirse en un segundo pase local
                    # imposible de medir (terminaría conservando la foto).
                    print(
                        "[ImgEditor] Selector «camera»: resto del prompt sin eje "
                        "medido; solo se aplica la pasada de cámara",
                        flush=True,
                    )
                    extra_edit = ""
                    extra_facts = {}
                full_instruction_in_camera_pass = bool(
                    extra_edit and (
                        self._explicit_viewpoint_request(extra_edit, extra_edit)
                        or extra_facts.get("pose")
                        or extra_facts.get("scenario")
                    )
                )
                camera_prompt = (
                    f"{pose}. Apply the complete edit request: {prompt}"
                    if full_instruction_in_camera_pass
                    else f"{pose}. {camera_instruction(prompt_raw, prompt)}"
                )
                if not self._active_budget_left():
                    camera_result, camera_message = (
                        None, "Presupuesto de pasadas agotado",
                    )
                    print(
                        "[ImgEditor] Cámara omitida: presupuesto de "
                        "pasadas agotado",
                        flush=True,
                    )
                else:
                    camera_result, camera_message = self._generate_after_gpu_release(QwenCameraComfyClient(),
                        img, camera_prompt, seed=seed, progress_callback=progress_callback,
                        cancel_check=cancel_check,
                    )
                if camera_result is not None:
                    # v5.1517: la pasada de cámara también descuenta.
                    try:
                        pass_budget["used"] = int(pass_budget.get("used", 0)) + 1
                    except (TypeError, ValueError):
                        pass_budget["used"] = 1
                    output = camera_result.image.convert("RGB")
                    # v5.1529 — si la firma de encuadre dice que el
                    # viewpoint NO cambió («cambia el angulo» con el
                    # azimut genérico cayendo en el de la propia foto,
                    # edit_1796930475), un reintento con el azimut rotado
                    # un cuarto de giro, si queda presupuesto. Solo mide
                    # y reintenta; la verificación final sigue abajo.
                    try:
                        from roop.img_editor.measured_verification import (
                            framing_change as _framing_change_retry,
                        )
                        from roop.img_editor.qwen_camera_comfy_client import (
                            rotate_camera_pose,
                        )

                        _retry_report = _framing_change_retry(img, output)
                    except Exception:
                        _retry_report = {}
                    if (
                        _retry_report.get("medible")
                        and not _retry_report.get("changed")
                        and not (cancel_check and cancel_check())
                        and self._active_budget_left()
                    ):
                        _rotated_pose = rotate_camera_pose(pose, 2)
                        if _rotated_pose != pose:
                            print(
                                "[ImgEditor] Cámara: encuadre sin cambio "
                                f"medido (score={_retry_report.get('score')}); "
                                f"reintento con «{_rotated_pose}»",
                                flush=True,
                            )
                            _retry_prompt = (
                                _rotated_pose + camera_prompt[len(pose):]
                            )
                            _retry_seed = (
                                int(seed) + 1 if seed is not None else None
                            )
                            _retry_result, _retry_message = (
                                self._generate_after_gpu_release(QwenCameraComfyClient(),
                                    img, _retry_prompt, seed=_retry_seed,
                                    progress_callback=progress_callback,
                                    cancel_check=cancel_check,
                                )
                            )
                            if _retry_result is not None:
                                try:
                                    pass_budget["used"] = (
                                        int(pass_budget.get("used", 0)) + 1
                                    )
                                except (TypeError, ValueError):
                                    pass_budget["used"] = 1
                                output = _retry_result.image.convert("RGB")
                                pose = _rotated_pose
                                camera_message = _retry_message
                    from roop.img_editor.edit_execution import record_execution_scope
                    record_execution_scope("fotograma completo (cambio de cámara)")
                    route_note = f"Qwen Camera {camera_message} ({pose})"
                    if extra_edit and full_instruction_in_camera_pass:
                        route_note += " | instrucción mixta enviada en la pasada de cámara"
                    elif extra_edit:
                        if cancel_check and cancel_check():
                            return None, "Cancelado", None
                        local_mask = self._measure_camera_followup_mask(
                            output, extra_edit,
                        )
                        if local_mask is None:
                            if not hint_camera_wins:
                                return img, (
                                    "Edición combinada no aplicada: no se midió una "
                                    "región para los cambios restantes; foto original conservada"
                                ), None
                            # v5.1349: con la categoría «Cámara» el cambio de
                            # cámara ES la petición; un resto sin región medida
                            # no tira abajo el reencuadre ya generado.
                            route_note += (
                                " | resto sin región medida; se conserva el "
                                "cambio de cámara"
                            )
                        else:
                            follow_result, follow_message, _ = self.generate_intelligent(
                                output,
                                extra_edit,
                                negative_prompt=negative_prompt,
                                seed=seed,
                                use_rewriter=False,
                                use_semantic=False,
                                engine="longcat",
                                mask_image=local_mask,
                                mask_mode="global",
                                enhance_faces=False,
                                lora_name=lora_name,
                                lora_strength=lora_strength,
                                progress_callback=progress_callback,
                                cancel_check=cancel_check,
                            )
                            if follow_result is None:
                                if not hint_camera_wins:
                                    return img, (
                                        "Edición combinada no aplicada: falló el pase local; "
                                        f"foto original conservada ({follow_message})"
                                    ), None
                                route_note += (
                                    " | resto no aplicado; se conserva el cambio "
                                    "de cámara"
                                )
                            else:
                                output = follow_result.convert("RGB")
                                route_note += " + cambios restantes sobre regiones medidas"
                    # v5.1330: no aplicar acabado TOP post-edit en cambios de cámara.
                    # Qwen Cámara ya genera a ~1 MP con la LoRA de ángulos; el
                    # upscale + preservación facial + color/luz re-escribe píxeles
                    # y puede revertir el reencuadre. Si el usuario quiere calidad,
                    # puede pedirla en una pasada separada sin cambio de cámara.
                    if quality_hybrid:
                        route_note += " | calidad híbrida omitida en cambio de cámara"
                    elif output.size != img.size:
                        output = output.resize(img.size, Image.Resampling.LANCZOS)
                        route_note += " | tamaño original por interpolación"
                    # v5.1365 (P9): el cambio de cámara se verifica con la
                    # FIRMA DE ENCUADRE medida (posición, tamaño, roll y
                    # proporción frente de la cara). Antes se usaba
                    # `_camera_change_score`, que devolvía 0.00 cuando la
                    # malla 468 no encontraba cara en la salida: eso se leía
                    # como «no hubo cambio» en un cambio de cámara REAL
                    # (medido el 2026-11-15 con la salida de Qwen Camera).
                    # Ahora la ausencia de malla se informa como «no
                    # medible», que es lo que realmente pasó.
                    try:
                        from roop.img_editor.measured_verification import framing_change
                        cam_report = framing_change(img, output)
                        if not cam_report.get("medible"):
                            route_note += (
                                " | cambio de cámara NO medible "
                                f"({cam_report.get('reason')})"
                            )
                            print(
                                "[ImgEditor] Cambio de cámara no medible: "
                                f"{cam_report.get('reason')}",
                                flush=True,
                            )
                        elif cam_report.get("changed"):
                            route_note += (
                                " | cambio de encuadre medido "
                                f"(score={cam_report['score']:.2f}, "
                                f"desplazamiento={cam_report['center_shift']:.3f}, "
                                f"tamaño={cam_report['area_ratio']:.2f})"
                            )
                            print(
                                f"[ImgEditor] Cambio de encuadre medido: "
                                f"score={cam_report['score']:.2f} "
                                f"{cam_report['indicators']}",
                                flush=True,
                            )
                        else:
                            route_note += (
                                " | cambio de encuadre NO medido "
                                f"(score={cam_report['score']:.2f})"
                            )
                            print(
                                f"[ImgEditor] Cambio de encuadre no medido: "
                                f"score={cam_report['score']:.2f} "
                                f"{cam_report['indicators']}",
                                flush=True,
                            )
                    except Exception as cam_val_error:
                        print(f"[ImgEditor] Validación de cámara no disponible: {cam_val_error}", flush=True)
                    if cancel_check and cancel_check():
                        return None, "Cancelado", None
                    route_note += " | resultado visual no verificado"
                    print(f"[ImgEditor] {route_note}", flush=True)
                    return output, route_note, None
                print(f"[ImgEditor] Qwen Camera no disponible: {camera_message}", flush=True)
            except Exception as camera_error:
                camera_message = f"Qwen Camera falló: {camera_error}"
                print(f"[ImgEditor] {camera_message}", flush=True)
            if cancel_check and cancel_check():
                return None, "Cancelado", None
            print("[ImgEditor] POV no aplicado; LongCat no se encola", flush=True)
            return img, (
                f"POV no aplicado: {camera_message}. "
                "Se conserva el ángulo original."
            ), None

        # v5.1579 — compuesto corporal por cláusulas: cada cláusula con
        # firma medida propia (sujeto x objetivo x dirección) se ejecuta
        # SOLA por su ruta natural, encadenando la imagen, como hacía el
        # usuario a mano («una a una sí va», sesión 2026-12-15 13:41).
        # El pase único anterior metía la instrucción completa en el
        # recorte de UN sujeto: el prompt local solo nombraba el primer
        # objetivo (medido v5.1285: nombrar más repinta el objeto), la
        # cláusula de otra persona se pegaba por la silueta ajena
        # (1797339778) y las retiradas múltiples no quitaban nada
        # (1797340439/0840). Profundidad 0 + cláusula en su idioma
        # original: la pasada anidada ES la petición manual equivalente
        # (misma traducción, misma ruta descrita/global); la guarda
        # `_composed_clause` impide recomponer. Cada cláusula conserva
        # su tope de pasadas de la petición (mismo criterio que las
        # zonas divididas en v5.1562), vía el presupuesto compartido.
        if (_compound_depth == 0 and not _composed_clause
                and mask_image is None and prompt and prompt_raw
                and (engine == "qwen_edit" or auto_requested)
                and not explicit_viewpoint_request
                and not quality_only and quality_style != "solo_mejora"
                and not (quality_hybrid and quality_use_generative is True)):
            _clause_plans = self._described_clause_plans(prompt_raw, prompt)
            if _clause_plans:
                current = img
                completed = 0
                confirmed = 0
                clause_warnings = []
                last_mask = None
                if isinstance(pass_budget, dict):
                    pass_budget["max"] = int(
                        pass_budget.get("max", max_passes)) + (
                            (len(_clause_plans) - 1) * max_passes)
                print(
                    "[ImgEditor] Composición por cláusulas: "
                    f"{len(_clause_plans)} pasadas (una por cláusula medida): "
                    + ", ".join(
                        f"«{p['en']}» (sujeto={p['subject'] or '—'}, "
                        f"objetivo={p['target'] or '—'}, "
                        f"dir={p['direction'] or '—'})"
                        for p in _clause_plans),
                    flush=True,
                )
                for clause_index, _plan in enumerate(_clause_plans, 1):
                    if cancel_check and cancel_check():
                        return (
                            (current if completed else None),
                            "Cancelado", last_mask,
                        )
                    edited, clause_msg, clause_mask = self.generate_intelligent(
                        image=current, prompt=_plan["raw"],
                        negative_prompt=negative_prompt,
                        num_inference_steps=num_inference_steps,
                        guidance_scale=guidance_scale, seed=seed,
                        use_rewriter=use_rewriter, use_semantic=use_semantic,
                        ref_metadata=ref_metadata, engine=engine,
                        enhance_faces=False, lora_name=lora_name,
                        lora_strength=lora_strength, denoise=denoise,
                        progress_callback=progress_callback, auto_upscale=False,
                        quality_mode=False, enhance_tier=enhance_tier,
                        face_preserve=face_preserve, cancel_check=cancel_check,
                        scope_hint=scope_hint,
                        _compound_depth=0, _composed_clause=True,
                        _source_clause=_plan["raw"],
                    )
                    clause_compliance = self._last_instruction_compliance
                    if edited is None:
                        if str(clause_msg) == "Cancelado":
                            return (
                                (current if completed else None),
                                "Cancelado", last_mask,
                            )
                        clause_warnings.append(
                            f"cláusula {clause_index} ({_plan['raw']}) "
                            f"no aplicado: {clause_msg}")
                        print(
                            "[ImgEditor] Composición: cláusula "
                            f"{clause_index} sin resultado ({clause_msg}); "
                            "se sigue con las demás",
                            flush=True,
                        )
                        continue
                    if str(clause_msg).startswith("Omitida:"):
                        clause_warnings.append(
                            f"cláusula {clause_index} ({_plan['raw']}) "
                            f"no aplicado: {clause_msg}")
                        continue
                    # v5.1583 — una cláusula cuya pasada devuelve la
                    # foto intacta (sin región medida) no se cuenta
                    # como aplicada: sin píxeles cambiados no hubo
                    # edición, y el aviso lo dice en la nota final.
                    _changed_pixels = edited.size != current.size or bool(
                        np.any(
                            np.asarray(edited.convert("RGB"))
                            != np.asarray(current.convert("RGB"))))
                    if not _changed_pixels:
                        clause_warnings.append(
                            f"cláusula {clause_index} ({_plan['raw']}) "
                            "no aplicado: sin cambios medidos")
                        print(
                            "[ImgEditor] Composición: cláusula "
                            f"{clause_index} sin cambios medidos "
                            f"(«{_plan['raw']}»); no se cuenta como aplicada",
                            flush=True,
                        )
                        continue
                    current, last_mask = edited, clause_mask
                    completed += 1
                    try:
                        from roop.img_editor.selected_region_edit import (
                            _note_reports_residual_failure,
                        )
                        _residual = _note_reports_residual_failure(
                            str(clause_msg))
                    except Exception:
                        _residual = False
                    _clause_ok = not (_residual or (
                        isinstance(clause_compliance, dict)
                        and clause_compliance.get("compliant") is False))
                    if _clause_ok:
                        confirmed += 1
                    if not _clause_ok:
                        clause_warnings.append(
                            f"cl\u00e1usula {clause_index} ({_plan['raw']}) sin cumplimiento confirmado")
                    print(
                        "[ImgEditor] Composici\u00f3n: cl\u00e1usula "
                        f"{clause_index}/{len(_clause_plans)} "
                        + ("aplicada" if _clause_ok else "aplicada pero NO confirmada")
                        + f" (\u00ab{_plan['raw']}\u00bb)",
                        flush=True,
                    )
                if completed:
                    note = (
                        f"Composición por cláusulas "
                        f"({completed}/{len(_clause_plans)}): una pasada "
                        "por cláusula sobre su sujeto/objetivo medido"
                    )
                    if clause_warnings:
                        note += " | " + " | ".join(clause_warnings)
                    try:
                        from roop.img_editor.instruction_verifier import (
                            get_instruction_verifier,
                        )
                        verification = get_instruction_verifier().verify(
                            current, prompt)
                        self._last_instruction_compliance = verification
                        if verification.get("compliant") is False:
                            note += " | Verificación del conjunto: no confirmada"
                    except Exception as verify_error:
                        print(
                            "[ImgEditor] Verificación del conjunto "
                            f"omitida: {verify_error}",
                            flush=True,
                        )
                    if clause_warnings:
                        # v5.1583 — una cláusula no aplicada no puede
                        # quedar como cumplimiento confirmado aunque
                        # el verificador del conjunto diga que sí.
                        self._last_instruction_compliance = {
                            "compliant": False,
                            "source": "compound_clauses",
                            "confirmed_clauses": confirmed,
                            "applied_clauses": completed,
                            "detail": "; ".join(clause_warnings),
                        }
                    return current, note, last_mask
                print(
                    "[ImgEditor] Composición sin ninguna cláusula "
                    "ejecutada: se continúa con la instrucción completa "
                    "por la ruta normal",
                    flush=True,
                )

        # v5.1244 — un cambio corporal sin postura ni cámara nombra a alguien.
        # El router global reinterpretaba el marco entero (log 00:48:
        # mask=global, identidad 0/2, edit_1792709573.png). Una sola pasada
        # escribe el prompt en la persona medida y deja el resto de la foto.
        _simple_structural_remove = bool(
            prompt
            and not self._split_compound_instruction(prompt)
            and self._prompt_authority_facts(prompt_raw, prompt).get("structural_remove")
        )
        from roop.img_editor import partial_removal as _partial_policy

        _partial_target = (
            self._extract_removal_target(prompt)
            or self._requested_removal_target(prompt_raw, prompt)
        )
        _force_partial = bool(_partial_target) and self._partial_removal_requested(
            prompt_raw, prompt, None, _partial_target,
        )
        if (prompt and mask_image is None and _compound_depth == 0
                and not quality_only and quality_style != "solo_mejora"
                and not (quality_hybrid and quality_use_generative is True)
                and (engine in ("kontext", "qwen_edit") or auto_requested)
                and not explicit_viewpoint_request
                and not _simple_structural_remove):
            from roop.img_editor.selected_region_edit import edit_described_subject
            described = edit_described_subject(
                self, img, prompt_raw, prompt, detected_faces,
                engine=engine,
                negative_prompt=negative_prompt, seed=seed,
                automatic=auto_requested,
                progress_callback=progress_callback, quality_mode=quality_mode,
                auto_upscale=auto_upscale, enhance_tier=enhance_tier,
                quality_preserve_faces=quality_preserve_faces,
                quality_steps=quality_steps, cancel_check=cancel_check,
                pass_budget=pass_budget,
                force_partial=_force_partial,
                partial_target=_partial_target,
            )
            if described is not None:
                out_img, out_note, out_mask = described
                # v5.1357 (P3): la ruta descrita ya gastó sus pasadas.
                passes_used = int(pass_budget.get("used", passes_used))
                if engine == "qwen_edit":
                    # A measured local request must not fall through to a full-frame retry.
                    if out_img is None:
                        return described
                    from roop.img_editor.selected_region_edit import (
                        _note_reports_residual_failure,
                    )
                    residual = _note_reports_residual_failure(out_note)
                    nearby = (getattr(self, "_last_instruction_compliance", {}) or {}).get("nearby_target_residual")
                    left = self._measured_removal_left(img, out_img, prompt_raw, prompt, out_mask)
                    verdict = getattr(self, "_last_removal_verdict", "unmeasured")
                    if residual and not left and not nearby and verdict in ("clean", "skin_accepted"):
                        # v5.1644 - la verificación final ya contestó que el
                        # objetivo se eliminó (sin residuo medido o con piel
                        # resultado de la edición). El aviso local de residual
                        # queda superado: no marca la cláusula como no
                        # confirmada ni fuerza un reintento completo que puede
                        # perder las demás cláusulas.
                        residual = False
                        out_note = _supersede_residual_note(out_note, verdict)
                    if residual or left or nearby:
                        self._last_instruction_compliance = {
                            "compliant": False, "source": "described_subject",
                            "detail": "resultado local conservado; cumplimiento visual no confirmado",
                        }
                        out_note += " | Aviso: cumplimiento no confirmado; se conserva el exterior sin reintento global"
                    return out_img, out_note, out_mask
                # v5.1311 — residual del objetivo medido: el pase cambió
                # píxeles pero no retiró lo pedido (zapatos/medias/objeto).
                # No aceptar como «Validación visual OK»; probar ruta fuerte.
                from roop.img_editor.selected_region_edit import (
                    _note_reports_residual_failure,
                )
                # v5.1548 — sin presupuesto para la ruta directa, el
                # candidato descrito se entrega con aviso (medido
                # 2026-12-11 21:05: 3 pasadas con residual creciente,
                # directa omitida por presupuesto y la UI repitiendo el
                # ciclo entero hasta no entregar nada).
                _budget_spent = passes_used >= max_passes
                if _note_reports_residual_failure(out_note):
                    # v5.1334 — el resultado mide residual del objetivo: NO se
                    # entrega como hecho (log 2026-11-11: «sin camiseta, sin
                    # pantalón» salió con el 90 % de la ropa y se guardó).
                    # El pase de zona cambió píxeles pero no obedeció; caer a
                    # la ruta directa de LongCat, que envía la instrucción
                    # completa a una pasada fuerte de la foto.
                    print(
                        "[ImgEditor] Objetivo residual tras ruta descrita: "
                        "se reintenta con la ruta directa",
                        flush=True,
                    )
                    if _budget_spent:
                        self._last_instruction_compliance = {
                            "compliant": False,
                            "source": "measured_removal",
                            "detail": (
                                "el objetivo pedido sigue medido tras la "
                                "ruta descrita; sin presupuesto para la "
                                "ruta directa"
                            ),
                        }
                        return (
                            out_img,
                            f"{out_note} | cumplimiento visual no "
                            "verificado (sin presupuesto para la ruta directa)",
                            out_mask,
                        )
                    described = None
                else:
                    # v5.1547 — aceptación de la ruta descrita: algunas
                    # pasadas internas no dejan marcador de residual (la
                    # pasada Kontext sin verificación de objetivo y la
                    # reconciliación por piel de la pasada con visión).
                    # La misma pregunta medida se contesta aquí antes de
                    # decir «Validación visual OK»; si el objetivo sigue,
                    # cae a la ruta directa como cualquier residual.
                    _acc_left = self._measured_removal_left(
                        img, out_img, prompt_raw, prompt, out_mask,
                    )
                    if _acc_left:
                        print(
                            "[ImgEditor] Objetivo residual tras ruta "
                            "descrita (aceptación): se reintenta con la "
                            "ruta directa",
                            flush=True,
                        )
                        _local_evidence = self._last_instruction_compliance or {}
                        _confirmed_local = (
                            _local_evidence.get("source") == "described_subject"
                            and _local_evidence.get("local_target_confirmed") is True
                        )
                        if _confirmed_local and not _budget_spent:
                            self._last_instruction_compliance = {
                                "compliant": False, "source": "measured_removal",
                                "detail": "la medida global contradice la zona local; candidato conservado sin repetir",
                            }
                            return (
                                out_img,
                                f"{out_note} | Aviso: el objetivo «{_acc_left}» sigue medido "
                                "globalmente; cumplimiento visual no verificado; se conserva "
                                "el candidato local sin otra pasada",
                                out_mask,
                            )
                        if _budget_spent:
                            self._last_instruction_compliance = {
                                "compliant": False,
                                "source": "measured_removal",
                                "detail": (
                                    f"el objetivo «{_acc_left}» sigue "
                                    "medido tras la ruta descrita; sin "
                                    "presupuesto para la ruta directa"
                                ),
                            }
                            return (
                                out_img,
                                f"{out_note} | Aviso: el objetivo "
                                f"«{_acc_left}» sigue medido en la foto "
                                "(cumplimiento visual no verificado; sin "
                                "presupuesto para la ruta directa)",
                                out_mask,
                            )
                        described = None
                        ok = False
                        reason = f"el objetivo «{_acc_left}» sigue medido en la foto"
                    else:
                        ok, reason = self._validate_visual_edit(img, out_img, prompt)
                    if not ok:
                        print(f"[ImgEditor] Validación visual falló en ruta descrita: {reason}", flush=True)
                        # Si no hay cambio real, dejar que continúe a la ruta
                        # directa de LongCat que puede tener más fuerza.
                        if "sin cambio real" in reason:
                            described = None
                        else:
                            # Hay cambio pero fantasma: reintentar una vez con
                            # mayor fuerza antes de rendirse.
                            print(f"[ImgEditor] Reintentando con mayor fuerza para '{prompt}'", flush=True)
                            # Continuar a la ruta directa abajo (described = None)
                            described = None
                    else:
                        print(f"[ImgEditor] Validación visual OK: {reason or 'cambio real, sin fantasma'}", flush=True)
                        return described

        # Auto retains the focal appearance path validated before the general
        # Turbo route. Explicit engines, masks and mixed edits keep their route.
        if (auto_requested and engine == "longcat" and mask_image is None
                and _compound_depth == 0 and not quality_only
                and quality_style != "solo_mejora"
                and not (quality_hybrid and quality_use_generative is True)
                and not explicit_viewpoint_request):
            try:
                appearance_engine = self._automatic_appearance_engine(
                    prompt_raw, prompt, engine,
                )
            except ValueError as config_error:
                return None, f"Error de configuración: {config_error}", None
            if appearance_engine == "kontext":
                from roop.img_editor.edit_execution import permit_automatic_model
                permit_automatic_model(get_kontext_model_config()["model_file"])
                engine = appearance_engine
                print(
                    "[ImgEditor] Auto: apariencia medida por la ruta focal "
                    "Kontext; la foto exterior queda protegida",
                    flush=True,
                )

        # For ordinary LongCat edits on this GPU, send the full instruction
        # and image to one strong visual pass. The small text planner
        # can otherwise invent regions or interpret subject descriptions as
        # commands. A Quality edit with a prompt uses the same Turbo edit and
        # then the classical quality finish, avoiding a second LongCat pass.
        if (prompt and mask_image is None and not quality_only
                and quality_style != "solo_mejora"
                and not (quality_hybrid and quality_use_generative is True)
                and engine in ("longcat", "imagine")
                and 0 < get_vram_gb() <= 10):
            # A compound prompt is ONE generation: the full instruction goes
            # to Turbo once, and only the zones each clause measured are
            # pasted back. Per-clause passes were slow (~1 min each), left
            # grey ghosts between overlapping passes, and dropped the clause
            # that ran last. The prompt is still split, to measure each
            # clause's zone on this photo; never to generate once per clause.
            # v5.1211: la ruta compuesta medida TAMBIÉN en modo calidad. Antes
            # `not quality_hybrid` la desactivaba: la cláusula de región que el
            # paso de sujeto descartaba ("'the walls' cubre 39.4% pero no
            # coincide con una cara; se descarta") desaparecía de la
            # instrucción y el color de pared nunca se pedía en modo calidad
            # (edit_1792086034: paredes intactas con el mismo prompt que en
            # edit_1792086138 sí las pintó). El acabado TOP se aplica después
            # del pegado, igual que en la ruta única (run_quality_enhance_after_edit).
            if (_compound_depth == 0
                    and self._split_compound_instruction(prompt)):
                clauses = self._split_compound_instruction(prompt)
                sources = self._split_compound_instruction(prompt_raw)
                if len(sources) != len(clauses):
                    sources = [""] * len(clauses)
                zones = []
                unmeasured = []
                unmeasured_local = []
                unmeasured_non_global = []
                # v5.1515: cláusulas con zona medida (para prompt parcial).
                measured_clauses = []
                partial_missing = []
                # The full-prompt score dilutes one clause ("bald and naked"
                # reads as weak body). The wrapper flags come from the
                # strongest clause, the same way the single-clause path
                # composes its own instruction.
                compound_pose = False
                compound_body = False
                compound_local = False
                compound_addition = False
                # v5.1215: «que esté en una playa» no admite ancla: la escena
                # se regenera aunque las caras cambien (prioridad del usuario:
                # que quede bien). Misma concesión que la postura.
                compound_scenario = False
                compound_direction = "change"
                compound_intensity = 0.0
                compound_face_guard = True
                for clause, source in zip(clauses, sources):
                    if cancel_check and cancel_check():
                        return None, "Cancelado", None
                    clause_facts = self._prompt_authority_facts(
                        source or clause, clause,
                    )
                    compound_addition = compound_addition or bool(
                        clause_facts.get("structural_add")
                    )
                    compound_face_guard = (
                        compound_face_guard and self._preserves_face_layout(clause_facts)
                    )
                    if clause_facts.get("pose"):
                        compound_pose = True
                    if clause_facts.get("scenario"):
                        compound_scenario = True
                    if clause_facts.get("body") and (
                            float(clause_facts.get("body_intensity", 0.0))
                            > compound_intensity):
                        compound_body = True
                        compound_direction = str(clause_facts.get("body_direction", "change"))
                        compound_intensity = float(clause_facts.get("body_intensity", 0.0))
                    if (clause_facts.get("local_appearance")
                            or clause_facts.get("local_region")
                            or clause_facts.get("region_ambiguous")
                            or clause_facts.get("structural_add")):
                        compound_local = True
                    local_clause = bool(
                        clause_facts.get("local_appearance")
                        or clause_facts.get("local_region")
                        or clause_facts.get("region_ambiguous")
                        or clause_facts.get("structural_add")
                    )
                    zone = self._compound_clause_zone(
                        img, clause, source, clause_facts, source_faces,
                        detected_faces=detected_faces,
                    )
                    if zone is not None:
                        zones.append(zone)
                        measured_clauses.append(clause)
                    else:
                        unmeasured.append(clause)
                        if local_clause:
                            unmeasured_local.append(clause)
                        if not (clause_facts.get("pose") or clause_facts.get("scenario")):
                            unmeasured_non_global.append(clause)
                # An addition's support cannot stand in for an unmeasured
                # companion clause, even when its concepts were inconclusive.
                # An inconclusive concept score is not permission to replace
                # the photo. The existing planner may locate the complete
                # instruction when none of its clauses had a measured target.
                if (not zones and unmeasured_non_global
                        and not any((compound_pose, compound_scenario,
                                     compound_body, compound_local, compound_addition))):
                    proposed = self._proposed_region_passes(
                        img, prompt, self._get_clipseg_masker(), source_faces,
                        allow_multiple=True,
                    )
                    if proposed:
                        zones = [item["mask"] for item in proposed]
                        unmeasured = []
                        unmeasured_local = []
                        unmeasured_non_global = []
                        compound_local = True
                missing_clauses = list(dict.fromkeys(
                    unmeasured_local + (
                        unmeasured_non_global
                        if not (compound_pose or compound_scenario) else []
                    )
                ))
                if missing_clauses:
                    missing = ", ".join(missing_clauses)
                    if zones and not (compound_pose or compound_scenario):
                        # v5.1515: compuesto parcial. Antes una cláusula
                        # sin zona abortaba TODO el compuesto aunque el
                        # resto midiera (log 2026-12-10: «descalza, sin
                        # medias, sin blusa, sujetador dorado y mini» no
                        # hacía nada). Se aplican las zonas medidas —el
                        # pegado sigue limitado a ellas— y lo no medido se
                        # avisa en log y en la nota de resultado. Con
                        # pose/escenario el aborto se mantiene: son
                        # semántica global, no parches locales.
                        partial_missing = list(missing_clauses)
                        print(
                            "[ImgEditor] Compuesto parcial: se aplican "
                            f"{len(zones)} zona(s) medida(s); sin zona "
                            f"(no aplicado): {missing}",
                            flush=True,
                        )
                    else:
                        print(
                            "[ImgEditor] Zona local no medida; se conserva la foto "
                            f"en vez de regenerar globalmente: {missing}",
                            flush=True,
                        )
                        return (
                            img,
                            f"Zona solicitada no medida: {missing}; foto conservada | "
                            "cumplimiento visual no verificado",
                            None,
                        )
                print(
                    "[ImgEditor] Compuesto: un solo pase Turbo con los "
                    f"{len(clauses)} cambios; zonas medidas={len(zones)}"
                    + (f", sin zona={len(unmeasured)}" if unmeasured else ""),
                    flush=True,
                )
                self._release_local_gpu_before_comfy()
                from roop.img_editor.flux_edit_comfy_client import get_flux_edit_comfy_client
                fast_client = get_flux_edit_comfy_client()
                loaded, load_msg = fast_client.load(get_longcat_model_config()["model_file"])
                fast_result = None
                fast_msg = load_msg
                # The union of the measured zones is both the sampler hole
                # and the paste. Measured before generating, it drives the
                # local window the same way the single-instruction path
                # does. A full-photo pass without an anchor regenerated the
                # scene from noise and painted a white blob
                # (edit_1791840439; edit_1791843357).
                union = None
                if zones:
                    union = zones[0]
                    for extra in zones[1:]:
                        left = np.asarray(union.convert("L"), dtype=np.uint8)
                        right = np.asarray(extra.convert("L"), dtype=np.uint8)
                        if left.shape != right.shape:
                            right = cv2.resize(
                                right, (left.shape[1], left.shape[0]),
                                interpolation=cv2.INTER_LINEAR,
                            )
                        union = Image.fromarray(np.maximum(left, right), "L")
                generation_image = img
                generation_mask = None
                local_box = None
                # v5.1215: con cláusula de escenario no hay ventana local ni
                # ancla: la escena completa se regenera (misma concesión que
                # la postura). El usuario acepta que las caras cambien.
                compound_unanchored = bool(compound_pose or compound_scenario)
                if union is not None and not compound_unanchored:
                    generation_image, generation_mask, local_box = (
                        self._appearance_work_region(img, union)
                    )
                    if local_box is None:
                        local_box = (0, 0, img.size[0], img.size[1])
                if loaded:
                    # Same client flags as the single-instruction path: the
                    # measured zone is the sampler hole and the paste, and
                    # the photo stays anchored so the room survives. A pose
                    # or a scenario still redraws the frame.
                    compound_authority = bool(
                        compound_pose or compound_body or compound_local
                        or compound_scenario
                    )
                    compound_preserve = bool(
                        not compound_unanchored
                        and (compound_body or compound_local)
                    )
                    # The full sentence dilutes a clause's exposure score
                    # ("bald and naked" reads as weak body, 0.23 < 0.50,
                    # and the nude suffix was dropped). The change list
                    # keeps every clause, but each one is scored alone,
                    # the same as the single-clause path.
                    # v5.1515: en parcial, el prompt solo pide lo medido;
                    # pedir también lo sin zona haría que el motor lo
                    # borrara dentro de un recorte que luego no se pega.
                    # Delta F1 (revisor): NO redividir las cláusulas ya
                    # medidas — _compound_change_list exige 2-6 cláusulas
                    # y con 1 sola devuelve '' (prompt vacío en silencio).
                    if partial_missing:
                        _prompt_source = ", ".join(
                            part.strip(" .,!?;") for part in measured_clauses
                            if part and part.strip(" .,!?;")
                        )
                        _change_list = _prompt_source
                    else:
                        _prompt_source = prompt
                        _change_list = self._compound_change_list(prompt)
                    fast_prompt = self._compose_generation_prompt(
                        _change_list,
                        engine="longcat", magnitude=0.85,
                        pose_change=compound_unanchored,
                        body_transform=compound_body,
                        body_direction=compound_direction,
                        body_intensity=compound_intensity,
                    )
                    if negative_prompt:
                        fast_prompt += f" Avoid: {negative_prompt}."
                    if int(pass_budget.get("used", 0)) >= max_passes:
                        # v5.1517 (delta F2 revisor): el pase compuesto
                        # tampoco genera sin presupuesto.
                        print(
                            "[ImgEditor] Pase compuesto omitido: "
                            "presupuesto de pasadas agotado",
                            flush=True,
                        )
                        return img, (
                            f"Presupuesto de pasadas agotado ({max_passes}); "
                            "foto conservada | cumplimiento visual no verificado"
                        ), None
                    print(
                        "[ImgEditor] Un pase, 12 pasos, fuerza 1.00, "
                        f"{len(clauses)} cambios juntos"
                        + (
                            "; escenario nuevo, la escena completa sale del modelo"
                            if compound_scenario else ""
                        ),
                        flush=True,
                    )
                    fast_result, fast_msg = self._generate_after_gpu_release(fast_client,
                        image=generation_image, prompt=fast_prompt,
                        negative_prompt=negative_prompt,
                        guidance_scale=1.0, seed=seed,
                        prompt_authority=compound_authority,
                        preserve_frame=compound_preserve,
                        mask_image=generation_mask,
                        keep_source_pixels=generation_mask is not None,
                        lora_name=lora_name, lora_strength=lora_strength,
                        progress_callback=progress_callback,
                        cancel_check=cancel_check,
                        num_inference_steps=12, denoise=1.0,
                        no_kontext=compound_unanchored,
                    )
                if fast_result is not None:
                    # v5.1517: el pase compuesto también descuenta.
                    try:
                        pass_budget["used"] = int(pass_budget.get("used", 0)) + 1
                    except (TypeError, ValueError):
                        pass_budget["used"] = 1
                    generated = fast_result.image.convert("RGB")
                    if union is not None and not compound_unanchored:
                        dropped_face = self._degenerate_faces_mask(
                            img, generated, source_faces,
                        )
                        if dropped_face is not None:
                            union = Image.fromarray(
                                np.minimum(
                                    np.asarray(union),
                                    255 - np.asarray(dropped_face),
                                ).astype(np.uint8),
                                "L",
                            )
                        output = self._integrate_local_generation(
                            img, generated, union, local_box,
                            keep_measured_mask=True,
                        )
                        # v5.1218: el compuesto también pega a escala ×N
                        # sobre foto grande (log 01:19: 6390x4263 → lienzo
                        # 1248x832, paste x5.12 → la zona medida y su entorno
                        # quedaban suaves, «pintados»). El refino focal
                        # regenera la zona ya pegada en su zoom nativo.
                        if local_box is not None:
                            refined = self._second_focused_pass(
                                fast_client, output, img, union, local_box,
                                generated.size, fast_prompt, negative_prompt,
                                seed, compound_authority, compound_preserve,
                                None, lora_name, lora_strength,
                                {"num_inference_steps": 12, "denoise": 1.0},
                                progress_callback, cancel_check,
                            )
                            if refined is not None:
                                output = refined
                                fast_msg = (
                                    f"{fast_msg}; refino focal de la zona medida"
                                )
                        note = (
                            f"un solo pase Turbo ({len(clauses)} cambios); "
                            f"{len(zones)} zonas medidas pegadas, "
                            "el resto de la foto se conserva"
                        )
                    elif compound_unanchored:
                        output = generated
                        if compound_scenario:
                            note = (
                                f"un solo pase Turbo ({len(clauses)} cambios); "
                                "escenario nuevo, la escena completa sale del modelo"
                            )
                        else:
                            note = (
                                f"un solo pase Turbo ({len(clauses)} cambios); "
                                "postura nueva, la geometría sale del modelo"
                            )
                    else:
                        output = generated
                        note = (
                            f"un solo pase Turbo ({len(clauses)} cambios); "
                            "sin zona medida, la foto entera sale del modelo"
                        )
                    if partial_missing:
                        note += (
                            "; no aplicado por falta de zona: "
                            + ", ".join(partial_missing)
                        )
                        self._last_instruction_compliance = {
                            "compliant": False,
                            "source": "unmeasured_clauses",
                            "detail": "No aplicado: " + ", ".join(partial_missing),
                        }
                    if output.size != img.size:
                        output = output.resize(img.size, Image.Resampling.LANCZOS)
                    passes_used = int(pass_budget.get("used", passes_used))
                    if (compound_face_guard and union is not None
                            and (not unmeasured or partial_missing)
                            and not compound_unanchored
                            and passes_used < max_passes
                            and (detected_faces or source_faces)):
                        reference_faces = detected_faces or source_faces
                        added_face = self._added_face_mask(img, output, reference_faces)
                        if added_face is not None:
                            if cancel_check and cancel_check():
                                return None, "Cancelado", None
                            print("[ImgEditor] Cara añadida por el modelo; segundo intento compuesto con las mismas personas", flush=True)
                            retry_prompt = self._same_people_retry_prompt(_change_list)
                            if negative_prompt:
                                retry_prompt += f" Avoid: {negative_prompt}."
                            retry_prompt += self._bald_recipe_tail(_prompt_source)
                            try:
                                retry, retry_msg = self._generate_after_gpu_release(fast_client,
                                    image=generation_image, prompt=retry_prompt,
                                    negative_prompt=negative_prompt,
                                    guidance_scale=1.0, seed=seed,
                                    prompt_authority=compound_authority,
                                    preserve_frame=compound_preserve,
                                    mask_image=generation_mask,
                                    keep_source_pixels=generation_mask is not None,
                                    lora_name=lora_name, lora_strength=lora_strength,
                                    progress_callback=progress_callback,
                                    cancel_check=cancel_check,
                                    num_inference_steps=12, denoise=1.0,
                                    no_kontext=compound_unanchored,
                                )
                            except Exception as retry_error:
                                retry, retry_msg = None, str(retry_error)
                            if cancel_check and cancel_check():
                                return None, "Cancelado", None
                            if retry is not None:
                                # v5.1517: el reintento por cara añadida
                                # también descuenta del presupuesto.
                                try:
                                    pass_budget["used"] = (
                                        int(pass_budget.get("used", 0)) + 1
                                    )
                                except (TypeError, ValueError):
                                    pass_budget["used"] = 1
                                output = self._integrate_local_generation(
                                    img, retry.image.convert("RGB"), union,
                                    local_box or (0, 0, img.width, img.height),
                                    keep_measured_mask=True,
                                )
                                added_face = self._added_face_mask(img, output, reference_faces)
                            fast_msg = f"{fast_msg}; segundo intento: {retry_msg}"
                            if added_face is not None:
                                output = Image.composite(img, output, added_face)
                                fast_msg += "; cara añadida restaurada de la foto original"
                                print("[ImgEditor] Cara añadida persistente; esa región se restaura de la foto original", flush=True)
                    if unmeasured and not partial_missing:
                        note += " | sin zona medida: " + ", ".join(unmeasured)
                    if quality_hybrid:
                        from roop.img_editor.top_tier_finish import run_quality_enhance_after_edit
                        output, finish_note, quality_analysis = run_quality_enhance_after_edit(
                            output, img, enhance_tier=enhance_tier,
                            use_generative=False,
                            preserve_faces=bool(quality_preserve_faces),
                            progress_callback=progress_callback,
                            cancel_check=cancel_check,
                            quality_steps=quality_steps,
                        )
                        self._last_quality_analysis = quality_analysis
                        if cancel_check and cancel_check():
                            return None, "Cancelado", None
                        note += f" | Turbo + {finish_note}"
                        print(
                            "[ImgEditor] Calidad con prompt: Turbo (compuesto) "
                            "+ acabado clásico",
                            flush=True,
                        )
                    note += " | cumplimiento visual no verificado"
                    # v5.1546 — la entrega compuesta tampoco declaraba el
                    # objetivo medido: si una cláusula de quitar sigue
                    # medida, la nota lo dice y no se añade «aprobada».
                    _compound_left = self._measured_removal_left(
                        img, output, score_raw, prompt, locals().get("union"),
                    )
                    if _compound_left:
                        self._last_instruction_compliance = {
                            "compliant": False,
                            "source": "measured_removal",
                            "detail": (
                                f"el objetivo «{_compound_left}» sigue "
                                "medido en la foto"
                            ),
                        }
                        note += (
                            f" | Aviso: el objetivo «{_compound_left}» "
                            "sigue medido en la foto "
                            "(cumplimiento visual no verificado)"
                        )
                    ok, reason = self._validate_visual_edit(img, output, _prompt_source)
                    if not ok:
                        print(f"[ImgEditor] Validación visual falló en LongCat compuesto: {reason}", flush=True)
                        if "sin cambio real" in reason:
                            # No hay cambio: continuar a la ruta directa abajo
                            pass
                        else:
                            # Fantasma: marcar en la nota pero continuar
                            note += f" | ADVERTENCIA: {reason}"
                    else:
                        print("[ImgEditor] Cambio de píxeles medido en LongCat compuesto", flush=True)
                        if not _compound_left and not partial_missing:
                            note += " | cambio de píxeles medido"
                    print(f"[ImgEditor] {note}", flush=True)
                    return output, f"{fast_msg}; {note}", None
                if cancel_check and cancel_check():
                    return None, "Cancelado", None
                print(
                    f"[ImgEditor] Pase único de {len(clauses)} cambios no generó "
                    f"({fast_msg}); se intenta la instrucción completa",
                    flush=True,
                )
            try:
                from roop.img_editor.flux_edit_comfy_client import get_flux_edit_comfy_client
                authority_facts = self._prompt_authority_facts(score_raw, prompt)
                _partial_garment_target = (
                    self._extract_removal_target(prompt)
                    or self._requested_removal_target(score_raw, prompt)
                )
                if self._partial_removal_requested(
                        score_raw, prompt, None, _partial_garment_target):
                    authority_facts = dict(authority_facts)
                    authority_facts["structural_remove"] = True
                    authority_facts["body"] = True
                    authority_facts["body_direction"] = "uncover"
                    authority_facts["body_intensity"] = max(
                        float(authority_facts.get("body_intensity", 0.0) or 0.0), 0.9)
                    authority_facts["local_appearance"] = False
                    authority_facts["pose"] = False
                    authority_facts["scenario"] = False
                    print(
                        f"[ImgEditor] Política parcial activa: objetivo "
                        f"«{_partial_garment_target}» → ruta de retirada medida",
                        flush=True,
                    )
                appearance_edit = bool(authority_facts.get("local_appearance"))
                ambiguous_region = bool(authority_facts.get("region_ambiguous"))
                region_edit = bool(
                    authority_facts.get("local_region") or ambiguous_region
                )
                recolor_edit = region_edit and bool(authority_facts.get("surface_recolor"))
                # v5.1215: «que esté en una playa» pide escena nueva; el
                # usuario acepta que la cara original cambie si así queda
                # bien. Como la postura, manda la regeneración completa: ni
                # ancla ni ventana local.
                scenario_edit = bool(
                    authority_facts.get("scenario")
                    and not authority_facts["pose"]
                    and not authority_facts["body"]
                )
                prompt_authority = bool(
                    authority_facts["authority"] or appearance_edit or region_edit
                    or scenario_edit
                )
                # A change that does not ask for a new pose keeps every pixel
                # outside the measured region. A camera move is handled before
                # this path and still sees the whole photo.
                preserve_frame = bool(
                    (authority_facts["body"] and not authority_facts["pose"])
                    or appearance_edit
                    or region_edit
                )
                if scenario_edit:
                    preserve_frame = False
                subject_mask = None
                removal_protected_mask = None
                paste_limit = None
                subject_passes = []
                edit_text = prompt
                unclassified_scope = not any(authority_facts.get(key) for key in (
                    "pose", "scenario", "body", "local_appearance", "local_region",
                    "region_ambiguous", "structural_add", "structural_remove",
                ))
                if unclassified_scope:
                    # The same measured fallback applies to one unfamiliar
                    # instruction; an inconclusive score never implies global.
                    subject_passes = self._proposed_region_passes(
                        img, prompt, self._get_clipseg_masker(), source_faces,
                        allow_multiple=True,
                    )
                    # Grounded proposals define the write support too; delta
                    # growth must not enlarge a region the planner measured.
                    subject_passes = [
                        {**item, "measured_request": True}
                        for item in subject_passes
                    ]
                    region_edit = True
                    preserve_frame = True
                    prompt_authority = True
                elif ambiguous_region:
                    # Shared concept terms can leave region/body tied. Ground
                    # the original instruction before allowing any repaint;
                    # the translation must not turn its object into another.
                    edit_text = (score_raw or prompt).strip()
                    # v5.1209: medir PRIMERO, igual que la ruta compuesta
                    # (_compound_clause_zone). El planner local en español
                    # propone 'cuadros' y CLIPSeg no lee español (0,00 %); la
                    # query EN de la misma frase medía 11,4 % y no se
                    # preguntaba, así que "quita los cuadros" abortaba sin
                    # generar (foto intacta, edición del 15/10 a las 16:51).
                    subject_passes = self._measured_region_passes(
                        img, score_raw, prompt,
                        surface_recolor=False,
                        faces=source_faces,
                        structural_remove=bool(authority_facts.get("structural_remove")),
                    )
                    if not subject_passes:
                        subject_passes = self._proposed_region_passes(
                            img, edit_text, self._get_clipseg_masker(), source_faces,
                        )
                        if subject_passes:
                            translated_instruction = self._ambiguous_region_translation(edit_text)
                            if not translated_instruction:
                                return img, "Traducción local no disponible; foto conservada | cumplimiento visual no verificado", None
                            subject_passes = [
                                {**item, "text": translated_instruction} for item in subject_passes
                            ]
                elif region_edit:
                    subject_passes = self._measured_region_passes(
                        img, score_raw, prompt,
                        surface_recolor=recolor_edit,
                        faces=source_faces,
                        structural_remove=bool(authority_facts.get("structural_remove")),
                    )
                elif authority_facts.get("structural_remove"):
                    # v5.1357: una ELIMINACIÓN pide una zona medida: el objeto
                    # que se quita, medido en la foto («black helmet», 11,9 %).
                    # Sin esta rama el pedido caía en la ruta global: el modelo
                    # redibujaba la foto entera, el casco salía por recorte de
                    # cuadro y además inventaba un parche nuevo en el pecho
                    # (matriz P1, categoría «remove»: FAIL visual).
                    region_edit = True
                    preserve_frame = True
                    prompt_authority = True
                    subject_passes = self._measured_region_passes(
                        img, score_raw, prompt,
                        surface_recolor=False,
                        faces=source_faces,
                        structural_remove=True,
                    )
                elif preserve_frame:
                    subject_passes = self._measured_subject_passes(
                        img, score_raw, prompt, source_faces,
                        detected_faces=detected_faces,
                        refine_existing_surface=bool(
                            appearance_edit
                            and not authority_facts.get("structural_add")
                            and not authority_facts.get("structural_remove")
                            and not authority_facts.get("pose")
                            and not authority_facts.get("body")
                        ),
                    )
                    tried_head = False
                    if appearance_edit and not subject_passes:
                        recovered = self._appearance_head_pass(
                            img, score_raw, prompt, source_faces,
                        )
                        tried_head = True
                        if recovered is not None:
                            subject_passes = [recovered]
                    if appearance_edit and subject_passes:
                        subject_passes = self._narrow_appearance_passes(
                            img, subject_passes, score_raw, prompt_raw, prompt, source_faces,
                        )
                        # An appearance predicate the segmenter cannot draw
                        # ("bald", "beard") falls back to the whole person, and
                        # the full-photo pass regenerates everything with no
                        # spatial anchor (glossy scalp, edit_1791760178). The
                        # head of the measured person is where those changes
                        # live; the local pass keeps the photo anchored.
                        if (len(subject_passes) == 1
                                and subject_passes[0].get("deliver_region")
                                and subject_passes[0].get("person") is not None):
                            head_zone = self._head_zone_for_subject(
                                img, subject_passes[0]["person"], source_faces,
                                raw_prompt=score_raw, translated_prompt=prompt,
                            )
                            if head_zone is not None:
                                head_zone = self._head_with_its_hair(
                                    img, head_zone, source_faces,
                                    self._get_clipseg_masker(),
                                    subject_passes[0]["person"],
                                ) or head_zone
                                subject_passes = [{
                                    **subject_passes[0],
                                    "mask": head_zone,
                                    "deliver_region": False,
                                    "measured_request": True,
                                    "head_appearance": True,
                                }]
                        # v5.1211 (medido, sin formas ni palabras): si la parte
                        # que el segmentador midió está CONTENIDA en la cabeza,
                        # el agujero de generación pasa a ser la cabeza — con el
                        # agujero de 0,7% que «calvo» mide sobre un pelo
                        # existente el modelo no puede quitar el pelo que queda
                        # fuera (edit_1792085759 siguió con pelo;
                        # edit_1792085849, por la ruta de cabeza, salió calvo) —
                        # y el pegado mide el cambio real dentro de esa cabeza
                        # (doctrina «cambio medido ∩ permitido»): el pelo
                        # quitado es cambio y entra; pelo, gafas o cara que el
                        # modelo no cambió no entran.
                        if (len(subject_passes) == 1
                                and subject_passes[0].get("measured_request")
                                and not subject_passes[0].get("deliver_region")
                                and subject_passes[0].get("person") is not None):
                            measured_item = subject_passes[0]
                            # Color continuation can spread a small requested
                            # part across the person. Classify its location
                            # from the original segmenter seed, before that
                            # growth, so the regenerated contour is not cut.
                            request_seed = (
                                measured_item.get("request_seed")
                                if measured_item.get("request_seed") is not None
                                else measured_item.get("mask")
                            )
                            head_zone = self._head_zone_for_subject(
                                img, measured_item["person"], source_faces,
                                announce=False,
                                raw_prompt=score_raw, translated_prompt=prompt,
                                request_mask=request_seed,
                            )
                            if head_zone is not None:
                                head_zone = self._head_with_its_hair(
                                    img, head_zone, source_faces,
                                    self._get_clipseg_masker(),
                                    measured_item["person"],
                                ) or head_zone
                            if head_zone is not None and measured_item.get("mask") is not None:
                                part = np.asarray(
                                    request_seed.convert("L").resize(
                                        img.size, Image.Resampling.NEAREST,
                                    )
                                ) >= 96
                                head = np.asarray(
                                    head_zone.convert("L").resize(
                                        img.size, Image.Resampling.NEAREST,
                                    )
                                ) >= 96
                                part_px = int(part.sum())
                                inside = (
                                    float((part & head).sum()) / part_px
                                    if part_px else 0.0
                                )
                                from roop.img_editor.element_selection import load_settings

                                head_settings = load_settings()["edit"]["head_measurement"]
                                if (part_px >= int(head_settings["min_face_seed_pixels"])
                                        and inside >= float(head_settings["request_seed_inside_fraction"])):
                                    print(
                                        "[ImgEditor] La parte pedida mide dentro "
                                        f"de la cabeza ({inside:.0%}): el agujero "
                                        "es la cabeza y el pegado es el cambio "
                                        "medido en ella",
                                        flush=True,
                                    )
                                    subject_passes = [{
                                        **measured_item,
                                        "mask": head_zone,
                                        "paste_change_only": True,
                                        "head_appearance": True,
                                    }]
                                    # v5.1213: esta ruta entrega el mismo
                                    # cambio de apariencia anclado a la cabeza
                                    # que el plan focal; la medición de pelo
                                    # residual tiene que cubrirla también.
                                    _head_hole_plan = True
                                    _head_hole_zone = head_zone
                    if appearance_edit and not subject_passes and not tried_head:
                        recovered = self._appearance_head_pass(
                            img, score_raw, prompt, source_faces,
                        )
                        if recovered is not None:
                            subject_passes = self._narrow_appearance_passes(
                                img, [recovered], score_raw, prompt_raw, prompt, source_faces,
                            )
                if recolor_edit and subject_passes:
                    kept_passes = []
                    for item in subject_passes:
                        if item.get("requested_part"):
                            # The requested part may belong to a person.
                            # Completing the whole surface and then removing
                            # people would erase the very part being edited.
                            kept_passes.append(item)
                            continue
                        surface = item.get("mask")
                        # The semantic surface was already completed/refined.
                        # Repeating the colour flood over the whole photo grew
                        # 3.7% measured hair to 32.5% of the photograph.
                        surface = self._surface_without_people(
                            img, surface, source_faces,
                        )
                        if surface is None:
                            continue
                        coverage = float((np.asarray(surface.convert("L")) >= 96).mean())
                        # A speck whose box already fills the photo is not the
                        # surface. Painting it at full strength leaves a stain.
                        from roop.img_editor.element_selection import load_settings
                        if coverage < load_settings()["segmenter"]["min_coverage"]:
                            print(
                                f"[ImgEditor] La superficie medida queda en {coverage:.1%}; "
                                "no se sustituye la foto",
                                flush=True,
                            )
                            continue
                        kept_passes.append({
                            **item,
                            "mask": surface,
                            "measured_request": True,
                            "coverage": coverage,
                        })
                    subject_passes = kept_passes
                if (region_edit and not recolor_edit
                        and authority_facts.get("structural_remove")
                        and subject_passes):
                    # v5.1209: lo que se ELIMINA vive entre los parches de la
                    # zona medida (los cuadros sobre la pared medida; las
                    # hojas sueltas del caso planta) y FastEdit no toca nada
                    # fuera de la máscara (0 % medido el 15/10). El cierre
                    # ocurre dentro de la propia caja de la zona y después se
                    # restan las personas; nada se escribe fuera de ella.
                    closed_passes = []
                    for item in subject_passes:
                        zone = item.get("mask")
                        finished = (
                            self._closed_structural_zone(img, zone, source_faces)
                            if zone is not None else None
                        )
                        if finished is None:
                            closed_passes.append(item)
                            continue
                        coverage = float(
                            (np.asarray(finished.convert("L")) >= 96).mean()
                        )
                        closed_passes.append({
                            **item,
                            "mask": finished,
                            "coverage": coverage,
                        })
                    subject_passes = closed_passes
                    for item in subject_passes:
                        protected = item.get("protected")
                        if protected is not None:
                            removal_protected_mask = (
                                protected if removal_protected_mask is None
                                else Image.fromarray(np.maximum(
                                    np.asarray(removal_protected_mask), np.asarray(protected)), "L")
                            )
                if preserve_frame:
                    if len(subject_passes) == 1:
                        subject_mask = subject_passes[0]["mask"]
                        paste_limit = subject_passes[0].get("person")
                        edit_text = subject_passes[0]["text"]
                        # The grouped sentence is often English only. Scoring
                        # that text alone drops the concept the user wrote:
                        # "sin medias" is a body change, and "go without
                        # stockings" is not, so the measured subject was sent
                        # as a global pass. The original clause stays in the
                        # score. This block runs for one instruction; a comma
                        # list has already left on its own passes.
                        authority_facts = self._prompt_authority_facts(score_raw, edit_text)
                    elif not subject_passes:
                        if region_edit:
                            print(
                                "[ImgEditor] Región no medida; no se sustituye la foto",
                                flush=True,
                            )
                        else:
                            print(
                                "[ImgEditor] Sujeto no medido; no se sustituye la foto por un fotograma vacío",
                                flush=True,
                            )
                body_edit = bool(authority_facts["body"] and not authority_facts["pose"])
                # v5.1334 — un cambio anclado a una persona (ropa/cuerpo,
                # apariencia o añadido sobre alguien) con la zona de soporte
                # sin medir no termina en «sin cambios»: recae en el sujeto
                # que la instrucción nombra, medido sobre la foto (patrón
                # v5.1257). Log 2026-11-11: «el hombre debe ir con un top de
                # mujer» midió 'man s' 3,2 % y salió sin editar. Las ediciones
                # de región pura (paredes, cuadros) conservan su bail conservador.
                if (not subject_passes and subject_mask is None
                        and (appearance_edit or body_edit
                             or authority_facts.get("structural_add"))):
                    subject_passes = self._measured_subject_passes(
                        img, score_raw, prompt, source_faces,
                        detected_faces=detected_faces,
                        refine_existing_surface=bool(
                            appearance_edit
                            and not authority_facts.get("structural_add")
                            and not authority_facts.get("structural_remove")
                            and not authority_facts.get("pose")
                            and not authority_facts.get("body")
                        ),
                    )
                    if subject_passes:
                        print(
                            "[ImgEditor] Zona de soporte sin medida: la edición "
                            "recae en el sujeto medido de la instrucción",
                            flush=True,
                        )
                if scenario_edit:
                    frame_note = "escenario nuevo, la escena completa sale del modelo"
                elif appearance_edit and len(subject_passes) > 1:
                    frame_note = "cada zona medida, el resto de la foto se conserva"
                elif appearance_edit and subject_mask is not None:
                    frame_note = "solo la zona medida, el resto de la foto se conserva"
                elif appearance_edit:
                    frame_note = "zona no medida; no se sustituye la foto"
                elif region_edit and subject_mask is not None:
                    frame_note = "región medida, el resto de la foto se conserva"
                elif region_edit:
                    frame_note = "región no medida; no se sustituye la foto"
                elif body_edit and subject_mask is not None:
                    frame_note = "cuerpo medido, el resto de la foto se conserva"
                elif body_edit:
                    frame_note = "edición corporal global; otros detalles pueden cambiar"
                elif prompt_authority and preserve_frame and len(subject_passes) > 1:
                    frame_note = "cada frase en su sujeto, el resto de la foto se conserva"
                elif prompt_authority and preserve_frame and subject_mask is not None:
                    frame_note = "sujeto medido, el resto de la foto se conserva"
                elif prompt_authority and preserve_frame:
                    frame_note = "foto conservada, sujeto no medido"
                elif prompt_authority:
                    frame_note = "postura/cuerpo sin ancla de latente"
                else:
                    frame_note = ""
                if (
                    (appearance_edit or region_edit or body_edit)
                    and subject_mask is None
                    and not subject_passes
                ):
                    if body_edit:
                        frame_note = "cuerpo no medido; se conserva la foto"
                    return img, f"{frame_note} | cumplimiento visual no verificado", None
                self._release_local_gpu_before_comfy()
                fast_client = get_flux_edit_comfy_client()
                loaded, load_msg = fast_client.load(get_longcat_model_config()["model_file"])
                if loaded:
                    multi_output = None
                    if len(subject_passes) > 1 and prompt_authority:
                        multi_output, fast_msg, produced = self._apply_subject_passes(
                            fast_client, img, subject_passes, seed, negative_prompt,
                            lora_name, lora_strength, progress_callback, cancel_check,
                            localize=appearance_edit or region_edit, faces=source_faces,
                        )
                        if not produced:
                            multi_output = None
                    fast_result = None
                    generation_image = img
                    # A distinct part is still the sampler hole and the paste.
                    # Painting the whole person at full strength flattened the
                    # skin and left the request undone (2026-10-08 22:09, 19%
                    # skin; 22:12, the man at 35% still had hair). The path
                    # that followed the sentence was one Turbo of the photo:
                    # 12 steps, the instruction, no hole. The person already
                    # measured is only the paste, so the room stays.
                    local_box = None
                    vision_reference = None
                    body_request_region = None
                    body_zone = None
                    deliver_region = bool(
                        len(subject_passes) == 1
                        and subject_passes[0].get("deliver_region")
                    )
                    # v5.1357: un escenario nuevo con personas MEDIBLES se
                    # repinta solo en el fondo. La regeneración completa
                    # duplicaba a la persona y cambiaba ambas caras (matriz P1,
                    # categoría «background»: FAIL visual). Con la zona de
                    # fondo medida, el sampler pinta el cenário y los píxeles
                    # de las personas se conservan (SetLatentNoiseMask).
                    background_zone = None
                    people_mask = None
                    if multi_output is None and scenario_edit:
                        measured_background = self._measured_background_zone(
                            img, source_faces,
                        )
                        if measured_background is not None:
                            background_zone, people_mask = measured_background
                            frame_note = (
                                "escenario nuevo con las personas medidas "
                                "conservadas"
                            )
                    if body_edit and subject_mask is not None and multi_output is None:
                        # v5.1357: la zona pedida se mide con la FRASE que
                        # nombra la cosa («astronaut suit»), no con la frase
                        # entera. La frase entera no es una zona: CLIPSeg la
                        # reparte por la foto, midió 5,0 % y el modelo repintó
                        # una esquirla del cuello dejando el traje naranja
                        # (matriz P1, diagnostics/out/editor_categories_20261114).
                        # Si la frase cubre el sujeto medido, no es «una parte
                        # más»: ES el sujeto, y el traje entero se repinta.
                        body_request_region = self._request_region_on_subject(
                            img, subject_mask, [score_raw, edit_text],
                            queries=self._body_part_queries(
                                [score_raw, edit_text],
                            ),
                        )
                        if body_request_region is not None:
                            body_request_region = self._continue_body_part(
                                img, body_request_region, subject_mask, source_faces,
                            )
                    # A body change with no distinct part ("nude") used to
                    # regenerate the whole photo without an anchor, and the
                    # model painted a white blob over the scene
                    # (edit_1791840439). The measured person is the zone; the
                    # local pass keeps the photo anchored, the same recipe
                    # that fixed the appearance fallback.
                    body_full_frame = bool(
                        multi_output is None and body_edit
                        and self._use_body_full_frame(
                            img, authority_facts, subject_passes,
                            body_request_region, detected_faces or source_faces,
                        )
                    )
                    if body_full_frame:
                        frame_note = "cambio corporal completo; encuadre y fondo pueden cambiar"
                    body_local = bool(
                        multi_output is None and body_edit and not body_full_frame
                        and body_request_region is None and subject_mask is not None
                    )
                    instruction_on_photo = bool(
                        multi_output is None
                        and subject_mask is not None
                        and appearance_edit and deliver_region
                    )
                    # v5.1448: para una edición de apariencia anclada a una
                    # cabeza, el modelo ve la persona entera (máscara completa)
                    # para tener contexto y repintar con decisión; el pegado
                    # sigue restringido a la cabeza+pelo medidos. Con la máscara
                    # parcial (solo cabeza) el modelo preservaba el pelo y
                    # dejaba rastros (log 21:54, 6.8% de cambio, 1.6% pegado).
                    if (appearance_edit and subject_mask is not None
                            and len(subject_passes) == 1
                            and subject_passes[0].get("person") is not None):
                        generation_subject = subject_passes[0]["person"]
                    else:
                        generation_subject = subject_mask
                    generation_mask = (
                        generation_subject
                        if (
                            (appearance_edit or region_edit)
                            and not instruction_on_photo
                        )
                        else None
                    )
                    if body_full_frame:
                        generation_image, generation_mask, local_box = img, None, None
                        print("[ImgEditor] Cuerpo completo medido: se permite ajustar el fondo sin pegado local", flush=True)
                    elif multi_output is None and background_zone is not None:
                        generation_image = img
                        generation_mask = background_zone
                        # local_box stays None: the scenery is already the
                        # full frame and the people are put back over it, so
                        # there is no local paste to integrate.
                        print(
                            "[ImgEditor] Escenario: solo el fondo medido se "
                            "repinta; las personas conservan sus píxeles",
                            flush=True,
                        )
                    elif (
                        multi_output is None
                        and (appearance_edit or region_edit)
                        and subject_mask is not None
                        and not instruction_on_photo
                    ):
                        generation_image, generation_mask, local_box = self._appearance_work_region(
                            img, generation_subject,
                            subject_passes[0].get("person")
                            if len(subject_passes) == 1 else None,
                        )
                        if local_box is None:
                            local_box = (0, 0, img.size[0], img.size[1])
                            print(
                                "[ImgEditor] La ventana local no cupo; "
                                "se integra solo la zona medida sobre la foto original",
                                flush=True,
                            )
                        # v5.1292: el agujero binario hace que el modelo corte
                        # en seco contra la frente (costura recta del log
                        # 00:08). El borde suave se aplica SOLO a la máscara
                        # que ve el modelo; el pegado sigue midiendo el cambio.
                        if appearance_edit and generation_mask is not None:
                            generation_mask = self._soften_generation_edge(
                                generation_mask,
                            )
                    elif (
                        multi_output is None and body_edit
                        and body_request_region is not None
                    ):
                        generation_image, generation_mask, local_box = (
                            self._appearance_work_region(img, body_request_region)
                        )
                        if local_box is None:
                            local_box = (0, 0, img.size[0], img.size[1])
                            generation_mask = body_request_region
                    elif body_local:
                        generation_image, generation_mask, local_box = (
                            self._appearance_work_region(
                                img, subject_mask,
                                subject_passes[0].get("person")
                                if len(subject_passes) == 1 else None,
                            )
                        )
                        if local_box is None:
                            local_box = (0, 0, img.size[0], img.size[1])
                        print(
                            "[ImgEditor] Cuerpo sin parte distinta: la persona "
                            "medida es la zona y la foto queda anclada",
                            flush=True,
                        )
                    elif instruction_on_photo:
                        # Anclar el pase en la persona medida. Un pase de la
                        # foto entera con no_kontext y sin máscara a denoise
                        # 1.0 arranca de ruido (el latente de la foto se
                        # reemplaza del todo) y pinta un blob; la persona ya
                        # medida es la zona y la ventana local mantiene la
                        # foto anclada, la misma receta del fallback de
                        # apariencia y del cuerpo sin parte.
                        generation_image, generation_mask, local_box = (
                            self._appearance_work_region(
                                img, subject_mask,
                                subject_passes[0].get("person")
                                if len(subject_passes) == 1 else None,
                            )
                        )
                        if local_box is None:
                            local_box = (0, 0, img.size[0], img.size[1])
                        print(
                            "[ImgEditor] Sin cabeza medida: la persona es la "
                            "zona y la foto queda anclada",
                            flush=True,
                        )
                    _partial_removal_target = ""
                    if authority_facts.get("structural_remove"):
                        _partial_removal_target = (
                            self._extract_removal_target(score_raw)
                        )
                    _partial_removal = self._partial_removal_requested(
                        prompt_raw, prompt, authority_facts,
                        _partial_removal_target,
                    )
                    if multi_output is None:
                        if appearance_edit:
                            fast_prompt = self._compose_generation_prompt(
                                edit_text, engine="longcat", magnitude=0.85,
                                pose_change=False, body_transform=False,
                            )
                            print(
                                "[ImgEditor] Apariencia: solo la zona medida, el resto queda fuera",
                                flush=True,
                            )
                        elif region_edit:
                            removal_target = (
                                self._extract_removal_target(edit_text)
                                or self._extract_removal_target(score_raw)
                            ) if authority_facts["structural_remove"] else ""
                            if removal_target:
                                fast_prompt = self._compose_local_target_prompt(
                                    edit_text, removal_target, body_transform=False,
                                    partial_removal=_partial_removal,
                                )
                            else:
                                fast_prompt = self._compose_generation_prompt(
                                    edit_text, engine="longcat", magnitude=0.85,
                                    pose_change=False, body_transform=False,
                                    partial_removal=_partial_removal,
                                )
                            print(
                                "[ImgEditor] Región: solo la zona medida, el resto de la foto queda fuera",
                                flush=True,
                            )
                        elif prompt_authority:
                            # Pose may change the frame. A body change keeps the
                            # camera and only replaces the requested body state.
                            # v5.1215: un escenario nuevo pide que la escena
                            # cambie — el wrapper recibe el mismo gesto que la
                            # postura para no escribir «keep the same room»
                            # contra «que esté en una playa».
                            if scenario_edit and background_zone is not None:
                                # v5.1357: con el fondo medido, el wrapper de
                                # escenario no puede decir «keep the same room»
                                # (contradice el pedido) ni «the face may
                                # change» (las personas se conservan).
                                fast_prompt = self._compose_background_prompt(
                                    edit_text,
                                )
                                print(
                                    "[ImgEditor] Escenario: Turbo repinta el "
                                    "fondo medido y conserva a las personas",
                                    flush=True,
                                )
                            else:
                                fast_prompt = self._compose_generation_prompt(
                                    edit_text, engine="longcat", magnitude=0.85,
                                    pose_change=bool(authority_facts["pose"]) or scenario_edit,
                                    body_transform=bool(authority_facts["body"]),
                                    body_direction=str(authority_facts["body_direction"]),
                                    body_intensity=float(authority_facts["body_intensity"]),
                                    body_reframe=body_full_frame,
                                    partial_removal=_partial_removal,
                                )
                            if scenario_edit:
                                authority_label = "Escenario"
                            elif authority_facts["pose"] and authority_facts["body"]:
                                authority_label = "Postura y cuerpo"
                            elif authority_facts["pose"]:
                                authority_label = "Postura"
                            else:
                                authority_label = "Cuerpo"
                            print(
                                f"[ImgEditor] {authority_label}: Turbo ve la foto y la instrucción manda"
                                + ("; solo la zona medida del cuerpo" if generation_mask is not None else ""),
                                flush=True,
                            )
                        elif quality_hybrid:
                            fast_prompt = (
                                "Edit this exact photo. "
                                f"Apply the requested change fully and make it clearly visible: {prompt}. "
                                "Keep every person, object, room detail, camera view "
                                "and composition that the request does not change "
                                "exactly as in the input. Do not alter anything else. "
                                "Keep people anatomically coherent, with no missing or extra limbs."
                            )
                            fast_prompt += self._bald_recipe_tail(prompt)
                        else:
                            fast_prompt = (
                                "Instruction: Edit this exact photo. "
                                f"Apply every requested change: {prompt}. "
                                "Make all requested changes clearly visible. "
                                "Keep people anatomically coherent, with no missing or extra limbs."
                            )
                            fast_prompt += self._bald_recipe_tail(prompt)
                        if negative_prompt:
                            # Turbo uses CFG=1 and does not encode a separate
                            # negative branch, so keep user exclusions in text.
                            fast_prompt += f" Avoid: {negative_prompt}."
                        from roop.img_editor.flux_edit_comfy_client import measured_appearance_sample, measured_region_sample
                        if background_zone is not None:
                            # v5.1357: el fondo medido se repinta entero
                            # (fuerza 1,00) y el texto manda; los píxeles de
                            # las personas no entran en el ruido.
                            appearance_sample = self._measured_sampling("background")
                        else:
                            appearance_sample = (
                                measured_appearance_sample(generation_mask is not None)
                                if appearance_edit or recolor_edit
                                else measured_region_sample(generation_mask is not None) if region_edit
                                else {
                                    "num_inference_steps": 12, "denoise": 1.0,
                                    # The local body pass keeps the photo anchored;
                                    # the full-photo body pass does not.
                                    "no_kontext": generation_mask is None,
                                }
                            )
                        if appearance_edit and generation_mask is not None and not deliver_region:
                            appearance_sample, vision_reference = (
                                self._with_covered_reference(
                                    appearance_sample, generation_image,
                                    generation_mask, paste_limit, local_box,
                                )
                            )
                        fast_steps, fast_max_side = self._local_appearance_quality()
                        if ((appearance_edit or recolor_edit)
                                and isinstance(appearance_sample, dict)
                                and background_zone is None):
                            appearance_sample["num_inference_steps"] = max(
                                int(appearance_sample.get("num_inference_steps", 8)),
                                fast_steps,
                            )
                            appearance_sample["step_cap"] = appearance_sample["num_inference_steps"]
                        native_local_edit = bool(
                            appearance_edit and generation_mask is not None
                            and local_box is not None and engine == "longcat"
                            and len(subject_passes) == 1
                            and not region_edit
                            and not any(authority_facts.get(concept) for concept in (
                                "pose", "body", "structural_add",
                                "structural_remove", "scenario",
                            ))
                        )
                        native_refine_enabled = True
                        if native_local_edit:
                            from roop.img_editor.element_selection import load_settings

                            native_refine_enabled = bool(
                                load_settings()["edit"]["native_local_focused_refine_enabled"]
                            )
                            native_recipe = get_longcat_model_config()
                            appearance_sample["num_inference_steps"] = int(native_recipe["steps"])
                            appearance_sample["step_cap"] = int(native_recipe["steps"])
                            appearance_sample["reference_latents_method"] = native_recipe[
                                "reference_latents_method"
                            ]
                            sampling_mask = None
                            print(
                                "[ImgEditor] Apariencia local: edición nativa "
                                "LongCat sin máscara de ruido; el pegado conserva "
                                "solo la región medida",
                                flush=True,
                            )
                        else:
                            sampling_mask = generation_mask
                        if appearance_edit and generation_mask is not None:
                            print(
                                "[ImgEditor] Apariencia: una pasada, "
                                f"{appearance_sample['num_inference_steps']} pasos, "
                                f"fuerza {appearance_sample['denoise']:.2f}",
                                flush=True,
                            )
                        elif instruction_on_photo:
                            print(
                                "[ImgEditor] Un pase, "
                                f"{appearance_sample['num_inference_steps']} pasos, "
                                f"fuerza {appearance_sample['denoise']:.2f}, sin agujero",
                                flush=True,
                            )
                        # v5.1444 (Fase 2): el codificador Qwen VL recibe la
                        # imagen de trabajo antes de muestrear. Un recorte de
                        # 3480x2901 lo dejó 5 min sin eventos WS el 24/11.
                        # Acotar el lado largo no altera la zona: el cliente
                        # muestrea a ~1 MP y el pegado reescala al recorte.
                        if (appearance_edit and fast_max_side > 0
                                and generation_image is not None
                                and max(generation_image.size) > fast_max_side):
                            scale = float(fast_max_side) / float(max(generation_image.size))
                            bounded = (
                                max(1, int(round(generation_image.width * scale))),
                                max(1, int(round(generation_image.height * scale))),
                            )
                            print(
                                "[ImgEditor] Imagen de trabajo acotada "
                                f"{generation_image.size[0]}x{generation_image.size[1]} -> "
                                f"{bounded[0]}x{bounded[1]} antes de ComfyUI",
                                flush=True,
                            )
                            generation_image = generation_image.resize(
                                bounded, Image.Resampling.LANCZOS,
                            )
                            if (generation_mask is not None
                                    and generation_mask.size != bounded):
                                generation_mask = generation_mask.resize(
                                    bounded, Image.Resampling.BILINEAR,
                                )
                        if region_edit and authority_facts.get("structural_remove"):
                            appearance_sample = (
                                self._measured_sampling("partial_removal")
                                if _partial_removal
                                else self._measured_sampling("removal")
                            )
                        elif recolor_edit or (body_edit and authority_facts["body_direction"] != "uncover"):
                            appearance_sample = self._measured_sampling("surface")
                            sampling_mask = None
                            print("[ImgEditor] Superficie medida: edición nativa del original; el pegado conserva su región", flush=True)
                        if passes_used >= max_passes:
                            # v5.1517: presupuesto agotado en rutas previas —
                            # la ruta directa ya no genera otra pasada.
                            fast_result, fast_msg = None, (
                                f"presupuesto de pasadas agotado ({max_passes})"
                            )
                            print(
                                f"[ImgEditor] Ruta directa omitida: {fast_msg}",
                                flush=True,
                            )
                        elif (region_edit and authority_facts.get("structural_remove")
                                and generation_mask is not None):
                            try:
                                from roop.img_editor.lama_inpaint import is_available, lama_inpaint
                                # v5.1522 (delta F1 revisor): la dilatación va
                                # antes de LaMa/disponibilidad (también vale
                                # para el hueco Turbo si LaMa no está) y crece
                                # también la zona de PEGADO (subject_mask):
                                # sin eso, el margen rellenado se recortaba al
                                # pegar y la sombra quedaba fuera. Se restan
                                # las personas de los pases restantes.
                                generation_mask = self._dilated_removal_mask(
                                    generation_mask,
                                )
                                if sampling_mask is not None:
                                    sampling_mask = self._dilated_removal_mask(
                                        sampling_mask,
                                    )
                                if subject_mask is not None:
                                    _dilated_subject = self._dilated_removal_mask(
                                        subject_mask,
                                    )
                                    _zone_arr = (
                                        np.asarray(_dilated_subject.convert("L")) >= 128
                                    )
                                    for _other in (subject_passes or [])[1:]:
                                        _pm = (
                                            _other.get("person")
                                            if isinstance(_other, dict) else None
                                        )
                                        if _pm is not None:
                                            _zone_arr &= ~(
                                                np.asarray(_pm.convert("L")) >= 128
                                            )
                                    subject_mask = Image.fromarray(
                                        (_zone_arr.astype(np.uint8) * 255), "L",
                                    )
                                if removal_protected_mask is not None:
                                    protected_full = np.asarray(removal_protected_mask) >= 128
                                    if subject_mask is not None:
                                        subject_mask = Image.fromarray(
                                            np.where(protected_full, 0, np.asarray(subject_mask)).astype(np.uint8), "L")
                                    protected_work = (
                                        removal_protected_mask.crop(local_box)
                                        if local_box is not None else removal_protected_mask)
                                    def exclude_occlusion(mask):
                                        if mask is None:
                                            return None
                                        veto = np.asarray(protected_work.resize(mask.size, Image.Resampling.NEAREST)) >= 128
                                        return Image.fromarray(np.where(veto, 0, np.asarray(mask)).astype(np.uint8), "L")
                                    generation_mask = exclude_occlusion(generation_mask)
                                    sampling_mask = exclude_occlusion(sampling_mask)
                                    print("[ImgEditor] Oclusiones de otras personas protegidas tras el margen de eliminación", flush=True)
                                from roop.img_editor.element_selection import load_settings
                                fill_mode = load_settings()["edit"]["removal_fill_mode"]
                                if fill_mode not in ("lama", "selected_engine"):
                                    raise ValueError("Invalid edit.removal_fill_mode")
                                if fill_mode == "lama" and is_available():
                                    print(
                                        "[ImgEditor] Eliminación con inpaint LaMa "
                                        "(relleno desde el entorno, sin invención)",
                                        flush=True,
                                    )

                                    lama_output = lama_inpaint(
                                        generation_image, generation_mask,
                                    )
                                    class _Shim:
                                        pass
                                    fast_result = _Shim()
                                    fast_result.image = lama_output
                                    fast_msg = "LaMa inpaint: zona rellenada desde el entorno"
                                    passes_used = passes_used
                                else:
                                    fast_result, fast_msg = self._generate_after_gpu_release(fast_client,
                                        image=generation_image, prompt=fast_prompt,
                                        negative_prompt=negative_prompt,
                                        guidance_scale=1.0,
                                        seed=seed,
                                        prompt_authority=prompt_authority,
                                        preserve_frame=preserve_frame,
                                        mask_image=sampling_mask,
                                        keep_source_pixels=sampling_mask is not None,
                                        reference_image=vision_reference,
                                        lora_name=lora_name, lora_strength=lora_strength,
                                        progress_callback=progress_callback,
                                        cancel_check=cancel_check,
                                        **appearance_sample,
                                    )
                            except Exception as _lama_error:
                                print(
                                    f"[ImgEditor] LaMa falló, se usa el pase difuso: "
                                    f"{_lama_error}",
                                    flush=True,
                                )
                                fast_result, fast_msg = self._generate_after_gpu_release(fast_client,
                                    image=generation_image, prompt=fast_prompt,
                                    negative_prompt=negative_prompt,
                                    guidance_scale=1.0,
                                    seed=seed,
                                    prompt_authority=prompt_authority,
                                    preserve_frame=preserve_frame,
                                    mask_image=sampling_mask,
                                    keep_source_pixels=sampling_mask is not None,
                                    reference_image=vision_reference,
                                    lora_name=lora_name, lora_strength=lora_strength,
                                    progress_callback=progress_callback,
                                    cancel_check=cancel_check,
                                    **appearance_sample,
                                )
                        else:
                            fast_result, fast_msg = self._generate_after_gpu_release(fast_client,
                                image=generation_image, prompt=fast_prompt,
                            negative_prompt=negative_prompt,
                            guidance_scale=1.0,
                            seed=seed,
                            prompt_authority=prompt_authority,
                            preserve_frame=preserve_frame,
                            mask_image=sampling_mask,
                            keep_source_pixels=sampling_mask is not None,
                            reference_image=vision_reference,
                            lora_name=lora_name, lora_strength=lora_strength,
                            progress_callback=progress_callback,
                            cancel_check=cancel_check,
                            **appearance_sample,
                        )
                        if fast_result is not None:
                            pass_budget["used"] = int(pass_budget.get("used", 0)) + 1
                            passes_used = int(pass_budget["used"])
                    if multi_output is not None or fast_result is not None:
                        if multi_output is not None:
                            output = multi_output
                        else:
                            output = fast_result.image.convert("RGB")
                            gen_size = output.size
                            surface_composite_applied = False
                            if (body_edit and not body_full_frame and subject_mask is not None
                                    and len(subject_passes) == 1
                                    and authority_facts.get("body_direction") not in ("uncover", "cover")):
                                recolored = self._body_surface_finish(
                                    img, output, subject_mask, [score_raw, edit_text],
                                    local_box, source_faces,
                                )
                                if recolored is not None:
                                    output = recolored
                                    surface_composite_applied = True
                            if (
                                recolor_edit and subject_mask is not None
                                and len(subject_passes) == 1
                                and not subject_passes[0].get("requested_part")
                                and not any(authority_facts.get(concept) for concept in (
                                    "pose", "body", "structural_add",
                                    "structural_remove", "scenario",
                                ))
                            ):
                                recolored = self._recolor_source_texture(
                                    img, output, subject_mask, local_box,
                                )
                                if recolored is not None:
                                    output = recolored
                                    surface_composite_applied = True
                            if background_zone is not None:
                                # v5.1357: las personas medidas vuelven sobre el
                                # escenario nuevo; la costura se suaviza y el
                                # fondo se mide para saber si el modelo repintó
                                # algo (si no cambió, el pedido no se cumplió).
                                output = self._restore_measured_people(
                                    img, output, people_mask,
                                )
                                changed = self._background_change_fraction(
                                    img, output, background_zone,
                                )
                                print(
                                    "[ImgEditor] Fondo repintado: "
                                    f"{changed:.1%} de los píxeles del fondo "
                                    "cambiaron; las personas conservan la foto",
                                    flush=True,
                                )
                                fast_msg = (
                                    f"{fast_msg}; escenario nuevo con las "
                                    "personas medidas conservadas"
                                )
                                # El modelo puede poblar el fondo pintado con
                                # otra persona (medido 2026-11-14: pintó un
                                # segundo astronauta junto a la original). Las
                                # personas medidas NO se mueven en esta ruta,
                                # así que una cara añadida es un defecto y se
                                # reintenta con el contrato de «las mismas
                                # personas».
                                added_face = self._added_face_mask(
                                    img, output, detected_faces or source_faces,
                                )
                                if added_face is not None:
                                    if cancel_check and cancel_check():
                                        return img, "Cancelado; foto original conservada", None
                                    if passes_used >= max_passes:
                                        return (
                                            img,
                                            "Fondo no aplicado: apareció una persona nueva y "
                                            "se agotó el presupuesto de intentos; foto original "
                                            "conservada | cumplimiento visual no verificado",
                                            None,
                                        )
                                    print(
                                        "[ImgEditor] Persona nueva pintada en el "
                                        "fondo; segundo intento con las mismas "
                                        "personas",
                                        flush=True,
                                    )
                                    pass_budget["used"] = int(pass_budget.get("used", 0)) + 1
                                    passes_used = int(pass_budget["used"])
                                    retry_prompt = (
                                        "The previous edit painted a new person "
                                        "that is not in the input photo. "
                                        + self._same_people_clause()
                                        + " "
                                        + self._compose_background_prompt(edit_text)
                                    )
                                    try:
                                        retry_result, retry_msg = self._generate_after_gpu_release(fast_client,
                                            image=generation_image, prompt=retry_prompt,
                                            negative_prompt=negative_prompt,
                                            guidance_scale=1.0,
                                            seed=seed,
                                            prompt_authority=prompt_authority,
                                            preserve_frame=preserve_frame,
                                            mask_image=generation_mask,
                                            keep_source_pixels=generation_mask is not None,
                                            reference_image=vision_reference,
                                            lora_name=lora_name, lora_strength=lora_strength,
                                            progress_callback=progress_callback,
                                            cancel_check=cancel_check,
                                            **appearance_sample,
                                        )
                                    except Exception as retry_error:
                                        retry_result, retry_msg = None, str(retry_error)
                                    if retry_result is not None:
                                        output = retry_result.image.convert("RGB")
                                        output = self._restore_measured_people(
                                            img, output, people_mask,
                                        )
                                        leftover = self._added_face_mask(
                                            img, output, detected_faces or source_faces,
                                        )
                                        if leftover is not None:
                                            print(
                                                "[ImgEditor] El segundo intento sigue "
                                                "pintando una persona; se rechaza la "
                                                "edición de fondo",
                                                flush=True,
                                            )
                                            return (
                                                img,
                                                "Fondo no aplicado: el segundo intento "
                                                "también añadió una persona; foto original "
                                                "conservada | cumplimiento visual no verificado",
                                                None,
                                            )
                                        fast_msg = f"{retry_msg}; escenario nuevo con las personas medidas conservadas"
                                    else:
                                        print(
                                            f"[ImgEditor] Segundo intento falló: {retry_msg}",
                                            flush=True,
                                        )
                                        return (
                                            img,
                                            f"Fondo no aplicado: el reintento falló "
                                            f"({retry_msg}); foto original conservada "
                                            "| cumplimiento visual no verificado",
                                            None,
                                        )
                            if (region_edit and generation_mask is not None
                                    and not surface_composite_applied
                                    and not (recolor_edit
                                             and any(item.get("requested_part") for item in subject_passes))):
                                output, repair_msg = self._repair_inserted_surface(
                                    fast_client, generation_image, generation_mask, output,
                                    source_faces, local_box, fast_prompt, seed,
                                    negative_prompt, lora_name, lora_strength,
                                    progress_callback, cancel_check,
                                )
                                if repair_msg:
                                    fast_msg = f"{fast_msg}; {repair_msg}"

                            if surface_composite_applied:
                                print(
                                    "[ImgEditor] Superficie integrada sobre "
                                    "el contorno medido",
                                    flush=True,
                                )
                            elif body_full_frame:
                                output = output.resize(img.size, Image.Resampling.LANCZOS)
                                if not self._body_frame_has_one_face(output):
                                    return img, "Cambio corporal no aplicado: no se pudo confirmar una sola cara en el resultado; foto conservada | cumplimiento visual no verificado", None
                                print("[ImgEditor] Resultado corporal completo, sin costuras de pegado", flush=True)
                            elif body_edit and subject_mask is not None:
                                zone_box = (
                                    local_box
                                    if local_box is not None
                                    else (0, 0, img.size[0], img.size[1])
                                )
                                body_zone = self._body_paste_zone(
                                    img, output, subject_mask, body_request_region,
                                    [score_raw, edit_text], zone_box,
                                    queries=self._body_part_queries(
                                        [score_raw, edit_text],
                                    ), faces=source_faces,
                                )
                                output = (
                                    self._integrate_local_generation(
                                        img, output, body_zone, zone_box,
                                        keep_measured_mask=True,
                                    ) if body_zone is not None else img
                                )
                                print(
                                    "[ImgEditor] Cuerpo: la zona pedida se pega "
                                    "entera; el resto de la persona se conserva",
                                    flush=True,
                                )
                                if local_box is not None and body_zone is not None:
                                    refined = self._second_focused_pass(
                                        fast_client, output, img,
                                        body_zone, local_box, gen_size,
                                        fast_prompt, negative_prompt, seed,
                                        prompt_authority, preserve_frame,
                                        vision_reference, lora_name, lora_strength,
                                        appearance_sample, progress_callback,
                                        cancel_check,
                                    )
                                    passes_used = int(pass_budget.get("used", passes_used))
                                    if refined is not None:
                                        output = refined
                                        fast_msg = (
                                            f"{fast_msg}; refino focal de la zona medida"
                                        )
                                else:
                                    print(
                                        "[ImgEditor] Refino focal omitido: "
                                        f"ventana={local_box is not None} "
                                        f"zona corporal={body_zone is not None}",
                                        flush=True,
                                    )
                            elif local_box is not None and subject_mask is not None:
                                keep_request = bool(
                                    len(subject_passes) == 1
                                    and (
                                        subject_passes[0].get("measured_request")
                                        or subject_passes[0].get("deliver_region")
                                    )
                                    # v5.1211: cabeza como agujero pega el
                                    # cambio medido, no la máscara entera.
                                    and (native_local_edit or not subject_passes[0].get("paste_change_only"))
                                )
                                output = self._integrate_local_generation(
                                    img, output, subject_mask, local_box,
                                    limit_mask=paste_limit,
                                    keep_measured_mask=keep_request,
                                    expand_head_support=bool(
                                        native_local_edit
                                        and len(subject_passes) == 1
                                        and subject_passes[0].get("head_appearance")
                                    ),
                                    source_faces=detected_faces or source_faces,
                                )
                                print(
                                    "[ImgEditor] Región integrada sobre la foto original",
                                    flush=True,
                                )
                                if authority_facts.get("structural_remove"):
                                    # No regenerar otra vez la zona ya rellenada
                                    # con el mismo prompt de eliminación: ese pase
                                    # puede reintroducir lo que acaba de quitarse.
                                    print(
                                        "[ImgEditor] Refino focal omitido en "
                                        "eliminación; se conserva el resultado "
                                        "del pase de reconstrucción",
                                        flush=True,
                                    )
                                elif native_local_edit and not native_refine_enabled:
                                    print(
                                        "[ImgEditor] Refino focal omitido: la edición "
                                        "local nativa conserva su primer pase",
                                        flush=True,
                                    )
                                else:
                                    refined = self._second_focused_pass(
                                        fast_client, output, img, subject_mask,
                                        local_box, gen_size, fast_prompt,
                                        negative_prompt, seed, prompt_authority,
                                        preserve_frame, vision_reference,
                                        lora_name, lora_strength, appearance_sample,
                                        progress_callback, cancel_check,
                                    )
                                    passes_used = int(pass_budget.get("used", passes_used))
                                    if refined is not None:
                                        output = refined
                                        fast_msg = f"{fast_msg}; refino focal de la zona medida"
                            elif instruction_on_photo:
                                output = self._integrate_local_generation(
                                    img, output, subject_mask,
                                    (0, 0, img.size[0], img.size[1]),
                                    keep_measured_mask=True,
                                )
                                if body_edit:
                                    body_zone = subject_mask
                                print(
                                    "[ImgEditor] La instrucción ve la foto; "
                                    "se pega solo la persona medida",
                                    flush=True,
                                )
                            elif body_edit and generation_mask is not None:
                                output = self._integrate_local_generation(
                                    img, output, generation_mask,
                                    (0, 0, img.size[0], img.size[1]),
                                    keep_measured_mask=True,
                                )
                                body_zone = generation_mask
                                print(
                                    "[ImgEditor] El predicado no tiene zona; "
                                    "se pega la región ya medida",
                                    flush=True,
                                )
                        if (
                            multi_output is None
                            and recolor_edit
                            and not surface_composite_applied
                            and subject_mask is not None
                            and len(subject_passes) == 1
                        ):
                            # v5.1262: el modelo deja la franja de la superficie
                            # pegada a personas/muebles con el color viejo
                            # (medido 2026-11-02 en la generación cruda). Se
                            # completa con el color que la propia superficie ya
                            # recibió, sin otra generación y solo dentro de la
                            # zona medida.
                            completed = self._complete_surface_recolor(
                                img, output, subject_mask, source_faces,
                            )
                            if completed is not None:
                                output = completed
                                fast_msg = (
                                    f"{fast_msg}; superficie completada con el "
                                    "color medido"
                                )
                        if quality_hybrid or prompt_authority:
                            no_op = self._edit_is_nearly_unchanged(img, output)
                            # v5.1219: un fantasma NO es no-op: el modelo
                            # desvaneció el material original a opacidad
                            # parcial (log 01:49: cáscara gris sobre el
                            # cuero cabelludo con el tono de la pared) y el
                            # pegado lo conservó porque midió cambio. Firma:
                            # estructura HF retenida + amplitud caída.
                            ghost = (
                                (not no_op)
                                and self._edit_leaves_a_ghost(img, output)
                            )
                            # v5.1220: una cara que el modelo pinta donde la
                            # foto no tiene ninguna (log 10:23: tercera cara
                            # sobre la coronilla del calvo; la foto entró
                            # con 2 caras y salió con 3). El pegado por
                            # cambio medido la conserva porque es textura
                            # nueva; ni el no-op ni el fantasma la cogen.
                            # v5.1287: la compuerta de v5.1220 empareja centros
                            # de cara del resultado con los de la entrada y, si
                            # no empareja, restaura el rectangulo de la foto
                            # original en esas coordenadas. Con una postura
                            # nueva la cara real se mueve, se mide como nueva y
                            # el rectangulo que se pega encima es el contenido
                            # original de esa altura (log 2026-11-03 15:46: el
                            # poster tapo la cara de la mujer arrodillada).
                            added_face = (
                                (not no_op) and (not ghost)
                                and not body_full_frame
                                and not self._instruction_moves_people_position(
                                    edit_text, prompt,
                                )
                                and self._added_face_mask(
                                    img, output,
                                    detected_faces or source_faces,
                                ) is not None
                            )
                            if (multi_output is None
                                    and (no_op or ghost or added_face)
                                    and passes_used < max_passes
                                    and not (cancel_check and cancel_check())):
                                if body_full_frame:
                                    retry_prompt = fast_prompt
                                elif added_face:
                                    print(
                                        "[ImgEditor] Cara añadida por el modelo "
                                        "sin contrapartida en la foto; segundo "
                                        "intento Turbo con las mismas personas",
                                        flush=True,
                                    )
                                    retry_prompt = (
                                        "The previous edit painted a new face "
                                        "or person that is not in the input "
                                        "photo. The result must contain exactly "
                                        "the same people as the input: no face "
                                        "may be added, copied or duplicated. "
                                        f"Do this visible edit now: {edit_text}. "
                                        "Keep the pose and the framing, and "
                                        "leave every original person exactly "
                                        "where they are."
                                    )
                                elif ghost:
                                    print(
                                        "[ImgEditor] Resto fantasma del material "
                                        "original dentro de la zona cambiada; "
                                        "segundo intento Turbo con reemplazo "
                                        "completo (sin resto translúcido)",
                                        flush=True,
                                    )
                                    retry_prompt = (
                                        "The previous edit only faded the original "
                                        "content instead of replacing it, which "
                                        "leaves a translucent ghost of the "
                                        "original. Do this visible edit now: "
                                        f"{edit_text}. "
                                        "Fully replace the previous material: no "
                                        "translucent remnant of it may remain, "
                                        "the new content must be fully opaque. "
                                        "Keep the pose and the framing. "
                                        "Leave every other part of the photo "
                                        "exactly as it is."
                                    )
                                else:
                                    print(
                                        "[ImgEditor] Cambio casi nulo sobre la foto; "
                                        "segundo intento Turbo con la instrucción de refuerzo",
                                        flush=True,
                                    )
                                    if prompt_authority and authority_facts["pose"]:
                                        retry_prompt = (
                                            f"The input photo has not yet been changed. Do this visible edit now: {edit_text}. "
                                            "The requested pose or body change must be obvious. "
                                            "Do not keep the previous pose or the previous state of what was asked to change. "
                                            "Leave every other person as they are."
                                        )
                                    elif prompt_authority:
                                        retry_prompt = (
                                            f"The input photo has not yet been changed. Do this visible edit now: {edit_text}. "
                                            "Keep the pose and the framing. "
                                            "Do not keep the previous state of what was asked to change. "
                                            "Leave every other person as they are."
                                        )
                                    else:
                                        retry_prompt = (
                                            f"The input photo has not yet been changed. Do this visible edit now: {prompt}. "
                                            "The requested change must be obvious in the result. "
                                            "Preserve unrelated people, objects, anatomy and the camera view."
                                        )
                                if negative_prompt:
                                    retry_prompt += f" Avoid: {negative_prompt}."
                                retry_prompt += self._bald_recipe_tail(
                                    edit_text if prompt_authority else prompt
                                )
                                _retry_image = generation_image
                                if ghost and local_box is not None and output.size == img.size:
                                    # v5.1522: el reintento parte del resultado
                                    # ya rellenado (LaMa), no de la foto con el
                                    # objetivo: el modelo rellena fondo en vez
                                    # de redibujar a la persona eliminada.
                                    _retry_image = output.crop(local_box)
                                    if _retry_image.size != generation_image.size:
                                        _retry_image = _retry_image.resize(
                                            generation_image.size,
                                            Image.Resampling.LANCZOS,
                                        )
                                try:
                                    retry_result, retry_msg = self._generate_after_gpu_release(fast_client,
                                        image=_retry_image, prompt=retry_prompt,
                                        negative_prompt=negative_prompt,
                                        guidance_scale=1.0,
                                        seed=seed,
                                        prompt_authority=prompt_authority,
                                        preserve_frame=preserve_frame,
                                        mask_image=sampling_mask,
                                        keep_source_pixels=sampling_mask is not None,
                                        reference_image=vision_reference,
                                        lora_name=lora_name, lora_strength=lora_strength,
                                        progress_callback=progress_callback,
                                        cancel_check=cancel_check,
                                        **appearance_sample,
                                    )
                                except Exception as retry_error:
                                    retry_result, retry_msg = None, str(retry_error)
                                if retry_result is None:
                                    fast_msg = f"{fast_msg}; segundo intento falló: {retry_msg}"
                                    print(f"[ImgEditor] Segundo intento falló: {retry_msg}", flush=True)
                                if retry_result is not None:
                                    # v5.1517 (delta F1 revisor): el gasto se
                                    # descuenta YA, antes del pegado/refino de
                                    # este reintento (no al final: el dict es
                                    # la única fuente y el refino lee el dict).
                                    pass_budget["used"] = int(pass_budget.get("used", 0)) + 1
                                    passes_used = int(pass_budget["used"])
                                    output = retry_result.image.convert("RGB")
                                    if body_full_frame:
                                        output = output.resize(img.size, Image.Resampling.LANCZOS)
                                        if not self._body_frame_has_one_face(output):
                                            return img, "Cambio corporal no aplicado: reintento sin una sola cara confirmada; foto conservada | cumplimiento visual no verificado", None
                                    elif body_edit and subject_mask is not None:
                                        zone_box = (
                                            local_box
                                            if local_box is not None
                                            else (0, 0, img.size[0], img.size[1])
                                        )
                                        body_zone = self._body_paste_zone(
                                            img, output, subject_mask, body_request_region,
                                            [score_raw, edit_text], zone_box,
                                            faces=source_faces,
                                        )
                                        surface_finished = self._body_surface_finish(
                                            img, output, subject_mask, [score_raw, edit_text],
                                            zone_box, source_faces,
                                        )
                                        if surface_finished is not None:
                                            output = surface_finished
                                            body_zone = subject_mask
                                        else:
                                            output = (
                                                self._integrate_local_generation(
                                                    img, output, body_zone, zone_box,
                                                    keep_measured_mask=True,
                                                ) if body_zone is not None else img
                                            )
                                    elif local_box is not None:
                                        keep_request = bool(
                                            len(subject_passes) == 1
                                            and (
                                                subject_passes[0].get("measured_request")
                                                or subject_passes[0].get("deliver_region")
                                            )
                                        )
                                        output = self._integrate_local_generation(
                                            img, output, subject_mask, local_box,
                                            limit_mask=paste_limit,
                                            keep_measured_mask=keep_request,
                                            expand_head_support=bool(
                                                native_local_edit
                                                and len(subject_passes) == 1
                                                and subject_passes[0].get("head_appearance")
                                            ),
                                            source_faces=detected_faces or source_faces,
                                        )
                                    elif instruction_on_photo:
                                        output = self._integrate_local_generation(
                                            img, output, subject_mask,
                                            (0, 0, img.size[0], img.size[1]),
                                            keep_measured_mask=True,
                                        )
                                        if body_edit:
                                            body_zone = subject_mask
                                    elif body_edit and generation_mask is not None:
                                        output = self._integrate_local_generation(
                                            img, output, generation_mask,
                                            (0, 0, img.size[0], img.size[1]),
                                            keep_measured_mask=True,
                                        )
                                        body_zone = generation_mask
                                    # El retry también pega a escala ×N sobre
                                    # foto grande (log 01:22: x3.34 sin
                                    # refinar); el mismo zoom nativo que la
                                    # pasada principal le corresponde aquí.
                                    refine_subject = (
                                        body_zone
                                        if body_edit and body_zone is not None
                                        else subject_mask
                                    )
                                    if (local_box is not None and refine_subject is not None
                                            and (not native_local_edit or native_refine_enabled)):
                                        refined = self._second_focused_pass(
                                            fast_client, output, img,
                                            refine_subject, local_box, gen_size,
                                            fast_prompt, negative_prompt, seed,
                                            prompt_authority, preserve_frame,
                                            vision_reference, lora_name,
                                            lora_strength, appearance_sample,
                                            progress_callback, cancel_check,
                                        )
                                        passes_used = int(pass_budget.get("used", passes_used))
                                        if refined is not None:
                                            output = refined
                                            fast_msg = (
                                                f"{fast_msg}; refino focal de la zona medida"
                                            )
                                    elif native_local_edit and not native_refine_enabled:
                                        print(
                                            "[ImgEditor] Refino focal del reintento omitido: "
                                            "la edición local nativa conserva su pase",
                                            flush=True,
                                        )
                                    # v5.1220: si el retry vuelve a pintar la
                                    # misma cara, esa región se restaura de
                                    # la foto original: una foto no gana
                                    # personas por un defecto del modelo.
                                    leftover_face = (
                                        self._added_face_mask(
                                            img, output,
                                            detected_faces or source_faces,
                                        )
                                        if not body_full_frame and not self._instruction_moves_people_position(
                                            edit_text, prompt,
                                        )
                                        else None
                                    )
                                    if (leftover_face is not None
                                            and output.size == img.size):
                                        output = Image.composite(
                                            img, output, leftover_face,
                                        )
                                        fast_msg = (
                                            f"{fast_msg}; cara añadida "
                                            "restaurada de la foto original"
                                        )
                                        print(
                                            "[ImgEditor] El segundo intento "
                                            "conserva una cara añadida; esa "
                                            "región se restaura de la foto "
                                            "original",
                                            flush=True,
                                        )
                                    fast_msg = f"{fast_msg}; segundo intento: {retry_msg}"
                                    print(f"[ImgEditor] Segundo intento aplicado: {retry_msg}", flush=True)
                                    no_op = self._edit_is_nearly_unchanged(img, output)
                            elif (multi_output is None
                                    and (no_op or ghost or added_face)):
                                # v5.1357 (P3): el tope de pasadas se alcanzó;
                                # no se alarga la espera. El resultado se
                                # entrega y el log dice que no se verificó.
                                print(
                                    f"[ImgEditor] Tope de {max_passes} pasadas "
                                    "alcanzado: se entrega el resultado sin más "
                                    "reintentos",
                                    flush=True,
                                )
                                if body_edit and body_zone is None:
                                    fast_msg = (
                                        f"{fast_msg}; «{edit_text}» sin cambio "
                                        "medido en la zona pedida"
                                    )
                                    print(
                                        "[ImgEditor] Cuerpo: sin cambio medido "
                                        "en la zona pedida tras el reintento",
                                        flush=True,
                                    )
                            if no_op:
                                self._last_instruction_compliance = {
                                    "compliant": False,
                                    "source": "visual_change",
                                    "detail": "El edit generativo apenas cambió la imagen",
                                }
                            if quality_hybrid:
                                from roop.img_editor.top_tier_finish import run_quality_enhance_after_edit
                                output, finish_note, quality_analysis = run_quality_enhance_after_edit(
                                    output, img, enhance_tier=enhance_tier,
                                    use_generative=False,
                                    preserve_faces=bool(quality_preserve_faces),
                                    progress_callback=progress_callback,
                                    cancel_check=cancel_check,
                                    quality_steps=quality_steps,
                                )
                                self._last_quality_analysis = quality_analysis
                                if cancel_check and cancel_check():
                                    return None, "Cancelado", None
                                pov_warning = (
                                    " | POV no verificado: el modelo puede conservar el ángulo original"
                                    if explicit_viewpoint_request else ""
                                )
                                print(f"[ImgEditor] Calidad con prompt: Turbo + acabado clásico{pov_warning}", flush=True)
                                no_op_warning = (
                                    " | cambio solicitado apenas visible"
                                    if no_op else " | cumplimiento visual no verificado"
                                )
                                authority_note = f" | {frame_note}" if frame_note else ""
                                ok, reason = self._validate_visual_edit(img, output, prompt)
                                if not ok:
                                    print(f"[ImgEditor] Validación visual falló en LongCat directo: {reason}", flush=True)
                                    if "sin cambio real" in reason:
                                        no_op_warning = " | cambio solicitado apenas visible (sin cambio real)"
                                    else:
                                        no_op_warning = f" | ADVERTENCIA: {reason}"
                                else:
                                    # v5.1357 (P13): el acabado puede cambiar la
                                    # foto y aun así el pedido NO se cumplió
                                    # (el generativo apenas movió nada). El
                                    # aviso del cambio pedible no se pierde
                                    # debajo del «validación visual aprobada».
                                    no_op_warning = (
                                        " | validación visual aprobada, pero el "
                                        "cambio solicitado apenas visible"
                                        if no_op else " | validación visual aprobada"
                                    )
                                _removal_zone = locals().get("subject_mask")
                                if _removal_zone is None:
                                    _removal_zone = locals().get("final_mask")
                                _removal_left = self._measured_removal_left(
                                    img, output, score_raw, edit_text, _removal_zone,
                                )
                                if _removal_left:
                                    # v5.1543: se entrega la imagen generada
                                    # con aviso explícito, nunca como OK. El
                                    # bloqueo devolviendo la original dejaba
                                    # el editor sin editar (logs 2026-12-10:
                                    # ciclos repetidos hasta agotar presupuesto).
                                    self._last_instruction_compliance = {
                                        "compliant": False,
                                        "source": "measured_removal",
                                        "detail": (
                                            f"el objetivo «{_removal_left}» sigue "
                                            "medido en la foto"
                                        ),
                                    }
                                    no_op_warning = (
                                        f" | Aviso: el objetivo «{_removal_left}» "
                                        "sigue medido en la foto "
                                        "(cumplimiento visual no verificado)"
                                    )
                                return output, f"{fast_msg} | Turbo + {finish_note}{authority_note}{no_op_warning}{pov_warning}", None
                        if prompt_authority:
                            no_op = self._edit_is_nearly_unchanged(img, output)
                            if no_op:
                                self._last_instruction_compliance = {
                                    "compliant": False,
                                    "source": "visual_change",
                                    "detail": "El edit generativo apenas cambió la imagen",
                                }
                        if output.size != img.size:
                            output = output.resize(img.size, Image.Resampling.LANCZOS)
                        warning = (
                            " | POV no verificado: el modelo puede conservar el ángulo original"
                            if explicit_viewpoint_request else ""
                        )
                        if prompt_authority:
                            no_op_warning = (
                                " | cambio solicitado apenas visible"
                                if no_op else " | cumplimiento visual no verificado"
                            )
                            # v5.1446: esta ruta también mide el cambio pedido
                            # antes de entregar. Antes se saltaba y la foto se
                            # entregaba con «cumplimiento visual no verificado»
                            # sin decir qué falló.
                            try:
                                _mv_zone = locals().get("subject_mask")
                                if _mv_zone is None:
                                    _mv_zone = locals().get("final_mask")
                                _mv = (
                                    self._measure_requested_change(
                                        img, output, prompt_raw, prompt,
                                        _mv_zone,
                                    )
                                    if _mv_zone is not None else None
                                )
                                if _mv is not None and not _mv.get("ok"):
                                    _unmet = _mv.get("unmet") or "cambio no medido"
                                    no_op_warning = f" | Aviso: {_unmet}"
                                    print(
                                        "[ImgEditor] Verificación medida: NO cumple "
                                        f"({_unmet})", flush=True,
                                    )
                            except Exception as _mv_exc:
                                print(
                                    "[ImgEditor] Verificación medida omitida: "
                                    f"{_mv_exc}", flush=True,
                                )
                            _removal_zone = locals().get("subject_mask")
                            if _removal_zone is None:
                                _removal_zone = locals().get("final_mask")
                            _removal_left = self._measured_removal_left(
                                img, output, score_raw, edit_text, _removal_zone,
                            )
                            if _removal_left:
                                # v5.1543: aviso medido en la nota y entrega
                                # de la imagen generada (sin OK falso); ver
                                # la ruta de calidad arriba.
                                self._last_instruction_compliance = {
                                    "compliant": False,
                                    "source": "measured_removal",
                                    "detail": (
                                        f"el objetivo «{_removal_left}» sigue "
                                        "medido en la foto"
                                    ),
                                }
                                no_op_warning = (
                                    f" | Aviso: el objetivo «{_removal_left}» "
                                    "sigue medido en la foto "
                                    "(cumplimiento visual no verificado)"
                                )
                            print(
                                f"[ImgEditor] {frame_note}{no_op_warning}{warning}",
                                flush=True,
                            )
                            return (output,
                                    f"{fast_msg} | {frame_note}{no_op_warning}{warning}",
                                    None)
                        print(f"[ImgEditor] Prompt traducido enviado a Turbo; cumplimiento visual no verificado{warning}", flush=True)
                        return (output,
                                f"{fast_msg} | prompt traducido enviado a Turbo; cumplimiento visual no verificado{warning}",
                                None)
                    fast_failure = fast_msg
                else:
                    fast_failure = load_msg
                    print(f"[ImgEditor] Ruta rápida no cargada: {load_msg}", flush=True)
            except Exception as fast_error:
                fast_failure = str(fast_error)
                print(f"[ImgEditor] Ruta rápida falló: {fast_error}", flush=True)
            if cancel_check and cancel_check():
                return None, "Cancelado", None
            # The user chose Turbo. A failed upload or inference is not
            # permission to load the slower Full model through the legacy path.
            return None, f"Turbo no pudo aplicar la edición: {fast_failure}", None

        if engine == "flux_dev_abliterated":
            vram = get_vram_gb()
            if 0 < vram <= 8:
                print(f"[ImgEditor] VRAM={vram}GB detectada. Flux Dev puede ser lento o fallar.")
        elif engine == "qwen_edit":
            pass

        img_description = ""  # DELIBERADAMENTE vacío: no usamos descripciones generativas de imagen (evita alucinaciones). El análisis es texto-del-prompt + preservación fuerte.

        structural_score = 0.0
        high_structural = False
        structural_bias = "neutral"
        body_transform_intensity = 0.0
        body_direction = "change"
        background_focus = False
        appearance_score = 0.0
        if quality_only:
            mag_suggested = 0.35
            mask_target = "subject"
            axis_scores = {}
            is_global = True
            # v5.1131b — inicializar flags de detección aquí también: los checks
            # posteriores (`if angle_change and not quality_only:`) evalúan
            # angle_change PRIMERO en el `and` → UnboundLocalError en modo
            # calidad sin prompt (log 15:14, crash x2 en tier hd/4k).
            angle_change = False
            pose_change = False
        elif use_semantic:
            try:
                nlp = self._get_semantic_analyzer(full_ai=False)
                mag_suggested = nlp.get_magnitude(prompt)
                mask_target = nlp.detect_target(prompt)
                axis_scores = nlp.get_axis_scores(prompt) if hasattr(nlp, "get_axis_scores") else {}
                # La descripción del referente identifica a quién editar; no
                # pide cambiar su prenda, postura ni estructura. Medir ese eje
                # sobre el predicado solicitado, igual que el gate de cámara.
                _semantic_change_scope = self._requested_change_scope(prompt)
                _structural_axes = (nlp.get_axis_scores(_semantic_change_scope)
                                    if hasattr(nlp, "get_axis_scores") else {})
                try:
                    appearance_score = float(nlp.score_concepts(prompt).get("attribute_appearance", 0.0))
                except Exception:
                    appearance_score = 0.0
                structural_score = float(_structural_axes.get("structural", 0.0))
                if hasattr(nlp, "get_body_transform_intensity"):
                    body_transform_intensity = float(nlp.get_body_transform_intensity(prompt))
                if hasattr(nlp, "get_body_direction"):
                    body_direction = str(nlp.get_body_direction(prompt))
                if hasattr(nlp, "is_structural_dominant"):
                    high_structural = nlp.is_structural_dominant(_semantic_change_scope)
                else:
                    struct_thresh = getattr(nlp, "STRUCTURAL_SIGNAL_THRESHOLD", 0.06)
                    high_structural = structural_score > struct_thresh
                if hasattr(nlp, "get_structural_bias"):
                    structural_bias = nlp.get_structural_bias(_semantic_change_scope)
                if (mask_target in ("face", "hair") and structural_bias == "neutral"
                        and float(_structural_axes.get("attribute", 0.0)) > structural_score):
                    # Señal estructural incidental en un cambio de apariencia:
                    # manda el eje medido dominante. Una mención a las otras
                    # personas no autoriza regenerarlas para editar el pelo.
                    high_structural = False
                background_focus = (
                    mask_target == "background" and structural_bias == "neutral"
                )
                is_global = (
                    not background_focus
                    and (
                        high_structural
                        or (mask_target == "subject" and mag_suggested < 0.45)
                    )
                )
                print(
                    f"[ImgEditor] Semantic: Magnitude={mag_suggested:.2f}, Target={mask_target}, "
                    f"Structural={structural_score:.2f}, Bias={structural_bias}, "
                    f"BodyTransform={body_transform_intensity:.2f}, Appearance={appearance_score:.2f}"
                    + (", BackgroundFocus=True" if background_focus else "")
                )
                # The raw-language axis is measured independently because
                # translation can weaken posture evidence.
                _raw_change_scope = self._requested_change_scope(prompt_raw)
                try:
                    _raw_axes = nlp.get_axis_scores(_raw_change_scope) if hasattr(nlp, "get_axis_scores") else {}
                    _raw_pose = float((_raw_axes or {}).get("pose", 0.0))
                    try:
                        axis_scores["pose"] = max(float(axis_scores.get("pose", 0.0)), _raw_pose)
                    except Exception:
                        pass
                except Exception:
                    _raw_pose = 0.0
                try:
                    angle_change = self._explicit_viewpoint_request(
                        prompt_raw, prompt,
                    )
                    if angle_change:
                        print(
                            "[ImgEditor] Cambio de cámara medido → regeneración + FacePreserver",
                            flush=True,
                        )
                    _raw_structural = float((_raw_axes or {}).get("structural", 0.0))
                    _raw_attribute = float((_raw_axes or {}).get("attribute", 0.0))
                    # The pose concept must lead the other measured axes; a
                    # shared verb alone is not evidence of a new posture.
                    _pose_leads = bool(
                        _raw_pose >= 0.20
                        and _raw_pose >= 1.25 * max(_raw_structural, _raw_attribute)
                    )
                    pose_change = _pose_leads
                    if pose_change:
                        print(
                            f"[ImgEditor] Cambio de postura medido "
                            f"(pose={_raw_pose:.2f} vs "
                            f"structural={_raw_structural:.2f}/attribute={_raw_attribute:.2f}) "
                            "→ regeneración sin ancla",
                            flush=True,
                        )
                except Exception:
                    angle_change = False
                    pose_change = False
            except Exception as e:
                print(f"[NLP] Error en análisis semántico: {e}. Usando fallback.")
                mag_suggested = 0.58
                mask_target = "subject"
                structural_score = 0.0
                high_structural = False
                structural_bias = "neutral"
                axis_scores = {}
                background_focus = False
                is_global = True
                angle_change = False
                pose_change = False
        else:
            mag_suggested = 0.58
            mask_target = "subject"
            structural_score = 0.0
            high_structural = False
            structural_bias = "neutral"
            axis_scores = {}
            background_focus = False
            is_global = True
            angle_change = False
            pose_change = False
            print("[ImgEditor] Análisis semántico desactivado — params por defecto")

        body_transform = (
            not quality_only
            and body_transform_intensity >= 0.08
            and mag_suggested >= 0.52
        )
        # A weak body signal inside an independently grounded clause describes
        # a local appearance change. Reserve whole-frame body regeneration for
        # strong transformations; otherwise the other people lose detail.
        _weak_compound_body = bool(
            body_transform and _compound_depth > 0
            and _compound_region_hint.strip()
            and body_transform_intensity < 0.30
        )
        if _weak_compound_body:
            body_transform = False
            print(
                f"[ImgEditor] Cambio corporal débil ({body_transform_intensity:.2f}) "
                "en cláusula localizada: edición de la región, no de toda la foto",
                flush=True,
            )
        # v5.1127 — SEÑAL CERO = SEÑAL (estructural, sin vocabulario): el analyzer
        # es un solapador token↔concepto. Cualquier palabra fuera de sus conceptos
        # ('calvo', 'ponle melen', la que sea) puntúa 0 en TODOS los ejes →
        # mag cae al floor 0.50 → klein EDIT (copy machine: no ejecuta y encima
        # deriva identidad, log 12:11). Pero 'cero señal semántica + frase con
        # verbo/atributo' NO es un pedido débil: es un pedido que el vocabulario
        # del analyzer no cubre. El resto del pipeline SÍ sabrá qué hacer si el
        # modelo ejecuta. Régimen fuerte para el sujeto (global, sin ancla).
        # quality_only/structural/pose/POV quedan excluidos (tienen señal propia).
        _zero_signal = (
            not quality_only
            and float(body_transform_intensity) <= 0.0
            and not high_structural
            and not angle_change
            and not pose_change
            and mag_suggested <= 0.55
            and len((prompt_raw or "").split()) >= 2
        )
        if _zero_signal:
            mag_suggested = 0.90
            is_global = True
            background_focus = False
            mask_target = "subject"
            print("[ImgEditor] Señal semántica CERO (fuera de conceptos): régimen fuerte para el sujeto (mag=0.90, global, sin ancla)", flush=True)
        if body_transform:
            mag_suggested = max(mag_suggested, 0.68 + body_transform_intensity * 0.12)
            # v5.1244 — sin selección, un uncover sin postura ni cámara ya
            # tuvo su pasada (la persona que nombra el prompt). Llegar aquí
            # es el fallo de las 00:52: mask=global y otra foto. No se carga
            # el rewriter ni se muestrea un marco nuevo.
            if (
                str(body_direction).lower() == "uncover"
                and not pose_change and not angle_change
                and mask_image is None
                and _compound_depth == 0
                and not getattr(self, "_last_described_subject_skip", None)
            ):
                print(
                    "[ImgEditor] Cambio corporal sin selección: el marco no "
                    "se reinterpreta; se conserva la foto",
                    flush=True,
                )
                return img, (
                    "Sin selección: el cambio corporal no se colocó en una "
                    "persona; se conserva la foto"
                ), None
            is_global = True
            background_focus = False
        # POV/ángulo: forzar regeneración global (la vista no existe, debe alucinarse)
        if angle_change and not quality_only:
            mag_suggested = max(mag_suggested, 0.85)
            is_global = True
            background_focus = False
            print("[ImgEditor] POV: mag≥0.85 + global forzado (vista nueva)", flush=True)
        # Postura: el cuerpo destino TAMPOCO existe en la fuente. El modo EDIT
        # con ancla conserva la pose y el cambio NUNCA ocurre (log 12:56:
        # 'DEBE ESTAR DE RODILLAS' → klein+mask = misma pose). Mismo régimen
        # que POV. Body manda si hay señal corporal real (compuesto).
        if pose_change and not quality_only and not body_transform:
            mag_suggested = max(mag_suggested, 0.85)
            is_global = True
            background_focus = False
            print("[ImgEditor] POSE: mag≥0.85 + global forzado (postura nueva)", flush=True)
        # body_transform se decide exclusivamente con la señal corporal mínima
        # de arriba (>=0.08). La antigua promoción por magnitud alta convertía
        # ajustes de fondo/ambiente en body edits y podía cambiar de LongCat a
        # Kontext entre dos peticiones, obligando a una recarga de varios minutos.
        if angle_change and not quality_only and not body_transform:
            print("[ImgEditor] POV puro (sin señal corporal): body_transform NO forzado — regeneración de vista con img2img fuerte", flush=True)
        elif pose_change and not quality_only and not body_transform:
            print("[ImgEditor] POSE puro (sin señal corporal): body_transform NO forzado — regeneración de postura con img2img fuerte", flush=True)
        elif not quality_only:
            background_focus = (
                mask_target == "background"
                and structural_bias == "neutral"
                and not body_transform
            )
            if background_focus:
                is_global = False

        quality_anchors = [
            "improve quality sharpness detail resolution clarity enhance deblur upscale",
            "mejorar calidad nitidez detalle sharper mejorar color realzar ultra realista hiperrealista",
            "better colors vibrant lighting higher detail photographic quality",
            "desposterizar posterización posterization natural skin texture remove artifacts photographic realism",
        ]
        prompt_lower = prompt.lower()
        has_quality_request = self._light_score(prompt_lower, quality_anchors) > 0.03
        # La petición de calidad MEDIDA en el texto. `has_quality_request` se
        # contamina después (análisis: `has_quality_request or quality_enhance`)
        # para las cláusulas de prompt del híbrido; el ENRUTADO (force_global)
        # no debe derivar a global toda instrucción solo porque el Modo
        # Calidad está activo (log 2026-11-11: «el hombre debe ser calvo» con
        # híbrido fue a global, identidad 0,92→0,81, en vez de su ruta focal).
        _measured_quality_request = has_quality_request

        env_anchors = [
            "entorno", "environment", "fondo", "background", "escena", "scenery",
            "paisaje", "ambiente", "surroundings", "landscape",
        ]
        bg_in_prompt = self._light_score(prompt_lower, env_anchors) > 0.04
        subject_scene_anchors = [
            "personajes", "personas", "characters", "people", "sujetos", "subjects",
            "personaje", "persona", "cuerpos", "bodies", "caras", "faces", "figuras",
        ]
        subject_in_prompt = self._light_score(prompt_lower, subject_scene_anchors) > 0.03
        global_scene_realism = (
            bg_in_prompt and subject_in_prompt and has_quality_request and quality_hybrid
        )
        if global_scene_realism and not quality_only:
            background_focus = False
            is_global = True
            mask_target = "subject"
            high_structural = False
            structural_bias = "neutral"
            mag_suggested = min(mag_suggested, 0.52)
            print(
                "[ImgEditor] Fondo + personajes realismo → edición global de escena + TOP "
                "(no solo fondo, no structural add)"
            )
        elif bg_in_prompt and quality_hybrid and not quality_only:
            mask_target = "background"
            background_focus = True
            is_global = False

        quality_primary = False
        if quality_style == "solo_mejora" and quality_hybrid:
            if bg_in_prompt:
                mask_target = "background"
                background_focus = True
                is_global = False
                print(
                    "[ImgEditor] Prompt pide fondo/entorno → edit de fondo + TOP "
                    "(«Solo mejora» no aplica a cambios de escena)"
                )
            else:
                quality_primary = True
                mag_suggested = min(mag_suggested, 0.42)
                is_global = True
                print(
                    "[ImgEditor] Modo solo mejora (UI) → pipeline TOP clásico "
                    "(sin edit LongCat fuerte)"
                )
        elif quality_style == "hibrido":
            quality_primary = False
            if quality_hybrid:
                print("[ImgEditor] Modo híbrido forzado (UI) → edit + mejora TOP")
        elif (
            quality_hybrid
            and has_quality_request
            and not body_transform
            and not high_structural
            and not background_focus
            and not bg_in_prompt
        ):
            nlp = self._get_semantic_analyzer(full_ai=False)
            if hasattr(nlp, "is_quality_dominant") and nlp.is_quality_dominant(prompt):
                quality_primary = True
                mag_suggested = min(mag_suggested, 0.42)
                is_global = True
                print(
                    "[ImgEditor] Híbrido calidad-primaria (auto) → pipeline TOP clásico "
                    "(sin edit LongCat fuerte; evita sobre-procesar)"
                )

        if quality_hybrid and not quality_only and bg_in_prompt and not global_scene_realism:
            print(
                "[ImgEditor] Híbrido fondo/entorno → edit focal de fondo + TOP "
                "(personas preservadas)"
            )
        elif (
            quality_hybrid
            and not quality_only
            and not quality_primary
            and has_quality_request
            and not body_transform
            and not background_focus
        ):
            is_global = True
            print(
                "[ImgEditor] Híbrido calidad → edición global "
                "(sin máscara, evita costuras)"
            )

        rewrote = False
        requires_scene_regeneration = False
        multi_region_edit = False
        affected_regions = []
        rw_subject = ""
        # Texto pre-rewriter (intacto) por si el rewrite hay que descartarlo.
        prompt_pre_rewrite = prompt
        # v5.1127b — target DETERMINISTA (pre-rewriter) para el gate de abajo.
        _det_target_pre = mask_target
        _det_structural_pre = bool(high_structural)
        # v5.1630 - si el texto del rewriter se va a descartar (entrada no
        # ingles), no se carga el modelo del rewriter.
        _skip_rewrite_load = self._discard_rewrite_text(
            prompt_raw, body_direction, engine,
        )
        if use_rewriter and not quality_only and not quality_hybrid and prompt:
            prompt, mag_suggested, rw_target, rw_global, rewrote, rw_scene_regeneration, rw_regions, rw_subject = self._apply_prompt_rewriter(
                prompt,
                img_context=img_description,
                magnitude=mag_suggested,
                body_transform=body_transform,
                allow_load=not _skip_rewrite_load,
            )
            if rewrote:
                # El plan de regiones es el único referente visual concreto que
                # entrega el rewriter. Debe sobrevivir hasta la construcción de
                # la máscara focal; antes se imprimía correctamente pero se
                # perdía aquí y CLIPSeg recibía el genérico "subject".
                affected_regions = list(rw_regions or [])
                # v5.1127 — el LLM 0.5B es INESTABLE: la misma frase ('the boy is
                # bald') dio mag=0.9 (log 11:37) y mag=0.1 + target=background
                # (log 12:11). El routing no puede depender de su humor. Si el
                # analyzer determinista NO vio señal (_zero_signal), el rewriter
                # no puede ABAJAR el régimen (mag ya está en 0.90 desde el bloque
                # anterior y _apply_prompt_rewriter toma max) ni redirigir a
                # background (el 0.5B alucina targets).
                if _zero_signal:
                    rw_target = "subject"
                    rw_global = True
                if rw_target in ("subject", "background", "clothes", "face", "hair"):
                    # v5.1127b — el 0.5B alucina targets (log 12:11: 'the boy is
                    # bald' → background = copy machine de fondo). El analyzer
                    # determinista ya decidió el target con scores: si dijo
                    # subject SIN señal structural, el LLM no puede redirigir a
                    # background. En la dirección contraria (LLM dice subject,
                    # analyzer fondo) tampoco hay redirección a la inversa:
                    # gana el determinista salvo señal structural.
                    if rw_target != _det_target_pre and not _det_structural_pre and _det_target_pre != "background":
                        rw_target = _det_target_pre
                    mask_target = rw_target
                    background_focus = mask_target == "background" and not body_transform
                if rw_global or high_structural:
                    is_global = True
                    background_focus = False
                if rw_scene_regeneration:
                    # Clasificación semántica del LLM: la geometría de partida no
                    # puede conservarse. Reutilizamos el régimen pose/POV ya
                    # probado (Full + bypass) sin inspeccionar palabras del prompt.
                    requires_scene_regeneration = True
                    pose_change = True
                    is_global = True
                    background_focus = False
                    print("[ImgEditor] Rewriter semántico: recomposición de escena requerida → Full sin ancla", flush=True)
                # Kontext edits the whole reference from the complete prompt.
                # Splitting its instruction into grounded subedits can omit a
                # clause whose requested state is not present in the source.
                if (_compound_depth == 0 and mask_image is None
                        and engine != "kontext"):
                    # Una única muestra global de LongCat sobre varios destinos
                    # cambió toda la foto sin obedecer ninguno (run 23:18 del 22-sep).
                    # Separar cláusulas independientes cuando se puedan asignar
                    # visualmente. Si el plan falla, conservar la instrucción
                    # completa y dejar que la ruta normal intente generarla.
                    aligned = self._align_compound_regions(
                        prompt_pre_rewrite, rw_regions, rw_subject
                    )
                    if len(aligned) >= 2:
                        print(f"[ImgEditor] Plan multi-región localizado: {aligned}", flush=True)
                        current = img
                        completed = 0
                        skipped = []
                        clause_warnings = []
                        last_mask = None
                        for clause_index, (clause, region_hint) in enumerate(aligned, 1):
                            if cancel_check and cancel_check():
                                return (current if completed else None), "Cancelado", last_mask
                            edited, clause_msg, clause_mask = self.generate_intelligent(
                                image=current, prompt=clause, negative_prompt=negative_prompt,
                                num_inference_steps=num_inference_steps,
                                guidance_scale=guidance_scale, seed=seed,
                                use_rewriter=use_rewriter, use_semantic=use_semantic,
                                ref_metadata=ref_metadata, engine=engine,
                                enhance_faces=False, lora_name=lora_name,
                                lora_strength=lora_strength, denoise=denoise,
                                progress_callback=progress_callback, auto_upscale=False,
                                quality_mode=False, enhance_tier=enhance_tier,
                                face_preserve=face_preserve, cancel_check=cancel_check,
                                _compound_depth=1,
                                _compound_region_hint=str(region_hint or ""),
                            )
                            if edited is None:
                                note = f"Edición parcial ({completed}/{len(aligned)} regiones): {clause_msg}"
                                print(f"[ImgEditor] {note}", flush=True)
                                return (current if completed else None), note, last_mask
                            if clause_msg.startswith("Omitida:"):
                                skipped.append(clause)
                                print(f"[ImgEditor] {clause_msg}", flush=True)
                                continue
                            for part in str(clause_msg).split(" | "):
                                part = part.strip()
                                if part.startswith("Aviso") or part.startswith("Verificación visual: no confirmada"):
                                    clause_warnings.append(f"cláusula {clause_index}: {part}")
                            current, last_mask = edited, clause_mask
                            completed += 1
                        if completed == 0:
                            # v5.1578 — ninguna clausula se ejecuto (todas
                            # omitidas sin mascara segura): devolver la foto
                            # intacta como si fuera el resultado es un no-op
                            # silencioso. Medido 2026-12-15 13:21 («mas delgada
                            # y top sin manga»): ambas subediciones omitidas y
                            # cero generaciones. La instruccion completa sigue
                            # por la ruta normal, que decide con su sujeto.
                            print(
                                "[ImgEditor] Plan multi-región sin ninguna "
                                "cláusula ejecutada: se continúa con la "
                                "instrucción completa por la ruta normal",
                                flush=True,
                            )
                        else:
                            note = f"Edición localizada de {completed}/{len(aligned)} regiones completada"
                            if skipped:
                                note += f" | {len(skipped)} región(es) sin máscara segura, conservadas sin cambios"
                            if clause_warnings:
                                note += " | " + " | ".join(clause_warnings)
                            try:
                                from roop.img_editor.instruction_verifier import get_instruction_verifier
                                verification = get_instruction_verifier().verify(current, prompt_pre_rewrite)
                                self._last_instruction_compliance = verification
                                if verification.get("compliant") is False:
                                    note += " | Verificación del conjunto: no confirmada"
                            except Exception as verify_error:
                                print(f"[ImgEditor] Verificación del conjunto omitida: {verify_error}", flush=True)
                            return current, note, last_mask
                    if len(rw_regions) >= 2:
                        # The small rewriter sometimes labels an appearance
                        # attribute as a second visual region ("man", "bald").
                        # A single clause with one grounded subject is still
                        # one local edit, not a compound whole-frame request.
                        _single_subject = (
                            self._leading_visual_subject(prompt_pre_rewrite, rw_subject)
                            if (not self._split_compound_instruction(prompt_pre_rewrite)
                                and appearance_score >= 0.08
                                and mask_target in ("subject", "face", "hair")
                                and not body_transform and not high_structural
                                and not angle_change and not pose_change)
                            else ""
                        )
                        if _single_subject:
                            affected_regions = [_single_subject]
                            is_global = False
                            print(
                                f"[ImgEditor] Atributos del rewriter descartados como regiones; "
                                f"edición focal de {_single_subject}", flush=True,
                            )
                        else:
                            print(
                                "[ImgEditor] Plan multi-región no separable; "
                                "continuando con la instrucción completa por la ruta normal "
                                f"(regiones={rw_regions})",
                                flush=True,
                            )
                            # Las regiones del plan no describen un único destino.
                            # Evitar que el fallback de una cara limite toda la
                            # instrucción compuesta a una máscara facial.
                            is_global = True
                            background_focus = False
                if mag_suggested >= 0.55:
                    quality_primary = False
                # body_transform is exclusively an image+semantic property.  A
                # text-only rewriter must not recategorise an ordinary edit as a
                # body regeneration merely because it emitted a large scalar.

            # v5.1110: si el usuario escribió en otro idioma, el TEXTO
            # reescrito se descarta SIEMPRE (el 0.5B mangla/omite mitades al
            # traducir: logs 11:40, 11:57, 12:12) pero mag/target se
            # conservan. Se usa el traducido intacto (mappings + MyMemory),
            # que ya es inglés completo. Ver método.
            # El idioma se mira en prompt_raw: el texto ya traducido-local
            # (mezclado) puede colar como "inglés" aunque la API fallara.
            if rewrote and (engine == "kontext" or self._discard_rewrite_text(prompt_raw, body_direction, engine)):
                if (engine != "kontext"
                        and self._rewriter_repairs_short_translation(prompt_pre_rewrite, prompt, prompt_raw)):
                    print(
                        "[ImgEditor] Rewrite-text aceptado: reparó token dañado en una instrucción breve "
                        "sin perder contenido",
                        flush=True,
                    )
                else:
                    print("[ImgEditor] Texto del rewriter descartado: instrucción traducida completa intacta", flush=True)
                    prompt = prompt_pre_rewrite
            if rewrote and _compound_depth > 0:
                # El plan de regiones sí es útil, pero el 0.5B amplificó una
                # petición de color hasta "no texture left". Cada pase conserva
                # la cláusula exacta que el usuario pidió.
                prompt = prompt_pre_rewrite
                print("[ImgEditor] Subedición: texto original de la cláusula conservado", flush=True)

        if _compound_depth > 0 and _compound_region_hint.strip():
            # El plan global ya identificó una región por cláusula. Un segundo
            # pase del LLM pequeño puede olvidar esa región (incluso devolver []),
            # pero no debe convertir por ello el pase local en una edición global.
            affected_regions = [_compound_region_hint.strip()]
            is_global = False
            print(f"[ImgEditor] Región heredada del plan compuesto: {affected_regions[0]}", flush=True)

        if (
            _compound_depth == 0
            and not affected_regions
            and not quality_only
            and not quality_hybrid
            and not is_global
            and not body_transform
            and not high_structural
            and not angle_change
            and not pose_change
            and mask_target in ("subject", "face", "hair")
        ):
            # The planner has repeatedly returned regions=[] for a single
            # person's edit. Query the subject named in the intact translated
            # instruction, then measure it on the photo with the existing
            # coverage and face gates before forcing that region.
            # v5.1639 — vale para cualquier edición local del sujeto (no solo
            # apariencia con magnitud alta): la región textual se acepta solo
            # si el segmentador encuentra persona(s) en la foto; si no se mide,
            # no se fuerza y sigue la ruta normal.
            grounded_subject = self._leading_visual_subject(prompt_pre_rewrite, rw_subject)
            if grounded_subject:
                measured_subjects = []
                try:
                    measured_subjects = self._measured_subject_passes(
                        img, prompt_pre_rewrite, prompt,
                        detected_faces if detected_faces is not None else source_faces,
                        detected_faces=detected_faces,
                    )
                except Exception as measure_error:
                    print(
                        "[ImgEditor] Medida del sujeto textual omitida: "
                        f"{measure_error}", flush=True,
                    )
                if measured_subjects:
                    affected_regions = [grounded_subject]
                    print(
                        "[ImgEditor] Región omitida por el rewriter; sujeto "
                        f"textual medido: {grounded_subject} "
                        f"({len(measured_subjects)} grupo(s), cobertura="
                        + ", ".join(
                            f"{float(group.get('coverage', 0.0)):.1%}"
                            for group in measured_subjects)
                        + ")",
                        flush=True,
                    )
                else:
                    print(
                        "[ImgEditor] Región omitida por el rewriter; el sujeto "
                        f"textual «{grounded_subject}» no se midió en la foto; "
                        "sin región forzada",
                        flush=True,
                    )

        # Calidad pura no es una edición: debe conservar cada píxel de contenido
        # salvo las operaciones clásicas de restauración.  El pase LongCat se
        # desactivó para este camino porque puede reinterpretar caras/objetos y,
        # además, cargar el modelo pesado hacía que la siguiente edición pagase
        # un coste de VRAM innecesario.  El híbrido mantiene el pulido generativo
        # salvo que el llamador lo desactive explícitamente.
        quality_generation_enabled = bool(
            quality_hybrid
            and not quality_primary
            and quality_use_generative is not False
            # The edit itself has already run LongCat. A second LongCat polish
            # reloads the model and may change requested content. Keep it only
            # when the caller explicitly asks for that extra generative pass.
            and (quality_use_generative is True
                 or engine not in ("longcat", "imagine", "longcat_full"))
        )
        if quality_only or quality_primary:
            print(
                "[ImgEditor] Calidad pura: pipeline clásico medido, sin LongCat ni edición de contenido",
                flush=True,
            )

        analysis = {
            "prompt": prompt,
            "magnitude": mag_suggested,
            "mask_target": mask_target,
            "is_global": is_global,
            "quality_only": quality_only,
            "quality_enhance": quality_enhance,
            "quality_hybrid": quality_hybrid,
            "quality_primary": quality_primary,
            "quality_enhance_style": quality_style,
            "quality_use_generative": quality_generation_enabled,
            "quality_preserve_faces": bool(quality_preserve_faces),
            "quality_steps": quality_steps,
            "has_quality_request": has_quality_request or quality_enhance,
            "enhance_tier": enhance_tier,
            "structural_score": structural_score,
            "high_structural": high_structural,
            "structural_bias": structural_bias,
            "angle_change": angle_change,
            "pose_change": pose_change,
            "requires_scene_regeneration": requires_scene_regeneration,
            "multi_region_edit": multi_region_edit,
            "affected_regions": affected_regions,
            "appearance_score": appearance_score,
            "axis_scores": axis_scores,
            "body_transform_intensity": body_transform_intensity,
            "body_transform": body_transform,
            "body_direction": body_direction,
            "background_focus": background_focus,
            "global_scene_realism": global_scene_realism,
        }

        # 3. Resolución de Parámetros basada en el Análisis
        params = self.auto_detect_params(analysis, engine)
        mask_target = str(analysis.get("mask_target", "subject")).lower()
        is_global = bool(analysis.get("is_global", False))

        if num_inference_steps:
            params["num_inference_steps"] = num_inference_steps
        if guidance_scale:
            params["guidance_scale"] = guidance_scale
        if denoise:
            params["denoise"] = denoise

        if quality_only and not negative_prompt:
            negative_prompt = (
                "blurry, low quality, noise, jpeg artifacts, soft focus, out of focus, "
                "pixelated, washed out, oversmoothed, plastic skin"
            )
        elif high_structural and not negative_prompt:
            if structural_bias == "remove":
                negative_prompt = (
                    "people visible, person in frame, leftover figure, ghost silhouette, "
                    "incomplete removal, duplicate person, partial body, blurry patch"
                )
            elif structural_bias == "add":
                negative_prompt = (
                    "floating figure, cutout collage, mismatched lighting, pasted person, "
                    "wrong scale, extra limbs, blurry face, bad integration"
                )
        elif body_transform and not negative_prompt:
            # v5.1093: negative consciente de la DIRECCIÓN (semántica, no palabras).
            # uncover (quitar) → negar prendas que tapen. cover/change (vestir de
            # nieve, cambiar outfit...) → negative neutro para no pelear con el pedido.
            negative_prompt = self._body_negative_prompt(
                str(analysis.get("body_direction", "change")))

        has_quality_request = bool(analysis.get("has_quality_request", False))
        high_structural = bool(analysis.get("high_structural", False))
        structural_bias = str(analysis.get("structural_bias", "neutral"))
        if high_structural and structural_bias == "remove":
            has_quality_request = False
        analysis["has_quality_request"] = has_quality_request
        mask_target = str(analysis.get("mask_target", "subject")).lower()
        # El engine puede ser override a longcat_full más adelante (body_transform).
        # Para el prompt, usar longcat_full si body_transform para que se aplique
        # el wrapper de preservación (is_longcat check).
        effective_engine = "longcat_full" if (body_transform and engine in ("klein", "klein_base", "klein_9b")) else engine
        # v5.1232 — la dirección y la intensidad CORPORALES para la frase de
        # estado y el motor se miden POR CLÁUSULA (la misma medición que la
        # ruta de selección): en plano la cláusula corporal se diluye y el
        # estado final no llega al modelo.
        _state_direction, _state_intensity = self._measured_body_state_facts(
            prompt_raw, prompt,
            str(analysis.get("body_direction", "change")),
            float(analysis.get("body_transform_intensity", 0.0)),
        )
        _state_magnitude = float(mag_suggested)
        if body_transform and str(_state_direction).lower() == "uncover":
            # El cambio corporal medido se ejecuta SIN ancla (el texto manda
            # sobre el marco). El wrapper anclado («mantén el fondo y la
            # composición») contradice esa receta: medido, con él la persona
            # salía con ropa de playa (piel 0,2101) en lugar del estado
            # pedido. El régimen de bypass es el medido para esta dirección.
            _state_magnitude = max(0.75, float(mag_suggested))
        # v5.1571 — la ruta semántica principal no veía los ejes pose/body que
        # la categoría («Tipo de edición») eleva vía _prompt_authority_facts
        # (la ruta rápida de Auto sí). Sin esto, pose/body por qwen_edit
        # recibían el wrapper de preservación y no se ejecutaban (medido
        # 14/12). Los hechos ya medidos mandan también aquí, solo para el
        # texto del prompt; el enrutado posterior no cambia.
        _authority_facts = self._prompt_authority_facts(prompt_raw, prompt)
        if _authority_facts.get("pose") or _authority_facts.get("body"):
            # Un eje pose/body medido (o elevado por la categoría) ya es una
            # instrucción fuerte: su wrapper es el de bypass, como en la ruta
            # rápida de Auto (medido 14/12: sin esto, mag 0.65 dejaba body en
            # el wrapper de preservación de composición).
            _state_magnitude = max(0.75, _state_magnitude)
        # v5.1574 — una edición global sin máscara regenera la foto entera: el
        # prompt no puede hablar de «región medida» ni de «elemento
        # seleccionado». Se excluyen las rutas estructurales (añadir/quitar),
        # que sí construyen su propia zona después.
        _whole_photo_prompt = (
            bool(analysis.get("is_global", False))
            and mask_image is None
            and not high_structural
        )
        prompt_enhanced = self._compose_generation_prompt(
            prompt, img_context=img_description, engine=effective_engine, magnitude=_state_magnitude,
            quality_only=quality_only, has_quality_request=has_quality_request,
            enhance_tier=enhance_tier, high_structural=high_structural,
            structural_bias=structural_bias,
            body_transform=body_transform or bool(_authority_facts.get("body")),
            multi_region_edit=bool(analysis.get("multi_region_edit", False)),
            mask_target=mask_target, quality_hybrid=quality_hybrid,
            detected_age=detected_age, shot_type=shot_type,
            body_direction=_state_direction,
            body_intensity=_state_intensity,
            angle_change=bool(analysis.get("angle_change", False)),
            pose_change=bool(analysis.get("pose_change", False)) or bool(_authority_facts.get("pose")) or bool(_authority_facts.get("body")),
            global_edit=_whole_photo_prompt,
        )
        is_global = bool(analysis.get("is_global", False))
        mag_suggested = float(analysis.get("magnitude", mag_suggested))
        # POV: añadir descriptores de vista para guiar la regeneración
        prompt_enhanced = self._apply_pov_hint(prompt_enhanced, analysis, quality_only)

        print(f"[ImgEditor] Target: {mask_target} (Global: {is_global})", flush=True)
        print(f"[ImgEditor] Prompt final: {prompt_enhanced}", flush=True)
        if quality_only:
            print(
                f"[ImgEditor] Pipeline TOP: desposterizar + restaurar caras + "
                f"upscale adaptativo tier={enhance_tier} (sin LongCat)"
            )
        elif _measured_quality_request and mag_suggested > 0.6:
            print("[ImgEditor] Compound prompt detected (main change + quality/color polish)")
        elif body_transform:
            print(
                f"[ImgEditor] Cambio corporal/ropa (semántico, intensity={body_transform_intensity:.2f}, "
                f"dir={body_direction}) → global puro en {engine} (FacePreserver OFF por preferencia)"
            )
        elif background_focus:
            print(
                "[ImgEditor] Edición de fondo focalizada — máscara clipseg, denoise moderado, "
                "sujetos preservados"
            )

        # No automatic anti-clothing negative anymore.
        # It was fighting requests like "ropa raída con mangas".
        # Prompt del usuario + análisis semántico local + preservación mag-dependent.
        # This way it adapts to ANY clothing request (add, modify, remove, specific style) without lists or hardcodes.
        # The semantic + preservation text is enough to guide the model.

        final_mask = mask_image
        # v5.1575 — ruta global sin máscara: la foto se regenera entera y el
        # color de las superficies que no cambian puede derivar. Se marca aquí,
        # donde se decide la ruta, y no al final (varios ramos regionales
        # reasignan `final_mask` después de generar).
        _global_no_mask = False
        _focal_protected_heads = None
        _focal_rejected_target = False
        _focal_write_mask = None
        _compound_scene_background = False
        _scene_head_preserve_mask = None
        _compound_foreground_mask = None
        _compound_generated_reference = None
        _compound_measurement_mask = None
        _compound_strict_foreground_mask = None
        # Una máscara pintada por el usuario define una edición focal. No es una
        # pista semántica: es una restricción espacial explícita y debe ganar a
        # cualquier router que elija motores EDIT globales sin soporte inpaint.
        manual_focal_mask = final_mask is not None and str(mask_mode).lower() == "manual"

        if high_structural and structural_bias == "remove" and body_transform and final_mask is None:
            # Compuesto cuerpo+quitar: el cuerpo necesita regeneración GLOBAL
            # (bypass no_kontext). Enmascarar a la persona pelearía con el nude
            # y dejaría el objeto intacto fuera de máscara (log 19:54: cov=64.7%
            # persona, perro intacto). Se va a global puro con prompt combinado.
            print("[ImgEditor] Compuesto body+remove → global puro (sin máscara persona; el bypass regenera la escena sin el objeto)")
        elif high_structural and structural_bias == "remove" and final_mask is None:
            target = self._extract_removal_target(prompt) or self._extract_removal_target(prompt_raw)
            final_mask = self._build_object_removal_mask(img, target=target, faces=source_faces)
            if final_mask is None:
                return img, (
                    "Objetivo de eliminación no medido; foto conservada | "
                    "cumplimiento visual no verificado"
                ), None
        elif high_structural and structural_bias == "add" and final_mask is None:
            # ADD con máscara: protege personas existentes, deja el resto editable.
            # Si la foto ya tiene gente, la máscara les cierra paso; si no, todo editable.
            final_mask = self._build_person_addition_mask(img)
            if final_mask is not None:
                cov = self._mask_coverage(final_mask)
                print(
                    f"[ImgEditor] Máscara ADD persona cov={cov*100:.1f}% " +
                    ("(caras detectadas)" if faces else "(sin detección de cara)"),
                    flush=True,
                )

        structural_inpaint = (
            high_structural and structural_bias in ("remove", "add") and final_mask is not None
        )

        # Intentar máscara de ropa si los ejes semánticos indican cambio de atributo (ropa/color)
        # y NO cambio de pose. Así la decisión es semántica, sin hardcoding de targets.
        # REGLA de cobertura (ver bloque do_cloth_mask abajo): la máscara solo se acepta
        # si cubre una fracción real de la imagen (>=12% body / >5% attr). Si CLIPSeg
        # apenas detecta ropa (planos generales, det 352px, personaje pequeño → 3-6%),
        # se descarta y se usa edición GLOBAL (img2img puro), que es el diseño original:
        # el modelo regenera el cuerpo completo con piel/tono consistentes, sin parches.
        skip_focal_cloth = (
            global_scene_realism
            or quality_primary
            or (quality_hybrid and is_global and has_quality_request)
        )
        # Undress/body fuerte: SOLO si la máscara de ropa resulta fiable (cobertura >=12%)
        # se enmascara la ropa y se inpaintsa esa zona (el resto de la foto queda intacto).
        # Con cobertura baja el inpaint focal pinta un parche diminuto y la edición
        # "no hace nada" o rompe la zona → descartar y caer a global.
        do_cloth_mask = False
        cloth_reason = ""
        cloth_mask_rejected = False
        if final_mask is None and not skip_focal_cloth:
            axes = analysis.get("axis_scores", {})
            attr_score = axes.get("attribute", 0)
            pose_score = axes.get("pose", 0)
            # "Undress fuerte": saltar máscara de ropa SOLO cuando la dirección
            # medida es destapar (uncover). Un inpaint focal pinta gris sobre la
            # piel revelada. Para cubrir/añadir ropa (cover/change) no se fuerza
            # global: se intenta máscara de ropa y, si no hay cobertura fiable,
            # cae a global por la guarda de cobertura medida más abajo.
            if (
                body_transform
                and mag_suggested >= 0.62
                and pose_score <= attr_score
                and body_direction == "uncover"
            ):
                # Body/undress fuerte: NUNCA máscara focal de ropa.
                # Un inpaint focal pinta gris sobre el cuerpo — necesita GLOBAL
                # (mask=None) para que el modelo regeneré cuerpo completo con piel.
                do_cloth_mask = False
                cloth_mask_rejected = True
                cloth_reason = f"body mag={mag_suggested:.2f} dir={body_direction} → global (skip cloth mask)"
                print(f"[ImgEditor] Body transform: skip cloth mask ({cloth_reason})")
            elif 0.45 <= mag_suggested < 0.62 and not body_transform:
                if attr_score > pose_score or (attr_score > 0 and pose_score == 0):
                    do_cloth_mask = True
                    cloth_reason = f"attr={attr_score:.3f} > pose={pose_score:.3f}"
        if do_cloth_mask:
            try:
                seg = self._get_clothing_segmenter()
                if seg:
                    cloth_mask, _ = seg.segment_clothing(img, threshold=0.45)
                    cov = self._mask_coverage(cloth_mask) if cloth_mask is not None else 0.0
                    # Umbral de aceptación según tipo de cambio:
                    #  - Cambio moderado (attr): basta >5% de la imagen (prenda real
                    #    localizada: camisa, vestido, etc.).
                    #  - Body/undress fuerte (body_transform): CLIPSeg va a 352px y en
                    #    planos generales/fullbody casi no detecta ropa (3-6%). Con un
                    #    umbral bajo la máscara-basura se acepta y el inpaint focal pinta
                    #    un parche diminuto → la edición "no hace nada" o rompe esa zona.
                    #    Exigimos cobertura >=12% (ropa real muy visible); si no llega,
                    #    edición GLOBAL (img2img puro con bypass Kontext), que es el
                    #    diseño original: el modelo regenera el cuerpo sin parches.
                    min_cov = 0.12 if body_transform else 0.05
                    if cloth_mask is not None and cov > min_cov:
                        final_mask = cloth_mask
                        print(f"[ImgEditor] Máscara de ropa para edit focalizado ({cloth_reason}, cobertura={cov:.1%})")
                    else:
                        cloth_mask_rejected = True
                        destino = "GLOBAL (img2img puro)" if body_transform else "global (sin máscara)"
                        print(
                            f"[ImgEditor] Máscara de ropa insuficiente "
                            f"(cobertura={cov:.1%}, mínimo {min_cov:.0%}) → {destino}"
                        )
            except Exception as e:
                print(f"[ImgEditor] ClothingSegmenter no disponible: {e}")

        # force_global solo cuando NO hay máscara y es cambio estructural o quality_hybrid sin máscara exitosa.
        # La máscara de ropa ya se intentó arriba (incluido undress/body); si existe, se usará
        # como inpaint: solo la ropa se repinta, el resto de la foto queda intacto.
        force_global = final_mask is None and not background_focus and (
            high_structural
            # Solo una petición de calidad MEDIDA en el texto fuerza global
            # (p.ej. «mejora la nitidez y detalles»); el Modo Calidad activo
            # por sí solo no reescribe el enrutado de la instrucción.
            or (quality_hybrid and _measured_quality_request and not quality_primary)
        )

        use_flux_structural_inpaint = bool(
            structural_inpaint and structural_bias == "remove" and engine != "longcat"
        )
        _head_only_plan = self._head_only_plan(
            analysis, mask_target, body_transform or _weak_compound_body,
            cloth_mask_rejected, high_structural, body_direction=body_direction,
        )

        if use_flux_structural_inpaint:
            print("[ImgEditor] Structural remove → Flux Fill inpaint (máscara, sin Kontext)")
        elif structural_inpaint and structural_bias == "remove" and engine == "longcat":
            print("[ImgEditor] Structural remove → LongCat Turbo inpaint (máscara medida)")
        elif structural_inpaint:
            bias_label = structural_bias.upper()
            print(f"[ImgEditor] Structural {bias_label}: inpaint LongCat + denoise alto")
        elif force_global:
            reason = "cambio estructural (ancla)" if high_structural else "alta magnitud"
            bias_note = f", bias={structural_bias}" if high_structural else ""
            ref_label = "offset" if not high_structural else "index"
            print(f"[ImgEditor] Edición global ({reason}{bias_note}) — ref {ref_label}, denoise alto")
            final_mask = None
        elif final_mask is None and (
            # El plan de una sola persona solo autoriza crop de cabeza si el
            # análisis describe una edición de apariencia aislada. Un cambio
            # corporal o de ropa necesita ver la zona fuera de la cabeza.
            _head_only_plan
            or (not is_global and not body_transform and not cloth_mask_rejected)
        ):
            # v5.1114 — EDIT engines (kontext/klein) generan la imagen COMPLETA
            # desde latente vacío con la foto como conditioning: la máscara
            # pixel no existe en su workflow (el cliente ya la ignora al
            # encolar), pero el composite post-generación SÍ la usa y repinta
            # la foto ORIGINAL dentro de ella → la edición se deshace en esa
            # zona. En engines EDIT no tiene sentido máscara focal: es global
            # por construcción. Decisión por capacidad del motor, sin palabras.
            _edit_engine = engine in ("kontext", "klein", "klein_base", "klein_9b")
            if _edit_engine and not _head_only_plan:
                print(f"[ImgEditor] Motor EDIT ({engine}): máscara focal sin sentido (workflow sin máscara) → global")
            else:
                try:
                    mask_query = mask_target
                    _regions_for_mask = analysis.get("affected_regions", [])
                    _focal_head_plan = _head_only_plan
                    # Una región única + un cambio de apariencia física se
                    # resuelve de forma visual: CLIPSeg localiza la región y la
                    # máscara resultante se reduce a la cabeza que más solapa.
                    # No depende de nombres de personas, géneros ni posiciones.
                    if isinstance(_regions_for_mask, list) and len(_regions_for_mask) == 1:
                        _region_query = str(_regions_for_mask[0] or "").strip()
                        if _region_query:
                            mask_query = _region_query
                            print(f"[ImgEditor] Auto-máscara focal desde plan de región: {mask_query}")
                    print(f"[ImgEditor] Intentando auto-máscara para: {mask_query}")
                    masker = self._get_clipseg_masker()
                    subject_measure = getattr(masker, "generate_subject_mask", None)
                    subject_template = None
                    if _focal_head_plan and engine == "kontext" and callable(subject_measure):
                        from roop.img_editor.element_selection import load_settings
                        try:
                            subject_template = load_settings()["segmenter"].get("subject_prompt_template")
                        except (OSError, ValueError, KeyError, TypeError, AttributeError) as config_error:
                            raise SubjectPromptConfigError(
                                "No se puede leer segmenter.subject_prompt_template"
                            ) from config_error

                    def measure_query(query):
                        if _focal_head_plan and engine == "kontext" and callable(subject_measure):
                            return subject_measure(img, query, subject_template)
                        return masker.generate_mask(img, query)

                    _scene_location_request = (
                        _compound_depth > 0 and self._is_scene_location_clause(prompt)
                    )
                    # A destination setting may not exist in the source image;
                    # segmenting its name (e.g. a new room) cannot locate the
                    # pixels to replace. Use the people-protected background.
                    mask_queries = [] if _scene_location_request else [mask_query]
                    _visual_subject_mask = None
                    _visual_subject_query = ""
                    if not _scene_location_request and _compound_depth > 0:
                        _visual_subject_query = self._visual_subject_description(prompt)
                        if _visual_subject_query:
                            _visual_subject_mask = measure_query(_visual_subject_query)
                            if _visual_subject_mask is not None:
                                print(
                                    f"[ImgEditor] Sujeto descrito localizado en la imagen: "
                                    f"'{_visual_subject_query}'",
                                    flush=True,
                                )
                                if _focal_head_plan:
                                    mask_queries.insert(0, _visual_subject_query)
                    if not _scene_location_request and _compound_depth > 0 and _compound_region_hint.strip():
                        # Una cláusula ausente del plan LLM se usa como consulta
                        # visual completa. Si CLIPSeg no la entiende, probar sus
                        # términos por separado sin asumir clases de objetos.
                        terms = re.findall(r"\w+", mask_query)
                        if len(terms) == 2:
                            # En frases de dos términos como "gray walls", el
                            # segundo suele nombrar el objeto. El prompt entero
                            # puede producir una máscara diminuta pero válida.
                            mask_queries = [terms[-1], mask_query, terms[0]]
                        elif len(terms) > 2:
                            mask_queries.extend(reversed(terms))
                    auto_mask = None
                    _preselected_head_mask = None
                    for query in dict.fromkeys(mask_queries):
                        candidate = (_visual_subject_mask if query == _visual_subject_query
                                     and _visual_subject_mask is not None else measure_query(query))
                        if candidate is None:
                            continue
                        if _focal_head_plan:
                            # v5.1636: la protección de las demás cabezas
                            # se pide en TODOS los motores. Antes solo
                            # Kontext la recibía; qwen_edit y el resto
                            # completaban la máscara sin restar a la otra
                            # persona y el composite pegaba su edición
                            # (mujer calva, hombre con pelo, 2026-12-26).
                            # v5.1582 - todas las caras detectadas
                            # compiten por solape con la región medida
                            # en todos los motores (antes solo las
                            # creíbles: un perfil real quedaba fuera
                            # por 0,03 de det_score y el respaldo
                            # editaba a la otra persona). La guarda
                            # de área del plan mantiene el veto a
                            # detecciones diminutas.
                            candidate_head, candidate_protection = self._head_mask_from_region_plan(
                                img, detected_faces, candidate,
                                continue_region=(engine != "kontext"),
                                return_protection=True,
                                protection_faces=detected_faces,
                                eligible_faces=source_faces,
                            )
                            if candidate_head is None:
                                if (mask_target == "subject"
                                        and float(analysis.get("appearance_score", 0.0)) >= 0.08):
                                    # La ruta de apariencia pura del sujeto
                                    # (p. ej. calvo, pelo, barba, cualquier rasgo de
                                    # cabeza) solo se ancla a la cabeza si la región
                                    # medida la identifica sin ambigüedad. Si no, la
                                    # región general (cuerpo/persona) no sirve como
                                    # máscara de composite para un cambio de cabeza:
                                    # limita o desvía la edición (FAIL medido). Se
                                    # cae a edición global para no adivinar ni omitir
                                    # la petición; el prompt ya preserva el resto.
                                    print(
                                        "[ImgEditor] Región de apariencia sin cabeza "
                                        "inequívoca; se omite máscara focal y se usa "
                                        "edición global (la región medida no ancla cabeza)",
                                        flush=True,
                                    )
                                    _focal_head_plan = False
                                    auto_mask = None
                                    break
                                if len(source_faces) == 1 and not _focal_rejected_target:
                                    rejected = [
                                        face for face in detected_faces
                                        if not self._same_face(face, source_faces[0])
                                    ]
                                    # A weak face cannot authorize an edit, but
                                    # a region measured on it cannot authorize
                                    # editing a different, more credible face.
                                    if any(self._head_mask_from_region_plan(
                                            img, [face], candidate,
                                            continue_region=False) is not None
                                           for face in rejected):
                                        _focal_rejected_target = True
                                continue
                            _preselected_head_mask = candidate_head
                            _focal_protected_heads = candidate_protection
                        elif _visual_subject_mask is not None:
                            # Validate the edited object against the person
                            # described in the photo. A whole-person mask is
                            # too broad for an attribute-level subedit.
                            candidate_arr = np.asarray(candidate.convert("L")) >= 128
                            subject_arr = np.asarray(_visual_subject_mask.convert("L")) >= 96
                            if not candidate_arr.any():
                                continue
                            near_subject = cv2.dilate(
                                subject_arr.astype(np.uint8),
                                cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (13, 13)),
                            ) > 0
                            inside = float((candidate_arr & near_subject).sum()) / float(candidate_arr.sum())
                            relative_size = float(candidate_arr.sum()) / max(1.0, float(subject_arr.sum()))
                            if inside < 0.30 or relative_size > 0.80:
                                print(
                                    f"[ImgEditor] Región '{query}' no corresponde a un atributo "
                                    f"local del sujeto (solape={inside:.2f}, tamaño={relative_size:.2f})",
                                    flush=True,
                                )
                                continue
                        auto_mask = candidate
                        mask_query = query
                        break
                    if auto_mask:
                        if _focal_head_plan:
                            final_mask = _preselected_head_mask
                            if final_mask is not None:
                                # La geometría facial ancla a la persona; la
                                # segmentación visual completa el contorno de
                                # la región que esa geometría puede recortar.
                                head_region = masker.generate_mask(img, "head")
                                hair_region = masker.generate_mask(img, "hair")
                                final_mask = self._complete_localized_region_mask(
                                    final_mask,
                                    self._union_grayscale_masks(head_region, hair_region),
                                    protected_mask=_focal_protected_heads,
                                )
                                if engine != "kontext" and self._is_bald_request(prompt_pre_rewrite):
                                    hair_mask = hair_region
                                    head = np.asarray(final_mask.convert("L")) >= 128
                                    hair = (np.asarray(hair_mask.convert("L")) >= 96
                                            if hair_mask is not None else None)
                                    ys = np.flatnonzero(head.any(axis=1))
                                    if hair is not None and ys.size:
                                        scalp = head.copy()
                                        scalp[int(ys[0] + 0.60 * (ys[-1] - ys[0])) + 1:, :] = False
                                        selected_hair = float(hair[scalp].mean()) if scalp.any() else 0.0
                                        if selected_hair < 0.04:
                                            alternate = self._unique_subject_hair_mask(img, auto_mask, hair_mask)
                                            if alternate is not None:
                                                final_mask = alternate
                                                _hair_subject_no_face = True
                                                print(
                                                    "[ImgEditor] Cara detectada ya calva; pelo único dentro "
                                                    "del sujeto localizado para edición focal",
                                                    flush=True,
                                                )
                                print(f"[ImgEditor] Máscara de cabeza focal GENERADA para '{mask_query}'")
                            else:
                                # Una máscara regional no identifica por sí sola qué
                                # cabeza debe cambiar. Con varias personas, usarla
                                # como fallback puede editar a la persona equivocada.
                                print(f"[ImgEditor] Región '{mask_query}' sin cabeza inequívoca; máscara focal omitida")
                        else:
                            final_mask = self._complete_localized_region_mask(
                                auto_mask, auto_mask,
                            )
                            _compound_measurement_mask = auto_mask
                            print(f"[ImgEditor] Máscara automática GENERADA para '{mask_query}'")
                            if _compound_depth > 0 and _compound_region_hint.strip():
                                # CLIPSeg's person query misses long hair in this
                                # scene. Protect all measured foreground before
                                # broadening a surface mask or its color finish.
                                from PIL import ImageChops, ImageFilter
                                person_mask = masker.generate_mask(img, "person")
                                human_mask = masker.generate_mask(img, "human")
                                woman_mask = masker.generate_mask(img, "woman")
                                man_mask = masker.generate_mask(img, "man")
                                hair_mask = masker.generate_mask(img, "hair")
                                head_mask = masker.generate_mask(img, "head")
                                if head_mask is not None:
                                    head_mask = head_mask.filter(ImageFilter.MaxFilter(11))
                                face_geometry = np.zeros((img.height, img.width), dtype=np.uint8)
                                for face_obj in source_faces:
                                    x1, y1, x2, y2 = [float(value) for value in face_obj.bbox]
                                    fw, fh = max(1.0, x2 - x1), max(1.0, y2 - y1)
                                    cv2.ellipse(
                                        face_geometry,
                                        (int(round((x1 + x2) * 0.5)), int(round(y1 + fh * 0.42))),
                                        (int(round(fw * 0.58)), int(round(fh * 0.65))),
                                        0, 0, 360, 255, -1,
                                    )
                                face_mask = (
                                    Image.fromarray(face_geometry, "L")
                                    if face_geometry.any() else None
                                )
                                strict_parts = [
                                    part for part in (hair_mask, head_mask, face_mask)
                                    if part is not None
                                ]
                                if strict_parts:
                                    _compound_strict_foreground_mask = strict_parts[0]
                                    for part in strict_parts[1:]:
                                        _compound_strict_foreground_mask = ImageChops.lighter(
                                            _compound_strict_foreground_mask, part
                                        )
                                protection_parts = [
                                    part for part in (
                                        person_mask, human_mask, woman_mask, man_mask,
                                        hair_mask, head_mask, face_mask,
                                    )
                                    if part is not None
                                ]
                                if protection_parts:
                                    _compound_foreground_mask = protection_parts[0]
                                    for part in protection_parts[1:]:
                                        _compound_foreground_mask = ImageChops.lighter(
                                            _compound_foreground_mask, part
                                        )
                                    if hair_mask is not None:
                                        _compound_foreground_mask = ImageChops.lighter(
                                            _compound_foreground_mask,
                                            hair_mask.filter(ImageFilter.MaxFilter(15)),
                                        )
                                    core = np.asarray(final_mask.convert("L")) >= 180
                                    foreground = np.asarray(_compound_foreground_mask.convert("L")) >= 96
                                    overlap = float((core & foreground).sum()) / max(1, int(core.sum()))
                                    # A lower CLIPSeg threshold fills thin or
                                    # softly lit surfaces. A candidate may cross
                                    # a small foreground edge, so measure its
                                    # raw overlap and remove those pixels before
                                    # accepting it. Reject masks that mostly
                                    # describe a person instead of the object.
                                    if overlap < 0.20:
                                        for threshold in (0.15, 0.20, 0.25):
                                            expanded = masker.generate_mask(
                                                img, mask_query, threshold=threshold
                                            )
                                            if expanded is None:
                                                continue
                                            expanded_pixels = np.asarray(expanded.convert("L")).copy()
                                            expanded_core = expanded_pixels >= 180
                                            raw_overlap = float((expanded_core & foreground).sum()) / max(
                                                1, int(expanded_core.sum())
                                            )
                                            if raw_overlap >= 0.10:
                                                continue
                                            expanded_pixels[foreground] = 0
                                            clipped_coverage = float((expanded_pixels >= 180).mean())
                                            if (core.mean() * 1.12 <= clipped_coverage
                                                    <= min(core.mean() * 2.5, 0.35)):
                                                final_mask = Image.fromarray(expanded_pixels, "L")
                                                print(
                                                    f"[ImgEditor] Máscara regional ampliada: "
                                                    f"{core.mean():.1%}→{clipped_coverage:.1%} "
                                                    f"(solape recortado={raw_overlap:.1%})",
                                                    flush=True,
                                                )
                                                break
                                        else:
                                            pixels = np.asarray(final_mask.convert("L")).copy()
                                            pixels[foreground] = 0
                                            final_mask = Image.fromarray(pixels, "L")
                except SubjectPromptConfigError as error:
                    return None, f"Error de configuración del referente: {error}", None
                except Exception as e:
                    print(f"[ImgEditor] Error en máscara: {e}")

                if (final_mask is None and _compound_depth > 0
                        and self._is_scene_location_clause(prompt)):
                    try:
                        final_mask = self._background_mask_from_people(
                            img, self._get_clipseg_masker(), source_faces,
                        )
                    except Exception as scene_mask_error:
                        print(f"[ImgEditor] Protección de personas no disponible: {scene_mask_error}", flush=True)
                    if final_mask is None:
                        return img, (
                            "Omitida: cambio de entorno sin máscara de personas fiable; "
                            "se conserva la edición anterior"
                        ), None
                    _compound_scene_background = True
                    background_focus = True
                    is_global = False
                    mask_target = "background"
                    scene_clause = re.sub(r"^(?:and|y)\s+", "", prompt.strip(), flags=re.I)
                    prompt_enhanced = (
                        "Instruction: Replace the visible setting and background of this exact photo "
                        f"so that {scene_clause}. Keep the same people, faces, bodies, clothes, "
                        "poses and camera framing. Change the surroundings only."
                    )
                    print(
                        f"[ImgEditor] Cambio de entorno: fondo localizado "
                        f"({self._mask_coverage(final_mask):.1%}); personas protegidas",
                        flush=True,
                    )

                # Si el grounding textual no puede segmentar una región concreta,
                # no se adivina una persona por tamaño, sexo o posición. Se abre
                # como zona editable el conjunto de cabezas detectadas y el modelo
                # de edición resuelve el referente desde la foto + el prompt.
                # Esto mantiene el flujo automático y preserva el resto de imagen.
                # El suelo de credibilidad (0,5×mejor) ya excluye las detecciones
                # de ruido: en fast_1792015141 la "cara" de los DEDOS (0,30 vs
                # 0,69 del hombre, medido en H-EDIT-003) queda fuera de
                # source_faces. Exigir además `detected_faces == 1` (a4e1bfd)
                # hacía que cualquier falso positivo bloqueara esta apertura y la
                # petición SALIERA OMITIDA ("no se pudo localizar") en vez de
                # anclarse a la única persona creíble — regresión medida en
                # probe_editor_ui_skip y probe_editor_bald_backhair_20261016.
                # Una segunda persona creíble ya bloquea `len(source_faces) == 1`.
                # Si la región sí respondió a otra detección descartada,
                # abstenerse: la única cara creíble no es el referente medido.
                if (
                    final_mask is None
                    and locals().get("_focal_head_plan", False)
                    and len(source_faces) == 1
                    and not _focal_rejected_target
                ):
                    final_mask = self._head_mask_from_faces(img, source_faces)
                    others = [face for face in detected_faces
                              if not self._same_face(face, source_faces[0])]
                    _focal_protected_heads = self._head_mask_from_faces(img, others) if others else None
                    if final_mask is not None:
                        print(
                            "[ImgEditor] Grounding textual no concluyente → "
                            "única cabeza candidata para edición guiada por prompt",
                            flush=True,
                        )

                # Fallback sin hardcoding: si no hay máscara y el target es una zona de la persona,
                # usar detección facial real para generar una máscara elíptica aproximada.
                # No depende de palabras del prompt, solo de geometría de la imagen.
                if (final_mask is None and not locals().get("_focal_head_plan", False)
                        and not (_compound_depth > 0 and _compound_region_hint.strip())
                        and mask_target in ("subject", "clothes", "face", "hair")):
                    try:
                        face_mask = self._create_mask_from_face_detection(img, target=mask_target)
                        if face_mask is not None:
                            final_mask = face_mask
                            print(f"[ImgEditor] Máscara facial/geometrica generada para '{mask_target}' (fallback deteccion)")
                    except Exception as e:
                        print(f"[ImgEditor] Error en máscara facial: {e}")

        if (final_mask is None and _compound_depth > 0
                and _compound_region_hint.strip() and not _compound_scene_background
                and not high_structural):
            note = (
                "Omitida: la región descrita no se pudo confirmar en la imagen; "
                "se conserva la edición anterior"
            )
            print(f"[ImgEditor] {note}", flush=True)
            return img, note, None

        # LongCat Image Edit no interpreta de forma fiable el alpha de una
        # máscara facial automática: en vez de regenerar el área deja el valor
        # de relleno de VAE (elipse gris). La máscara sigue siendo útil para
        # localizar que hay una región focal, pero el workflow estable de
        # LongCat es su referencia visual `index` sin nodo de inpaint. Esto se
        # decide por procedencia/geometry de máscara, no por el contenido de la
        # instrucción; las máscaras manuales y los inpaints estructurales siguen
        # conservando su ruta explícita.
        _longcat_focal_reference = bool(
            (
                final_mask is not None
                and not manual_focal_mask
                and not body_transform
                and not cloth_mask_rejected
                and locals().get("_focal_head_plan", False)
                and not structural_inpaint
                and engine in ("longcat", "longcat_full", "imagine", "kontext", "qwen_edit")
            )
        )
        if _longcat_focal_reference:
            _longcat_focal_mask = final_mask
            final_mask = None
            print(
                f"[ImgEditor] Región facial localizada; {engine} usará referencia visual "
                "sin inpaint; integración limitada a la región medida",
                flush=True,
            )

        # Una petición focal sin región inequívoca no autoriza a regenerar la
        # escena entera: eso cambió personas, texturas y calidad en fotos reales.
        if (final_mask is None and locals().get("_focal_head_plan", False)
                and not _longcat_focal_reference):
            note = (
                "Omitida: no se pudo localizar de forma inequívoca la región "
                "solicitada; se conserva la imagen"
            )
            print(f"[ImgEditor] {note}", flush=True)
            return img, note, None

        if _compound_depth > 0 and _compound_region_hint.strip() and final_mask is None and not _longcat_focal_reference:
            print(
                "[ImgEditor] Subedición sin máscara fiable; continuando con "
                "referencia visual de la imagen anterior",
                flush=True,
            )

        if final_mask is None and is_global:
             _global_no_mask = True
             print("[ImgEditor] Edición global detectada (sin máscara)")

        if final_mask is None and (body_transform or cloth_mask_rejected):
             print(
                 "[ImgEditor] Edición GLOBAL (img2img puro) — sin máscara focal "
                 "(solo ropa insuficiente / cambio de cuerpo requiere regenerar el cuerpo)"
             )

        try:
            result = None
            msg = ""
            _local_focal_crop = None
            _generation_image = img
            print(f"[ImgEditor] Iniciando generación con motor: {engine}")

            quality_primary = bool(analysis.get("quality_primary", False))
            if quality_only or quality_primary:
                label = "calidad-primaria" if quality_primary else "mejora UI"
                quality_gen = bool(analysis.get("quality_use_generative", False))
                pipeline_kind = "LongCat realismo" if quality_gen else "clásico medido (sin generación)"
                print(
                    f"[ImgEditor] Pipeline TOP tier={enhance_tier} ({label}) — "
                    f"{pipeline_kind} + upscale IA adaptativo"
                )
                result = img.copy()
                msg = f"Mejora TOP tier={enhance_tier}"
                if progress_callback:
                    progress_callback({
                        "phase": "Mejorando imagen",
                        "progress": 0.04,
                        "detail": f"TOP {enhance_tier} {img.size[0]}×{img.size[1]}",
                    })
            else:
                client = None
                version = None
                flux_structural_override = False

                if use_flux_structural_inpaint and engine in ("longcat", "imagine", "longcat_full", "kontext", "klein", "klein_base", "klein_9b", "qwen_edit"):
                    from roop.img_editor.flux_edit_comfy_client import get_flux_edit_comfy_client
                    from roop.img_editor.icedit_comfy_client import ICEditComfyClient
                    if self.flux_dev_abl_client is None:
                        self.flux_dev_abl_client = get_flux_edit_comfy_client()
                    client = self.flux_dev_abl_client
                    icedit = ICEditComfyClient()
                    fill_path = icedit._resolve_flux_fill(
                        os.path.join(
                            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                            "ui", "tob", "ComfyUI", "models",
                        )
                    )
                    version = os.path.basename(fill_path) if os.path.isfile(fill_path) else "flux1-dev-Q2_K.gguf"
                    if not os.path.isfile(fill_path):
                        # Sin Fill en disco, conservar la edición con Kontext
                        # y su composición localizada, sin recuperar LongCat.
                        print(f"[ImgEditor] Flux Fill ausente ({fill_path}) → Kontext (sin Flux Fill)")
                        flux_structural_override = False
                        from roop.img_editor.flux_edit_comfy_client import get_flux_edit_comfy_client as _lc_cli
                        if self.flux_klein_client is None:
                            self.flux_klein_client = _lc_cli()
                        client = self.flux_klein_client
                        version = get_kontext_model_config()["model_file"]
                    else:
                        flux_structural_override = True
                        if engine == "qwen_edit":
                            # El motor Qwen no tiene workflow de inpaint con
                            # máscara: la retirada medida se ejecuta en Flux
                            # Fill (máscara + prompt) igual que con Kontext.
                            engine = "kontext"
                            print(
                                "[ImgEditor] Structural remove: Qwen seleccionado "
                                "→ Flux Fill inpaint con la máscara medida",
                                flush=True,
                            )
                elif engine in ("longcat", "imagine"):
                    from roop.img_editor.flux_edit_comfy_client import get_flux_edit_comfy_client
                    if self.flux_klein_client is None:
                        self.flux_klein_client = get_flux_edit_comfy_client()
                    client = self.flux_klein_client
                    mag = analysis.get("magnitude", 0.0)
                    # LongCat retirado por defecto → Kontext. Pero si el usuario
                    # selecciona LongCat explícitamente en el dropdown, usar
                    # LongCat de verdad (no normalizar a Kontext).
                    if engine == "longcat":
                        version = get_longcat_model_config()["model_file"]
                    else:
                        version = get_kontext_model_config()["model_file"]
                elif engine == "kontext":
                    from roop.img_editor.flux_edit_comfy_client import get_flux_edit_comfy_client
                    if self.flux_klein_client is None:
                        self.flux_klein_client = get_flux_edit_comfy_client()
                    client = self.flux_klein_client
                    # v5.1102: Q4_K_M (6.46GB) en vez de Q2_K (3.75GB). El Q2_K
                    # demostró ser una "copy machine": con offset copiaba limpio
                    # (std 56, ropa intacta) y con uxo colapsaba a gris (std 9/18)
                    # — la quant de 2-bit destruyó el instruction-following pero
                    # no la vía de copia. Q4 + T5 GGUF ≈ 9.4GB → offload en 8GB
                    # (más lento, ~4-6min) pero adherencia real.
                    version = get_kontext_model_config()["model_file"]
                elif engine == "longcat_full":
                    from roop.img_editor.flux_edit_comfy_client import get_flux_edit_comfy_client
                    if self.flux_klein_client is None:
                        self.flux_klein_client = get_flux_edit_comfy_client()
                    client = self.flux_klein_client
                    version = get_longcat_full_model_config()["model_file"]
                    # VRAM check: LongCat Full necesita ~12.3GB. En 8GB, el body router
                    # ya redirige a Kontext/Klein. Para non-body, warning si VRAM justa.
                    try:
                        _vram_lc = get_vram_gb()
                    except Exception:
                        _vram_lc = 0
                    if _vram_lc and _vram_lc < 11 and not body_transform:
                        print(f"[ImgEditor] AVISO: LongCat Full en {_vram_lc}GB VRAM (necesita ~12GB) — puede ser lento")
                elif engine == "flux_dev_abliterated":
                    from roop.img_editor.flux_edit_comfy_client import get_flux_edit_comfy_client
                    if self.flux_dev_abl_client is None:
                        self.flux_dev_abl_client = get_flux_edit_comfy_client()
                    client = self.flux_dev_abl_client
                    version = "T8-flux.1-dev-abliterated-V2-GGUF-Q4_K_M.gguf"
                elif engine == "qwen_edit":
                    from roop.img_editor.qwen_edit_comfy_client import get_qwen_edit_comfy_client
                    if self.qwen_edit_client is None:
                        self.qwen_edit_client = get_qwen_edit_comfy_client()
                    client = self.qwen_edit_client
                    from roop.img_editor.element_selection import load_settings as _load_edit_settings
                    version = _load_edit_settings().get("edit", {}).get("qwen_version", "q2")
                elif engine == "omnigen2":
                    from roop.img_editor.omnigen2_gguf_comfy_client import get_omnigen2_comfy_client
                    if self.omnigen2_client is None:
                        self.omnigen2_client = get_omnigen2_comfy_client()
                    client = self.omnigen2_client
                    version = None
                elif engine == "klein_9b":
                    vram = get_vram_gb()
                    if vram < 12:
                        return None, f"FLUX.2 Klein 9B necesita >=12GB VRAM (detectado {vram:.1f}GB). Usá Klein 4B o LongCat en 8GB."
                    from roop.img_editor.flux_edit_comfy_client import get_flux_edit_comfy_client
                    if self.flux_klein_client is None:
                        self.flux_klein_client = get_flux_edit_comfy_client()
                    client = self.flux_klein_client
                    version = "flux-2-klein-9b-Q4_K_S.gguf"
                    # body_transform override manejado por _route_body_engine() más abajo
                elif engine == "klein":
                    from roop.img_editor.flux_edit_comfy_client import get_flux_edit_comfy_client
                    if self.flux_klein_client is None:
                        self.flux_klein_client = get_flux_edit_comfy_client()
                    client = self.flux_klein_client
                    version = "flux-2-klein-base-4b-Q4_K_S.gguf"
                    # body_transform override manejado por _route_body_engine() más abajo
                elif engine == "klein_base":
                    from roop.img_editor.flux_edit_comfy_client import get_flux_edit_comfy_client
                    if self.flux_klein_client is None:
                        self.flux_klein_client = get_flux_edit_comfy_client()
                    client = self.flux_klein_client
                    version = "flux-2-klein-base-4b-Q4_K_S.gguf"
                    # body_transform override manejado por _route_body_engine() más abajo
                elif engine == "flux_q2":
                     from roop.img_editor.flux_edit_comfy_client import get_flux_edit_comfy_client
                     if self.flux_dev_abl_client is None:
                         self.flux_dev_abl_client = get_flux_edit_comfy_client()
                     client = self.flux_dev_abl_client
                     version = "flux1-dev-Q2_K.gguf"
                elif engine == "hart":
                     from roop.img_editor.hart_edit_comfy_client import get_hart_edit_comfy_client
                     if not hasattr(self, 'hart_client') or self.hart_client is None:
                         self.hart_client = get_hart_edit_comfy_client()
                     client = self.hart_client
                     version = None
                elif engine == "boogu":
                     from roop.img_editor.boogu_edit_comfy_client import get_boogu_edit_comfy_client
                     if self.boogu_edit_client is None:
                         self.boogu_edit_client = get_boogu_edit_comfy_client()
                     client = self.boogu_edit_client
                     version = "boogu-image-edit-Q2_K.gguf"
                else:
                     from roop.img_editor.flux_edit_comfy_client import get_flux_edit_comfy_client
                     if self.flux_klein_client is None:
                         self.flux_klein_client = get_flux_edit_comfy_client()
                     client = self.flux_klein_client
                     version = get_kontext_model_config()["model_file"]

                # --- EDIT ENGINE ROUTER ---
                # Router general: para CUALQUIER tipo de edición, seleccionar
                # el engine óptimo según el análisis semántico + VRAM.
                # Cubre: body, structural, background, quality, POV, compound.
                override_e = None
                if final_mask is not None and not flux_structural_override:
                    # Kontext/Klein descartan mask_image por diseño
                    # (ReferenceLatent global). Toda máscara focal, automática o
                    # manual, debe ir a LongCat, cuyo workflow la conecta al
                    # inpaint.
                    # v5.1451: qwen_edit también conserva su motor: su workflow
                    # es img2img sin máscara y el composite post-generación
                    # (final_mask) escribe solo la región medida.
                    if engine not in ("longcat", "imagine", "longcat_full", "qwen_edit"):
                        engine = "kontext"
                        version = get_kontext_model_config()["model_file"]
                        from roop.img_editor.flux_edit_comfy_client import get_flux_edit_comfy_client
                        if self.flux_klein_client is None:
                            self.flux_klein_client = get_flux_edit_comfy_client()
                        client = self.flux_klein_client
                    _mask_origin = "manual" if manual_focal_mask else "automática"
                    if _compound_scene_background:
                        print("[ImgEditor] Máscara de fondo reservada para composición final; generación visual global", flush=True)
                    else:
                        _mask_route = (
                            "con composite medido post-generación"
                            if engine == "qwen_edit" else "con inpaint"
                        )
                        print(
                            f"[ImgEditor] Máscara focal {_mask_origin} → {engine} {_mask_route} "
                            "(router global omitido)",
                            flush=True,
                        )
                elif not flux_structural_override and engine != "longcat":
                    try:
                        _vram_router = get_vram_gb()
                    except Exception:
                        _vram_router = 0
                    override_e, override_v, override_reason = self._route_edit_engine(
                        engine, analysis, _vram_router,
                    )
                    if override_e:
                        print(f"[ImgEditor] Edit router: {override_reason}", flush=True)
                        engine = override_e
                        version = override_v
                        # Actualizar cliente si el engine target usa flux_klein_client
                        if engine in ("longcat", "imagine", "longcat_full", "kontext",
                                       "klein", "klein_base", "klein_9b"):
                            if self.flux_klein_client is None:
                                from roop.img_editor.flux_edit_comfy_client import get_flux_edit_comfy_client
                                self.flux_klein_client = get_flux_edit_comfy_client()
                            client = self.flux_klein_client

                # An automatic, localized mask already confines the requested
                # change. On an 8 GB card the Full LongCat inpaint path can
                # degrade from seconds to more than a minute per step; the
                # distilled model uses the same mask workflow without changing
                # the semantic plan. Manual and structural edits keep their
                # separately chosen engines.
                if (engine == "longcat" and final_mask is not None
                        and not manual_focal_mask and not body_transform
                        and not high_structural and not _compound_scene_background):
                    try:
                        _vram_focal = get_vram_gb()
                    except Exception:
                        _vram_focal = 0
                    if 0 < _vram_focal <= 10:
                        version = get_longcat_model_config()["model_file"]
                        params = {"denoise": 1.0, "num_inference_steps": 12,
                                  "guidance_scale": 1.0, "mode": "img2img"}
                        print(
                            "[ImgEditor] Máscara automática localizada en GPU de "
                            f"{_vram_focal:.1f} GB: LongCat Turbo, 12 pasos",
                            flush=True,
                        )

                if engine == "kontext" and _longcat_focal_reference:
                    from roop.img_editor.element_selection import load_settings
                    _kontext_focal_settings = load_settings()["edit"]
                    _portrait_crop_options = (
                        {"max_area": float(_kontext_focal_settings["crop_max_area"])}
                        if len(source_faces) == 1 else {})
                    _local_focal_crop = self._crop_focal_context(
                        img, _longcat_focal_mask, **_portrait_crop_options)
                    if _local_focal_crop is None:
                        return img, (
                            "Omitida: la región solicitada no admite un recorte fiable; "
                            "se conserva la imagen y las otras personas"
                        ), None
                    print("[ImgEditor] Kontext focal: recorte medido, otras personas protegidas", flush=True)
                elif engine == "qwen_edit" and _longcat_focal_reference:
                    # v5.1636: Qwen Edit con la foto completa elegía a la
                    # persona equivocada (mujer calva con "Man must be bald",
                    # 2026-12-26). Se le da solo el recorte medido de la
                    # cabeza seleccionada y, si otra cabeza detectada entra
                    # en el recorte, se oculta en la referencia; el composite
                    # final solo pega dentro de la máscara protegida.
                    from roop.img_editor.element_selection import load_settings
                    _qwen_focal_settings = load_settings()["edit"]
                    # En primeros planos la cabeza medida ocupa más del 35%
                    # de la foto (caso real 2026-12-26: 48%); el límite sale
                    # de la configuración, no de un literal que fuerza a
                    # enviar la foto completa con la otra persona visible.
                    _qwen_crop_cap = float(
                        _qwen_focal_settings.get("crop_max_area", 0.35)
                    )
                    _qwen_focal_mask = locals().get("_longcat_focal_mask")
                    if _qwen_focal_mask is not None:
                        _local_focal_crop = self._crop_focal_context(
                            img, _qwen_focal_mask, max_area=_qwen_crop_cap,
                        )
                    if _local_focal_crop is not None:
                        _qwen_reference = _local_focal_crop[0]
                        if _focal_protected_heads is not None:
                            _protected_crop = np.asarray(
                                _focal_protected_heads.crop(
                                    _local_focal_crop[2]).convert("L")
                            ) > 0
                            _selected_crop = np.asarray(
                                _qwen_focal_mask.crop(
                                    _local_focal_crop[2]).convert("L")
                            ) >= 128
                            _hide = _protected_crop & ~_selected_crop
                            if _hide.any():
                                from roop.img_editor.element_selection import (
                                    blind_mask_in_image,
                                )
                                _qwen_reference = blind_mask_in_image(
                                    _qwen_reference,
                                    Image.fromarray(
                                        _hide.astype(np.uint8) * 255, "L"),
                                    dilate_radius=int(
                                        _qwen_focal_settings.get(
                                            "blind_dilate_radius", 0) or 0
                                    ),
                                )
                                print(
                                    "[ImgEditor] Qwen focal: cabezas ajenas "
                                    "ocultas en la referencia",
                                    flush=True,
                                )
                        _generation_image = _qwen_reference
                        _cw, _ch = _generation_image.size
                        print(
                            f"[ImgEditor] Qwen focal crop: {_cw}x{_ch}; "
                            "el modelo no regenera la foto completa",
                            flush=True,
                        )
                    else:
                        print(
                            "[ImgEditor] Crop focal Qwen no viable; la "
                            "protección de máscara sigue limitando el pegado",
                            flush=True,
                        )
                elif (
                    engine == "longcat"
                    and _longcat_focal_reference
                    and locals().get("_longcat_focal_mask") is not None
                    and not body_transform
                    and not high_structural
                ):
                    _focal_full_context = False
                    if locals().get("_hair_subject_no_face", False):
                        # With no reliable face, the full scene is needed to
                        # locate the named subject and keep the other people.
                        _local_focal_crop = (
                            img, _longcat_focal_mask, (0, 0, img.width, img.height),
                        )
                        _focal_full_context = True
                    elif locals().get("_focal_head_plan", False):
                        # A cropped face is a different visual reference for
                        # the edit model and may be redrawn at a different
                        # size. Preserve the source frame as the reference for
                        # every localized head edit; the measured head mask
                        # still limits the final change.
                        _local_focal_crop = (
                            img, _longcat_focal_mask, (0, 0, img.width, img.height),
                        )
                        _focal_full_context = True
                        print(
                            "[ImgEditor] Edición de cabeza: referencia de foto completa, "
                            "integración limitada a la cabeza localizada",
                            flush=True,
                        )
                    else:
                        from roop.img_editor.element_selection import load_settings
                        _kontext_focal_settings = load_settings()["edit"]
                        _local_focal_crop = self._crop_focal_context(
                            img, _longcat_focal_mask,
                            max_area=float(_kontext_focal_settings.get("crop_max_area", 0.35))
                        )
                    if _local_focal_crop is not None:
                        _crop_image = _local_focal_crop[0]
                        _crop_share = (_crop_image.width * _crop_image.height) / max(1, img.width * img.height)
                        _bald_crop = bool(
                            locals().get("_focal_head_plan", False)
                            and self._is_bald_request(prompt_pre_rewrite)
                        )
                        if locals().get("_hair_subject_no_face", False):
                            version = get_longcat_model_config()["model_file"]
                            params = {"denoise": 1.0, "num_inference_steps": 12,
                                      "guidance_scale": 1.0, "mode": "img2img"}
                            prompt_enhanced += (
                                " Edit the person who currently has visible hair; "
                                "leave people who are already bald unchanged."
                            )
                            print(
                                "[ImgEditor] Perfil sin cara detectada: LongCat Turbo "
                                "ve la foto completa; solo se integra el pelo localizado",
                                flush=True,
                            )
                        elif _bald_crop:
                            version = get_longcat_model_config()["model_file"]
                            params = {"denoise": 1.0, "num_inference_steps": 12,
                                      "guidance_scale": 1.0, "mode": "img2img"}
                            print(
                                f"[ImgEditor] Edición de calvicie ({_crop_share:.1%} de referencia): "
                                "LongCat Turbo, 12 pasos",
                                flush=True,
                            )
                        elif _crop_share >= 0.20 and not _focal_full_context:
                            _core_y, _core_x = np.where(np.asarray(_longcat_focal_mask.convert("L")) >= 160)
                            if _core_x.size:
                                _box = _local_focal_crop[2]
                                _margins = (
                                    int(_core_x.min()) - _box[0],
                                    _box[2] - int(_core_x.max()) - 1,
                                    int(_core_y.min()) - _box[1],
                                    _box[3] - int(_core_y.max()) - 1,
                                )
                                if max(_margins) <= 2:
                                    _roomier_crop = self._crop_focal_context(
                                        img, _longcat_focal_mask, max_area=0.55
                                    )
                                    if _roomier_crop is not None:
                                        _local_focal_crop = _roomier_crop
                                        print("[ImgEditor] Crop Klein ampliado con contexto para evitar borde cortado", flush=True)
                            # A larger focal appearance edit can use the
                            # lighter local EDIT model while preserving pose.
                            engine = "klein"
                            version = "flux-2-klein-base-4b-Q4_K_S.gguf"
                            params = {"denoise": 1.0, "num_inference_steps": 4,
                                      "guidance_scale": 1.0, "mode": "img2img"}
                            prompt_enhanced = (
                                f"Edit this exact photo: {prompt.strip().rstrip('.')}. "
                                "Preserve the same face, expression, pose, other people and background."
                            )
                            print(
                                f"[ImgEditor] Crop de cabeza ({_crop_share:.1%}): "
                                "Klein EDIT local para conservar cara y pose",
                                flush=True,
                            )

                if client and not (use_flux_structural_inpaint and result is not None):
                    if body_transform or override_e:
                        # Params Y prompt se calcularon con el engine ORIGINAL:
                        # tras el override se recalculan con el real (log 13:33:
                        # klein→turbo corrió con steps=4 de klein + prompt plano
                        # sin instrucción fuerte). Estructural, sin vocabulario.
                        params = self.auto_detect_params(analysis, engine)
                        if num_inference_steps:
                            params["num_inference_steps"] = num_inference_steps
                        if guidance_scale:
                            params["guidance_scale"] = guidance_scale
                        if denoise:
                            params["denoise"] = denoise
                        print(f"[ImgEditor] Params recalculados para {engine}: denoise={params['denoise']:.2f}, steps={params['num_inference_steps']}, cfg={params['guidance_scale']:.1f}")
                        if override_e:
                            _eff_ov = "longcat_full" if (body_transform and engine in ("klein", "klein_base", "klein_9b")) else engine
                            prompt_enhanced = self._compose_generation_prompt(
                                prompt, img_context=img_description, engine=_eff_ov, magnitude=mag_suggested,
                                quality_only=quality_only, has_quality_request=has_quality_request,
                                enhance_tier=enhance_tier, high_structural=high_structural,
                                structural_bias=structural_bias, body_transform=body_transform,
                                mask_target=mask_target, quality_hybrid=quality_hybrid,
                                detected_age=detected_age, shot_type=shot_type,
                                body_direction=str(analysis.get("body_direction", "change")),
                                body_intensity=float(analysis.get("body_transform_intensity", 0.0)),
                                angle_change=bool(analysis.get("angle_change", False)),
                                pose_change=bool(analysis.get("pose_change", False)),
                            )
                            prompt_enhanced = self._apply_pov_hint(prompt_enhanced, analysis, quality_only)
                            print(f"[ImgEditor] Prompt recompuesto para {engine}: {prompt_enhanced}", flush=True)
                    # El reintento de geometría de más abajo lee `_vision_body`
                    # en todas las ramas. Solo se asignaba dentro del `else`
                    # final, así que en hart/qwen_edit/kontext la lectura
                    # lanzaba UnboundLocalError y la entrega se perdía con
                    # «SIN IMAGEN» pese a que el motor ya había generado.
                    _vision_body = False
                    if engine == "hart":
                        print("[ImgEditor] Generando con HART (autoregresivo) - prompt puro...")
                        hart_prompt = prompt_enhanced or prompt
                        try:
                            ok, load_msg = client.load()
                            if not ok:
                                return None, load_msg or "HART no disponible", final_mask
                        except Exception:
                            pass

                        if not self._active_budget_left():
                            return None, "Presupuesto de pasadas agotado", final_mask
                        _image_strength = 1.0 if body_transform else (0.9 if analysis.get("mag", 0) >= 0.62 else 0.7)
                        result_obj, msg = client.generate(
                            prompt=hart_prompt,
                            num_inference_steps=params.get("num_inference_steps", 8),
                            guidance_scale=params.get("guidance_scale", 4.5),
                            source_image=img,
                            image_strength=_image_strength,
                        )
                        if result_obj:
                            self._spend_active_pass()
                    elif engine == "qwen_edit":
                        self._release_local_gpu_before_comfy()
                        # v5.1451 — la versión del modelo (nsfw/2511/q2/q3) sale de
                        # config/editor_selection.json (edit.qwen_version); el cliente
                        # mapea cada clave al GGUF NSFW Rapid AIO (diffusion_models/v23).
                        from roop.img_editor.element_selection import load_settings as _load_edit_settings
                        qwen_version = _load_edit_settings().get("edit", {}).get("qwen_version", "q2")
                        success, msg = client.load(qwen_version=qwen_version)
                        if not success:
                            return None, msg or "Qwen-Image-Edit no disponible", final_mask
                        if not self._active_budget_left():
                            return None, "Presupuesto de pasadas agotado", final_mask
                        qwen_prompt = prompt_enhanced or prompt
                        # v5.1451: construir gen_params con los parámetros esperados por el cliente
                        gen_params = {
                            # v5.1636: si la cabeza focal tiene recorte
                            # medido, Qwen recibe solo ese recorte.
                            "image": _generation_image,
                            "prompt": qwen_prompt,
                            "num_inference_steps": params.get("num_inference_steps"),
                            "guidance_scale": params.get("guidance_scale"),
                            "seed": params.get("seed", None),
                            "denoise": params.get("denoise"),
                            "progress_callback": progress_callback,
                            "cancel_check": cancel_check,
                        }
                        result_obj, msg = self._generate_after_gpu_release(client, **gen_params)
                    else:
                        self._release_local_gpu_before_comfy()
                        # v5.1232 — el cambio corporal medido («quitar») se
                        # ejecuta en el motor CON VISIÓN también en la ruta
                        # global. Medido: en Kontext el negative es inerte
                        # (CFG=1) y la instrucción no se cumple (piel 0,0676;
                        # la generación salía como un personaje anime, 100 % de
                        # píxeles cambiados); con el motor con visión se
                        # cumple (0,5299). Esta ruta global ya reinterpreta el
                        # marco entero, así que la receta del motor con
                        # visión encaja sin collage.
                        from roop.img_editor.selected_region_edit import VISION_BODY_MODEL
                        _vision_body = bool(
                            body_transform
                            and str(_state_direction).lower() == "uncover"
                            and engine == "kontext")
                        if _vision_body:
                            load_params = {
                                "flux_version": VISION_BODY_MODEL,
                                "allow_vision_engine": True,
                            }
                        else:
                            if "qwen" in engine:
                                load_params = {"qwen_version": version}
                            elif engine == "longcat":
                                load_params = {"flux_version": version, "allow_vision_engine": True}
                            else:
                                load_params = {"flux_version": version}
                        success, msg = client.load(**load_params)
                        if not success:
                            # Turbo es el motor elegido (spec/00): si no carga
                            # se informa, no se cambia a Klein (ignora mascara).
                            return None, msg, final_mask

# Una región focal detectada no se manda como un inpaint
                        # LongCat (su VAE puede rellenarla de gris), ni se deja
                        # regenerar sobre el fotograma entero. Se genera un crop
                        # con contexto y después se repone exactamente en ese
                        # rectángulo. Así el modelo no puede borrar elementos de
                        # la foto fuera de la región visual localizada.
                        _generation_image = img
                        if (
                            _longcat_focal_reference
                            and locals().get("_longcat_focal_mask") is not None
                            and engine in ("longcat", "longcat_full", "imagine", "klein", "kontext")
                        ):
                            if _local_focal_crop is None:
                                from roop.img_editor.element_selection import load_settings
                                _kontext_focal_settings = load_settings()["edit"]
                                _local_focal_crop = self._crop_focal_context(
                                    img, locals().get("_longcat_focal_mask"),
                                    max_area=float(_kontext_focal_settings.get("crop_max_area", 0.35))
                                )
                            if _local_focal_crop is None:
                                _longcat_focal_reference = False
                                _longcat_focal_mask = None
                                print(
                                    "[ImgEditor] Crop focal no viable; continuando "
                                    "con la foto completa como referencia visual",
                                    flush=True,
                                )
                            else:
                                _generation_image = _local_focal_crop[0]
                                if engine == "kontext":
                                    _generation_image = self._scale_kontext_focal_reference(
                                        _generation_image)
                                _cw, _ch = _generation_image.size
                                if engine == "klein" and min(_cw, _ch) < 256:
                                    _scale = 256.0 / min(_cw, _ch)
                                    _generation_image = _generation_image.resize(
                                        (int(round(_cw * _scale)), int(round(_ch * _scale))),
                                        Image.Resampling.LANCZOS,
                                    )
                                    print(
                                        f"[ImgEditor] Crop Klein ampliado: {_cw}x{_ch} → "
                                        f"{_generation_image.width}x{_generation_image.height}",
                                        flush=True,
                                    )
                                if locals().get("_hair_subject_no_face", False):
                                    print(
                                        f"[ImgEditor] Referencia completa {_cw}x{_ch}; "
                                        "solo se integrará el pelo localizado",
                                        flush=True,
                                    )
                                elif locals().get("_focal_full_context", False):
                                    print(
                                        f"[ImgEditor] Referencia completa {_cw}x{_ch}; "
                                        "solo se integrará la cabeza localizada",
                                        flush=True,
                                    )
                                else:
                                    print(
                                        f"[ImgEditor] Focal crop: {_cw}x{_ch}; "
                                        "el modelo no regenerará la foto completa",
                                        flush=True,
                                    )

                        print(f"[ImgEditor] Enviando a ComfyUI ({engine}, version={version})...")
                        gen_params = {
                            "image": _generation_image, "prompt": prompt_enhanced,
                            "negative_prompt": negative_prompt,
                            "num_inference_steps": params["num_inference_steps"],
                            "guidance_scale": params["guidance_scale"],
                            "seed": seed, "denoise": params["denoise"],
                            "lora_name": lora_name,
                            "lora_strength": lora_strength,
                            "progress_callback": progress_callback,
                        }
                        if (engine == "kontext" and _local_focal_crop is not None
                                and locals().get("_focal_head_plan", False)):
                            # The crop already identifies the person and its
                            # write mask protects the rest. Inferred age/frame
                            # suffixes can override the requested appearance.
                            gen_params["prompt"] = _kontext_focal_settings["prompt_template"].format(
                                instruction=prompt_pre_rewrite)
                            print("[ImgEditor] Kontext focal: instrucción completa en plantilla regional", flush=True)
                        # ControlNet Pose: si hay cambio estructural/postura, generar pose map
                        # para garantizar coherencia anatómica (sin miembros extra/deformes).
                        # Pero NO en pose_change: el esqueleto FUENTE congelaría la pose
                        # vieja y el cambio nunca ocurriría (el bypass ya va sin ancla).
                        if high_structural and not body_transform and not analysis.get("pose_change", False) and engine in ("klein", "longcat", "imagine", "longcat_full", "kontext"):
                            try:
                                from roop.img_editor.controlnet_utils import get_controlnet_utils
                                cn_utils = get_controlnet_utils()
                                pose_np = cn_utils.detect_pose(img)
                                if pose_np is not None:
                                    from PIL import Image as _PILImage
                                    import numpy as _np
                                    pose_pil = _PILImage.fromarray(pose_np.astype(_np.uint8))
                                    gen_params["controlnet_pose_image"] = pose_pil
                                    gen_params["controlnet_strength"] = 0.65
                                    print("[ImgEditor] ControlNet Pose activo (strength=0.65, garantía anatómica)", flush=True)
                            except Exception as e:
                                print(f"[ImgEditor] ControlNet Pose skip: {e}", flush=True)
                        if flux_structural_override:
                            gen_params["denoise"] = min(0.98, max(params["denoise"], 0.97))
                            gen_params["grow_mask_by"] = 48
                            gen_params["mask_image"] = final_mask
                            gen_params["num_inference_steps"] = max(26, params["num_inference_steps"])
                            gen_params["guidance_scale"] = 1.0
                            _flux_target = (
                                self._extract_removal_target(prompt)
                                or self._extract_removal_target(prompt_raw)
                            )
                            if _flux_target:
                                gen_params["prompt"] = self._compose_local_target_prompt(
                                    prompt, _flux_target, lower_body=False,
                                    body_transform=False,
                                )
                        elif high_structural and engine in ("longcat", "imagine", "longcat_full", "kontext"):
                            if structural_inpaint and structural_bias == "remove":
                                gen_params["grow_mask_by"] = 40
                                gen_params["denoise"] = min(0.98, max(params["denoise"], 0.97))
                            elif structural_inpaint and structural_bias == "add":
                                gen_params["grow_mask_by"] = 30
                                gen_params["denoise"] = min(0.98, max(params["denoise"], 0.94))
                        ref_method = self._resolve_reference_latents_method(
                            analysis,
                            background_focus=background_focus,
                            structural_inpaint=structural_inpaint,
                            engine=engine,
                            body_transform=body_transform,
                        )
                        if ref_method:
                            gen_params["reference_latents_method"] = ref_method
                            print(f"[ImgEditor] Kontext ref={ref_method}")
                        # v5.1104 — uncover en Kontext: img2img PURO (denoise del
                        # auto_detect, ~0.83) SIN ReferenceLatent. Evidencia: con
                        # tokens limpios el modelo siempre resuelve a favor de la
                        # foto (Q2+offset=copia, Q4+offset=copia, Q4+uxo=solo
                        # color). Cover/change/no-body siguen en modo EDIT.
                        _bdir_img = str(analysis.get("body_direction", "change")).lower()
                        _body_regime = self._kontext_body_regime(
                            body_transform, _bdir_img, float(params.get("denoise", 0.83)))
                        if engine == "kontext" and _body_regime:
                            gen_params.update(_body_regime)
                            print(f"[ImgEditor] Kontext uncover: img2img PURO denoise={gen_params['kontext_img2img_denoise']:.2f} (sin ReferenceLatent)", flush=True)
                        # v5.1106 — uncover en LongCat: bypass no_kontext CON visión
                        # (Qwen-VL ve género/pose/proporciones, SIN ancla estructural
                        # de latentes → el prompt manda libremente). Régimen probado
                        # en junio para desnudo ("ha seguido las instrucciones").
                        # El patch _patch_strong_edit.py nunca llegó a aplicarse al
                        # manager — este bloque es su implementación real.
                        if engine in ("longcat", "longcat_full") and _bdir_img == "uncover":
                            gen_params["no_kontext"] = True
                            gen_params["drop_edit_image_ref"] = False
                            gen_params["prompt_authority"] = True
                            print("[ImgEditor] Bypass LongCat uncover: Qwen-VL ve la foto, sin ancla (sigue el prompt)", flush=True)
                        # v5.1116 — change FUERTE: mismo bypass que uncover. La matriz
                        # de evidencia (v5.1101-1104) demostró que CUALQUIER ancla de
                        # latentes (offset/uxo) gana a la instrucción en cambios
                        # fuertes — el contenido destino no existe en la fuente y el
                        # modelo resuelve a favor de la foto. A partir de 0.70 el
                        # analizador ya ha clasificado una instrucción como fuerte;
                        # dejar 0.70-0.74 anclado produjo un copy-machine aunque el
                        # prompt exigiera que el cambio fuese visible.
                        # v5.1118 — extendido a NO-body: el log real 07:22 (mag=0.80,
                        # pose no flaggeada por el analyzer) cayó en kontext+offset
                        # = copy machine (std=52). El ancla pierde contra el cambio
                        # por MAGNITUD, no por dirección/flag. Cualquier longcat-family
                        # Sin máscara, solo los cambios realmente fuertes usan
                        # bypass global. Un atributo localizado debe conservar
                        # su máscara de inpaint: es la forma de cambiar el
                        # sujeto sin reconstruir la escena completa.
                        _focal_reference_needs_following = bool(
                            locals().get("_longcat_focal_reference", False)
                            and float(analysis.get("appearance_score", 0.0)) >= 0.08
                            and float(analysis.get("magnitude", 0.0)) >= 0.65
                        )
                        if (final_mask is None
                                and (
                                    body_transform
                                    or float(analysis.get("magnitude", 0.0)) >= 0.75
                                    or _focal_reference_needs_following
                                )
                                and (_bdir_img != "uncover" or not body_transform)
                                and engine in ("longcat", "imagine", "longcat_full")):
                            gen_params["no_kontext"] = True
                            gen_params["drop_edit_image_ref"] = False
                            gen_params["prompt_authority"] = True
                            _follow_reason = (
                                "región focal localizada" if _focal_reference_needs_following
                                else f"magnitud={analysis.get('magnitude', 0.0):.2f}"
                            )
                            print(
                                f"[ImgEditor] LongCat fuerte ({_follow_reason}): "
                                "Qwen-VL ve la foto y la instrucción tiene prioridad",
                                flush=True,
                            )
                        if _compound_scene_background:
                            gen_params["no_kontext"] = True
                            gen_params["drop_edit_image_ref"] = False
                            print("[ImgEditor] Entorno: generación fuerte y composición solo del fondo", flush=True)
                        if bool(analysis.get("multi_region_edit", False)) and engine in ("longcat", "imagine", "longcat_full"):
                            # El plan viene del rewriter; para varios destinos se
                            # refuerza el muestreo pero se mantiene la referencia
                            # visual. Es una decisión de complejidad, no una lista
                            # de instrucciones codificada.
                            gen_params["reference_latents_method"] = "index"
                            gen_params["denoise"] = max(float(gen_params.get("denoise", 0.0)), 0.90)
                            gen_params["num_inference_steps"] = max(int(gen_params.get("num_inference_steps", 0)), 30)
                            gen_params["guidance_scale"] = max(float(gen_params.get("guidance_scale", 0.0)), 3.5)
                            print("[ImgEditor] Multi-región: referencia index + muestreo reforzado (30 pasos, denoise 0.90)", flush=True)
                        # v5.1111 — POV (sin body): mismo régimen que uncover —
                        # Qwen-VL ve la foto (género/pose/escena) pero SIN ancla
                        # de latentes → el prompt manda y el modelo alucina la
                        # vista nueva. Con ancla (EDIT+offset) la vista NUNCA
                        # cambia (evidencia v5.1101-1105: offset = copy machine).
                        if (not body_transform) and analysis.get("angle_change", False) and engine in ("longcat", "imagine", "longcat_full"):
                            gen_params["no_kontext"] = True
                            gen_params["drop_edit_image_ref"] = False
                            gen_params["prompt_authority"] = True
                            print("[ImgEditor] POV bypass: Qwen-VL ve la foto, sin ancla → alucina vista nueva", flush=True)
                        # Postura nueva: mismo bypass (el ancla conserva la pose).
                        if (not body_transform) and analysis.get("pose_change", False) and engine in ("longcat", "imagine", "longcat_full"):
                            gen_params["no_kontext"] = True
                            gen_params["drop_edit_image_ref"] = False
                            gen_params["prompt_authority"] = True
                            print("[ImgEditor] POSE bypass: Qwen-VL ve la foto, sin ancla → alucina postura nueva", flush=True)
                        # v5.1118 — pose SIN flag pero mag>=0.75: el analyzer a veces
                        # no detecta la pose (log real: 'leans over' → Structural=0.07,
                        # pose_change=False) pero el cambio igualmente es fuerte. El
                        # bypass de magnitud de arriba ya lo cubre; este elif solo
                        # ajusta el mensaje. (No-op real: la condición mag>=0.75 del
                        # bloque v5.1118 dispara primero.)
                        # Bypass sin ancla = regeneración global: la máscara focal
                        # no tiene sentido aquí (el KSampler arranca de latente
                        # vacío; el cliente la ignora al encolar) y el composite
                        # post-generación repintaría la foto ORIGINAL sobre el
                        # cambio (log 19:15: subject + composite → pelo original
                        # de vuelta, calvo no ejecutado). Global puro, salvo
                        # inpaint estructural que SÍ necesita su máscara.
                        if (bool(gen_params.get("no_kontext", False)) and final_mask is not None
                                and not structural_inpaint and not flux_structural_override
                                and not _compound_scene_background and not manual_focal_mask):
                            final_mask = None
                            print("[ImgEditor] Bypass sin ancla → global puro (sin máscara focal ni composite: el cambio manda)", flush=True)
                        # El engine puede ser override a longcat_full más adelante.
                        # Usar effective_engine para decisiones de prompt/denoise.
                        effective_engine_for_check = "longcat_full" if body_transform else engine
                        # v5.1098: Kontext body-uncover entra a strong/bypass como
                        # longcat (ancla VAEEncode 0.93 conserva la ropa).
                        # Sin esto el body-Kontext nunca subía de 0.93.
                        if body_transform and engine == "kontext":
                            effective_engine_for_check = "longcat"
                        strong_edit = body_transform or (mag_suggested >= 0.75 and effective_engine_for_check in ("longcat", "imagine", "longcat_full", "kontext"))
                        if strong_edit and engine == "kontext" and body_transform:
                            _bdir = str(analysis.get("body_direction", "change")).lower()
                            if _bdir == "uncover":
                                # v5.1101: 4.8→3.5 (el 4.8 no movía la aguja, log 08:41;
                                # la adherencia la da el método uxo/uno, no más guidance)
                                gen_params["guidance_scale"] = max(gen_params.get("guidance_scale", params["guidance_scale"]), params["guidance_scale"], 3.5)
                            else:
                                gen_params["guidance_scale"] = max(gen_params.get("guidance_scale", params["guidance_scale"]), params["guidance_scale"], 3.5)
                            print(f"[ImgEditor] Kontext body strong (EDIT): guidance={gen_params['guidance_scale']:.1f}", flush=True)
                        # Los parámetros ya vienen adaptativos desde auto_detect_params().
                        # No se fuerzan overrides agresivos aquí porque rompían la
                        # preservación de identidad/rostro y alejaban el resultado
                        # de la imagen original. Cualquier ajuste fino se hace en
                        # auto_detect_params(), no por condiciones sueltas.
                        if _vision_body and (
                            not angle_change and not pose_change
                            and final_mask is None and mask_image is None
                            and _compound_depth == 0
                        ):
                            print(
                                "[ImgEditor] Cambio corporal: el marco no se "
                                "reinterpreta; se conserva la foto",
                                flush=True,
                            )
                            return img, (
                                "Sin selección: el cambio corporal no se "
                                "colocó en una persona; se conserva la foto"
                            ), None
                        if _vision_body:
                            # Receta medida del motor con visión: el texto es la
                            # única autoridad (sin ancla de latentes), sin
                            # agujero —el marco se reinterpreta entero— y con el
                            # negative medido dentro del texto (con CFG=1 el
                            # negative no tiene efecto propio).
                            gen_params["no_kontext"] = True
                            gen_params["drop_edit_image_ref"] = False
                            gen_params["prompt_authority"] = True
                            gen_params["guidance_scale"] = 1.0
                            gen_params["num_inference_steps"] = 12
                            gen_params["denoise"] = 1.0
                            gen_params.pop("mask_image", None)
                            gen_params.pop("kontext_img2img_denoise", None)
                            if negative_prompt:
                                gen_params["prompt"] = (
                                    f"{gen_params['prompt']} Avoid: {negative_prompt}.")
                            print("[ImgEditor] Cambio corporal: motor con visión "
                                  "(el texto manda; el marco se reinterpreta)", flush=True)
                        if "qwen" not in engine and not flux_structural_override:
                            gen_params["mask_image"] = (
                                final_mask if engine != "kontext" and mask_mode in ["manual", "global"]
                                and not _compound_scene_background else None
                            )
                            if gen_params["mask_image"] is not None:
                                print(
                                    f"[ImgEditor] Máscara focal entregada al cliente "
                                    f"(modo={mask_mode}, cobertura={self._mask_coverage(gen_params['mask_image']):.1%})",
                                    flush=True,
                                )
                            elif final_mask is not None:
                                print(
                                    f"[ImgEditor] Máscara focal no enviada (modo={mask_mode}, motor={engine})",
                                    flush=True,
                                )

                        if cancel_check and cancel_check():
                            return None, "Cancelado", final_mask
                        gen_params["cancel_check"] = cancel_check
                        if not self._active_budget_left():
                            result_obj, msg = None, "Presupuesto de pasadas agotado"
                            print(
                                "[ImgEditor] Generación omitida: "
                                "presupuesto de pasadas agotado",
                                flush=True,
                            )
                        else:
                            result_obj, msg = self._generate_after_gpu_release(client, **gen_params)
                        if cancel_check and cancel_check():
                            return None, "Cancelado", final_mask
                    if result_obj:
                        self._spend_active_pass()
                        result = result_obj.image
                        if _vision_body and result.size != img.size:
                            # El motor con visión entrega a 1 MP (832×1248 para
                            # una foto 400×600). La salida se devuelve con la
                            # geometría de la foto de entrada, como el resto de
                            # las rutas.
                            result = result.resize(img.size, Image.Resampling.LANCZOS)
                            print("[ImgEditor] Geometría de la foto conservada "
                                  f"({result.size[0]}×{result.size[1]})", flush=True)
                        # v5.1220 (puerto a la ruta viva) — una instrucción de
                        # apariencia no autoriza personas nuevas. La ruta Turbo
                        # que contenía esta compuerta quedó inalcanzable tras el
                        # alias longcat→kontext (9b5b6d0): el modelo pintó una
                        # cara sobre la coronilla del calvo y el pegado la
                        # conservó porque textura nueva mide como cambio real.
                        # Un solo reintento con las mismas personas; si el
                        # modelo vuelve a pintarla o el retry falla, esa
                        # región se restaura de la foto original. Pose,
                        # add-person y structural quedan exentos: ahí la gente
                        # nueva ES la petición.
                        if (
                            _local_focal_crop is None
                            and self._instruction_preserves_face_layout(prompt)
                            and self._active_budget_left()
                            and not (cancel_check and cancel_check())
                            and self._added_face_mask(
                                img, result, detected_faces or source_faces,
                            ) is not None
                        ):
                            print(
                                "[ImgEditor] Cara añadida por el modelo sin "
                                "contrapartida en la foto; segundo intento "
                                "con las mismas personas",
                                flush=True,
                            )
                            retry_params = dict(gen_params)
                            retry_params["prompt"] = self._same_people_retry_prompt(
                                gen_params.get("prompt") or prompt_enhanced or prompt
                            )
                            try:
                                retry_obj, retry_msg = self._generate_after_gpu_release(client, **retry_params)
                            except Exception as retry_error:
                                retry_obj, retry_msg = None, str(retry_error)
                            if cancel_check and cancel_check():
                                return None, "Cancelado", final_mask
                            if retry_obj is not None:
                                self._spend_active_pass()
                                retry_image = retry_obj.image.convert("RGB")
                                if _vision_body and retry_image.size != img.size:
                                    retry_image = retry_image.resize(
                                        img.size, Image.Resampling.LANCZOS,
                                    )
                                if retry_image.size == result.size:
                                    result = retry_image
                            leftover_face = self._added_face_mask(
                                img, result, detected_faces or source_faces,
                            )
                            if (leftover_face is not None
                                    and result.size == img.size):
                                result = Image.composite(
                                    img, result.convert("RGB"), leftover_face,
                                )
                                msg = (
                                    f"{msg}; cara añadida restaurada de la "
                                    "foto original"
                                )
                                print(
                                    "[ImgEditor] El segundo intento conserva "
                                    "una cara añadida; esa región se "
                                    "restaura de la foto original",
                                    flush=True,
                                )
                            msg = f"{msg}; segundo intento: {retry_msg}"
                        if _compound_scene_background:
                            scene_masker = self._get_clipseg_masker()
                            try:
                                scene_result, scene_error, _scene_head_preserve_mask = self._compose_scene_preserving_heads(
                                    img, result, final_mask, source_faces, scene_masker,
                                )
                            finally:
                                scene_masker.unload()
                            if scene_result is None:
                                print(f"[ImgEditor] Entorno omitido: {scene_error}", flush=True)
                                return img, f"Omitida: {scene_error}; se conserva la edición anterior", None
                            result = scene_result
                            final_mask = None
                            print("[ImgEditor] Entorno integrado; cabezas de la primera pasada conservadas", flush=True)
                        if _local_focal_crop is not None:
                            try:
                                _crop_source, _crop_mask, _crop_box = _local_focal_crop
                                if result.size != _crop_source.size:
                                    result = result.resize(_crop_source.size, Image.Resampling.LANCZOS)
                                # Use the grounded region from the input. For
                                # head edits this contains the complete head;
                                # a hair-only paste can overlap generated skin
                                # with the original eyes or ears.
                                _composite_mask = locals().get("_longcat_focal_mask")
                                _crop_soft_mask = self._feather_mask(
                                    _composite_mask.crop(_crop_box), amount=6
                                )
                                # v5.1636: todo motor con recorte focal
                                # (Kontext, Qwen Edit, ...) respeta el
                                # soporte medido y no invade cabezas ajenas.
                                # El suavizado no puede abrir píxeles fuera
                                # de la región ni pisar la protección.
                                alpha = np.asarray(_crop_soft_mask).copy()
                                alpha[np.asarray(_composite_mask.crop(_crop_box)) == 0] = 0
                                if _focal_protected_heads is not None:
                                    protected = np.asarray(_focal_protected_heads.crop(_crop_box)) > 0
                                    alpha[protected] = 0
                                _crop_soft_mask = Image.fromarray(alpha, "L")
                                _focal_write_mask = Image.new("L", img.size, 0)
                                _focal_write_mask.paste(
                                    Image.fromarray(np.where(alpha > 0, 255, 0).astype(np.uint8), "L"),
                                    _crop_box,
                                )
                                _crop_result = Image.composite(result, _crop_source, _crop_soft_mask)
                                _full_result = img.copy()
                                _full_result.paste(_crop_result, _crop_box)
                                if (engine == "kontext"
                                        and _kontext_focal_settings.get("head_blend_method") == "normal_clone"):
                                    try:
                                        from roop.img_editor.selected_region_edit import _blend_head_boundary
                                        _matched = _blend_head_boundary(
                                            img, result, _focal_write_mask, _crop_box)
                                        if not self._edit_is_nearly_unchanged(
                                                _crop_source, _matched.crop(_crop_box)):
                                            _full_result = _matched
                                            print("[ImgEditor] Borde de cabeza focal armonizado con la foto", flush=True)
                                    except Exception as _focal_blend_error:
                                        print(f"[ImgEditor] Ajuste de borde focal omitido: {_focal_blend_error}", flush=True)
                                result = _full_result
                                final_mask = _composite_mask
                                _local_focal_generated = True
                                _focal_output_composited = True
                                print(
                                    "[ImgEditor] Región localizada integrada; "
                                    "exterior de la foto intacto",
                                    flush=True,
                                )
                            except Exception as _crop_integrate_error:
                                if engine == "kontext":
                                    return img, (
                                        f"Omitida: no se pudo integrar la región medida ({_crop_integrate_error}); "
                                        "se conserva la imagen y las otras personas"
                                    ), None
                                note = (
                                    f"Error al integrar el recorte focal: {_crop_integrate_error}. "
                                    "Se entrega el recorte generado sin modificar la foto completa."
                                )
                                print(f"[ImgEditor] {note}", flush=True)
                                return result, note, _local_focal_crop[1]
                        if result.size != img.size and engine != "hart":
                            # v5.1153 — RESOLUCIÓN DE SALIDA: conservar la mayor de las
                            # dos áreas. Antes se forzaba SIEMPRE img.size con LANCZOS:
                            # (a) original pequeño (665×600) → la salida del modelo a
                            # 1MP (1072×976) se REDUCÍA tirando el detalle generado
                            # (log real: edit_1789505211.png salió a 665×600);
                            # (b) original grande (3692×3840) → la salida 1MP se
                            # AMPLIABA con LANCZOS puro = blanda ("poca resolución").
                            _ow, _oh = img.size
                            _rw, _rh = result.size
                            if _rw * _rh >= _ow * _oh:
                                _target_size = (_rw, _rh)
                            else:
                                _target_size = (_ow, _oh)
                            _enlarged_gen = (_rw * _rh) < (_ow * _oh)
                            _ratio_up = (max(_target_size) / max(1.0, float(max(_rw, _rh)))) if _enlarged_gen else 1.0
                            if _target_size != result.size:
                                result = result.resize(_target_size, Image.LANCZOS)
                            if _target_size != img.size:
                                img = img.resize(_target_size, Image.LANCZOS)
                            print(f"[ImgEditor] Resolución de salida: {_target_size[0]}x{_target_size[1]} (modelo {_rw}x{_rh}, original {_ow}x{_oh})", flush=True)
                            # Ampliación grande del resultado del modelo (>=1.6x):
                            # LANCZOS solo interpola. Añadir textura REAL con ESRGAN
                            # x2 full-frame blend (el finisher ya guarda tiles y VRAM;
                            # falla silenciosa si el modelo no está).
                            if _enlarged_gen and _ratio_up >= 1.35:
                                try:
                                    from roop.img_editor.image_quality_pipeline import get_quality_finisher as _gqf
                                    _res_img, _res_note = _gqf().esrgan_x2_fullframe_blend(
                                        result, tier="hd", blend=0.35
                                    )
                                    if _res_note:
                                        result = _res_img
                                        print(f"[ImgEditor] Textura ESRGAN en ampliación: {_res_note}", flush=True)
                                except Exception as _e_esr:
                                    print(f"[ImgEditor] ESRGAN en ampliación omitido: {_e_esr}", flush=True)
                        # Color transfer adaptativo: solo si la generada diverge del original.
                        # Mide divergencia en saturación media (HSV-S) y la corrige vía LAB.
                        # Sin hardcode: el umbral sale de la propia estadística, no de palabras.
                        # v5.1122 — también en RÉGIMEN BYPASS (mag>=0.75 + longcat-family):
                        # la regeneración total (denoise 1.0, sin ancla) quema colores
                        # (log 08:41: std=90.57, mean=144.73) y body_transform era False
                        # → nunca corregía. Mismo régimen, misma corrección.
                        _bypass_color = (
                            mag_suggested >= 0.75
                            and engine in ("longcat", "longcat_full", "imagine")
                        )
                        if (body_transform or _bypass_color) and not quality_only and engine != "hart" and not _compound_scene_background:
                            try:
                                import cv2 as _cv2
                                import numpy as _np
                                _src = _np.array(img.convert("RGB"))
                                _dst = _np.array(result.convert("RGB"))
                                _src_hsv = _cv2.cvtColor(_src, _cv2.COLOR_RGB2HSV).astype(_np.float32)
                                _dst_hsv = _cv2.cvtColor(_dst, _cv2.COLOR_RGB2HSV).astype(_np.float32)
                                _sat_src = float(_src_hsv[:, :, 1].mean())
                                _sat_dst = float(_dst_hsv[:, :, 1].mean())
                                _sat_ratio = _sat_dst / max(1.0, _sat_src)
                                # Solo corregir si la saturación diverge >35% (tolerancia natural del modelo)
                                if abs(_sat_ratio - 1.0) > 0.35:
                                    # Corrección HSV adaptativa: escala la saturación (S) para alinearla
                                    # con la fuente sin destruir la varianza cromática ni los canales de color.
                                    # Reinhard LAB aplastaba los canales A y B (scale ~0.4) provocando
                                    # piel de cadáver grisácea/verdosa y alteración radical de tonos.
                                    # La corrección es bidireccional: el bypass puede tanto
                                    # quemar como deslavar la foto. El límite evita convertir
                                    # una edición intencionalmente neutra en una sobresaturada.
                                    _corr_ratio = min(1.65, max(0.55, 1.0 / _sat_ratio))
                                    _corr_eff = 1.0 + (_corr_ratio - 1.0) * 0.70
                                    _dst_hsv[:, :, 1] = _np.clip(_dst_hsv[:, :, 1] * _corr_eff, 0, 255)
                                    # Alineación suave de luminancia media (V) sin aplastar varianza
                                    _v_src_m = _src_hsv[:, :, 2].mean()
                                    _v_dst_m = _dst_hsv[:, :, 2].mean()
                                    _dst_hsv[:, :, 2] = _np.clip(_dst_hsv[:, :, 2] + (_v_src_m - _v_dst_m) * 0.4, 0, 255)
                                    from PIL import Image as _PILImage
                                    result = _PILImage.fromarray(_cv2.cvtColor(_dst_hsv.astype(_np.uint8), _cv2.COLOR_HSV2RGB))
                                    print(f"[ImgEditor] Color adaptativo HSV aplicado (sat {1.0:.2f}→{_sat_ratio:.2f}, corr={_corr_eff:.2f})", flush=True)
                                else:
                                    print(f"[ImgEditor] Color OK (sat ratio {_sat_ratio:.2f}, sin corrección)", flush=True)
                            except Exception as e:
                                print(f"[ImgEditor] Color transfer omitido: {e}", flush=True)

                        # Restaurar rostros originales (el bypass/body pierde identidad).
                        # FacePreserver DESHABILITADO POR PREFERENCIA DEL USUARIO
                        # (lo ha dicho muchas veces: es lo que menos le importa).
                        # El output del modelo es final, sin paste manual.
                        # Para re-activar: poner _FP_ENABLED = True.
                        _FP_ENABLED = False
                        _do_fp_pov = False
                        _do_fp_body = False
                        if _FP_ENABLED and (_do_fp_pov or _do_fp_body):
                            try:
                                from roop.img_editor.face_preserver import FacePreserver
                                fp = FacePreserver()
                                ok_fp, _ = fp.initialize()
                                if ok_fp:
                                    restored = fp.preserve_faces(
                                        img.convert("RGB"), result.convert("RGB")
                                    )
                                    if restored is not None:
                                        result = restored
                                        _fp_kind = "POV" if _do_fp_pov else "BODY"
                                        print(f"[ImgEditor] FacePreserver {_fp_kind}: cara original restaurada (cuerpo/vista regenerados, identidad facial intacta)", flush=True)
                            except Exception as e:
                                print(f"[ImgEditor] FacePreserver omitido: {e}", flush=True)

                        if final_mask and engine != "hart" and not locals().get("_focal_output_composited", False):
                            if _compound_depth > 0 and _compound_region_hint.strip():
                                _compound_generated_reference = result.copy()
                            # v5.1153: la máscara se crea a tamaño del original; con la
                            # resolución de salida máxima puede no coincidir con result.
                            try:
                                if final_mask.size != result.size:
                                    final_mask = final_mask.resize(result.size)
                            except Exception:
                                pass
                            if flux_structural_override or structural_inpaint:
                                soft_mask = self._feather_mask(final_mask, amount=25)
                                result = Image.composite(result, img.copy(), soft_mask)
                            else:
                                if not _compound_scene_background:
                                    result = self._apply_skin_tone_match(img, result, final_mask)
                                feather_amt = 8 if _compound_scene_background else (32 if (quality_hybrid or background_focus) else 20)
                                soft_mask = self._feather_mask(final_mask, amount=feather_amt)
                                result = Image.composite(result, img.copy(), soft_mask)

            quality_primary = bool(analysis.get("quality_primary", False))
            if result is not None and (quality_only or quality_primary or quality_hybrid or auto_upscale):
                if cancel_check and cancel_check():
                    return None, "Cancelado", final_mask
                q_gen = bool(analysis.get("quality_use_generative", False))
                # Solo el pulido híbrido que realmente abre ComfyUI necesita
                # desalojar caches locales. En Calidad pura sería contraproducente:
                # libera ESRGAN/CodeFormer para recargarlos inmediatamente y deja
                # la siguiente mejora más lenta sin aportar nada.
                if q_gen:
                    try:
                        self._release_local_gpu_before_comfy()
                    except Exception:
                        pass
                else:
                    print(
                        "[ImgEditor] Calidad clásica: caches locales conservados (sin carga ComfyUI)",
                        flush=True,
                    )
                try:
                    q_faces = bool(analysis.get("quality_preserve_faces", True))
                    q_steps = analysis.get("quality_steps")
                    if quality_only or quality_primary:
                        from roop.img_editor.top_tier_finish import run_top_tier_quality
                        result, fin_note, quality_analysis = run_top_tier_quality(
                            result,
                            enhance_tier=enhance_tier,
                            use_generative=q_gen,
                            preserve_faces=q_faces,
                            progress_callback=progress_callback,
                            cancel_check=cancel_check,
                            quality_steps=q_steps,
                        )
                    elif quality_hybrid:
                        from roop.img_editor.top_tier_finish import run_quality_enhance_after_edit
                        result, fin_note, quality_analysis = run_quality_enhance_after_edit(
                            result,
                            img,
                            enhance_tier=enhance_tier,
                            use_generative=q_gen,
                            preserve_faces=q_faces,
                            progress_callback=progress_callback,
                            cancel_check=cancel_check,
                            quality_steps=q_steps,
                        )
                    else:
                        from roop.img_editor.image_quality_pipeline import get_quality_finisher
                        finisher = get_quality_finisher()
                        result, fin_note, quality_analysis = finisher.finish(
                            result,
                            upscale=auto_upscale,
                            enhance_tier="hd",
                            sharpen_image=True,
                            denoise=False,
                            ultra=False,
                            depixelize_image=False,
                            tile_restore=False,
                            cancel_check=cancel_check,
                            progress_callback=progress_callback,
                        )
                    self._last_quality_analysis = quality_analysis
                    if cancel_check and cancel_check():
                        return None, "Cancelado", final_mask
                    if quality_analysis and quality_analysis.get("summary"):
                        msg = f"{msg} | {quality_analysis['summary']}"
                    msg = f"{msg} | {fin_note}" if fin_note else msg
                    print(f"[ImgEditor] Post-calidad: {fin_note}")
                except Exception as e:
                    print(f"[ImgEditor] Post-calidad omitido: {e}")

            polish_analysis = None
            if result is not None and not quality_only and not quality_hybrid:
                try:
                    from roop.img_editor.top_tier_finish import (
                        run_top_tier_edit_finish,
                        should_edit_top_finish,
                    )
                    skip_heavy_polish = bool(
                        analysis.get("body_transform")
                        or float(analysis.get("magnitude", 0.0)) >= 0.62
                    )
                    # El pulido LongCat Full en 8GB va con offload (log 12:56:
                    # 547s por 16 steps) — impuesto brutal a cada edit medio.
                    # En VRAM <11GB se salta y las caras las restaura CodeFormer
                    # (ONNX, rápido) en el paso de abajo.
                    try:
                        _vram_polish = get_vram_gb()
                    except Exception:
                        _vram_polish = 0
                    _low_vram_polish = bool(_vram_polish and _vram_polish < 11)
                    if _low_vram_polish and should_edit_top_finish(analysis) and not skip_heavy_polish:
                        print(f"[ImgEditor] Polish Full omitido en {_vram_polish:.0f}GB VRAM (offload ~9min) — caras vía CodeFormer", flush=True)
                        skip_heavy_polish = True
                    if should_edit_top_finish(analysis) and not skip_heavy_polish:
                        print("[ImgEditor] Acabado TOP post-edit (LongCat pulido + caras)")
                        result, polish_note, polish_analysis = run_top_tier_edit_finish(
                            result,
                            img,
                            analysis,
                            enhance_tier=enhance_tier or "hd",
                            progress_callback=progress_callback,
                            cancel_check=cancel_check,
                        )
                        if polish_note and "omitido" not in polish_note:
                            msg = f"{msg} | {polish_note}" if msg else polish_note
                            print(f"[ImgEditor] Post-acabado TOP: {polish_note}")
                    elif bool(analysis.get("has_quality_request")):
                        from roop.img_editor.hyperreal_polish import polish_result_image
                        result, polish_note, polish_analysis = polish_result_image(
                            result, tier=enhance_tier or "hd",
                        )
                        if polish_note and "omitido" not in polish_note:
                            msg = f"{msg} | {polish_note}" if msg else polish_note
                            print(f"[ImgEditor] Post-acabado: {polish_note}")
                except Exception as e:
                    print(f"[ImgEditor] Post-acabado omitido: {e}")

            # v5.1145 — COLOR/CALIDAD AUTOMÁTICOS MEDIDOS (una pasada, bucle de feedback).
            # La queja recurrente es que la salida del edit sale con poca nitidez y
            # posterizada. Hasta ahora la mejora solo corría si el USUARIO pedía
            # calidad (quality_enhance) o si el polish top disparaba. Ahora se
            # analiza SIEMPRE la imagen RESULTADO (medida, no asumida): si el
            # finisher detecta posterización alta o nitidez baja, se aplica una
            # pasada adaptativa de color/nitidez/textura — como el bucle v5.1129
            # del modo calidad pero para toda edición. Respeta lo ya hecho por el
            # pipeline TOP (se re-mide el RESULTADO final, solo corrige si hace falta).
            _face_quality_analysis = None
            _candidate_poster = 0.0
            _candidate_restore = 0.0
            if result is not None and not quality_only:
                try:
                    from roop.img_editor.image_quality_pipeline import get_quality_finisher
                    from roop.img_editor.hyperreal_polish import polish_result_image
                    _qfin = get_quality_finisher()
                    _tier_adq = (enhance_tier or "hd").lower()
                    _qa_final = _qfin.analyze_image(result, tier=_tier_adq)
                    _sc = _qa_final.get("scores", {})
                    _poster_f = float(_sc.get("poster", 0.0))
                    _sharp_f = float(_sc.get("sharpness", 1.0))
                    if _poster_f > 0.28 or _sharp_f < 0.30:
                        _polish_img, _polish_note, _ = polish_result_image(
                            result, tier=_tier_adq,
                        )
                        if _polish_note and "omitido" not in _polish_note and "limpia" not in _polish_note:
                            result = _polish_img
                            msg = f"{msg} | {_polish_note}" if msg else _polish_note
                            print(f"[ImgEditor] Auto-acabado medido (poster={_poster_f:.2f}, nit={_sharp_f:.2f}): {_polish_note}", flush=True)
                        else:
                            print(f"[ImgEditor] Auto-acabado: sin cambios necesarios (poster={_poster_f:.2f}, nit={_sharp_f:.2f})", flush=True)
                    else:
                        print(f"[ImgEditor] Auto-acabado: salida limpia (poster={_poster_f:.2f}, nit={_sharp_f:.2f})", flush=True)
                    # El pulido ligero no siempre basta cuando el propio modelo
                    # devuelve planos de color. Re-medimos el RESULTADO y, solo
                    # si sigue alto, aplicamos la limpieza edge-aware del modo
                    # Calidad. Así una edición normal recibe calidad verificable
                    # sin afilar bandas ni inventar detalle.
                    _qa_after = _qfin.analyze_image(result, tier=_tier_adq)
                    _face_quality_analysis = _qa_after
                    _poster_after = float(_qa_after.get("scores", {}).get("poster", 0.0))
                    _candidate_poster = _poster_after
                    _candidate_restore = float(_qa_after.get("scores", {}).get("restore", 0.0))
                    if _poster_after > 0.36:
                        _dep_blend = min(0.46, 0.16 + _poster_after * 0.42)
                        _cleaned = _qfin.depixelize(result, blend_strength=_dep_blend, tier=_tier_adq)
                        _cleaned = _qfin.soften_poster_bands(
                            _cleaned, blend=min(0.26, 0.08 + _poster_after * 0.28)
                        )
                        _cleaned = _qfin.reduce_stripe_artifacts(
                            _cleaned, blend=min(0.18, 0.05 + _poster_after * 0.16)
                        )
                        _poster_clean = float(
                            _qfin.analyze_image(_cleaned, tier=_tier_adq).get("scores", {}).get("poster", 0.0)
                        )
                        if _poster_clean < _poster_after:
                            result = _cleaned
                            print(
                                f"[ImgEditor] Auto-calidad confirmada: poster {_poster_after:.2f}→{_poster_clean:.2f} "
                                f"(limpieza {_dep_blend:.0%})",
                                flush=True,
                            )
                        else:
                            print(
                                f"[ImgEditor] Auto-calidad conservadora: limpieza descartada "
                                f"(poster {_poster_after:.2f}→{_poster_clean:.2f})",
                                flush=True,
                            )
                    # v5.1145b — COLOR ADAPTATIVO vs ORIGINAL para TODA edición:
                    # mismo mecanismo HSV del bloque bypass/body (sin LAB destructivo),
                    # pero disparado por medida (divergencia >35%) y no por flags.
                    # Una edición fiel no se toca (abs(ratio-1)<=0.35); una salida
                    # quemada o desvaída se realinea con la foto fuente.
                    try:
                        import cv2 as _cv2c
                        import numpy as _npc
                        # v5.1575 — en una edición GLOBAL sin máscara la foto se
                        # regenera entera y las superficies que no cambiaron
                        # (paredes, alfombra, suelo) pueden perder color. La
                        # corrección de umbral de abajo no puede disparar ahí
                        # (exige desvío uniforme por baldosas y un cambio de
                        # postura mueve el cuerpo de baldosa), así que se mide
                        # aparte la superficie intacta. Medido 15/12: sat 0,82
                        # declarada «color equilibrado» con 10 % menos de
                        # saturación real en el 37,6 % del cuadro.
                        if _global_no_mask and not quality_only:
                            result, _surface_note = self._realign_global_surfaces(img, result)
                            print(f"[ImgEditor] Color de superficies: {_surface_note}", flush=True)
                        _src = _npc.array(img.convert("RGB"))
                        _dst = _npc.array(result.convert("RGB"))
                        # Nunca reescalar el RESULTADO para medir color: esa
                        # reducción silenciosa anulaba el upscale del modo Calidad
                        # (por ejemplo 1920px volvía a 1152px). Las medias HSV son
                        # comparables aunque las dos imágenes tengan distinta talla.
                        _src_hsv = _cv2c.cvtColor(_src, _cv2c.COLOR_RGB2HSV).astype(_npc.float32)
                        _dst_hsv = _cv2c.cvtColor(_dst, _cv2c.COLOR_RGB2HSV).astype(_npc.float32)
                        _sat_ratio_a = float(_dst_hsv[:, :, 1].mean()) / max(1.0, float(_src_hsv[:, :, 1].mean()))
                        # La corrección global solo es segura si el desvío de
                        # saturación es homogéneo. Una edición puede cambiar un
                        # área concreta y esa variación local es intencional;
                        # no debe ser "corregida" hacia la foto de entrada.
                        _tile_ratios = []
                        _grid = 4
                        for _gy in range(_grid):
                            for _gx in range(_grid):
                                _sy0, _sy1 = _gy * _src_hsv.shape[0] // _grid, (_gy + 1) * _src_hsv.shape[0] // _grid
                                _sx0, _sx1 = _gx * _src_hsv.shape[1] // _grid, (_gx + 1) * _src_hsv.shape[1] // _grid
                                _dy0, _dy1 = _gy * _dst_hsv.shape[0] // _grid, (_gy + 1) * _dst_hsv.shape[0] // _grid
                                _dx0, _dx1 = _gx * _dst_hsv.shape[1] // _grid, (_gx + 1) * _dst_hsv.shape[1] // _grid
                                _src_sat_tile = float(_src_hsv[_sy0:_sy1, _sx0:_sx1, 1].mean())
                                if _src_sat_tile >= 8.0:
                                    _dst_sat_tile = float(_dst_hsv[_dy0:_dy1, _dx0:_dx1, 1].mean())
                                    _tile_ratios.append(_dst_sat_tile / max(1.0, _src_sat_tile))
                        _tile_spread = float(_npc.percentile(_tile_ratios, 75) - _npc.percentile(_tile_ratios, 25)) if len(_tile_ratios) >= 4 else float("inf")
                        _uniform_color_shift = len(_tile_ratios) >= 4 and _tile_spread <= 0.18
                        if abs(_sat_ratio_a - 1.0) > 0.35 and _uniform_color_shift:
                            _corr = min(1.35, max(0.55, 1.0 / _sat_ratio_a))
                            # mezcla parcial (60% hacia el ratio exacto) — corrección suave, no a golpe
                            _corr_eff = 1.0 + (_corr - 1.0) * 0.60
                            _dst_hsv[:, :, 1] = _npc.clip(_dst_hsv[:, :, 1] * _corr_eff, 0, 255)
                            _v_src_m = float(_src_hsv[:, :, 2].mean())
                            _v_dst_m = float(_dst_hsv[:, :, 2].mean())
                            _dst_hsv[:, :, 2] = _npc.clip(_dst_hsv[:, :, 2] + (_v_src_m - _v_dst_m) * 0.30, 0, 255)
                            from PIL import Image as _PILImage
                            result = _PILImage.fromarray(_cv2c.cvtColor(_dst_hsv.astype(_npc.uint8), _cv2c.COLOR_HSV2RGB))
                            print(f"[ImgEditor] Color adaptativo automático (sat ratio {_sat_ratio_a:.2f} -> corr {_corr_eff:.2f})", flush=True)
                        else:
                            _color_reason = "variación regional preservada" if abs(_sat_ratio_a - 1.0) > 0.35 else "color equilibrado"
                            print(f"[ImgEditor] Color OK vs original (sat ratio {_sat_ratio_a:.2f}, {_color_reason})", flush=True)
                    except Exception as _e_color:
                        print(f"[ImgEditor] Color adaptativo automático omitido: {_e_color}", flush=True)
                except Exception as _e_adq:
                    print(f"[ImgEditor] Auto-acabado omitido: {_e_adq}", flush=True)

            # Una muestra de difusión no puede sustituir silenciosamente a las
            # personas de la foto. Para edits no estructurales se valida con los
            # embeddings locales. IMPORTANTE: RetinaFace sobre una salida de
            # difusión reescalada puede devolver muchos falsos positivos (ojos,
            # texturas y manos); exigir el MISMO número bruto de detecciones
            # convertía ese ruido en un veto y descartaba una imagen que sí
            # conservaba a todas las personas originales. La condición segura es
            # una asignación 1:1 de cada rostro de origen a uno del candidato.
            if (result is not None and source_faces and not high_structural
                    and not requires_scene_regeneration):
                try:
                    from roop.face_util import get_face_analyser, detect_faces_robust
                    _cand_bgr = cv2.cvtColor(np.array(result.convert("RGB")), cv2.COLOR_RGB2BGR)
                    _cand_faces = detect_faces_robust(_cand_bgr, get_face_analyser(), 0.20) or []
                    _source_count, _candidate_count = len(source_faces), len(_cand_faces)
                    _source_embeddings = []
                    for _src_idx, _src_face in enumerate(source_faces):
                        _src_emb = np.asarray(getattr(_src_face, "embedding", []), dtype=np.float32).flatten()
                        if _src_emb.size:
                            _src_norm = float(np.linalg.norm(_src_emb))
                            if _src_norm > 1e-8:
                                _source_embeddings.append((_src_idx, _src_emb / _src_norm))

                    # Greedy descending assignment is enough for the very small
                    # number of people in an edit and avoids letting one candidate
                    # falsely "preserve" two different source identities.
                    _identity_pairs = []
                    for _src_idx, _src_emb in _source_embeddings:
                        for _cand_idx, _cand_face in enumerate(_cand_faces):
                            _cand_emb = np.asarray(getattr(_cand_face, "embedding", []), dtype=np.float32).flatten()
                            if _cand_emb.size:
                                _cand_norm = float(np.linalg.norm(_cand_emb))
                                if _cand_norm > 1e-8:
                                    _identity_pairs.append((float(np.dot(_src_emb, _cand_emb / _cand_norm)), _src_idx, _cand_idx))
                    _identity_pairs.sort(reverse=True, key=lambda _item: _item[0])
                    _matched_sources, _matched_candidates, _identity_scores = set(), set(), []
                    for _sim, _src_idx, _cand_idx in _identity_pairs:
                        if (_sim < 0.25 or _src_idx in _matched_sources
                                or _cand_idx in _matched_candidates):
                            continue
                        _matched_sources.add(_src_idx)
                        _matched_candidates.add(_cand_idx)
                        _identity_scores.append(_sim)

                    _identity_floor = min(_identity_scores) if _identity_scores else 0.0
                    _has_identity_evidence = bool(_source_embeddings)
                    _all_sources_preserved = (
                        len(_matched_sources) == len(_source_embeddings)
                        if _has_identity_evidence else _candidate_count >= _source_count
                    )
                    # Un embedding facial es una señal excelente para proteger a
                    # terceras personas, pero puede caer por debajo de su umbral
                    # tras una edición LOCAL de la propia cara (pelo, expresión,
                    # maquillaje, etc.). En una foto de una sola persona no se
                    # descarta el resultado solo por ese cambio si una máscara
                    # focal toca la cara y el detector confirma que la cara sigue
                    # en la misma geometría. No hay vocabulario de prompts: se
                    # mide máscara, posición y escala.
                    _local_face_geometry_ok = False
                    if (
                        not _all_sources_preserved
                        and _source_count == 1
                        and _candidate_count == 1
                        and (final_mask is not None or locals().get("_longcat_focal_mask") is not None)
                    ):
                        try:
                            _integrity_mask = final_mask if final_mask is not None else locals().get("_longcat_focal_mask")
                            _mask_img = _integrity_mask.convert("L") if hasattr(_integrity_mask, "convert") else _integrity_mask
                            _mask_arr = np.asarray(_mask_img)
                            if _mask_arr.ndim == 3:
                                _mask_arr = _mask_arr[:, :, 0]
                            _mh, _mw = _mask_arr.shape[:2]
                            _mx = _mw / max(1.0, float(img.width))
                            _my = _mh / max(1.0, float(img.height))
                            _src_box_mask = np.asarray(source_faces[0].bbox, dtype=np.float32)
                            _x1, _y1, _x2, _y2 = _src_box_mask
                            _x1 = max(0, min(_mw, int(round(_x1 * _mx))))
                            _x2 = max(0, min(_mw, int(round(_x2 * _mx))))
                            _y1 = max(0, min(_mh, int(round(_y1 * _my))))
                            _y2 = max(0, min(_mh, int(round(_y2 * _my))))
                            _mask_global = float(np.mean(_mask_arr > 20))
                            _mask_face = (
                                float(np.mean(_mask_arr[_y1:_y2, _x1:_x2] > 20))
                                if _x2 > _x1 and _y2 > _y1 else 0.0
                            )
                            _src_box_result = np.asarray(source_faces[0].bbox, dtype=np.float32).copy()
                            _src_box_result[[0, 2]] *= result.width / max(1.0, float(img.width))
                            _src_box_result[[1, 3]] *= result.height / max(1.0, float(img.height))
                            _cand_box = np.asarray(_cand_faces[0].bbox, dtype=np.float32)
                            _src_center = (_src_box_result[:2] + _src_box_result[2:]) * 0.5
                            _cand_center = (_cand_box[:2] + _cand_box[2:]) * 0.5
                            _center_delta = float(np.linalg.norm(_src_center - _cand_center)) / max(
                                1.0, float(np.hypot(result.width, result.height))
                            )
                            _src_area = max(1.0, float((_src_box_result[2] - _src_box_result[0]) * (_src_box_result[3] - _src_box_result[1])))
                            _cand_area = max(1.0, float((_cand_box[2] - _cand_box[0]) * (_cand_box[3] - _cand_box[1])))
                            _scale_ratio = float(np.sqrt(_cand_area / _src_area))
                            _local_face_geometry_ok = (
                                _mask_global <= 0.45 and _mask_face >= 0.20
                                and _center_delta <= 0.12 and 0.45 <= _scale_ratio <= 2.20
                            )
                            if _local_face_geometry_ok:
                                print(
                                    f"[ImgEditor] Integridad geométrica OK para edición facial local "
                                    f"(máscara cara={_mask_face:.0%}, centro={_center_delta:.3f}, escala={_scale_ratio:.2f}); "
                                    "embedding no concluyente permitido",
                                    flush=True,
                                )
                        except Exception as _geometry_exc:
                            print(f"[ImgEditor] Integridad geométrica no concluyente: {_geometry_exc}", flush=True)
                    if _local_face_geometry_ok:
                        _all_sources_preserved = True
                    if not _all_sources_preserved:
                        _reason = (
                            f"identidad preservada {len(_matched_sources)}/{len(_source_embeddings)} "
                            f"(mínima {_identity_floor:.2f})"
                            if _has_identity_evidence
                            else f"caras {_source_count}→{_candidate_count} sin embeddings para comprobar identidad"
                        )
                        # La verificación sirve para INFORMAR, no para retirar una
                        # edición que el usuario acaba de pedir. ComfyUI ya produjo
                        # el archivo: ocultarlo convertía minutos de GPU en un
                        # resultado vacío sin autorización del usuario.
                        _integrity_note = f"Aviso de integridad: {_reason}."
                        msg = f"{msg} | {_integrity_note}" if msg else _integrity_note
                        print(
                            f"[ImgEditor] Integridad visual no concluyente; resultado entregado ({_reason})",
                            flush=True,
                        )
                    _detector_note = ""
                    if _candidate_count != _source_count:
                        _detector_note = f", detector {_source_count}→{_candidate_count} (extras no usados)"
                    print(
                        f"[ImgEditor] Integridad visual "
                        f"{'AVISO' if not _all_sources_preserved else 'OK'} "
                        f"(caras={_source_count}, "
                        f"identidad mínima={_identity_floor:.2f}{_detector_note})",
                        flush=True,
                    )
                except Exception as _integrity_exc:
                    # La validación es una red de seguridad: si un detector no
                    # está disponible no debe impedir una edición funcional.
                    print(f"[ImgEditor] Integridad visual omitida: {_integrity_exc}", flush=True)

            if result is not None and enhance_faces and quality_enhance:
                # v5.1322 — una sola restauración de caras: en Modo Calidad la
                # hace el acabado TOP, sobre la resolución final y con la puerta
                # de identidad. El manager no vuelve a pasar CodeFormer.
                print("[ImgEditor] Caras: restauración única en el acabado TOP", flush=True)

            if result is not None and enhance_faces and not quality_enhance:
                skip_cf = False
                try:
                    from roop.img_editor.top_tier_finish import should_edit_top_finish
                    skip_cf = bool(analysis and should_edit_top_finish(analysis))
                    # Si el polish Full se saltó por VRAM, CodeFormer SÍ corre.
                    if skip_cf and locals().get("_low_vram_polish", False):
                        skip_cf = False
                except Exception:
                    skip_cf = False
                if not skip_cf:
                    # La decisión facial debe usar la medición DEL resultado
                    # actual, no la de un edit anterior. CodeFormer es
                    # restauración, no un filtro estético: en una imagen ya
                    # nítida añade textura sintética y puede afectar falsos
                    # positivos de detección.
                    qa = _face_quality_analysis or polish_analysis or {}
                    face_scores = qa.get("scores", {}) if isinstance(qa, dict) else {}
                    face_sharpness = float(face_scores.get("sharpness", 0.0))
                    face_restore = float(face_scores.get("restore", 1.0))
                    face_poster = float(face_scores.get("poster", 0.0))
                    # La medida facial puede venir de ANTES de la limpieza de
                    # bandas. Si el resultado que se entrega ya no está
                    # posterizado, CodeFormer sí puede restaurar: se mide la
                    # imagen actual en vez de rendirse con la puntuación vieja
                    # (log 09/11: poster=0.62 omitía la restauración aun
                    # después de desposterizar).
                    if face_poster >= 0.45 and result is not None:
                        try:
                            from roop.img_editor.image_quality_pipeline import (
                                get_quality_finisher,
                            )
                            _cf_finisher = get_quality_finisher()
                            _cf_tier = (enhance_tier or "hd").lower()
                            _cf_fresh = _cf_finisher.analyze_image(result, tier=_cf_tier)
                            _cf_scores = _cf_fresh.get("scores", {})
                            _cf_poster = float(_cf_scores.get("poster", face_poster))
                            print(
                                f"[ImgEditor] CodeFormer reevaluado sobre el resultado "
                                f"(poster {face_poster:.2f}→{_cf_poster:.2f})",
                                flush=True,
                            )
                            qa = _cf_fresh
                            face_scores = _cf_scores
                            face_sharpness = float(_cf_scores.get("sharpness", face_sharpness))
                            face_restore = float(_cf_scores.get("restore", face_restore))
                            face_poster = _cf_poster
                        except Exception as _cf_remeasure:
                            print(
                                f"[ImgEditor] Re-medición facial omitida: {_cf_remeasure}",
                                flush=True,
                            )
                    if ((face_sharpness >= 0.72 and face_restore <= 0.30)
                            or face_poster >= 0.45 or face_restore >= 0.70):
                        print(
                            f"[ImgEditor] CodeFormer omitido: resultado no apto para restauración facial "
                            f"(nit={face_sharpness:.2f}, rest={face_restore:.2f}, poster={face_poster:.2f})",
                            flush=True,
                        )
                    else:
                        face_cap = None
                        if qa.get("profile"):
                            face_cap = qa["profile"].get("face_enhance_cap")
                        result = self._enhance_faces(
                            result,
                            progress_callback=progress_callback,
                            quality_mode=False,
                            face_enhance_cap=face_cap,
                        )

            # El acabado global puede modificar personas y objetos fuera de una
            # edición localizada incluso después del composite inicial. Restaurar
            # el exterior al FINAL mantiene cada paso de una edición compuesta
            # limitado a su región medible.
            if (result is not None and final_mask is not None
                    and (locals().get("_local_focal_generated", False)
                         or background_focus or manual_focal_mask
                         or (_compound_depth > 0 and bool(_compound_region_hint.strip())))
                    and not body_transform):
                try:
                    _preserve_source = img.convert("RGB")
                    if _preserve_source.size != result.size:
                        _preserve_source = _preserve_source.resize(result.size, Image.Resampling.LANCZOS)
                    _preserve_mask = final_mask.convert("L")
                    if _preserve_mask.size != result.size:
                        _preserve_mask = _preserve_mask.resize(result.size, Image.Resampling.BILINEAR)
                    if _focal_write_mask is not None:
                        # El crop ya se integró con su alfa. Restaurar solo el
                        # exterior tras acabados globales sin volver a difuminar.
                        _preserve_mask = _focal_write_mask.resize(result.size, Image.Resampling.NEAREST)
                    else:
                        _preserve_mask = self._feather_mask(
                            _preserve_mask, amount=6 if locals().get("_local_focal_generated", False) else (8 if _compound_scene_background else 16)
                        )
                    result = Image.composite(result.convert("RGB"), _preserve_source, _preserve_mask)
                    print("[ImgEditor] Exterior de la región restaurado tras el acabado", flush=True)
                except Exception as _preserve_error:
                    print(f"[ImgEditor] Restauración exterior omitida: {_preserve_error}", flush=True)
                    if _focal_write_mask is not None:
                        return img, (
                            f"Omitida: no se pudo proteger el exterior ({_preserve_error}); "
                            "se conserva la imagen y las otras personas"
                        ), None

            if (result is not None and final_mask is not None
                    and _compound_depth > 0 and _compound_region_hint.strip()
                    and not locals().get("_local_focal_generated", False)
                    and not _compound_scene_background):
                result, _ = self._refine_flat_region_color(
                    img, result, final_mask, _compound_foreground_mask,
                    _compound_generated_reference, _compound_measurement_mask,
                    _compound_strict_foreground_mask,
                )

            # Una selección manual tiene una expectativa objetiva adicional: el
            # resultado debe modificar de forma material la región que el usuario
            # pintó. Evita guardar una copia casi idéntica por un workflow que
            # ignoró la máscara; no depende del contenido del prompt.
            if result is not None and manual_focal_mask and final_mask is not None:
                try:
                    _manual_src = np.asarray(img.convert("RGB").resize(result.size, Image.Resampling.LANCZOS), dtype=np.int16)
                    _manual_dst = np.asarray(result.convert("RGB"), dtype=np.int16)
                    _manual_arr = np.asarray(final_mask.convert("L").resize(result.size, Image.Resampling.NEAREST)) > 128
                    if _manual_arr.any():
                        _manual_diff = np.abs(_manual_dst - _manual_src)
                        _manual_mae = float(_manual_diff[_manual_arr].mean())
                        _manual_changed = float((_manual_diff.max(axis=2)[_manual_arr] > 20).mean())
                        print(
                            f"[ImgEditor] Cambio medido en selección manual: "
                            f"mae={_manual_mae:.2f}, píxeles>20={_manual_changed:.1%}",
                            flush=True,
                        )
                        if _manual_mae < 2.0 and _manual_changed < 0.01:
                            note = "Aviso: no se detectó un cambio material en la selección manual."
                            print(f"[ImgEditor] {note}", flush=True)
                            self._last_instruction_compliance = {
                                "available": True,
                                "compliant": False,
                                "unmet": "la selección manual no cambió materialmente",
                            }
                            msg = f"{msg} | {note}" if msg else note
                except Exception as _manual_check_exc:
                    print(f"[ImgEditor] Medición de selección manual omitida: {_manual_check_exc}", flush=True)

            # Global finishing can recolor the heads already preserved in the
            # scene composite. Restore them once more on the delivered image.
            if result is not None and _scene_head_preserve_mask is not None:
                _scene_source = img.convert("RGB")
                _scene_mask = _scene_head_preserve_mask
                if _scene_source.size != result.size:
                    _scene_source = _scene_source.resize(result.size, Image.Resampling.LANCZOS)
                if _scene_mask.size != result.size:
                    _scene_mask = _scene_mask.resize(result.size, Image.Resampling.BILINEAR)
                result = Image.composite(_scene_source, result.convert("RGB"), _scene_mask)
                print("[ImgEditor] Cabezas originales restauradas tras el acabado", flush=True)

            # The local visual verifier has called unchanged hair a success in
            # real follow-up edits. Measure the named scalp independently.
            # v5.1213: el hueco de cabeza (Fix F) entrega el mismo cambio de
            # apariencia anclado a la cabeza que el plan focal, y la receta
            # anclada conserva el pelo que el modelo todavía ve — la medición
            # cubre ambas rutas y el reintento mide cuánto queda.
            _hair_plan_zone = None
            if result is not None and locals().get("_focal_head_plan", False):
                # En la ruta Kontext focal la máscara de cabeza vive en
                # _longcat_focal_mask (final_mask pasa a None en 10424); el
                # composite usa exactamente esa región, así que es la zona
                # válida para medir el pelo residual.
                _hair_plan_zone = (
                    final_mask if final_mask is not None
                    else locals().get("_longcat_focal_mask")
                )
            elif result is not None and locals().get("_head_hole_plan", False):
                _hair_plan_zone = locals().get("_head_hole_zone")
            if (_hair_plan_zone is not None
                    and self._is_bald_request(prompt_pre_rewrite)):
                _hair_masker = None
                try:
                    _hair_masker = self._get_clipseg_masker()
                    _hair_coverage = self._bald_hair_coverage(
                        img, result, _hair_plan_zone, _hair_masker,
                    )
                    if _hair_coverage is not None:
                        _hair_before, _hair_after = _hair_coverage
                        print(
                            f"[ImgEditor] Pelo en cabeza solicitada: "
                            f"{_hair_before:.1%}→{_hair_after:.1%}", flush=True,
                        )
                        if (_hair_before >= 0.04
                                and _hair_after > max(0.04, 0.60 * _hair_before)):
                            _unmet = "el pelo de la persona solicitada sigue visible"
                            self._last_instruction_compliance = {
                                "available": True, "compliant": False,
                                "unmet": _unmet, "source": "hair_mask",
                                "hair_before": _hair_before,
                                "hair_after": _hair_after,
                            }
                            if _hair_after >= _hair_before:
                                print(
                                    "[ImgEditor] Pelo residual no bajó en la "
                                    "cabeza solicitada; no es una mejora",
                                    flush=True,
                                )
                            msg = f"{msg} | Aviso: {_unmet}" if msg else f"Aviso: {_unmet}"
                except Exception as _hair_check_error:
                    print(f"[ImgEditor] Medición de pelo omitida: {_hair_check_error}", flush=True)
                finally:
                    if _hair_masker is not None:
                        _hair_masker.unload()

            # v5.1365 (P6, P7, P8): verificación MEDIDA de lo pedido, antes
            # de la opinión del VLM. Una persona u objeto añadido tiene que
            # dejar rastro medible (caras, evidencia nueva del concepto) y
            # un cambio de apariencia local tiene que medirse dentro de la
            # zona pedida. Sin esto, «cambió algo» era el único criterio.
            if result is not None and prompt_raw and not quality_only:
                try:
                    _measured_zone = final_mask
                    if _measured_zone is None:
                        _measured_zone = locals().get("_longcat_focal_mask")
                    if _measured_zone is None:
                        _measured_zone = locals().get("_head_hole_zone")
                    _measured = self._measure_requested_change(
                        img, result, prompt_raw, prompt, _measured_zone,
                    )
                    if _measured is not None:
                        _measured_detail = _measured.get("detail") or {}
                        print(
                            "[ImgEditor] Verificación medida: "
                            f"{'cumple' if _measured['ok'] else 'NO cumple'} "
                            f"({_measured.get('unmet') or 'sin avisos'}) "
                            f"{_measured_detail}",
                            flush=True,
                        )
                        if not _measured["ok"]:
                            _unmet_measured = str(_measured.get("unmet") or "")
                            if (self._last_instruction_compliance or {}).get(
                                "compliant") is not False:
                                self._last_instruction_compliance = {
                                    "available": True, "compliant": False,
                                    "unmet": _unmet_measured,
                                    "source": "measured_request",
                                    "detail": _measured_detail,
                                }
                            msg = (
                                f"{msg} | Aviso: {_unmet_measured}"
                                if msg else f"Aviso: {_unmet_measured}"
                            )
                except Exception as _measured_error:
                    print(
                        f"[ImgEditor] Verificación medida omitida: {_measured_error}",
                        flush=True,
                    )

            # A diffusion sample is not evidence that it followed the request.
            # Verify the rendered candidate against the full instruction, with
            # an independent local VLM.  Failure is reported to the retry loop;
            # an unavailable/inconclusive verifier never discards a result.
            if (result is not None and prompt_raw and not quality_only
                    and _is_top_request):
                # Liberar VRAM de ComfyUI antes de cargar el verificador (Moondream2)
                # para que haya suficiente memoria para el proyector de visión.
                try:
                    import requests
                    from roop.comfy_workflows import get_comfyui_url
                    _comfy_url = get_comfyui_url()
                    requests.post(f"{_comfy_url}/free", json={"unload_models": True, "free_memory": True}, timeout=10)
                    import time
                    time.sleep(1)
                    import gc
                    gc.collect()
                except Exception:
                    pass
                # v5.1331 — liberar también las sesiones ONNX del proceso
                # principal (ESRGAN del finisher, CodeFormer del pulido). En
                # híbrido 8K sostenían la VRAM tras el acabado TOP y el
                # verificador se saltaba (277 MiB libres de 1891 necesarios,
                # log 2026-11-11): la foto con Modo Calidad se guardaba sin
                # verificación visual. Mismo patrón que top_tier_finish usa
                # antes de cargar Kontext; se recargan bajo demanda.
                try:
                    from roop.img_editor.top_tier_finish import _preserve_faces
                    _verif_cf = getattr(_preserve_faces, "_cf", None)
                    if _verif_cf is not None:
                        _preserve_faces._cf = None
                        del _verif_cf
                        print("[TopTier] Sesión CodeFormer liberada (se recarga bajo demanda)", flush=True)
                except Exception:
                    pass
                try:
                    from roop.img_editor.image_quality_pipeline import get_quality_finisher
                    get_quality_finisher().release_gpu_caches()
                except Exception:
                    pass
                try:
                    from roop.img_editor.instruction_verifier import get_instruction_verifier, measure_change
                    # Medida objetiva antes del VLM: 0 px = la foto no cambió.
                    _observed = measure_change(
                        locals().get("image"), result, locals().get("final_mask")
                    )
                    if _observed.get("available"):
                        _zone = ""
                        if "inside_px" in _observed:
                            _zone = (
                                f" | dentro={_observed['inside_ratio']:.1%}"
                                f" fuera={_observed['outside_ratio']:.2%}"
                            )
                        print(
                            f"[ImgEditor] Cambio medido: {_observed['changed_px']} px "
                            f"({_observed['changed_ratio']:.2%}){_zone}",
                            flush=True,
                        )
                    verification = get_instruction_verifier().verify(
                        result, prompt, before=locals().get("image")
                    )
                    # A VLM verdict never replaces an objective failure from
                    # the manual selection or residual-hair measurement.
                    if (self._last_instruction_compliance is None
                            or self._last_instruction_compliance.get("compliant") is not False):
                        self._last_instruction_compliance = verification
                    if verification.get("compliant") is False:
                        unmet = str(verification.get("unmet") or "").strip()
                        # PASS/FAIL sin explicación es una señal auxiliar, no
                        # evidencia suficiente para afirmar qué parte falló.
                        verify_note = (
                            f"Verificación visual: no confirmada ({unmet})"
                            if unmet else "Verificación visual: no confirmada"
                        )
                        msg = f"{msg} | {verify_note}" if msg else verify_note
                        # Un veredicto negativo aislado es solo una señal. Las
                        # métricas de poster/restauración son heurísticas de
                        # acabado, no una prueba de que la muestra sea inválida
                        # (LongCat las eleva con frecuencia en imágenes naturales).
                        # Nunca deben tirar 10-15 minutos de generación; se
                        # conserva el candidato y el aviso llega al resultado.
                        if _candidate_poster >= 0.55 or _candidate_restore >= 0.75:
                            _quality_reason = (
                                f"poster={_candidate_poster:.2f}, restauración={_candidate_restore:.2f}"
                            )
                            print(
                                f"[ImgEditor] Verificación visual negativa + métrica de calidad alta ({_quality_reason}); "
                                "se conserva el candidato (señales no concluyentes)",
                                flush=True,
                            )
                except Exception as _verify_exc:
                    print(f"[ImgEditor] Verificación visual omitida: {_verify_exc}", flush=True)

            if result is not None:
                # v5.1542/v5.1543: gate de entrega final. La generación
                # Kontext explícita no pasa por el bloque directo de arriba
                # y llega aquí (trazado 2026-12-11: return final con la
                # media puesta y nota OK). La misma medida del objetivo se
                # contesta una última vez sobre el resultado ya
                # acabado/verificado; si sigue medido, la imagen se entrega
                # con aviso explícito (sin OK falso), no la foto original.
                _tail_original = locals().get("img") or locals().get("image")
                _tail_zone = final_mask
                if _tail_zone is None:
                    _tail_zone = locals().get("subject_mask")
                _tail_left = self._measured_removal_left(
                    _tail_original, result, prompt_raw, prompt, _tail_zone,
                )
                if _tail_left and _tail_original is not None:
                    self._last_instruction_compliance = {
                        "compliant": False,
                        "source": "measured_removal",
                        "detail": (
                            f"el objetivo «{_tail_left}» sigue medido en la "
                            "foto"
                        ),
                    }
                    _tail_note = (
                        f"el objetivo «{_tail_left}» sigue medido en la "
                        "foto (cumplimiento visual no verificado)"
                    )
                    msg = f"{msg} | {_tail_note}" if msg else _tail_note
                from roop.img_editor.edit_execution import record_execution_scope
                scope_mask = final_mask
                if scope_mask is None:
                    scope_mask = locals().get("_longcat_focal_mask")
                if scope_mask is not None:
                    coverage = self._mask_coverage(scope_mask)
                    record_execution_scope(
                        f"máscara/región medida ({coverage:.1%} del fotograma)"
                    )
                elif locals().get("_compound_measurement_mask") is not None:
                    record_execution_scope("zonas medidas de la edición compuesta")
                else:
                    record_execution_scope("fotograma completo")
                return result, msg, final_mask
            return None, msg if msg else "Error: no se generó resultado", final_mask

        except Exception as e:
            import traceback
            traceback.print_exc()
            return None, f"Error: {str(e)}", final_mask


    # ---------------------------------------------------------------------------
    # Métodos auxiliares para peticiones de remoción local
    # v5.1255 (2026-10-29): _requested_removal_target / _extract_removal_target
    # detectan el objeto local a remover («sin zapatos», «sin gafas», …)
    # ---------------------------------------------------------------------------

    def _requested_removal_target(self, raw_prompt: str, instruction: str) -> str:
        """Identify the specific object/person to remove from a local "uncover"."""
        text_to_check = instruction or raw_prompt or ""
        if not text_to_check or not text_to_check.strip():
            return ""

        try:
            from roop.img_editor.nlp.semantic_analyzer import get_semantic_analyzer
            scorer = get_semantic_analyzer(full_ai=False)

            concept_scores = scorer.score_concepts(text_to_check)
            rem_score = float(concept_scores.get("structural_remove", 0.0))
            body_score = float(concept_scores.get("attribute_body", 0.0))

            local_body = float(concept_scores.get("body_exposure_local", 0.0))
            full_body = float(concept_scores.get("body_exposure_full", 0.0))
            is_local = local_body > 0.1 or (local_body > 0 and full_body < 0.5)

            # v5.1539 — sin puerta por puntuación de concepto: «sin
            # medias» puntúa 0,000 en body/local (el concepto no está
            # en el vocabulario medido) y abortaba antes de extraer,
            # aunque la gramática sí nombra el objeto y la dirección
            # medida es uncover. Evidencia sin vocabulario nuevo: la
            # extracción gramatical existente + dirección uncover del
            # analizador. Sin complemento gramatical sigue sin haber
            # objetivo (guarda v5.1323 de abajo, intacta).
            try:
                direction_uncover = (
                    str(scorer.get_body_direction(text_to_check)) == "uncover"
                )
            except Exception:
                direction_uncover = False

            target_type = scorer.detect_target(text_to_check)

            # Try to extract specific target from both texts
            for candidate in (instruction, raw_prompt, text_to_check):
                if not candidate:
                    continue
                target = self._extract_removal_target(candidate)
                if target and len(target) >= 3:
                    if target_type in ("clothes", "subject", "hair") and is_local:
                        return target
                    if rem_score > 0.08 and is_local:
                        return target
                    if body_score > 0.08 and is_local:
                        return target
                    if direction_uncover:
                        return target

            # v5.1323 — sin complemento gramatical NO hay objetivo local.
            # Antes se devolvía el placeholder «objeto»/«objeto_removido», y
            # con él se medía una zona con CLIPSeg, se pintaba con el color
            # de alrededor («Superficie cubierta para Qwen») y se verificaba
            # un residual que nunca podía pasar. En «la mujer debe ir
            # descalza» (log 2026-11-10 00:10-00:14) el prompt local salió
            # «Remove the objeto completely», las piernas se rellenaron de
            # beige y se reintentó tres veces con la zona crecida. Sin
            # objetivo nombrado el «quitar» sigue su ruta medida (ropa o
            # banda inferior), sin cubierta inventada ni residual falso.
            if target_type in ("clothes", "subject", "hair") and is_local:
                return ""
            if rem_score > 0.08:
                return ""
            if body_score > 0.08 and is_local:
                return ""
        except Exception:
            pass

        return ""

    @staticmethod
    def _extract_removal_target(clause: str) -> str:
        """Extract a removal complement by grammar, not by object vocabulary."""
        text = str(clause or "").strip()
        if not text:
            return ""
        scope = ImgEditorManager._requested_change_scope(text) or text
        article = (
            r"(?:(?:the|a|an|any|my|your|his|her|their|its|el|la|los|las|"
            r"un|una|unos|unas|mi|tu|su|sus|al)\s+)?"
        )
        neg_wear = (
            r"(?:(?:must|should|can|could|may|do|does|did|will|would)\s+)?"
            r"(?:not|n't|no|never|nunca|jamás|jamas)\s+"
            r"(?:(?:be|go|estar|ir|quedar(?:se)?|seguir|remain|keep)\s+)?"
            r"(?:wear(?:ing)?|llevar|lleve|usar|use|viste|vista|vestir|"
            r"tener\s+puesto|tenga\s+puesto|ponerse|pone(?:rse)?)\s+"
        )
        patterns = (
            rf"\b(?:without|sin)\s+(?:wearing\s+|llevar\s+|ponerse\s+|tener\s+puesto\s+)?{article}"
            r"(?P<target>[^,;.!?]+)",
            rf"\b{neg_wear}{article}(?P<target>[^,;.!?]+)",
            rf"\bno\s+(?:(?:debe|debería|deberia|puede|tiene\s+que|va\s+a)\s+)?"
            rf"(?:llevar|usar|vestir|tener\s+puesto|ponerse|lleve|use|vista|tenga\s+puesto)\s+"
            rf"{article}(?P<target>[^,;.!?]+)",
            rf"\bno\s+{article}(?P<target>[^,;.!?]+)",
            rf"^\s*(?:please\s+)?(?:(?:remove|delete|eliminate|erase)(?:s|d)?|"
            rf"take\s+(?:away|off)|quitar|quita|quítale|eliminar|elimina|"
            rf"retirar|retira)\s+{article}(?P<target>.+?)"
            r"(?:\s+(?:from|off|out\s+of|de|del|de\s+la|de\s+los|"
            r"next\s+to|beside|near|junto\s+a|al\s+lado\s+de|cerca\s+de)"
            r"\s+.+)?\s*$",
        )
        for candidate_text in (scope, text):
            if not candidate_text:
                continue
            for pattern in patterns:
                match = re.search(pattern, candidate_text, flags=re.IGNORECASE)
                if not match:
                    continue
                target = match.group("target")
                target = re.sub(
                    r"\s+(?:completely|entirely|at\s+all|anymore|por\s+completo)$",
                    "", target, flags=re.IGNORECASE,
                )
                target = re.sub(r"\s+", " ", target).strip(" \t\r\n\"'")
                # v5.1559 — una conjunción seguida de preposición de estado
                # («and in underwear», «y en ropa interior») es otra cláusula
                # (cover), no parte del objeto a quitar. Log real 2026-12-13:
                # «without shoes and in underwear» extraía el objetivo entero
                # «shoes and in underwear» y se medía/pintaba como una sola
                # cosa. «and without…»/«y sin…» (otra retirada) se conservan:
                # la palabra siguiente no es la preposición de estado.
                target = re.sub(
                    r"\s+(?:and|y)\s+(?:in|en|con|with|wearing)\b.*$",
                    "", target, flags=re.IGNORECASE,
                ).strip(" \t\r\n\"'")
                if len(target) >= 2:
                    return target
        return ""

    @staticmethod
    def _extract_addition_target(clause: str) -> str:
        """Extract the complement of an "add" request, by grammar.

        Mirrors `_extract_removal_target`: the verb and the article are
        grammar, not an object vocabulary. The determiner is dropped so the
        segmenter receives the noun phrase («another astronaut» →
        «astronaut»), and the trailing prepositional phrase («beside the
        first one») is removed because it describes the place, not the thing.
        """
        text = str(clause or "").strip()
        if not text:
            return ""
        scope = ImgEditorManager._requested_change_scope(text) or text
        patterns = (
            r"\b(?:add|adds|adding|place|places|placing|put|puts|insert|inserts|"
            r"include|includes|añade|añadir|agrega|agregar|pon|poner|coloca|colocar|"
            r"inserta|insertar|incluye|incluir)\s+(?P<target>.+?)"
            r"(?:\s+(?:beside|next\s+to|near|in\s+front\s+of|behind|under|over|on|"
            r"at|to\s+the\s+\w+\s+of|al\s+lado\s+de(?:l)?|junto\s+a|cerca\s+de|"
            r"detrás\s+de|debajo\s+de|sobre|en\s+el\s+fondo|en\s+la\s+fondo)"
            r"\s+.+)?\s*$",
        )
        for pattern in patterns:
            match = re.search(pattern, scope, flags=re.IGNORECASE)
            if not match:
                continue
            target = match.group("target")
            target = re.sub(
                r"^\s*(?:the|a|an|any|another|some|my|your|his|her|their|its|el|la|los|"
                r"las|un|una|unos|unas|otro|otra|mi|tu|su|sus)\s+",
                "", target, flags=re.IGNORECASE,
            )
            target = re.sub(
                r"\s+(?:completely|entirely|at\s+all|por\s+completo)$",
                "", target, flags=re.IGNORECASE,
            )
            target = re.sub(r"\s+", " ", target).strip(" \t\r\n\"'")
            if len(target) >= 2:
                return target
        return ""


def _calculate_autoregressive_iterations(analysis: Dict, engine: str) -> int:
    """
    Calcula el número óptimo de iteraciones autoregresivas basándose en el análisis semántico.
    - Modo Hart: 3-5 iteraciones dependiendo de la complejidad
    - Otros motores: 1 iteración (solo paso único)
    """
    is_hart = engine == "hart"
    if not is_hart:
        return 1

    # Basado en la magnitud y keywords del análisis
    magnitude = analysis.get("magnitude", 0.5)
    body_transform = bool(analysis.get("body_transform", False))

    # Si hay body_transform, más iteraciones para cambios corporales
    if body_transform:
        if magnitude >= 0.7:
            return 5
        elif magnitude >= 0.5:
            return 4
        else:
            return 3

    # Para cambios generales (POV, ángulo, ropa)
    if magnitude >= 0.7:
        return 5
    elif magnitude >= 0.5:
        return 4
    else:
        return 3

_manager = None
def get_img_editor_manager() -> ImgEditorManager:
    global _manager
    if _manager is None:
        _manager = ImgEditorManager()
    return _manager
