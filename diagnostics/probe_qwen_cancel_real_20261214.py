"""Real local Qwen submission/cancellation; no simulated HTTP or inference."""
import argparse
from contextlib import redirect_stdout
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from threading import Event
import time

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from PIL import Image  # noqa: E402
import requests  # noqa: E402
from roop.comfy_workflows import get_comfyui_url  # noqa: E402
from roop.img_editor.edit_execution import begin_execution, end_execution  # noqa: E402
from roop.img_editor.qwen_edit_comfy_client import QwenEditComfyClient  # noqa: E402


class Tee:
    def __init__(self):
        self.stream, self.parts = sys.stdout, []

    def write(self, text):
        self.parts.append(text)
        return self.stream.write(text)

    def flush(self):
        self.stream.flush()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    base = get_comfyui_url()
    before = requests.get(f"{base}/queue", timeout=10).json()
    assert not before.get("queue_running") and not before.get("queue_pending"), "Queue occupied"
    client = QwenEditComfyClient()
    ok, note = client.load(qwen_version="qwen21")
    assert ok, note
    source = ROOT / "diagnostics/out/editor_camera_neutral_20261110/before.png"
    cancel = Event()
    events, during = [], []

    def progress(status):
        events.append(status)
        if not cancel.is_set():
            during.append(requests.get(f"{base}/queue", timeout=10).json())
            cancel.set()

    execution, token = begin_execution("qwen_edit")
    capture = Tee()
    started = time.monotonic()
    try:
        with redirect_stdout(capture):
            result, note = client.generate(
                Image.open(source).convert("RGB"), "Change the astronaut's hair to black",
                seed=424242, progress_callback=progress, cancel_check=cancel.is_set)
        elapsed = time.monotonic() - started
        own_id = re.search(r"prompt=([0-9a-f-]{36})", "".join(capture.parts)).group(1)
        after = requests.get(f"{base}/queue", timeout=10).json()
        history = requests.get(f"{base}/history/{own_id}", timeout=10).json()
        report = dict(scope="real HTTP submission and directed cancellation; not visual quality",
            source=str(source), seconds=elapsed, prompt_id=own_id, delivered=result is not None,
            note=note, queue_before=before, queue_during=during, queue_after=after,
            history=history, progress_events=events, models=[asdict(item) for item in execution.models],
            code_sha256=hashlib.sha256((ROOT / "roop/img_editor/qwen_edit_comfy_client.py").read_bytes()).hexdigest())
        (args.output / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        assert result is None and "Cancelado" in note, note
        assert not execution.models
        assert any(item[1] == own_id for sample in during
                   for item in sample.get("queue_running", []) + sample.get("queue_pending", []))
        assert not any(item[1] == own_id for item in after.get("queue_running", []) + after.get("queue_pending", []))
        print(f"PASS real cancellation {own_id}: {elapsed:.2f}s; own task absent from queue", flush=True)
    finally:
        end_execution(token)


if __name__ == "__main__":
    main()
