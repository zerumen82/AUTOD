"""Final collector for v5.1570 closure; read-only over evidence + code hashes."""
import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path.cwd()
BASE = ROOT / "logs/qwen_regions_v51570_20261214"


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def arr(path):
    return np.array(Image.open(path).convert("RGB")).astype(int)


snapshot = json.loads((ROOT / "logs/reviewer_qwen_regions_20261214.json").read_text(encoding="utf-8"))
hash_match = {name: sha(ROOT / name) == want for name, want in snapshot.items()}

regressions = json.loads((BASE / "regressions_final/cpu_report.json").read_text(encoding="utf-8"))
ui = json.loads((BASE / "ui_http_final.json").read_text(encoding="utf-8"))
cancel = json.loads((BASE / "cancel_real/report.json").read_text(encoding="utf-8"))
own = cancel["prompt_id"]
queue_clean = not any(
    item[1] == own
    for key in ("queue_running", "queue_pending")
    for item in cancel["queue_after"].get(key, []))


def exterior(src, out, mask):
    diff = np.abs(arr(src) - arr(out)).max(axis=2) > 0
    inside = np.array(Image.open(mask).convert("L")) > 0
    return dict(changed_total=int(diff.sum()), changed_inside=int((diff & inside).sum()),
                changed_outside=int((diff & ~inside).sum()))


report = dict(
    snapshot_all_match=all(hash_match.values()), snapshot=hash_match,
    regressions_total=len(regressions),
    regressions_pass=sum(r["exit_code"] == 0 for r in regressions),
    ui_title=ui["title"], ui_named_endpoints=ui["named_endpoints"],
    ui_advanced_controls=ui["editor_advanced_controls"],
    cancel_prompt_id=own, cancel_seconds=cancel["seconds"], cancel_note=cancel["note"],
    cancel_models_registered=len(cancel["models"]), cancel_queue_clean=queue_clean,
    cancel_delivered_new_image=cancel["delivered_new_image"],
    exterior_painted=exterior(BASE / "explicit_final_resumed/source.png",
                               BASE / "explicit_final_resumed/painted.png",
                               BASE / "explicit_final_resumed/painted_mask.png"),
    exterior_detected=exterior(BASE / "explicit_final_resumed/source.png",
                                BASE / "explicit_final_resumed/detected.png",
                                BASE / "explicit_final_resumed/detected_mask.png"),
    exterior_described=exterior(BASE / "described_final/source.png",
                                 BASE / "described_final/latest.png",
                                 BASE / "described_final/latest_mask.png"),
)
ok = (report["snapshot_all_match"] and report["regressions_pass"] == report["regressions_total"]
      and report["cancel_queue_clean"] and report["cancel_models_registered"] == 0
      and not report["cancel_delivered_new_image"]
      and all(v["changed_outside"] == 0 for k, v in report.items() if k.startswith("exterior")))
report["all_ok"] = ok
(BASE / "final_checks.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
print(json.dumps(report, indent=2, ensure_ascii=False))
raise SystemExit(0 if ok else 1)
