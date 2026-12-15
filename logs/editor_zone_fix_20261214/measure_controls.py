import os
os.environ['HF_HUB_OFFLINE']='1'
os.environ['TRANSFORMERS_OFFLINE']='1'
os.environ['NO_ALBUMENTATIONS_UPDATE']='1'
import sys,json
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from PIL import Image,ImageDraw
import torch,numpy as np
from roop.img_editor.clipseg_masker import get_clipseg_masker
from roop.img_editor.object_grounding import localize_target_mask
from roop.img_editor.element_selection import load_settings
root=Path('diagnostics/out/editor_zone_fix_20261214/mask_controls')
root.mkdir(parents=True,exist_ok=False)
torch.set_num_threads(4)
masker=get_clipseg_masker()
masker.device='cpu'
settings=load_settings()['edit']['local_target_refinement']
cases=[('latest','diagnostics/out/editor_zone_real_20261214/v51564/source.png','shoes'),('first','.autodeep_temp/da85813d66a01254e94ada700cfa0f4762ef16d750fd69078a664acdf96206ca/.trashed-1770561061-grok_image_xrgwdtt.jpg','shoes'),('dog','img_editor/edit_1797112390.png','dog'),('helmet','diagnostics/out/editor_camera_neutral_20261110/before.png','black helmet')]
report=[]
for name,path,query in cases:
    source=Image.open(path).convert('RGB')
    source.save(root/(name+'_source.png'))
    original=masker.generate_mask(source,query)
    if original is None:
        raise RuntimeError('No initial mask for '+name)
    original=np.asarray(original)>127
    refined,confirmed=localize_target_mask(source,original,query,masker,settings)
    Image.fromarray(original.astype('uint8')*255).save(root/(name+'_original.png'))
    Image.fromarray(refined.astype('uint8')*255).save(root/(name+'_refined.png'))
    report.append({'case':name,'query':query,'original_pixels':int(original.sum()),'refined_pixels':int(refined.sum()),'confirmed':bool(confirmed),'retained':float((refined&original).sum()/original.sum())})
(root/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
print('RESULT',json.dumps(report),flush=True)
assert next(r for r in report if r['case']=='latest')['confirmed']
assert not next(r for r in report if r['case']=='helmet')['confirmed']
