"""Reproduce y verifica el parpadeo del swap facial del lote 2026-11-29.

Usa frames reales de `bulljulius01` y las bboxes medidas en su log. No
reescribe ningún MP4 del usuario.
"""

import re
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from roop.ProcessMgr import ProcessMgr  # noqa: E402
from roop.face_util import extract_face_images  # noqa: E402
from roop.faceswap_config import get_faceswap_config  # noqa: E402

VIDEO = Path(r"D:\PROJECTS\uee\AUTO-DEEP\input\VBIDE\MORINVIDS"
             r"\bulljulius01_20260208__2020560990383853783_4_20205609181118013440.mp4")
LOG = ROOT / "logs/process_20261129_180533.log"
BASENAME = VIDEO.name
KEY = f"selected_face_ref_{BASENAME}"

checks = []


def check(name, condition, detail=""):
    checks.append((name, bool(condition), detail))
    print(("PASS " if condition else "FAIL ") + name + (" | " + detail if detail else ""))


def frame_at(index):
    cap = cv2.VideoCapture(str(VIDEO))
    cap.set(cv2.CAP_PROP_POS_FRAMES, index - 1)
    ok, image = cap.read()
    cap.release()
    if not ok:
        raise RuntimeError(f"No se pudo leer el frame {index} de {VIDEO.name}")
    return image


def logged_bbox(frame):
    text = LOG.read_text(encoding="utf-8", errors="replace")
    match = re.search(
        rf"\[TRACK\] Frame {frame}: Success .*?bbox=\((\d+),(\d+),(\d+),(\d+)\)", text)
    if match is None:
        raise RuntimeError(f"Sin bbox para el frame {frame}")
    return tuple(int(match.group(i)) for i in range(1, 5))


def detect_closest(image, bbox):
    faces = [item[0] for item in extract_face_images(
        image, (False, 0), is_source_face=False)]
    faces = [face for face in faces if getattr(face, "embedding", None) is not None]
    if not faces:
        raise RuntimeError("Sin detección facial real en el frame")
    center = np.array([bbox[0] + bbox[2], bbox[1] + bbox[3]], dtype=np.float32) * 0.5
    return min(faces, key=lambda face: float(np.linalg.norm(
        (np.asarray(face.bbox[:2]) + np.asarray(face.bbox[2:])) * 0.5 - center)))


def ellipse_mask(shape, bbox, scale=1.0):
    mask = np.zeros(shape[:2], dtype=np.float32)
    x1, y1, x2, y2 = bbox
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    rx, ry = (x2 - x1) / 2 * scale, (y2 - y1) / 2 * scale
    cv2.ellipse(mask, (int(cx), int(cy)), (int(rx), int(ry)), 0, 0, 360, 1.0, -1)
    return mask


def make_manager(prev_frame, prev_mask, bbox, embedding, frame_count=9, last_verified=8):
    # Sin __init__: no inicializa modelos, solo el estado que consume el puente.
    mgr = ProcessMgr.__new__(ProcessMgr)
    mgr._current_video_key = KEY
    mgr._prev_frame_result = {KEY: prev_frame.copy()}
    mgr._last_swap_bbox = {BASENAME: bbox}
    mgr._last_swap_mask = {BASENAME: prev_mask.copy()}
    emb = np.asarray(embedding, dtype=np.float32).reshape(-1)
    mgr._selected_target_fixed_embedding = {BASENAME: emb / np.linalg.norm(emb)}
    mgr._prev_final_mask = {}
    mgr._frame_count_ = {}
    setattr(mgr, f"_frame_count_{BASENAME}", frame_count)
    setattr(mgr, f"_last_verified_swap_frame_{BASENAME}", last_verified)
    mgr._hold_fade_count_ = {}
    mgr._ghost_hold_count_ = {}
    return mgr


def changed_pixels(a, b, bbox, threshold=12):
    x1, y1, x2, y2 = bbox
    d = np.abs(a[y1:y2, x1:x2].astype(np.int16) - b[y1:y2, x1:x2].astype(np.int16))
    return int((d.max(axis=2) > threshold).sum())


