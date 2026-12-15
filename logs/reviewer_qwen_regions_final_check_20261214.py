"""Independent CPU review; freeze the exact code/config under review."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

root = Path.cwd()
files = [
    "roop/img_editor/selected_region_edit.py", "roop/img_editor/img_editor_manager.py",
    "roop/img_editor/gen_prompt_config.py", "roop/img_editor/qwen_edit_comfy_client.py",
    "config/model_configs.json", "config/editor_selection.json", "config/generation_prompt.json",
    "ui/tabs/img_editor/ui.py", "ui/tabs/img_editor/events.py",
    "diagnostics/probe_qwen_regions_20261214.py", "diagnostics/probe_ui_http_20261213.py",
    "diagnostics/probe_engine_compare_20261214.py", "diagnostics/probe_editor_barefoot_state_20261113.py",
    "diagnostics/probe_editor_local_target_20261214.py", "diagnostics/verify_qwen_regions_real_20261214.py",
]
def hashes():
    return {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in files}
before = hashes()
env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", CUDA_VISIBLE_DEVICES="-1",
           OMP_NUM_THREADS="4", MKL_NUM_THREADS="4", PYTHONPATH=str(root))
checks = [
    ("contracts_final", [sys.executable, "-B", "-u", "diagnostics/run_editor_contract_cpu.py", "diagnostics/probe_qwen_regions_20261214.py"]),
    ("legacy_selection_final", [sys.executable, "-B", "-u", "diagnostics/run_editor_contract_cpu.py", "diagnostics/probe_editor_selection_contract_20261019.py"]),
    ("finish_matrix_final", [sys.executable, "-B", "-u", "diagnostics/run_editor_contract_cpu.py", "logs/reviewer_qwen_only_finish_final_20261214.py"]),
    ("ruff_final", [str(root / "venv/Scripts/ruff.exe"), "check", "--no-cache"] + [name for name in files if name.endswith(".py")]),
]
for name, command in checks:
    path = root / f"logs/reviewer_qwen_regions_{name}_20261214.txt"
    with path.open("w", encoding="utf-8") as stream:
        result = subprocess.run(command, env=env, stdout=stream, stderr=subprocess.STDOUT, timeout=240)
    print(name, "exit", result.returncode, flush=True)
    assert result.returncode == 0, path
assert hashes() == before, "Code/config changed while being reviewed"
(root / "logs/reviewer_qwen_regions_20261214.json").write_text(json.dumps(before, indent=2), encoding="utf-8")
print("FINAL SNAPSHOT STABLE", len(before), "files", flush=True)
