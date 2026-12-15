"""Classic NLI sanity controls for the ORIGINAL MoritzLaurer weights via transformers."""

import argparse
import hashlib
import json
import os
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "logs/perfect_20261213/qwen_surface_policy"
parser = argparse.ArgumentParser()
parser.add_argument("--out", type=Path, default=BASE / "nli_original_sanity_controls/report.json")
parser.add_argument("--model-dir", type=Path, default=ROOT / "models/nli/mdeberta-v3-xnli-original")
parser.add_argument("--threads", type=int, default=4)
args = parser.parse_args()
if args.out.exists():
    raise SystemExit("Refusing to overwrite evidence")

import torch  # noqa: E402
import torch.nn.functional as F  # noqa: E402
import transformers as _tf  # noqa: E402
from transformers import AutoModelForSequenceClassification, AutoTokenizer  # noqa: E402

torch.set_num_threads(args.threads)
tokenizer = AutoTokenizer.from_pretrained(
    str(args.model_dir), local_files_only=True, trust_remote_code=False
)
try:
    model = AutoModelForSequenceClassification.from_pretrained(
        str(args.model_dir), local_files_only=True, trust_remote_code=False, dtype=torch.float32
    )
except TypeError:
    model = AutoModelForSequenceClassification.from_pretrained(
        str(args.model_dir),
        local_files_only=True,
        trust_remote_code=False,
        torch_dtype=torch.float32,
    )
model.eval()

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
labels = ["entailment", "neutral", "contradiction"]
id2label = {int(k): v for k, v in model.config.id2label.items()}

started = time.monotonic()
rows = []
for premise, hypothesis, expected in CASES:
    enc = tokenizer(premise, hypothesis, truncation=True, max_length=512, return_tensors="pt")
    with torch.no_grad():
        logits = model(**enc).logits[0]
    probs = F.softmax(logits.float(), dim=-1).tolist()
    prob_map = {id2label[i]: float(probs[i]) for i in range(len(probs))}
    predicted = max(prob_map, key=prob_map.get)
    separation_ok = prob_map["entailment"] > 0.9 if expected == "entailment" else prob_map["entailment"] < 0.05
    rows.append({
        "premise": premise,
        "hypothesis": hypothesis,
        "expected": expected,
        "predicted_argmax": predicted,
        "argmax_passed": predicted == expected,
        "entailment_separation_passed": bool(separation_ok),
        "logits": [round(float(x), 6) for x in logits.tolist()],
        "probs": {k: round(v, 6) for k, v in prob_map.items()},
    })
    print(expected, "->", predicted, {k: round(v, 4) for k, v in prob_map.items()}, premise[:50], flush=True)

weights = args.model_dir / "model.safetensors"

report = {
    "model": str(weights),
    "model_sha256": hashlib.sha256(weights.read_bytes()).hexdigest(),
    "runtime": {
        "torch_version": torch.__version__,
        "transformers_version": _tf.__version__,
        "device": "cpu",
        "threads": args.threads,
        "param_dtype": str(next(model.parameters()).dtype),
    },
    "seconds_total": round(time.monotonic() - started, 3),
    "rows": rows,
    "argmax_correct": sum(1 for r in rows if r["argmax_passed"]),
    "entailment_separation_correct": sum(1 for r in rows if r["entailment_separation_passed"]),
    "cases": len(rows),
    "probe_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    "labels_order_note": labels,
}
args.out.parent.mkdir(parents=True, exist_ok=True)
args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print("ORIGINAL_CONTROLS argmax", report["argmax_correct"], "/", report["cases"],
      "separation", report["entailment_separation_correct"], "/", report["cases"])
print("REPORT", args.out)
