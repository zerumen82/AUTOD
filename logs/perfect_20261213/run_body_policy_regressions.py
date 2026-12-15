import json,subprocess,sys,time
from pathlib import Path
root=Path.cwd();out=root/"logs/perfect_20261213/body_policy_regressions";out.mkdir(exist_ok=True); logs=out/"contracts";logs.mkdir(exist_ok=True)
probes=[r["probe"] for r in json.loads((root/"logs/fix_all_20261213/regressions_final.json").read_text(encoding="utf-8-sig"))]+["probe_editor_contour_contracts_20261213.py","probe_editor_body_frame_policy_20261213.py"]
report=[]
for probe in probes:
 started=time.monotonic()
 with (logs/(probe+".txt")).open("w",encoding="utf-8") as stream:
  status=subprocess.run([sys.executable,"-X","utf8","-B","-u","-m","diagnostics.run_editor_contract_cpu",str(Path("diagnostics")/probe)],stdout=stream,stderr=subprocess.STDOUT).returncode
 row=dict(probe=probe,exit_code=status,seconds=round(time.monotonic()-started,2));report.append(row)
 (out/"regressions.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
 print(json.dumps(row),flush=True)
sys.exit(any(row["exit_code"] for row in report))

