"""Resume only CPU checks interrupted by the reboot; preserve prior logs."""
import json, subprocess, sys, time
from pathlib import Path
root=Path.cwd(); out=root/'logs/perfect_20261213'
previous=json.loads((out/'regressions.json').read_text(encoding='utf-8'))
probes=[r['probe'] for r in json.loads((root/'logs/fix_all_20261213/regressions_final.json').read_text(encoding='utf-8-sig'))]+['probe_editor_contour_contracts_20261213.py']
done={r['probe'] for r in previous if r['exit_code']==0}; resumed=[]
for probe in probes:
 if probe in done: continue
 started=time.monotonic()
 with (out/'contracts'/(probe+'.resumed.txt')).open('w',encoding='utf-8') as stream:
  status=subprocess.run([sys.executable,'-X','utf8','-B','-u','-m','diagnostics.run_editor_contract_cpu',str(Path('diagnostics')/probe)],stdout=stream,stderr=subprocess.STDOUT).returncode
 row=dict(probe=probe,exit_code=status,seconds=round(time.monotonic()-started,2));resumed.append(row)
 (out/'regressions_resumed.json').write_text(json.dumps(resumed,indent=2),encoding='utf-8');print(json.dumps(row),flush=True)
by_name={r['probe']:r for r in previous+resumed};combined=[by_name[p] for p in probes]
(out/'regressions_complete.json').write_text(json.dumps(combined,indent=2),encoding='utf-8')
sys.exit(any(r['exit_code'] for r in combined))
