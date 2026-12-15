"""Static final-state evidence, independent of GPU renders."""
import ast,json,hashlib,time
from pathlib import Path
root=Path.cwd();paths=[root/name for name in ['run.py','launcher.py','settings.py']]
for folder in ['roop','ui']:
 paths.extend(p for p in (root/folder).rglob('*.py') if not p.is_relative_to(root/'ui/tob') and '__pycache__' not in p.parts)
errors=[]
for p in paths:
 try:ast.parse(p.read_text(encoding='utf-8-sig'),filename=str(p))
 except (SyntaxError,UnicodeError) as error:errors.append(dict(path=str(p.relative_to(root)),error=str(error)))
configs=list((root/'config').glob('*.json'))
for p in configs:
 try:json.loads(p.read_text(encoding='utf-8-sig'))
 except (ValueError,UnicodeError) as error:errors.append(dict(path=str(p.relative_to(root)),error=str(error)))
files=['roop/img_editor/img_editor_manager.py','roop/img_editor/measured_contour.py','config/editor_selection.json','diagnostics/probe_editor_body_frame_policy_20261213.py','diagnostics/probe_editor_contour_contracts_20261213.py','run.py','roop/core.py','AGENTS.md','spec/00-PRINCIPIOS.md','dist/AutoAuto.exe']
report=dict(timestamp=time.strftime('%Y-%m-%d %H:%M:%S'),python=len(paths),json=len(configs),errors=errors,files=[dict(path=name,sha256=hashlib.sha256((root/name).read_bytes()).hexdigest(),bytes=(root/name).stat().st_size) for name in files])
(root/'logs/perfect_20261213/verification_v51556.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
print(json.dumps(dict(python=len(paths),json=len(configs),errors=errors)))
