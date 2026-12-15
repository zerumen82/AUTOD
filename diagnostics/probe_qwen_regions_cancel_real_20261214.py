"""Real regional (painted) Qwen cancellation via manager; own ComfyUI lifecycle."""
import argparse
import hashlib
import json
import os
import re
import sys
import time
from contextlib import redirect_stdout
from dataclasses import asdict
from pathlib import Path
from threading import Event

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", NO_ALBUMENTATIONS_UPDATE="1")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import requests  # noqa: E402
from PIL import Image  # noqa: E402
from roop.comfy_workflows import get_comfyui_url  # noqa: E402
from roop.img_editor.edit_execution import begin_execution, end_execution  # noqa: E402
from roop.img_editor.img_editor_manager import ImgEditorManager  # noqa: E402
from ui.tabs import comfy_launcher  # noqa: E402


class Tee:
    def __init__(self):
        self.stream, self.parts = sys.stdout, []

    def write(self, text):
        self.parts.append(text)
        return self.stream.write(text)

    def flush(self):
        self.stream.flush()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def wait_queue(base, seconds=240):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            return requests.get(f"{base}/queue", timeout=10).json()
        except requests.RequestException:
            time.sleep(3)
    raise RuntimeError("ComfyUI queue never responded")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    started_by_us = False
    base = get_comfyui_url()
    try:
        current = wait_queue(base, seconds=15) if comfy_launcher.is_port_in_use(8188) else None
        if current is None:
            ok, msg, _port = comfy_launcher.start(directly_run=True)
            assert ok, msg
            started_by_us = True
            current = wait_queue(base)
        assert not current.get("queue_running") and not current.get("queue_pending"), "Queue occupied"
        source_path = ROOT / "diagnostics/out/editor_camera_neutral_20261110/before.png"
        mask_path = ROOT / "logs/qwen_regions_v51570_20261214/explicit_final_resumed/painted_mask.png"
        source = Image.open(source_path).convert("RGB")
        mask = Image.open(mask_path).convert("L")
        cancel = Event()
        events, during = [], []

        def progress(status):
            events.append(str(status))
            if not cancel.is_set():
                try:
                    during.append(requests.get(f"{base}/queue", timeout=10).json())
                except requests.RequestException:
                    during.append({})
                cancel.set()

        execution, token = begin_execution("qwen_edit")
        capture = Tee()
        started = time.monotonic()
        result = note = None
        try:
            with redirect_stdout(capture):
                result, note, _effective = ImgEditorManager().generate_intelligent(
                    source, "Change the astronaut's hair to black", engine="qwen_edit", seed=424242,
                    quality_mode=False, auto_upscale=False, enhance_faces=False, use_rewriter=False,
                    mask_image=mask, mask_mode="manual",
                    progress_callback=progress, cancel_check=cancel.is_set)
            elapsed = time.monotonic() - started
            ids = re.findall(r"prompt=([0-9a-f-]{36})", "".join(capture.parts))
            own_id = ids[0] if ids else None
            after = requests.get(f"{base}/queue", timeout=10).json()
            history = requests.get(f"{base}/history/{own_id}", timeout=10).json() if own_id else {}
            delivered_new = result is not None and result.size == source.size and (
                result.tobytes() != source.tobytes())
            report = dict(scope="real regional painted Qwen via manager; cancellation after enqueue",
                seconds=elapsed, prompt_id=own_id, delivered_new_image=bool(delivered_new),
                note=note, queue_before=current, queue_during=during, queue_after=after,
                history_keys=list(history), progress_events=events,
                models=[asdict(m) for m in execution.models],
                started_comfy_by_probe=started_by_us,
                code_snapshot={n: sha(ROOT / n) for n in (
                    "roop/img_editor/selected_region_edit.py", "roop/img_editor/img_editor_manager.py",
                    "roop/img_editor/qwen_edit_comfy_client.py")})
            (args.output / "report.json").write_text(
                json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
            assert own_id, "no prompt id observed in client output"
            assert any(item[1] == own_id for s in during
                       for item in s.get("queue_running", []) + s.get("queue_pending", [])), during
            assert not any(item[1] == own_id for item in
                           after.get("queue_running", []) + after.get("queue_pending", [])), after
            assert not execution.models, execution.models
            assert not delivered_new, note
            print(f"PASS regional real cancellation {own_id}: {elapsed:.2f}s; "
                  f"no model registered; own task absent from queue; note={note!r}", flush=True)
        finally:
            end_execution(token)
    finally:
        if started_by_us:
            comfy_launcher.stop()


if __name__ == "__main__":
    main()
