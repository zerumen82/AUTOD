"""Check real source lip geometry and reject compensating 106-point outliers."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from roop.ProcessMgr import ProcessMgr
from roop.face_util import extract_face_images


def main():
    source_path = Path(r"D:\PROJECTS\uee\FACES\MARETA\[003856].jpg")
    source_face = extract_face_images(str(source_path), is_source_face=True)[0][0]
    manager = ProcessMgr.__new__(ProcessMgr)
    source_face.source_image = None
    ratio = manager._source_mouth_ratio_for_photo(source_face)
    assert ratio is not None and 0.18 < ratio < 0.24, ratio

    points = np.full((106, 2), (50.0, 70.0), dtype=np.float32)
    points[52, 1] = -100.0
    points[53, 1] = 240.0
    face = SimpleNamespace(
        landmark_2d_106=points,
        kps=np.full((5, 2), (50.0, 70.0), dtype=np.float32),
        bbox=np.array([0.0, 0.0, 100.0, 100.0], dtype=np.float32),
    )
    assert manager._mouth_ratio_106(face) is None
    face.embedding = np.ones(512, dtype=np.float32)
    face.source_image = str(source_path)
    with patch('roop.face_util.get_face_analyser', return_value=SimpleNamespace(get=lambda _: [face])):
        assert manager._source_mouth_ratio_for_photo(face) is None
    print(f"PASS: real source ratio={ratio:.3f}; compensated outliers rejected")


if __name__ == "__main__":
    main()
