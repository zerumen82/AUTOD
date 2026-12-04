"""Initial selected-face identity contracts; controlled inputs, no model/render.

Exercises the real setup method and reference-bank lookup. A selected bbox
may come from a different frame, so overlap must never replace identity.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import roop.globals  # noqa: E402
from roop.ProcessMgr import ProcessMgr  # noqa: E402


def face(axis, bbox=(100, 100, 200, 200)):
    embedding = np.zeros(512, dtype=np.float32)
    embedding[axis] = 1.0
    return SimpleNamespace(embedding=embedding, bbox=np.array(bbox, dtype=np.float32))


def main():
    video = ROOT / "diagnostics" / "controlled_identity.mp4"
    key = f"selected_face_ref_{video.name}"
    assigned = f"_target_face_assigned_{video.name}"
    selected_flag = f"_reference_face_selected_{video.name}"
    reference = face(0)
    stranger = face(1)
    moved = face(0, (300, 150, 400, 250))
    profile_reference = face(2)
    profile = face(2, (500, 100, 600, 200))
    old_refs = getattr(roop.globals, "selected_face_references", {})
    checks = []

    def manager(refs, distance=None):
        roop.globals.selected_face_references = {key: [
            {"face_obj": ref, "embedding": ref.embedding, "bbox": ref.bbox,
             "source_path": str(video)} for ref in refs
        ]}
        result = ProcessMgr.__new__(ProcessMgr)
        result.options = (SimpleNamespace(face_distance_threshold=distance)
                          if distance is not None else None)
        return result

    def check(name, condition):
        checks.append((name, bool(condition)))
        print(f"{'PASS' if condition else 'FAIL'} {name}")

    try:
        initial = manager([reference])
        initial._setup_selected_faces_frame_for_video(str(video), [stranger])
        check("overlapping stranger cannot become the initial anchor",
              not hasattr(initial, assigned) and not hasattr(initial, selected_flag)
              and not hasattr(initial, f"_original_embedding_{video.name}"))
        initial._setup_selected_faces_frame_for_video(str(video), [moved])
        check("selected identity arriving later is anchored despite changed position",
              getattr(initial, assigned, None) is moved)

        loose = manager([reference], distance=1.0)
        loose._setup_selected_faces_frame_for_video(str(video), [stranger])
        check("loosest UI distance cannot authorize a different initial identity",
              not hasattr(loose, assigned))

        bank = manager([reference, profile_reference])
        bank._setup_selected_faces_frame_for_video(str(video), [profile])
        check("secondary profile reference remains usable",
              getattr(bank, assigned, None) is profile)

        multiple = manager([reference])
        multiple._setup_selected_faces_frame_for_video(str(video), [stranger, moved])
        check("identity wins over spatial overlap in a multi-face frame",
              getattr(multiple, assigned, None) is moved)

        other_file = manager([reference])
        other = video.with_name("unselected_video.mp4")
        other_file._setup_selected_faces_frame_for_video(str(other), [reference])
        check("reference from another video cannot authorize this video",
              not hasattr(other_file, f"_target_face_assigned_{other.name}"))
    finally:
        roop.globals.selected_face_references = old_refs

    failed = [name for name, passed in checks if not passed]
    print(f"RESULT: {len(checks) - len(failed)}/{len(checks)} PASS; no render")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
