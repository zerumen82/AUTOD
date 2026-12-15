"""Run the frozen NLI benchmark with the ORIGINAL MoritzLaurer weights.

Uses transformers from the project venv (already installed) on CPU. Scores
exactly the hypotheses frozen in nli_benchmark_freeze.json and stores the
same report schema as the ONNX probe, so the gate analyzer can consume it.
Diagnostic only: no production routing is changed.
"""

import argparse
import hashlib
import json
import os
import statistics
import sys
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "logs/perfect_20261213/qwen_surface_policy"
sys.path.insert(0, str(ROOT))

import torch  # noqa: E402
import torch.nn.functional as F  # noqa: E402
import transformers as _tf  # noqa: E402
from transformers import AutoModelForSequenceClassification, AutoTokenizer  # noqa: E402

parser = argparse.ArgumentParser()
parser.add_argument("--experiment", type=Path, required=True)
parser.add_argument("--out", type=Path, required=True)
parser.add_argument("--freeze", type=Path, default=BASE / "nli_benchmark_freeze.json")
parser.add_argument("--model-dir", type=Path, default=ROOT / "models/nli/mdeberta-v3-xnli-original")
parser.add_argument("--threads", type=int, default=4)
args = parser.parse_args()
if args.out.exists() and any(args.out.iterdir()):
    raise SystemExit("Refusing to overwrite evidence; choose a fresh --out directory")
args.out.mkdir(parents=True, exist_ok=True)

freeze = json.loads(args.freeze.read_text(encoding="utf-8-sig"))
hypotheses = freeze.get("hypotheses") or freeze["hypotheses_v2"]
torch.set_num_threads(args.threads)
try:
    torch.set_num_interop_threads(1)
except RuntimeError:
    pass

started = time.monotonic()
tokenizer = AutoTokenizer.from_pretrained(
    str(args.model_dir), local_files_only=True, trust_remote_code=False
)
try:
    model = AutoModelForSequenceClassification.from_pretrained(
        str(args.model_dir),
        local_files_only=True,
        trust_remote_code=False,
        dtype=torch.float32,
    )
except TypeError:
    model = AutoModelForSequenceClassification.from_pretrained(
        str(args.model_dir),
        local_files_only=True,
        trust_remote_code=False,
        torch_dtype=torch.float32,
    )
model.eval()
load_seconds = time.monotonic() - started
id2label = {int(k): v for k, v in model.config.id2label.items()}
label_entail = [k for k, v in id2label.items() if v == "entailment"][0]
label_neutral = [k for k, v in id2label.items() if v == "neutral"][0]
label_contra = [k for k, v in id2label.items() if v == "contradiction"][0]
weights_path = args.model_dir / "model.safetensors"
print(
    "ORIGINAL_MODEL", weights_path, "LOAD_SECONDS", round(load_seconds, 3),
    "LABELS", id2label, "PARAM_DTYPE", str(next(model.parameters()).dtype),
    flush=True,
)


def entailment_scores(premise: str, hypothesis: str):
    enc = tokenizer(
        premise, hypothesis, truncation=True, max_length=512, return_tensors="pt"
    )
    token_count = int(enc["input_ids"].shape[1])
    with torch.no_grad():
        logits = model(**enc).logits[0]
    probs = F.softmax(logits.float(), dim=-1)
    return {
        "entailment": float(probs[label_entail]),
        "neutral": float(probs[label_neutral]),
        "contradiction": float(probs[label_contra]),
        "tokens": token_count,
        "truncated": token_count >= 512,
    }


