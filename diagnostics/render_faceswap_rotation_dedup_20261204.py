"""Render a real video segment with three measured destination references."""

import argparse
from copy import deepcopy
from pathlib import Path
import sys
from types import SimpleNamespace

import cv2
import numpy as np

import roop.globals
from diagnostics.probe_faceswap_video_recovery_render_20261107 import load_source_face
from roop.ProcessMgr import ProcessMgr
from roop.face_util_rotation import get_all_faces_smart
from roop.types import FaceSet


def read_frame(capture, number):
    capture.set(cv2.CAP_PROP_POS_FRAMES, number - 1)
    ok, frame = capture.read()
    if not ok:
        raise RuntimeError(f"Cannot decode frame {number}")
    return frame


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("video", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--start", type=int, required=True)
    parser.add_argument("--end", type=int, required=True)
    parser.add_argument("--references", type=int, nargs=3, required=True)
    parser.add_argument("--trace-frames", type=int, nargs="*", default=[])
    parser.add_argument("--require-swap-frames", type=int, nargs="*", default=[])
    args = parser.parse_args()
    capture = cv2.VideoCapture(str(args.video))
    if not capture.isOpened():
        raise RuntimeError(f"Cannot open {args.video}")
    source = load_source_face(Path("testdata/test_face.webp"))
    references = []
    for number in args.references:
        frame = read_frame(capture, number)
        faces = get_all_faces_smart(
            frame, for_target=True, prefer_fast=True, video_mode=True,
        )
        if not faces:
            raise RuntimeError(f"No reference face at frame {number}")
        references.append(max(faces, key=lambda face: face.det_score))
    roop.globals.selected_face_references = {
        f"selected_face_ref_{args.video.name}": [
            dict(face_obj=deepcopy(face), embedding=deepcopy(face.embedding),
                 bbox=deepcopy(face.bbox), source_path=str(args.video))
            for face in references
        ],
    }
    roop.globals.TARGET_FACES = deepcopy(references)
    roop.globals.face_swap_mode = "selected_faces"
    options = SimpleNamespace(
        current_video_path=str(args.video), face_swap_mode="selected_faces",
        blend_ratio=1.0, use_enhancer=True,
    )
    manager = ProcessMgr()
    manager.initialize([FaceSet([source])], deepcopy(references), options,
                       face_swap_mode="selected_faces")
    frame = read_frame(capture, args.start)
    height, width = frame.shape[:2]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    writer = cv2.VideoWriter(str(args.output), cv2.VideoWriter_fourcc(*"mp4v"),
                             capture.get(cv2.CAP_PROP_FPS), (width, height))
    if not writer.isOpened():
        raise RuntimeError(f"Cannot create {args.output}")
    try:
        for number in range(args.start, args.end + 1):
            frame = read_frame(capture, number)
            if number in args.trace_frames:
                def trace_decisions(frame_obj, event, value):
                    if event != "return":
                        return trace_decisions
                    name = frame_obj.f_code.co_name
                    if name in ("_find_target_face_for_selected_mode",
                                "_recovery_face_clipped", "_should_hold_previous_swap"):
                        local = frame_obj.f_locals
                        candidate = local.get("best_match")
                        checked = local.get("face")
                        print(
                            f"TRACE {number} {name}: returned={type(value).__name__}:{value if isinstance(value, bool) else ''} "
                            f"out_bbox={getattr(value, 'bbox', None)} "
                            f"ghost={getattr(value, 'is_ghost', None)} "
                            f"checked_bbox={getattr(checked, 'bbox', None)} "
                            f"best={getattr(candidate, 'bbox', None)} "
                            f"score={local.get('best_score')} identity={local.get('identity_ok')} "
                            f"spatial={local.get('spatial_lock')} "
                            f"partial={local.get('partial_unverified')} "
                            f"near_edge={local.get('partial_near_edge')} "
                            f"weak={local.get('weak_partial_track')} "
                            f"lost={local.get('lost_count')}", flush=True,
                        )
                    return trace_decisions
                sys.settrace(trace_decisions)
            try:
                result = manager.process_frame(frame.copy(), enable_temporal_smoothing=True)
            finally:
                sys.settrace(None)
            if result is None:
                raise RuntimeError(f"Processing returned no frame at {number}")
            changed = int(np.count_nonzero(cv2.absdiff(result, frame).max(axis=2) > 12))
            writer.write(result)
            print(f"FRAME {number}: changed_pixels_gt12={changed}", flush=True)
            if number in args.require_swap_frames:
                assert changed >= 100, f"Frame {number}: swap disappeared"
    finally:
        writer.release()
        capture.release()
        for processor in manager.processors.values():
            processor.Release()


if __name__ == "__main__":
    main()
