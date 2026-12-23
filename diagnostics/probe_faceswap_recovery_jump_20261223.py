"""v5.1626: un salto lejano no se acepta tras perder el track sin identidad fuerte.

Reproduce el caso del log process_20261223_075730: f290 rechaza un salto de 376px
y f291 acepta la misma cara lejana con score 0.33 (otra persona). El tracker
debe seguir rechazándola en recuperación salvo identidad fuerte, y el
reenganche estricto debe seguir funcionando para la misma persona.

Sin modelos: caras sintéticas con embedding de 3 valores.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import roop.globals  # noqa: E402
from roop.ProcessMgr import ProcessMgr  # noqa: E402

VIDEO = "recovery_jump.mp4"


def face(bbox, embedding, det=0.9):
    x1, y1, x2, y2 = bbox
    return SimpleNamespace(
        bbox=np.array(bbox, dtype=np.float32),
        kps=np.array([
            [x1 + 0.30 * (x2 - x1), y1 + 0.35 * (y2 - y1)],
            [x1 + 0.70 * (x2 - x1), y1 + 0.35 * (y2 - y1)],
            [x1 + 0.50 * (x2 - x1), y1 + 0.55 * (y2 - y1)],
            [x1 + 0.35 * (x2 - x1), y1 + 0.78 * (y2 - y1)],
            [x1 + 0.65 * (x2 - x1), y1 + 0.78 * (y2 - y1)],
        ], dtype=np.float32),
        det_score=det,
        embedding=np.asarray(embedding, dtype=np.float32),
    )


def manager(anchor):
    m = ProcessMgr.__new__(ProcessMgr)
    m.options = SimpleNamespace(current_video_path=VIDEO)
    m.sim_threshold = 0.28
    m._current_video_key = f"video_{VIDEO}"
    setattr(m, f'_target_face_assigned_{VIDEO}', anchor)
    setattr(m, f'_tracking_lost_count_{VIDEO}', 2)
    setattr(m, f'_frame_count_{VIDEO}', 300)
    setattr(m, f'_original_embedding_{VIDEO}', np.array([1.0, 0.0, 0.0], dtype=np.float32))
    setattr(m, f'_tracking_embedding_{VIDEO}', np.array([1.0, 0.0, 0.0], dtype=np.float32))
    setattr(m, f'_position_history_{VIDEO}', [np.array([160.0, 140.0], dtype=np.float32)])
    setattr(m, f'_consecutive_success_{VIDEO}', 0)
    m._last_swap_bbox = {VIDEO: np.array(anchor.bbox, dtype=np.float32)}
    return m


def main():
    old_refs = getattr(roop.globals, 'selected_face_references', None)
    roop.globals.selected_face_references = {}
    try:
        frame = np.zeros((720, 480, 3), dtype=np.uint8)
        anchor = face([120, 100, 200, 190], [1, 0, 0])
        # Cara a 376px del ancla, tamaño similar, identidad débil (score bajo).
        weak_far = face([280, 300, 360, 390], [0.35, 0.937, 0], det=0.7)
        # La misma posición pero de la misma persona (embedding idéntico).
        strong_far = face([280, 300, 360, 390], [1, 0, 0], det=0.95)

        m = manager(anchor)
        picked = m._find_target_face_for_selected_mode(VIDEO, [weak_far], frame)
        assert picked is not weak_far, (
            f"cara lejana de identidad débil aceptada tras pérdida: {picked}"
        )
        print("OK  salto lejano de identidad débil rechazado en recuperación")

        m2 = manager(anchor)
        picked2 = m2._find_target_face_for_selected_mode(VIDEO, [strong_far], frame)
        assert picked2 is strong_far, (
            "la misma persona lejana debe poder reengancharse por identidad fuerte"
        )
        print("OK  misma persona lejana sigue reenganchable")
        print("[PROBE] recovery jump guard: OK")
    finally:
        roop.globals.selected_face_references = old_refs


if __name__ == "__main__":
    main()

