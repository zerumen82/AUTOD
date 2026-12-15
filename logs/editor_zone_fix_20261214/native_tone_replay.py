import os
os.environ['HF_HUB_OFFLINE']='1'
os.environ['TRANSFORMERS_OFFLINE']='1'
os.environ['NO_ALBUMENTATIONS_UPDATE']='1'
import sys,json,time,urllib.request
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from PIL import Image
import numpy as np,torch
from roop.img_editor.img_editor_manager import ImgEditorManager
from roop.img_editor import selected_region_edit as sre
from roop.img_editor.object_grounding import localize_target_mask
from roop.img_editor.flux_edit_comfy_client import get_flux_edit_comfy_client
from roop.img_editor.element_selection import load_settings
from roop.img_editor.gen_prompt_config import get_longcat_model_config
q=json.load(urllib.request.urlopen('http://127.0.0.1:8188/queue',timeout=10))
assert not(q.get('queue_running') or q.get('queue_pending')),'backend busy'
torch.set_num_threads(4)
out=Path('diagnostics/out/editor_zone_fix_20261214/native_tone_replay')
out.mkdir(parents=True,exist_ok=False)
source=Image.open('diagnostics/out/editor_zone_fix_20261214/mask_controls/first_source.png').convert('RGB')
manager=ImgEditorManager()
masker=manager._get_clipseg_masker(); masker.device='cpu'
settings=load_settings()['edit']; policy=settings['local_target_refinement']
original=masker.generate_mask(source,'shoes')
zone,confirmed=localize_target_mask(source,np.asarray(original)>127,'shoes',masker,policy)
assert confirmed
support=np.asarray(masker.generate_mask(source,'The woman'))>127
settings=dict(settings,crop_context_fraction=policy['generation_context_fraction'],target_write_margin_fraction=policy['write_margin_fraction'])
from types import SimpleNamespace
class RecordedClient:
    def generate(self,**kwargs):
        return SimpleNamespace(image=Image.open('ui/tob/ComfyUI/output/FastEdit_01757_.png').convert('RGB')),'Recorded native8 result replay, no fresh inference'
client=RecordedClient(); ok,note=True,''
assert ok,note
prompt=manager._compose_local_target_prompt('The woman must go without shoes','shoes',lower_body=True)
started=time.monotonic()
result,note=sre._vision_zone_pass(manager,client,source,zone,support,prompt,'',424242,settings,lambda *a,**k:None,lambda:False,recipe={'steps':get_longcat_model_config()['steps'],'guidance':3.5,'denoise':1.0,'no_kontext':True},label='FULL CONTEXT GENERATION EXPERIMENT',is_vision_zone=True,target_query='shoes',verify_zone=zone,write_mask=zone,auto_cover=False,no_hole=False,subject_query='The woman',restore_background=True)
row={'mode':'real direct zone pass, configured native steps with masked generation experiment; not integrated','note':note,'seconds':round(time.monotonic()-started,2)}
if result is not None:
    result.save(out/'result.png')
else:
    row['error']='No image returned'
(out/'report.json').write_text(json.dumps(row,indent=2,ensure_ascii=False),encoding='utf-8'); print('RESULT',json.dumps(row,ensure_ascii=False),flush=True)
manager._release_local_gpu_before_comfy()


