"""Run the approved real local Qwen property test without altering production."""

import os
import sys
import json
import time
import statistics
import argparse
import hashlib
import re
from pathlib import Path

import psutil

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ["NO_ALBUMENTATIONS_UPDATE"] = "1"
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from roop.img_editor import prompt_rewriter  # noqa: E402, F401 -- prepares Windows DLL path
from llama_cpp import Llama, LlamaGrammar  # noqa: E402 -- root and offline setup precede local imports

parser = argparse.ArgumentParser()
parser.add_argument(
    "--experiment",
    type=Path,
    default=root / "logs/perfect_20261213/qwen_surface_policy/experiment.json",
)
parser.add_argument(
    "--out", type=Path, default=root / "logs/perfect_20261213/qwen_surface_policy"
)
parser.add_argument("--model-file", type=Path)
parser.add_argument("--context", type=int)
args = parser.parse_args()
out = args.out
if (out / "report.json").exists():
    raise SystemExit("Refusing to overwrite evidence; choose a fresh --out directory")
out.mkdir(parents=True, exist_ok=True)
experiment = json.loads(args.experiment.read_text(encoding="utf-8-sig"))
models = json.loads(
    (root / "config/model_configs.json").read_text(encoding="utf-8-sig")
)
model_config = (models.get("kontext") or models["longcat"])["region_proposal"]
model_path = (
    args.model_file
    if args.model_file is not None
    else root / model_config["model_path"]
)
context_size = (
    args.context if args.context is not None else model_config["context_size"]
)
if context_size <= 0:
    raise SystemExit("Context size must be positive")
if not model_path.is_file():
    raise SystemExit(f"Local model is absent; download is forbidden: {model_path}")
split_name = re.fullmatch(r"(.+)-(\d{5})-of-(\d{5})\.gguf", model_path.name)
artifact_files = [model_path]
if split_name:
    prefix, _, total = split_name.groups()
    artifact_files = [
        model_path.with_name(f"{prefix}-{index:05d}-of-{int(total):05d}.gguf")
        for index in range(1, int(total) + 1)
    ]
    if not all(path.is_file() for path in artifact_files):
        raise SystemExit(
            "All local GGUF shards are required; no downloads are performed"
        )
if model_config["gpu_layers"] != 0:
    raise SystemExit("This experiment requires the existing CPU-only configuration")
grammar = LlamaGrammar.from_json_schema(json.dumps(experiment["schema"]), verbose=False)
process = psutil.Process()
memory_before = process.memory_info()._asdict()
started = time.monotonic()
llm = Llama(
    model_path=str(model_path),
    n_ctx=context_size,
    n_gpu_layers=0,
    n_threads=experiment["threads"],
    n_threads_batch=experiment["threads"],
    verbose=False,
)
load_seconds = time.monotonic() - started
print("LOCAL_MODEL", model_path, "LOAD_SECONDS", round(load_seconds, 3), flush=True)
report = dict(
    model_path=str(model_path),
    entry_file_bytes=model_path.stat().st_size,
    artifact_files=[
        dict(path=str(path), bytes=path.stat().st_size) for path in artifact_files
    ],
    total_model_bytes=sum(path.stat().st_size for path in artifact_files),
    context_size=context_size,
    gpu_layers=0,
    experiment_sha256=hashlib.sha256(args.experiment.read_bytes()).hexdigest(),
    probe_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    memory_before_bytes=memory_before,
    memory_loaded_bytes=process.memory_info()._asdict(),
    load_seconds=load_seconds,
    threads=experiment["threads"],
    rows=[],
)
try:
    cases = [
        dict(case_index=i, repeat=False, **c) for i, c in enumerate(experiment["cases"])
    ]
    cases += [
        dict(case_index=i, repeat=True, **experiment["cases"][i])
        for i in experiment["repeat_indices"]
    ]
    for case in cases:
        began = time.monotonic()
        text = f"<|im_start|>system\n{experiment['system_prompt']}<|im_end|>\n<|im_start|>user\n{case['prompt']}<|im_end|>\n<|im_start|>assistant\n"
        row = dict(**case)
        try:
            answer = llm.create_completion(
                text,
                max_tokens=experiment["max_tokens"],
                temperature=experiment["temperature"],
                repeat_penalty=experiment["repeat_penalty"],
                stop=experiment["stop"],
                grammar=grammar,
                echo=False,
            )
            choice = answer["choices"][0]
            raw = choice["text"].strip()
            data = json.loads(raw)
            if experiment.get("decision_mode") == "goal_extraction":
                color_goals = data.get("color_goals")
                other_goals = data.get("noncolor_goals")
                valid = (
                    choice.get("finish_reason") == "stop"
                    and type(data.get("uncertain")) is bool
                    and isinstance(color_goals, list)
                    and isinstance(other_goals, list)
                    and all(
                        isinstance(value, str) and value.strip()
                        for value in color_goals + other_goals
                    )
                    and all(
                        value.casefold() in case["prompt"].casefold()
                        for value in color_goals
                    )
                )
                predicted = bool(
                    valid and color_goals and not other_goals and not data["uncertain"]
                )
            elif experiment.get("decision_mode") == "binary":
                valid = (
                    choice.get("finish_reason") == "stop"
                    and type(data.get("uncertain")) is bool
                    and type(data.get("color_only")) is bool
                )
                predicted = bool(valid and not data["uncertain"] and data["color_only"])
            else:
                valid = (
                    choice.get("finish_reason") == "stop"
                    and type(data.get("uncertain")) is bool
                    and isinstance(data.get("changes"), list)
                    and bool(data["changes"])
                    and all(isinstance(v, str) for v in data["changes"])
                )
                predicted = bool(
                    valid
                    and not data["uncertain"]
                    and set(data["changes"]) == {"color"}
                )
            row.update(
                predicted=predicted,
                result=data,
                finish_reason=choice.get("finish_reason"),
                usage=answer.get("usage"),
                raw=raw,
                completion_valid=bool(valid),
                passed=bool(valid and predicted == case["only_color"]),
            )
        except Exception as error:
            row.update(
                error=f"{type(error).__name__}: {error}", predicted=False, passed=False
            )
        row["seconds"] = round(time.monotonic() - began, 3)
        row["process_memory_bytes"] = process.memory_info()._asdict()
        report["rows"].append(row)
        (out / "report.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        print(json.dumps(row, ensure_ascii=False), flush=True)
finally:
    report["memory_before_close_bytes"] = process.memory_info()._asdict()
    report["total_seconds"] = round(time.monotonic() - started, 3)
    llm.close()
rows = [r for r in report["rows"] if not r["repeat"]]
report["summary"] = dict(
    cases=len(rows),
    passed=sum(r["passed"] for r in rows),
    false_color=sum(r["predicted"] and not r["only_color"] for r in rows),
    missed_color=sum(not r["predicted"] and r["only_color"] for r in rows),
    median_seconds=statistics.median(r["seconds"] for r in rows),
    max_seconds=max(r["seconds"] for r in rows),
    invalid_completions=sum(not r.get("completion_valid", False) for r in rows),
)
(out / "report.json").write_text(
    json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
)
print("SUMMARY", json.dumps(report["summary"]), flush=True)
