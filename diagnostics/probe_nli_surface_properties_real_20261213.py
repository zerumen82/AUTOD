"""Real local NLI (mDeBERTa XNLI, ONNX CPU) surface-property trial.

Measures entailment scores for the hypotheses frozen in
nli_benchmark_freeze.json on one frozen experiment file. This diagnostic
changes no production routing: a low/failed score simply means the habitual
native RGB edit route would be kept.
"""

import argparse
import hashlib
import json
import os
import statistics
import sys
import time
from pathlib import Path

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "logs/perfect_20261213/qwen_surface_policy"
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import onnxruntime as ort  # noqa: E402
from tokenizers import Tokenizer  # noqa: E402

try:
    import psutil
except Exception:  # pragma: no cover - psutil is a project dependency
    psutil = None

parser = argparse.ArgumentParser()
parser.add_argument("--experiment", type=Path, required=True)
parser.add_argument("--out", type=Path, required=True)
parser.add_argument("--freeze", type=Path, default=BASE / "nli_benchmark_freeze.json")
parser.add_argument("--model-dir", type=Path, default=ROOT / "models/nli/mdeberta-v3-xnli-int8")
parser.add_argument("--model-file", type=Path)
parser.add_argument("--threads", type=int, default=4)
args = parser.parse_args()

if args.out.exists() and any(args.out.iterdir()):
    raise SystemExit("Refusing to overwrite evidence; choose a fresh --out directory")
args.out.mkdir(parents=True, exist_ok=True)

freeze = json.loads(args.freeze.read_text(encoding="utf-8-sig"))
hypotheses = freeze["hypotheses"]
model_path = args.model_file or (args.model_dir / "onnx/model_int8.onnx")
tokenizer_path = args.model_dir / "tokenizer.json"
config_path = args.model_dir / "config.json"
for needed in (model_path, tokenizer_path, config_path):
    if not needed.is_file():
        raise SystemExit(f"Local NLI file is absent; downloads are forbidden here: {needed}")

config = json.loads(config_path.read_text(encoding="utf-8-sig"))
id2label = {int(k): v for k, v in config["id2label"].items()}
label_entail = [k for k, v in id2label.items() if v == "entailment"][0]
label_neutral = [k for k, v in id2label.items() if v == "neutral"][0]
label_contra = [k for k, v in id2label.items() if v == "contradiction"][0]

tokenizer = Tokenizer.from_file(str(tokenizer_path))
options = ort.SessionOptions()
options.intra_op_num_threads = args.threads
options.inter_op_num_threads = 1
options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
started = time.monotonic()
session = ort.InferenceSession(str(model_path), sess_options=options, providers=["CPUExecutionProvider"])
load_seconds = time.monotonic() - started
input_names = [i.name for i in session.get_inputs()]
process = psutil.Process() if psutil is not None else None
memory_loaded = process.memory_info()._asdict() if process else {}
print("NLI_MODEL", model_path, "LOAD_SECONDS", round(load_seconds, 3), "INPUTS", input_names, flush=True)


def softmax(logits):
    arr = np.asarray(logits, dtype=np.float64).ravel()
    arr = arr - float(arr.max())
    exp = np.exp(arr)
    return exp / exp.sum()


def entailment_scores(premise: str, hypothesis: str):
    encoding = tokenizer.encode(premise, hypothesis)
    truncated = False
    if len(encoding.ids) > 512:
        encoding.truncate(512, stride=0)
        truncated = True
    feeds = {}
    arrays = {
        "input_ids": np.asarray([encoding.ids], dtype=np.int64),
        "attention_mask": np.asarray([encoding.attention_mask], dtype=np.int64),
        "token_type_ids": np.asarray([encoding.type_ids], dtype=np.int64),
    }
    for name in input_names:
        if name not in arrays:
            raise SystemExit(f"Unsupported ONNX input {name!r}; inputs={input_names}")
        feeds[name] = arrays[name]
    out = session.run(None, feeds)[0]
    probs = softmax(out[0])
    return {
        "entailment": float(probs[label_entail]),
        "neutral": float(probs[label_neutral]),
        "contradiction": float(probs[label_contra]),
        "tokens": len(encoding.ids),
        "truncated": truncated,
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
            means["color"] >= 0.5 and means["color_only"] >= 0.5 and max(noncolor.values()) < 0.5
        ) if noncolor else bool(means["color"] >= 0.5 and means["color_only"] >= 0.5)
        row = {
            "case_index": index,
            "prompt": prompt,
            "only_color": bool(case["only_color"]),
            "seconds": round(time.monotonic() - began, 4),
            "error": None,
            "category_entailment_mean": {k: round(v, 6) for k, v in means.items()},
            "pair_scores": {k: {kk: (round(vv, 6) if isinstance(vv, float) else vv) for kk, vv in v.items()} for k, v in scores.items()},
            "noncolor_max": round(max(noncolor.values()), 6) if noncolor else None,
            "noncolor_max_category": noncolor_max_category,
            "predicted_only_color_raw05": predicted_raw,
            "passed_raw05": predicted_raw == bool(case["only_color"]),
        }
    except Exception as exc:  # a failed case must be visible, never silently passed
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
    "model_path": str(model_path),
    "model_bytes": model_path.stat().st_size,
    "model_sha256": hashlib.sha256(model_path.read_bytes()).hexdigest(),
    "tokenizer_sha256": hashlib.sha256(tokenizer_path.read_bytes()).hexdigest(),
    "config_labels": id2label,
    "experiment": str(args.experiment),
    "experiment_sha256": hashlib.sha256(args.experiment.read_bytes()).hexdigest(),
    "freeze_sha256": hashlib.sha256(args.freeze.read_bytes()).hexdigest(),
    "probe_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    "onnxruntime_version": ort.__version__,
    "providers": session.get_providers(),
    "threads": args.threads,
    "input_names": input_names,
    "load_seconds": round(load_seconds, 4),
    "memory_loaded_bytes": memory_loaded,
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
    "measurement_scope": "Separate CPU ONNX inference process in this diagnostic; not integrated editor latency. Raw 0.5 gate is reported for comparison; the frozen gate selection happens on development scores only (see analyze script).",
}
out_report = args.out / "report.json"
out_report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print("NLI_SUMMARY_RAW05", json.dumps(report["summary_raw05"]))
print("NLI_REPORT", out_report)
