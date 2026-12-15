import os
os.environ['HF_HUB_OFFLINE']='1'
os.environ['TRANSFORMERS_OFFLINE']='1'
os.environ['NO_ALBUMENTATIONS_UPDATE']='1'
import sys,json,time,urllib.request
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from PIL import Image
import torch,numpy as np
from roop.img_editor.img_editor_manager import ImgEditorManager
from roop.img_editor.flux_edit_comfy_client import get_flux_edit_comfy_client
from roop.img_editor import selected_region_edit as sre
from roop.img_editor import element_selection as selection
with urllib.request.urlopen('http://127.0.0.1:8188/queue',timeout=5) as response:
    queue=json.load(response)
if queue.get('queue_running') or queue.get('queue_pending'):
    raise RuntimeError('ComfyUI busy; no diagnostic submitted')
torch.set_num_threads(4)
root=Path('diagnostics/out/editor_zone_real_20261214')
out=root/'production_mask_context'
out.mkdir(parents=True,exist_ok=False)
source=Image.open(root/'v51564/source.png').convert('RGB')
zone=np.asarray(Image.open(root/'local_mask/full.png'))>127
manager=ImgEditorManager()
masker=manager._get_clipseg_masker()
masker.device='cpu'
support=np.asarray(masker.generate_mask(source,'The woman'))>127
state,_,_=sre._measured_state_zone(manager,source,support,'la mujer debe ir sin zapatos','The woman must go without shoes')
if state is not None:
    zone=zone|state
support=support|zone
Image.fromarray(zone.astype('uint8')*255).save(out/'zone.png')
Image.fromarray(support.astype('uint8')*255).save(out/'support.png')
workflow=json.loads(Image.open('ui/tob/ComfyUI/output/FastEdit_01732_.png').info['prompt'])
prompt=workflow['6']['inputs']['prompt']
recipe={'steps':workflow['8']['inputs']['steps'],'guidance':3.5,'denoise':1.0,'no_kontext':True}
report={'mode':'diagnostic direct real zone pass; manually selected measured local mask; not integrated production','source':'v51564/source.png','zone':'local_mask/full.png','prompt':prompt,'seed':424242,'recipe':recipe,'visual_acceptance':'pending','auto_cover':True}
client=get_flux_edit_comfy_client()
ok,note=client.load(flux_version=workflow['2']['inputs']['unet_name'],allow_vision_engine=True)
if not ok:
    raise RuntimeError(note)
settings=selection.load_settings()['edit']
settings['crop_context_fraction']=settings['removal_grounding']['context_fractions'][0]
report['crop_context_fraction']=settings['crop_context_fraction']
started=time.monotonic()
try:
    result,note=sre._vision_zone_pass(manager,client,source,zone,support,prompt,'',424242,settings,lambda *a,**k:None,lambda:False,recipe=recipe,label='LOCAL MASK ORIGINAL INPUT EXPERIMENT',is_vision_zone=True,target_query='shoes',verify_zone=zone,write_mask=zone,auto_cover=True)
    report['note']=note
    if result is None:
        raise RuntimeError('No image: '+str(note))
    result.save(out/'result.png')
except Exception as error:
    report['error']=type(error).__name__+': '+str(error)
    raise
finally:
    report['seconds']=round(time.monotonic()-started,2)
    (out/'report.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
    print('RESULT',json.dumps(report,ensure_ascii=False),flush=True)
    manager._release_local_gpu_before_comfy()




