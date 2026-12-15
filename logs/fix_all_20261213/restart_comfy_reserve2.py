from pathlib import Path
import json,os,psutil,socket,subprocess,sys,time,urllib.request
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from ui.tabs.comfy_launcher import COMFYUI_PYTHON,COMFYUI_DIR,COMFYUI_TEMP_ROOT,configured_vram_reservation
root=Path.cwd()
with urllib.request.urlopen("http://127.0.0.1:8188/queue",timeout=5) as response:
    queue=json.load(response)
if queue.get("queue_running") or queue.get("queue_pending"):
    raise SystemExit("REFUSED: shared server is not idle")
with socket.socket() as sock:
    sock.settimeout(.3)
    if sock.connect_ex(("127.0.0.1",7861))==0:
        raise SystemExit("REFUSED: active desktop UI requires coordination")
main=Path(COMFYUI_DIR)/"main.py"
processes=[]
for process in psutil.process_iter(["pid","name","cmdline"]):
    try:
        args=process.info["cmdline"] or []
        if process.info["name"].lower().startswith("python") and str(main) in args and "--port" in args and args[args.index("--port")+1]=="8188":
            processes.append(process)
    except (psutil.AccessDenied,psutil.NoSuchProcess):pass
if not processes:raise SystemExit("No identified ComfyUI process to restart")
environment=processes[-1].environ()
original_args=processes[-1].cmdline()[1:]
if "--reserve-vram" in original_args:
    index=original_args.index("--reserve-vram")
    del original_args[index:index+2]
from roop.utils import get_vram_gb
command=[COMFYUI_PYTHON,*original_args,*configured_vram_reservation(get_vram_gb())]
for process in reversed(processes):
    try:process.terminate()
    except psutil.NoSuchProcess:pass
gone,alive=psutil.wait_procs(processes,timeout=5)
for process in alive:process.kill()
environment["HF_HUB_OFFLINE"]="1"
environment["TRANSFORMERS_OFFLINE"]="1"
environment["NO_ALBUMENTATIONS_UPDATE"]="1"
log=root/"logs/fix_all_20261213/comfy_reserve2_start.txt"
with log.open("w",encoding="utf-8") as stream:
    child=subprocess.Popen(command,cwd=COMFYUI_DIR,env=environment,
        stdout=stream,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
(root/"logs/fix_all_20261213/comfy_reserve2_process.json").write_text(json.dumps({"pid":child.pid,"command":command,"log":str(log)},indent=2),encoding="utf-8")
print("STARTED_CONFIGURED_COMFY",child.pid,command,flush=True)
