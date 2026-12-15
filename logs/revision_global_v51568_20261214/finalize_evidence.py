"""Congela metadatos de revisión y presenta salidas originales sin alterarlas."""
import hashlib
import json
from pathlib import Path
import re
from PIL import Image, ImageDraw
import requests

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).parent
SAMPLES = OUT / "qwen21_additional_real"
FILES = [
    "run.py", "roop/core.py", "ui/tabs/comfy_launcher.py",
    "roop/img_editor/img_editor_manager.py", "roop/img_editor/selected_region_edit.py",
    "roop/img_editor/qwen_edit_comfy_client.py", "roop/img_editor/object_grounding.py",
    "config/editor_selection.json", "config/editor_verification.json",
    "config/model_configs.json", "config/generation_prompt.json",
]
snapshot = {name: {"sha256": hashlib.sha256((ROOT / name).read_bytes()).hexdigest(),
                   "bytes": (ROOT / name).stat().st_size}
            for name in FILES}
previous_path = OUT / "code_config_snapshot.json"
unchanged = snapshot == json.loads(previous_path.read_text(encoding="utf-8")) if previous_path.exists() else None
assert unchanged is not False, "El código/config cambió durante la revisión: contrastar antes de cerrar"
(OUT / "code_config_snapshot.json").write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
state = {"code_config_unchanged_since_snapshot": unchanged,
         "comfy_queue": requests.get("http://127.0.0.1:8188/queue", timeout=10).json(),
         "active_ui_record": json.loads((ROOT / "logs/active_server.json").read_text(encoding="utf-8"))}
(OUT / "final_state.json").write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")

sheet = Image.new("RGB", (1024, 1084), "white")
draw = ImageDraw.Draw(sheet)
for index, (name, label) in enumerate([
    ("source", "Original"), ("features", "Qwen2.1: pelo negro / 198.08 s"),
    ("material", "Qwen2.1: traje azul terciopelo / 53.05 s"),
    ("remove", "Qwen2.1: quitar casco / 52.39 s"),
]):
    left = (index % 2) * 512
    top = (index // 2) * 542
    draw.text((left + 8, top + 8), label, fill="black")
    with Image.open(SAMPLES / f"{name}.png") as im:
        sheet.paste(im.convert("RGB"), (left, top + 30))
sheet.save(OUT / "qwen21_additional_comparison.png")

docs = [
    "README.md", "spec/00-PRINCIPIOS.md", "spec/01-ARQUITECTURA.md",
    "spec/03-PENDIENTES.md", "docs/IMGEDITOR_README.md",
    "docs/PENDIENTES_2026-11-13.md", "docs/CORRECCION_ZONA_EDITOR_2026-12-14.md",
    "docs/INVESTIGACION_MODELO_EDITOR_2026-12-14.md",
    "docs/REVISION_GLOBAL_Y_MOTOR_2026-12-14.md",
]
broken = []
checked = 0
for name in docs:
    path = ROOT / name
    for link in re.findall(r"\]\(([^)]+)\)", path.read_text(encoding="utf-8")):
        if "://" in link or link.startswith("#"):
            continue
        target = link.split("#", 1)[0].strip("<>")
        if not target:
            continue
        checked += 1
        if not (path.parent / target).exists():
            broken.append({"document": name, "link": link})
result = {"documents": len(docs), "local_links_checked": checked, "broken": broken}
(OUT / "markdown_links.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps(result), flush=True)
assert not broken
