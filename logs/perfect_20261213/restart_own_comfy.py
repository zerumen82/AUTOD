"""Restart only this session's idle diagnostic server outside the sandbox."""
import json,sys,urllib.request
from pathlib import Path
import psutil
root=Path.cwd(); record=root/'logs/perfect_20261213/comfy_after_reboot_process.json'
with urllib.request.urlopen('http://127.0.0.1:8188/queue',timeout=5) as response: queue=json.load(response)
if queue['queue_running'] or queue['queue_pending']: raise SystemExit('REFUSED: render queue is not empty')
prior=json.loads(record.read_text(encoding='utf-8')); parent=psutil.Process(prior['pid'])
if parent.cmdline()!=prior['command']:raise SystemExit('REFUSED: process does not match the saved command')
children=parent.children(recursive=True)
for proc in children[::-1]+[parent]:
 try:proc.terminate()
 except psutil.NoSuchProcess:pass
_,alive=psutil.wait_procs(children+[parent],timeout=5)
if alive:raise SystemExit('Process did not stop; no forced kill')
exec(compile((root/'logs/perfect_20261213/restore_comfy.py').read_text(encoding='utf-8-sig'),'restore_comfy.py','exec'))
