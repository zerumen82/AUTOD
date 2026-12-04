"""Real video regression: valid frontal face survives a bad rotated duplicate."""

import argparse

import cv2
import numpy as np

from roop.face_util import Face
from roop.face_util_rotation import _rotated_box_inflates_frontal, get_all_faces_smart
from roop.faceswap_config import get_faceswap_config, landmarks_fit_bbox


def _read_frame(capture, number):
    capture.set(cv2.CAP_PROP_POS_FRAMES, number - 1)
    ok, frame = capture.read()
    if not ok:
        raise RuntimeError(f"Cannot decode frame {number}")
    return frame


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("video", help="Original obloog2 video from the 2026-12-04 batch")
    parser.add_argument("second_video", help="Original goodinterracial video from the same batch")
    args = parser.parse_args()
    capture = cv2.VideoCapture(args.video)
    if not capture.isOpened():
        raise RuntimeError(f"Cannot open {args.video}")
    try:
        for number in (614, 615, 616, 617, 618):
            faces = get_all_faces_smart(
                _read_frame(capture, number), for_target=True,
                prefer_fast=True, include_180=False, video_mode=True,
            )
            matched = [
                face for face in faces
                if face.det_score >= 0.8
                and 180 <= face.bbox[0] <= 250
                and landmarks_fit_bbox(face.kps, face.bbox)
                and np.isfinite(np.asarray(face.embedding, dtype=np.float32)).all()
            ]
            assert matched, f"Frame {number}: tracked destination face disappeared"
            print(f"PASS frame {number}: det={matched[0].det_score:.3f}, bbox={matched[0].bbox}")
    finally:
        capture.release()

    capture = cv2.VideoCapture(args.second_video)
    if not capture.isOpened():
        raise RuntimeError(f"Cannot open {args.second_video}")
    previous_embedding = None
    previous_area = None
    try:
        for number in range(723, 733):
            faces = get_all_faces_smart(
                _read_frame(capture, number), for_target=True,
                prefer_fast=True, include_180=False, video_mode=True,
                track_embedding=previous_embedding,
            )
            matched = [
                face for face in faces
                if face.det_score >= 0.6
                and 50 < face.bbox[0] < 150
                and face.bbox[2] < 250
                and landmarks_fit_bbox(face.kps, face.bbox)
            ]
            assert matched, f"Frame {number}: destination face disappeared"
            face = max(matched, key=lambda item: item.det_score)
            bbox = face.bbox
            area = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
            embedding = np.asarray(face.embedding, dtype=np.float32)
            embedding /= np.linalg.norm(embedding)
            if previous_embedding is not None:
                similarity = float(np.dot(embedding, previous_embedding))
                area_ratio = max(area, previous_area) / min(area, previous_area)
                assert similarity >= 0.65, f"Frame {number}: unstable identity {similarity:.3f}"
                assert area_ratio <= 1.4, f"Frame {number}: unstable box area {area_ratio:.3f}"
            previous_embedding, previous_area = embedding, area
            print(f"PASS frame {number}: det={face.det_score:.3f}, bbox={bbox}")
    finally:
        capture.release()

    settings = get_faceswap_config()
    frontal = Face(bbox=[100, 100, 200, 200], det_score=0.86, embedding=[1.0, 0.0])
    rotated = Face(bbox=[80, 80, 220, 220], det_score=0.87, embedding=[0.0, 1.0])
    assert not _rotated_box_inflates_frontal(rotated, [frontal], settings)
    assert not _rotated_box_inflates_frontal(rotated, [frontal], settings, [0.0, 1.0])
    assert _rotated_box_inflates_frontal(rotated, [frontal], settings, [1.0, 0.0])
    print("PASS overlapping identities: selected rotated face is preserved")


if __name__ == "__main__":
    main()