experiment = json.loads(args.experiment.read_text(encoding="utf-8-sig"))
categories = list(hypotheses["en"].keys())
rows = []
errors = 0
for index, case in enumerate(experiment["cases"]):
    began = time.monotonic()
    prompt = case["prompt"]
    scores = {}
    try:
        for lang in ("en", "es"):
            for category in categories:
                scores[f"{lang}:{category}"] = entailment_scores(prompt, hypotheses[lang][category])
        means = {}
        for category in categories:
            vals = [scores[f"{lang}:{category}"]["entailment"] for lang in ("en", "es")]
            means[category] = sum(vals) / len(vals)
        noncolor = {c: means[c] for c in categories if c not in ("color", "color_only")}
        noncolor_max_category = max(noncolor, key=noncolor.get) if noncolor else None
        predicted_raw = bool(
            means["color"] >= 0.5
            and means.get("color_only", 1.0) >= 0.5
            and max(noncolor.values()) < 0.5
        )
        row = {
            "case_index": index,
            "prompt": prompt,
            "only_color": bool(case["only_color"]),
            "seconds": round(time.monotonic() - began, 4),
            "error": None,
            "category_entailment_mean": {k: round(v, 6) for k, v in means.items()},
            "pair_scores": {
                k: {kk: (round(vv, 6) if isinstance(vv, float) else vv) for kk, vv in v.items()}
                for k, v in scores.items()
            },
            "noncolor_max": round(max(noncolor.values()), 6),
            "noncolor_max_category": noncolor_max_category,
            "predicted_only_color_raw05": predicted_raw,
            "passed_raw05": predicted_raw == bool(case["only_color"]),
        }
    except Exception as exc:
        errors += 1
        row = {
            "case_index": index,
            "prompt": prompt,
            "only_color": bool(case["only_color"]),
            "seconds": round(time.monotonic() - began, 4),
            "error": f"{type(exc).__name__}: {exc}",
            "category_entailment_mean": {},
            "pair_scores": {},
            "noncolor_max": None,
            "noncolor_max_category": None,
            "predicted_only_color_raw05": False,
            "passed_raw05": False,
        }
    rows.append(row)
    print(
        f"[{index + 1}/{len(experiment['cases'])}] only_color={row['only_color']} "
        f"pred05={row['predicted_only_color_raw05']} passed={row['passed_raw05']} "
        f"{row['seconds']}s {prompt[:80]}",
        flush=True,
    )

valid = [r for r in rows if not r["error"]]
false_color = sum(1 for r in valid if r["predicted_only_color_raw05"] and not r["only_color"])
missed = sum(1 for r in valid if not r["predicted_only_color_raw05"] and r["only_color"])
correct = sum(1 for r in valid if r["passed_raw05"])
seconds = [r["seconds"] for r in rows]

report = {
    "model_path": str(weights_path),
    "model_bytes": weights_path.stat().st_size,
    "model_sha256": hashlib.sha256(weights_path.read_bytes()).hexdigest(),
    "tokenizer_sha256": hashlib.sha256((args.model_dir / "tokenizer.json").read_bytes()).hexdigest(),
    "config_labels": id2label,
    "experiment": str(args.experiment),
    "experiment_sha256": hashlib.sha256(args.experiment.read_bytes()).hexdigest(),
    "freeze_sha256": hashlib.sha256(args.freeze.read_bytes()).hexdigest(),
    "probe_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    "runtime": {
        "python_executable": sys.executable,
        "python_version": sys.version.split()[0],
        "torch_version": torch.__version__,
        "transformers_version": _tf.__version__,
        "device": "cpu",
        "param_dtype": str(next(model.parameters()).dtype),
    },
    "threads": args.threads,
    "load_seconds": round(load_seconds, 4),
    "rows": rows,
    "summary_raw05": {
        "cases": len(rows),
        "valid": len(valid),
        "errors": errors,
        "correct": correct,
        "false_color": false_color,
        "missed_color": missed,
        "coverage_predicted_only_color": sum(1 for r in valid if r["predicted_only_color_raw05"]),
        "median_seconds_per_case": statistics.median(seconds) if seconds else None,
        "max_seconds_per_case": max(seconds) if seconds else None,
        "total_seconds": round(sum(seconds), 4),
    },
    "measurement_scope": "Separate CPU transformers inference process in the project venv (not integrated editor latency). Raw 0.5 frozen gate reported for comparability; amended exclusion gate is evaluated by the analyzer from the same scores.",
}
out_report = args.out / "report.json"
out_report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print("ORIGINAL_SUMMARY_RAW05", json.dumps(report["summary_raw05"]))
print("ORIGINAL_REPORT", out_report)
