"""Verify audit evidence against the final reviewed files; no inference."""
import ast
import hashlib
import json
from pathlib import Path
import re
import subprocess

import cv2
import numpy as np
from PIL import Image
import requests

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).parent


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


review = json.loads((ROOT / "logs/reviewer_qwen_client_snapshot_20261214.json").read_text(encoding="utf-8"))
for path, digest in review.items():
    assert sha(ROOT / path) == digest, f"Reviewed file changed: {path}"
render = json.loads((OUT / "integrated_final/report.json").read_text(encoding="utf-8"))
for path, digest in render["code_snapshot"].items():
    assert review[path] == digest, f"Inference did not use reviewed file: {path}"
cancel = json.loads((OUT / "cancel_real/report.json").read_text(encoding="utf-8"))
assert cancel["code_sha256"] == review["roop/img_editor/qwen_edit_comfy_client.py"]
assert render["delivered"] and render["config_unchanged"] and render["progress_events"] > 0
assert render["execution_models"][0]["model_file"] == "qwen-image-2.1-turbo-Q4_K_M.gguf"
assert not cancel["delivered"] and not cancel["models"]
cpu = json.loads((OUT / "cpu_report.json").read_text(encoding="utf-8"))
assert len(cpu) == 10 and all(item["exit_code"] == 0 for item in cpu)
ui = json.loads((OUT / "ui_http.json").read_text(encoding="utf-8"))
assert "v5.1569" in ui["title"]

syntax_errors = []
python_paths = [ROOT / name for name in ("run.py", "launcher.py", "settings.py")]
python_paths += [path for folder in ("roop", "ui") for path in (ROOT / folder).rglob("*.py")
                 if "tob" not in path.relative_to(ROOT).parts and "__pycache__" not in path.parts]
for path in python_paths:
    try:
        ast.parse(path.read_text(encoding="utf-8-sig"))
    except Exception as error:
        syntax_errors.append({"path": str(path), "error": str(error)})
configs = list((ROOT / "config").rglob("*.json"))
for path in configs:
    json.loads(path.read_text(encoding="utf-8-sig"))
assert not syntax_errors, syntax_errors
selection = json.loads((ROOT / "config/editor_selection.json").read_text(encoding="utf-8"))
defaults = json.loads((ROOT / "config/generation_prompt.json").read_text(encoding="utf-8"))
assert selection["edit"]["qwen_version"] == "nsfw"
assert defaults["editor_ui"]["default_engine"] == "auto"
assert defaults["editor_ui"]["automatic_appearance_engine"] == "longcat"
assert defaults["route_editor"]["default_engine"] == "longcat"
for name in ("run.py", "roop/core.py", "AGENTS.md", "spec/00-PRINCIPIOS.md", "README.md", "MEMORY.md"):
    assert "v5.1569" in (ROOT / name).read_text(encoding="utf-8-sig"), name

docs = ["README.md", "MEMORY.md", "spec/00-PRINCIPIOS.md", "spec/01-ARQUITECTURA.md",
        "spec/02-REQUISITOS.md", "spec/03-PENDIENTES.md", "docs/IMGEDITOR_README.md",
        "docs/PENDIENTES_2026-11-13.md", "docs/INVESTIGACION_MODELO_EDITOR_2026-12-14.md",
        "docs/REVISION_GLOBAL_Y_MOTOR_2026-12-14.md", "docs/REPARACION_CLIENTE_QWEN_2026-12-14.md"]
broken = []
for name in docs:
    path = ROOT / name
    for link in re.findall(r"\]\(([^)]+)\)", path.read_text(encoding="utf-8")):
        if "://" in link or link.startswith("#"):
            continue
        target = link.split("#", 1)[0].strip("<>")
        if target and not (path.parent / target).exists():
            broken.append([name, link])
assert not broken, broken
queue = requests.get("http://127.0.0.1:8188/queue", timeout=10).json()
diff = subprocess.run(["git", "diff", "--check"], cwd=ROOT, capture_output=True, text=True)
(OUT / "git_diff_check.txt").write_text(diff.stdout + diff.stderr, encoding="utf-8")

source = np.asarray(Image.open(OUT / "integrated_final/source.png").convert("RGB"))
output = np.asarray(Image.open(OUT / "integrated_final/latest.png").convert("RGB"))
assert output.shape == source.shape
seed = np.asarray(Image.open(ROOT / "diagnostics/out/editor_zone_fix_20261214/mask_controls/latest_refined.png").convert("L")) > 127
allowed = cv2.dilate(seed.astype("uint8"), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (41, 41))) > 0
delta = np.abs(source.astype("int16") - output.astype("int16")).max(axis=2)
pixel_change = {threshold: {"outside_foot": int(((delta > threshold) & ~allowed).sum()),
                           "upper_700_rows": int((delta[:700] > threshold).sum())} for threshold in (8, 16)}
result = dict(review_snapshot_matches=True, inference_snapshot_matches=True,
              real_cancel_snapshot_matches=True, cpu_probes=len(cpu),
              python_files=len(python_paths), syntax_errors=syntax_errors, config_json_files=len(configs),
              markdown_documents=len(docs), broken_links=broken, defaults_unchanged=True,
              ui_title=ui["title"], queue=queue, diff_check_exit=diff.returncode,
              trailing_whitespace_warnings=diff.stdout.count("trailing whitespace"),
              executable_sha256=sha(ROOT / "dist/AutoAuto.exe"),
              exterior_pixel_changes_not_quality_pass=pixel_change)
(OUT / "final_checks.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
print(json.dumps(result, ensure_ascii=False), flush=True)
