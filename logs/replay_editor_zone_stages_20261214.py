import os
os.environ['HF_HUB_OFFLINE']='1'
os.environ['TRANSFORMERS_OFFLINE']='1'
os.environ['NO_ALBUMENTATIONS_UPDATE']='1'
import sys,json,time
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image,ImageDraw
import torch,numpy as np,cv2
from roop.img_editor.img_editor_manager import ImgEditorManager
from roop.img_editor import selected_region_edit as sre
from roop.img_editor import element_selection as selection
root=Path('diagnostics/out/editor_zone_real_20261214')
out=root/'stages_replay'
out.mkdir(parents=True,exist_ok=False)
torch.set_num_threads(4)
source=Image.open(root/'v51564/source.png').convert('RGB')
zone=np.asarray(Image.open(root/'local_mask/local.png'))>127
support=np.asarray(Image.open(root/'local_mask_context/support.png'))>127
raw=Image.open('ui/tob/ComfyUI/output/FastEdit_01736_.png').convert('RGB')
workflow=json.loads(Image.open('ui/tob/ComfyUI/output/FastEdit_01736_.png').info['prompt'])
settings=selection.load_settings()['edit']
settings['crop_context_fraction']=1.0
manager=ImgEditorManager()
manager._get_clipseg_masker().device='cpu'
stages={}
original_harmon=sre._harmonize_patch
original_clone=cv2.seamlessClone
class RecordedResult:
    def generate(self,**kwargs):
        assert kwargs['seed']==workflow['8']['inputs']['seed']
        stages['conditioning']=kwargs['image'].copy()
        return SimpleNamespace(image=raw.copy()),'Recorded real engine image replay (no new inference)'
def harmon(patch_image,image,box,write_crop,skin,*a,**kw):
    stages['box']=list(box)
    stages['raw']=patch_image.copy()
    stages['write']=Image.fromarray(write_crop.astype('uint8')*255)
    result=original_harmon(patch_image,image,box,write_crop,skin,*a,**kw)
    stages['harmonized']=result.copy()
    return result
def clone(src,dst,mask,center,flags):
    stages['before_poisson']=Image.fromarray(cv2.cvtColor(src,cv2.COLOR_BGR2RGB))
    result=original_clone(src,dst,mask,center,flags)
    stages['after_poisson']=Image.fromarray(cv2.cvtColor(result,cv2.COLOR_BGR2RGB))
    return result
with patch.object(sre,'_harmonize_patch',side_effect=harmon),patch.object(cv2,'seamlessClone',side_effect=clone):
    result,note=sre._vision_zone_pass(manager,RecordedResult(),source,zone,support,workflow['6']['inputs']['prompt'],'',424242,settings,lambda *a,**kw:None,lambda:False,recipe={'steps':24,'guidance':3.5,'denoise':1.0,'no_kontext':True},label='RECORDED REAL RESULT REPLAY',is_vision_zone=True,target_query='shoes',verify_zone=zone,write_mask=zone,auto_cover=False)
result.save(out/'result.png')
for name,im in stages.items():
    if isinstance(im,Image.Image):
        im.save(out/(name+'.png'))
box=tuple(stages['box'])
canvas=Image.new('RGB',(1400,350),'white')
draw=ImageDraw.Draw(canvas)
entries=[('Source',source.crop(box)),('Engine raw',stages['raw']),('Harmonized',stages['harmonized']),('Before Poisson',stages['before_poisson'].crop(box)),('After Poisson',result.crop(box))]
for i,(label,im) in enumerate(entries):
    im=im.copy(); im.thumbnail((280,310)); canvas.paste(im,(i*280,30)); draw.text((i*280+4,10),label,fill='black')
canvas.save(out/'comparison.png')
previous=Image.open(root/'local_mask_context/result.png').convert('RGB')
report={'mode':'replay of recorded real engine output, not fresh inference','box':list(box),'exact_match_to_previous':bool(np.array_equal(np.asarray(previous),np.asarray(result))),'note':note}
(out/'report.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
print('RESULT',json.dumps(report,ensure_ascii=False),flush=True)
manager._release_local_gpu_before_comfy()
