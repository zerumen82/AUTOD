import os
os.environ['HF_HUB_OFFLINE']='1'
os.environ['TRANSFORMERS_OFFLINE']='1'
os.environ['NO_ALBUMENTATIONS_UPDATE']='1'
import json, sys, time, hashlib, urllib.request
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from PIL import Image
import numpy as np
import torch
from roop.img_editor.img_editor_manager import ImgEditorManager
with urllib.request.urlopen('http://127.0.0.1:8188/queue',timeout=5) as response:
    queue=json.load(response)
if queue.get('queue_running') or queue.get('queue_pending'):
    raise RuntimeError('ComfyUI busy; no diagnostic submitted')
source_path=Path('.autodeep_temp/9ba33fbacc594c1a6ba27ce181acee83401a7f9fa7ccf93f87fc021b4adecbab/_7Cq9_Pr07_whoU.jpg')
out=Path('diagnostics/out/editor_zone_real_20261214/v51564')
out.mkdir(parents=True,exist_ok=False)
source=Image.open(source_path).convert('RGB')
source.save(out/'source.png')
report={'source':str(source_path),'source_sha256':hashlib.sha256(source_path.read_bytes()).hexdigest(),'prompt':'la mujer debe ir sin zapatos','seed':424242,'scope':'clothing','visual_acceptance':'pending'}
torch.set_num_threads(4)
manager=ImgEditorManager()
started=time.monotonic()
try:
    result,note,mask=manager.generate_intelligent(source,report['prompt'],engine='auto',scope_hint=report['scope'],seed=report['seed'],use_semantic=False,use_rewriter=False,enhance_faces=False,auto_upscale=False,quality_mode=False)
    report['note']=note
    report['compliance']=getattr(manager,'_last_instruction_compliance',None)
    if result is None:
        raise RuntimeError('No image: '+str(note))
    result.save(out/'result.png')
    report['size']=list(result.size)
    if result.size==source.size:
        changed=np.any(np.asarray(result)!=np.asarray(source),axis=2)
        yy,xx=np.nonzero(changed)
        report['changed_pixels']=int(changed.sum())
        report['changed_bbox']=[int(xx.min()),int(yy.min()),int(xx.max()+1),int(yy.max()+1)] if xx.size else None
    if mask is not None:
        mask.save(out/'mask.png')
except Exception as error:
    report['error']=type(error).__name__+': '+str(error)
    raise
finally:
    report['seconds']=round(time.monotonic()-started,2)
    (out/'report.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
    print('RESULT',json.dumps(report,ensure_ascii=False),flush=True)
    manager._release_local_gpu_before_comfy()
