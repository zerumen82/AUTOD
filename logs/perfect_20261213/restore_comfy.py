"""Restore the previous idle ComfyUI service after reboot, without updates."""
import json,os,socket,subprocess
from pathlib import Path
root=Path.cwd();out=root/'logs/perfect_20261213'
with socket.socket() as sock:
 if sock.connect_ex(('127.0.0.1',8188))==0: raise SystemExit('Service already listening; not starting another')
prior=json.loads((root/'logs/fix_all_20261213/comfy_reserve2_process.json').read_text(encoding='utf-8'))
command=prior['command']
env=os.environ.copy()
env.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',NO_ALBUMENTATIONS_UPDATE='1',HF_HUB_DISABLE_TELEMETRY='1',DO_NOT_TRACK='1',PYTORCH_CUDA_ALLOC_CONF='backend:cudaMallocAsync',CUDA_MODULE_LOADING='LAZY',COMFYUI_AUTO_CACHE='false')
log=out/'comfy_after_reboot.txt'
with log.open('w',encoding='utf-8') as stream:
 child=subprocess.Popen(command,cwd=root/'ui/tob/ComfyUI',env=env,stdout=stream,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
(out/'comfy_after_reboot_process.json').write_text(json.dumps(dict(pid=child.pid,command=command,log=str(log)),indent=2),encoding='utf-8')
print('STARTED',child.pid,flush=True)
