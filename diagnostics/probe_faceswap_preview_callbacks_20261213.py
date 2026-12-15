"""Execute the original preview callbacks on real image/video files."""
import ast
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

import cv2
import gradio as gr
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import roop.utilities as util  # noqa: E402
from roop.capturer import get_image_frame, get_video_frame  # noqa: E402


def callbacks():
    path = ROOT / "ui/tabs/faceswap/events.py"
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    names = {"_preview_scale", "_preview_gradio_image", "jump_frame", "on_frame_change"}
    nodes = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name in names]
    constant = next(node for node in tree.body if isinstance(node, ast.Assign)
                    and any(isinstance(target, ast.Name) and target.id == "_PREVIEW_MAX_SIDE" for target in node.targets))
    state = SimpleNamespace(list_files_process=[], selected_preview_index=0)
    scope = dict(gr=gr, cv2=cv2, util=util, state=state)
    exec(compile(ast.fix_missing_locations(ast.Module(body=[constant, *nodes], type_ignores=[])), str(path), "exec"), scope)
    return state, scope


def main():
    state, scope = callbacks()
    assert scope["jump_frame"](1, 1)[1] is None
    assert scope["on_frame_change"](1)[0] is None
    photo = ROOT / "testdata/test_person.jpg"
    expected = scope["_preview_gradio_image"](get_image_frame(str(photo)))
    state.list_files_process = [SimpleNamespace(filename=str(photo), endframe=1)]
    for name, args in (("jump_frame", (1, 1)), ("on_frame_change", (1,))):
        result = scope[name](*args)
        image = result[1] if name == "jump_frame" else result[0]
        assert np.array_equal(image, expected), name + " changed photograph pixels"
    with tempfile.TemporaryDirectory(dir=ROOT / "diagnostics") as folder:
        path = str(Path(folder) / "preview.avi")
        writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), 5, (128, 96))
        assert writer.isOpened(), "local video codec unavailable"
        try:
            for value in (30, 100, 180):
                writer.write(np.full((96, 128, 3), value, np.uint8))
        finally:
            writer.release()
        state.list_files_process = [SimpleNamespace(filename=path, endframe=3)]
        expected = scope["_preview_gradio_image"](get_video_frame(path, 2))
        assert expected is not None
        assert np.array_equal(scope["jump_frame"](1, 1)[1], expected)
        assert np.array_equal(scope["on_frame_change"](2)[0], expected)
    print("PASS: empty state, photograph and decoded video match real capturer output")


if __name__ == "__main__":
    main()
