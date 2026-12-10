"""Contracts for facial recovery failures and honest no-face reporting."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image

from ui.tabs.enhance import logic


class Analyzer:
    def __init__(self, faces):
        self.faces = faces

    def get(self, _bgr):
        return self.faces


def main():
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        source = root / "source.png"
        Image.fromarray(np.full((128, 128, 3), 110, np.uint8)).save(source)
        settings = {"recover_faces_strength": 0.4, "face_model": "GFPGAN",
                    "upscale_factor": 1, "denoise_strength": 1}
        face = SimpleNamespace(bbox=[25, 25, 100, 100], det_score=0.95)

        with patch.object(logic, "_get_face_analyser", return_value=Analyzer([])), \
             patch.object(logic, "get_face_processor", side_effect=AssertionError("model should not load")), \
             patch.object(logic, "detect_faces_count", return_value=0):
            _out, notes, _metrics = logic.process_single_image(source, settings)
        assert "recover_faces omitido (sin caras detectadas)" in notes, notes

        with patch.object(logic, "_get_face_analyser", return_value=None), \
             patch.object(logic, "detect_faces_count", return_value=0):
            result = logic.process_batch([source], settings, root / "failed_detector", "png", False, False)
        assert len(result) == 1 and not result[0]["success"], result
        assert "analizador facial no disponible" in result[0]["error"], result
        assert not list((root / "failed_detector").glob("*.png"))

        with patch.object(logic, "_get_face_analyser", return_value=Analyzer([face])), \
             patch.object(logic, "get_face_processor", side_effect=RuntimeError("motor averiado")), \
             patch.object(logic, "detect_faces_count", return_value=1):
            result = logic.process_batch([source], settings, root / "failed_model", "png", False, False)
        assert len(result) == 1 and not result[0]["success"], result
        assert "motor averiado" in result[0]["error"], result
        assert not list((root / "failed_model").glob("*.png"))

        with patch.object(logic, "_get_face_analyser", return_value=Analyzer([face])), \
             patch.object(logic, "get_face_processor", return_value=SimpleNamespace(
                 Run=lambda *_args: (_ for _ in ()).throw(RuntimeError("inferencia fallida")))), \
             patch.object(logic, "detect_faces_count", return_value=1):
            result = logic.process_batch([source], settings, root / "failed_inference", "png", False, False)
        assert len(result) == 1 and not result[0]["success"], result
        assert "inferencia fallida" in result[0]["error"], result
        assert not list((root / "failed_inference").glob("*.png"))

        with patch.object(logic, "_get_face_analyser", return_value=Analyzer([face])), \
             patch.object(logic, "get_face_processor", return_value=SimpleNamespace()), \
             patch.object(logic, "detect_faces_count", return_value=1):
            try:
                logic.apply_recover_faces_onnx(Image.open(source), 0.4,
                                               cancel_check=lambda: True)
            except RuntimeError as exc:
                assert "cancelada" in str(exc), exc
            else:
                raise AssertionError("La recuperación cancelada devolvió una imagen parcial")
    print("PASS: sin caras informado; detector/motor/inferencia fallidos no exportan éxito falso")


if __name__ == "__main__":
    main()