def main():
    settings = get_faceswap_config()
    f8, f9 = frame_at(8), frame_at(9)
    # f8 no tiene línea propia; se usa la última bbox medida (f7).
    bbox8, bbox9 = logged_bbox(7), logged_bbox(9)
    face9 = detect_closest(f9, bbox9)

    # Resultado previo sintético: swap real medido en f8 más un parche visible.
    prev_mask = ellipse_mask(f9.shape, bbox8)
    prev = f8.copy()
    patch = np.zeros_like(prev)
    patch[:] = (210, 120, 60)
    prev = np.where(prev_mask[:, :, None] > 0.5, patch, prev).astype(np.uint8)

    check("bboxes reales del log", bbox8 != bbox9 and all(v > 0 for v in bbox8 + bbox9),
          f"f7={bbox8} f9={bbox9}")

    # 1. El frame con destello deja de ser original al usar el puente.
    mgr = make_manager(prev, prev_mask, bbox8, face9.embedding)
    held = mgr._swap_continuity_hold(f9, BASENAME, face9, bbox9, 9, "sin segmentación medida")
    check("puente aplica swap en f9", held is not None,
          "None" if held is None else "fade usado")
    if held is not None:
        changed = changed_pixels(f9, held, bbox9)
        check("continuidad medible en f9", changed > 100, f"píxeles cambiados={changed}")
        padded = (max(0, bbox9[0] - 40), max(0, bbox9[1] - 40),
                  min(f9.shape[1], bbox9[2] + 40), min(f9.shape[0], bbox9[3] + 40))
        inside = changed_pixels(f9, held, padded)
        outside = changed_pixels(f9, held, (0, 0, f9.shape[1], f9.shape[0])) - inside
        check("sin fuga fuera de la cara", outside <= max(20, inside * 0.01),
              f"dentro={inside} fuera={outside}")

    # 2. Un salto espacial muy lejano no reutiliza el swap anterior.
    far_bbox = (600, 550, 690, 620)
    mgr = make_manager(prev, prev_mask, bbox8, face9.embedding)
    far = mgr._swap_continuity_hold(f9, BASENAME, face9, far_bbox, 9, "salto lejano")
    check("salto lejano rechazado", far is None, f"bbox sintética={far_bbox}")

    # 3. Confianza demasiado baja también se rechaza.
    low = SimpleNamespace(embedding=face9.embedding, bbox=bbox9, det_score=0.1)
    mgr = make_manager(prev, prev_mask, bbox8, face9.embedding)
    check("detección de baja confianza rechazada",
          mgr._swap_continuity_hold(f9, BASENAME, low, bbox9, 9, "baja confianza") is None)

    # 4. Fuera de la ventana de 2 frames no se conserva el swap.
    mgr = make_manager(prev, prev_mask, bbox8, face9.embedding, frame_count=15, last_verified=8)
    check("fuera de ventana rechazado",
          mgr._swap_continuity_hold(f9, BASENAME, face9, bbox9, 15, "ventana") is None)

    # 5. Un cambio brusco de forma/tamaño se suaviza con el frame medido.
    mgr = make_manager(prev, prev_mask, bbox8, face9.embedding)
    small = ellipse_mask(f9.shape, bbox8)
    large = ellipse_mask(f9.shape, bbox8, scale=2.2)
    mgr._prev_final_mask = {KEY: small}
    smooth = mgr._smooth_mask_shape(large, KEY, bbox8[2] - bbox8[0], bbox8[3] - bbox8[1])
    a_raw = int(np.count_nonzero(large > 0.15))
    a_prev = int(np.count_nonzero(small > 0.15))
    a_smooth = int(np.count_nonzero(smooth > 0.15))
    limit = settings['swap_mask_max_area_ratio'] * a_prev * 1.05
    check("salto de área suavizado",
          a_prev < a_smooth <= limit and a_smooth < a_raw,
          f"prev={a_prev} crudo={a_raw} suavizado={a_smooth} limite={limit:.0f}")

    # La racha que antes cortaba en el cuarto frame ahora decae hasta el 12.
    mgr = make_manager(prev, prev_mask, bbox8, face9.embedding)
    blends = [mgr._faded_hold_blend(BASENAME, 0.82) for _ in range(13)]
    check("hold decae durante 12 frames sin salto en el cuarto",
          len(blends) == 13 and blends[3] > 0.5
          and all(blends[i] > blends[i + 1] for i in range(12))
          and blends[11] > 0 and blends[12] == 0,
          f"f4={blends[3]:.3f} f12={blends[11]:.3f} f13={blends[12]:.3f}")

    invalid = mgr._hold_previous_face_region(
        f9, prev, bbox8, prev_mask=prev_mask, target_bbox=(0, 0, 0, 0))
    check("bbox inválida no pega el swap viejo", np.array_equal(invalid, f9))

    # A full mask must apply the configured blend once, not square it.
    from unittest.mock import patch
    current_flat = np.zeros((96, 96, 3), dtype=np.uint8)
    previous_flat = np.full_like(current_flat, 200)
    full_mask = np.ones((96, 96), dtype=np.float32)
    with patch("roop.ProcessMgr.match_color_histogram", return_value=previous_flat):
        held_flat = mgr._hold_previous_face_region(
            current_flat, previous_flat, (0, 0, 96, 96), blend=0.8,
            prev_mask=full_mask,
        )
    check("hold conserva fuerza configurada una sola vez",
          155 <= int(held_flat[48, 48, 0]) <= 161,
          f"nivel central={int(held_flat[48, 48, 0])}")

    failed = [name for name, ok, _ in checks if not ok]
    print(f"\nRESULTADO: {len(checks) - len(failed)}/{len(checks)} PASS")
    if failed:
        raise SystemExit("FAIL: " + ", ".join(failed))


if __name__ == "__main__":
    main()
