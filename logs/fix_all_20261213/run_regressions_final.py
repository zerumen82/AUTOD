"""Run the affected editor contracts without installing or downloading anything."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ["OMP_NUM_THREADS"] = "4"
os.environ["CUDA_VISIBLE_DEVICES"] = "-1"
os.environ["PYTHONPATH"] = str(Path.cwd())
checks = (
    "probe_faceswap_preview_callbacks_20261213.py",
    "probe_editor_measured_repairs_20261213.py",
    "probe_editor_recolor_texture_offset_20261126.py",
    "probe_editor_object_grounding_20261213.py",
    "probe_editor_versatility_integrity_20261105.py",
    "probe_editor_category_selector_20261113.py",
    "probe_editor_category_camera_20261113.py",
    "probe_editor_only_finish_20261113.py",
    "probe_editor_barefoot_state_20261113.py",
    "probe_editor_component_split_20261212.py",
    "probe_editor_uncover_cover_20261212.py",
    "probe_editor_target_zone_global_20261210.py",
    "probe_editor_remove_skip_focal_20261211.py",
    "probe_editor_direct_removal_gate_20261211.py",
    "probe_measured_verification_20261115.py",
    "probe_editor_compound_fast_dispatch.py",
    "probe_editor_viewpoint_dispatch.py",
)
report=[]
for name in checks:
    started=time.monotonic()
    with Path("logs/fix_all_20261213/contracts_final", name+".txt").open("w",encoding="utf-8") as stream:
        result=subprocess.run([sys.executable,"-u","diagnostics/run_editor_contract_cpu.py",str(Path("diagnostics",name))],stdout=stream,stderr=subprocess.STDOUT)
    row={"probe":name,"exit_code":result.returncode,"seconds":round(time.monotonic()-started,2)}
    report.append(row)
    Path("logs/fix_all_20261213/regressions_final.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(row,flush=True)
sys.exit(1 if any(row["exit_code"] for row in report) else 0)
