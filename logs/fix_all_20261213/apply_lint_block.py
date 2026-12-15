import json,pathlib,re,subprocess
root=pathlib.Path(__file__).resolve().parents[2]
def edit(name,fn):
    p=root/name; old=p.read_text(encoding='utf-8-sig'); new=fn(old)
    if old!=new: p.write_text(new,encoding='utf-8',newline='\n')
edit('roop/animate/mmaudio_client.py',lambda s:s.replace('_CANCELLED = "__cancelled__"\n\n','').replace('from roop.utils import get_ffmpeg_path, get_vram_gb\n','from roop.utils import get_ffmpeg_path, get_vram_gb\n\n_CANCELLED = "__cancelled__"\n'))
def globals_imports(s):
    for line in ['from settings import Settings\n','import json as _json\n','import os as _os\n','import time as time\n','import uuid as _uuid\n']:
        s=s.replace(line,'')
    return s.replace('import sys\n','import sys\nimport json as _json\nimport os as _os\nimport time as time\nimport uuid as _uuid\nfrom settings import Settings\n')
edit('roop/globals.py',globals_imports)
for name in ['settings.py','ui/globals.py','roop/globals.py','roop/utils.py','roop/comfy_workflows.py']:
    edit(name,lambda s:re.sub(r'(?m)^(\s*)except:\s*$',r'\1except Exception:',s))
cmd=[str(root/'venv/Scripts/ruff.exe'),'check','--no-cache','--output-format','json','run.py','launcher.py','settings.py','roop','ui','--exclude','ui/tob']
findings=json.loads(subprocess.run(cmd,cwd=root,capture_output=True,text=True,encoding='utf-8').stdout)
for file in sorted({i['filename'] for i in findings if i['code']=='F841'}):
    p=pathlib.Path(file); lines=p.read_text(encoding='utf-8-sig').splitlines(keepends=True)
    for i in sorted([i for i in findings if i['filename']==file and i['code']=='F841'],key=lambda x:x['location']['row'],reverse=True):
        n=i['location']['row']-1; line=lines[n]
        if 'result = sp.run(' in line: lines[n]=line.replace('result = ','',1)
        else: lines[n]=''
    p.write_text(''.join(lines),encoding='utf-8',newline='\n')
edit('roop/processors/Mask_Clip2Seg.py',lambda s:re.sub(r'\bl\b','left',s))
edit('ui/tabs/faceswap/events.py',lambda s:s.replace('from roop.capturer import get_video_frame\n','from roop.capturer import get_image_frame, get_video_frame\n'))
result=subprocess.run([str(root/'venv/Scripts/ruff.exe'),'check','--fix','--no-cache','run.py','launcher.py','settings.py','roop','ui','--exclude','ui/tob'],cwd=root,capture_output=True,text=True,encoding='utf-8')
print(result.stdout,result.stderr,'EXIT',result.returncode)
(root/'logs/fix_all_20261213/lint_after_block1.txt').write_text(result.stdout+result.stderr,encoding='utf-8')
raise SystemExit(result.returncode)
