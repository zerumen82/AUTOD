"""Rerender a small real FaceSwap photo batch and measure what changed.

Runs the same ProcessMgr.process_frame path used by the photo batch UI.
Originals are copied to the review folder untouched; outputs are written
next to them. Metrics are evidence, not a visual PASS: inspect the images.
"""

import json
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import roop.globals  # noqa: E402
from roop.ProcessMgr import ProcessMgr  # noqa: E402
from roop.ProcessOptions import ProcessOptions  # noqa: E402
from roop.face_util import extract_face_images  # noqa: E402
from roop.face_util_rotation import get_all_faces_with_rotation  # noqa: E402
from roop.types import FaceSet  # noqa: E402

SOURCE = ROOT / "testdata" / "test_face.webp"
PHOTO_DIR = Path(r"D:\PROJECTS\uee\tlk\IA\CARETU")
PHOTOS = [
    PHOTO_DIR / "grok_image_2gvylo.jpg",
    PHOTO_DIR / "grok_image_80dqlf.jpg",
    PHOTO_DIR / "grok_image_1z4gfw.jpg",
]
OUT_DIR = ROOT / "diagnostics" / "faceswap_review_20261204"


def unit(vector):
    vector = np.asarray(vector, dtype=np.float32)
    norm = np.linalg.norm(vector)
    return vector / norm if norm else vector


def face_geometry(face):
    return np.asarray(face.kps, dtype=np.float64)


def iou(a, b):
    ax1, ay1, ax2, ay2 = [float(v) for v in a]
    bx1, by1, bx2, by2 = [float(v) for v in b]
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    return inter / max(area_a + area_b - inter, 1e-9)


def procrustes_residual(before, after):
    """Landmark residual after the best similarity alignment (scale+rotation)."""
    a = before - before.mean(axis=0)
    b = after - after.mean(axis=0)
    u, s, vt = np.linalg.svd(a.T @ b)
    rotation = u @ vt
    scale = s.sum() / max(np.sum(a ** 2), 1e-9)
    aligned = (a * scale) @ rotation
    return float(np.mean(np.linalg.norm(aligned - b, axis=1)))


def face_grain(frame, bbox):
    """High-frequency standard deviation inside the detected face."""
    x1, y1, x2, y2 = [int(round(v)) for v in bbox]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(frame.shape[1], x2), min(frame.shape[0], y2)
    if x2 - x1 < 24 or y2 - y1 < 24:
        return 0.0
    gray = cv2.cvtColor(frame[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY).astype(np.float32)
    return float(np.std(gray - cv2.GaussianBlur(gray, (0, 0), 1.2)))


def main():
    for photo in PHOTOS:
        if not photo.is_file():
            raise SystemExit(f"missing real photo: {photo}")
    if not SOURCE.is_file():
        raise SystemExit(f"missing source face: {SOURCE}")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    source_faces = extract_face_images(str(SOURCE), is_source_face=True)
    if not source_faces:
        raise SystemExit("no source face detected")
    source_face = source_faces[0][0]
    source_face.face_img = source_faces[0][1]
    source_embedding = unit(source_face.embedding)

    # The photo UI swaps the destination face(s) the user selects; emulate that
    # contract instead of the legacy "all" mode, which has no source selector.
    roop.globals.face_swap_mode = "selected_faces"
    roop.globals.use_enhancer = True
    roop.globals.selected_enhancer = "GFPGAN"
    roop.globals.processing = True
    roop.globals.current_video_path = None

    options = ProcessOptions(
        {"face_swapper": {}}, roop.globals.distance_threshold,
        roop.globals.blend_ratio, "selected_faces", 0, "", None, 1, False,
        False, True, "seamless",
    )
    manager = ProcessMgr()
    manager.initialize([FaceSet(faces=[source_face], name=SOURCE.name)], [], options)

    report = {"source": str(SOURCE), "photos": []}
    for photo in PHOTOS:
        frame = cv2.imread(str(photo))
        if frame is None:
            raise SystemExit(f"could not read {photo}")
        target_faces = get_all_faces_with_rotation(frame, for_target=True)
        if not target_faces:
            raise SystemExit(f"no target face detected in {photo}")
        target = max(
            target_faces,
            key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]),
        )
        roop.globals.selected_face_references = {
            photo.name: [{
                "face_obj": target,
                "embedding": target.embedding,
                "bbox": np.asarray(target.bbox, dtype=np.float32),
                "source_path": str(photo),
            }]
        }
        before_path = OUT_DIR / f"{photo.stem}_before.png"
        after_path = OUT_DIR / f"{photo.stem}_after.png"
        cv2.imwrite(str(before_path), frame)
        print(f"[RERENDER] {photo.name} {frame.shape[1]}x{frame.shape[0]}", flush=True)
        processed = manager.process_frame(frame, file_path=str(photo))
        if processed is None:
            raise SystemExit(f"process_frame returned None for {photo}")
        after_path.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(after_path), processed)

        original_faces = get_all_faces_with_rotation(frame, for_target=True)
        output_faces = get_all_faces_with_rotation(processed, for_target=True)
        entries = []
        for index, face in enumerate(original_faces):
            bbox = face.bbox
            entry = {
                "face": index + 1,
                "selected": bool(iou(bbox, target.bbox) > 0.95),
                "bbox": [float(v) for v in bbox],
                "grain_before": face_grain(frame, bbox),
                "grain_after": face_grain(processed, bbox),
            }
            matching = [f for f in output_faces if iou(f.bbox, bbox) > 0.5]
            if matching:
                output = max(matching, key=lambda f: iou(f.bbox, bbox))
                entry["identity_similarity"] = float(
                    np.dot(unit(output.embedding), source_embedding))
                entry["landmark_residual_px"] = procrustes_residual(
                    face_geometry(face), face_geometry(output))
                entry["bbox_aspect_before"] = float(
                    (bbox[2] - bbox[0]) / max(bbox[3] - bbox[1], 1e-9))
                ob = output.bbox
                entry["bbox_aspect_after"] = float(
                    (ob[2] - ob[0]) / max(ob[3] - ob[1], 1e-9))
            entries.append(entry)
        identical = bool(np.array_equal(frame, processed))
        report["photos"].append({
            "file": str(photo),
            "faces_before": len(original_faces),
            "faces_after": len(output_faces),
            "output_identical_to_input": identical,
            "faces": entries,
            "before": str(before_path),
            "after": str(after_path),
        })
        print(f"[RERENDER] faces {len(original_faces)} -> {len(output_faces)}; "
              f"identical={identical}", flush=True)

    report_path = OUT_DIR / "report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"[RERENDER] report: {report_path}", flush=True)


if __name__ == "__main__":
    main()
