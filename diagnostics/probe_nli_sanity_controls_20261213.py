"""Classic NLI sanity controls for the downloaded int8 mDeBERTa artifact.

A working XNLI model must score entailment high on entailment pairs and
contradiction high on contradiction pairs (EN and ES). This diagnostic was
added after the prior64 benchmark returned near-constant ~0.5 entailment for
every pair; it checks whether the artifact itself discriminates at all under
the installed ONNX Runtime, independent of the colour benchmark cases.
"""

import argparse
import hashlib
import json
import os
import time
from pathlib import Path

os.environ["HF_HUB_OFFLINE"] = "1"
ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "logs/perfect_20261213/qwen_surface_policy"
_argp = argparse.ArgumentParser()
_argp.add_argument("--out", type=Path, default=BASE / "nli_sanity_controls/report.json")
_argp.add_argument("--model-file", type=Path)
_args = _argp.parse_args()
OUT = _args.out
if OUT.exists():
    raise SystemExit("Refusing to overwrite evidence")

import numpy as np  # noqa: E402
import onnxruntime as ort  # noqa: E402
from tokenizers import Tokenizer  # noqa: E402

MODEL_DIR = ROOT / "models/nli/mdeberta-v3-xnli-int8"
MODEL_PATH = _args.model_file or (MODEL_DIR / "onnx/model_int8.onnx")
tokenizer = Tokenizer.from_file(str(MODEL_DIR / "tokenizer.json"))
session = ort.InferenceSession(str(MODEL_PATH), providers=["CPUExecutionProvider"])

CASES = [
    ("A man is sleeping on a bench in the park.", "A man is sleeping.", "entailment"),
    ("A man is sleeping on a bench in the park.", "A man is awake and walking.", "contradiction"),
    ("Two dogs are running through the snow.", "The animals are outside.", "entailment"),
    ("Two dogs are running through the snow.", "Two cats are swimming in a pool.", "contradiction"),
    ("Stocks rose sharply after the earnings report.", "The stock market fell today.", "contradiction"),
    ("Stocks rose sharply after the earnings report.", "The stock market went up today.", "entailment"),
    ("Juan vive en Madrid con su familia desde hace muchos años.", "Juan reside en Madrid.", "entailment"),
    ("Juan vive en Madrid con su familia desde hace muchos años.", "Juan vive en Barcelona.", "contradiction"),
    ("María compró un coche rojo ayer.", "El coche de María es azul.", "contradiction"),
    ("María compró un coche rojo ayer.", "María tiene un coche.", "entailment"),
]

rows = []
started = time.monotonic()
for premise, hypothesis, expected in CASES:
    enc = tokenizer.encode(premise, hypothesis)
    feeds = {
        "input_ids": np.asarray([enc.ids], dtype=np.int64),
        "attention_mask": np.asarray([enc.attention_mask], dtype=np.int64),
    }
    logits = np.asarray(session.run(None, feeds)[0][0], dtype=np.float64)
    probs = np.exp(logits - logits.max())
    probs = probs / probs.sum()
    labels = ["entailment", "neutral", "contradiction"]
    predicted = labels[int(np.argmax(probs))]
    rows.append({
        "premise": premise,
        "hypothesis": hypothesis,
        "expected": expected,
        "predicted": predicted,
        "passed": predicted == expected,
        "logits": [round(float(x), 6) for x in logits],
        "probs": {label: round(float(probs[i]), 6) for i, label in enumerate(labels)},
        "tokens": len(enc.ids),
    })
    print(expected, "->", predicted, rows[-1]["probs"], premise[:50], flush=True)

# Content-invariance check: an empty pair must not score like real pairs.
enc = tokenizer.encode("", "")
feeds = {
    "input_ids": np.asarray([enc.ids], dtype=np.int64),
    "attention_mask": np.asarray([enc.attention_mask], dtype=np.int64),
}
empty_logits = np.asarray(session.run(None, feeds)[0][0], dtype=np.float64)

report = {
    "model": str(MODEL_PATH),
    "model_sha256": hashlib.sha256(MODEL_PATH.read_bytes()).hexdigest(),
    "onnxruntime_version": ort.__version__,
    "providers": session.get_providers(),
    "seconds_total": round(time.monotonic() - started, 3),
    "rows": rows,
    "correct": sum(1 for r in rows if r["passed"]),
    "cases": len(rows),
    "empty_pair_logits": [round(float(x), 6) for x in empty_logits],
    "probe_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    "conclusion_scope": "If entailment/contradiction controls both score ~0.5 and the empty pair scores the same, the int8 artifact as executed here does not discriminate meaning; benchmark scores from it are not usable evidence about the underlying task.",
}
OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print("NLI_CONTROLS", report["correct"], "/", report["cases"], "empty_logits", report["empty_pair_logits"])
print("REPORT", OUT)
