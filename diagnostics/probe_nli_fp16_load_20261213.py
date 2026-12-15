"""Attempt to load the pinned fp16 NLI ONNX and record the outcome.

The fp16 artifact was approved for download after the int8 artifact measured
input-invariant. Loading fails graph type validation in ONNX Runtime Python
(both installed versions); this diagnostic preserves that failure as evidence
instead of a traceback lost in a terminal.
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL_PATH = ROOT / "models/nli/mdeberta-v3-xnli-fp16/onnx/model_fp16.onnx"

parser = argparse.ArgumentParser()
parser.add_argument("--out", type=Path, required=True)
args = parser.parse_args()
if args.out.exists():
    raise SystemExit("Refusing to overwrite evidence")

import onnxruntime as ort  # noqa: E402

attempts = []
provider_sets = [["CPUExecutionProvider"]]
available = ort.get_available_providers()
if "CUDAExecutionProvider" in available:
    provider_sets.append(["CUDAExecutionProvider", "CPUExecutionProvider"])
for providers in provider_sets:
    try:
        session = ort.InferenceSession(str(MODEL_PATH), providers=providers)
        attempts.append({
            "providers_requested": providers,
            "providers_active": session.get_providers(),
            "loaded": True,
            "error": None,
        })
    except Exception as exc:
        attempts.append({
            "providers_requested": providers,
            "providers_active": None,
            "loaded": False,
            "error": f"{type(exc).__name__}: {exc}",
        })

report = {
    "model": str(MODEL_PATH),
    "model_bytes": MODEL_PATH.stat().st_size,
    "model_sha256": hashlib.sha256(MODEL_PATH.read_bytes()).hexdigest(),
    "python_executable": sys.executable,
    "python_version": sys.version.split()[0],
    "onnxruntime_version": ort.__version__,
    "available_providers": available,
    "attempts": attempts,
    "loaded_any": any(a["loaded"] for a in attempts),
    "probe_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
}
args.out.parent.mkdir(parents=True, exist_ok=True)
args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print("FP16_LOAD loaded_any=", report["loaded_any"], "ort=", report["onnxruntime_version"])
for attempt in attempts:
    print("ATTEMPT", attempt["providers_requested"], "loaded=", attempt["loaded"], attempt["error"])
print("REPORT", args.out)
