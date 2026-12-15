import os
os.environ['NO_ALBUMENTATIONS_UPDATE']='1'
os.environ['HF_HUB_OFFLINE']='1'
import sys,json,heapq
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from PIL import Image
import torch,numpy as np
from roop.img_editor.clipseg_masker import get_clipseg_masker
from roop.img_editor.element_selection import load_settings
from roop.img_editor.selected_region_edit import _zone_crop_box,_dilate
root=Path('diagnostics/out/editor_zone_fix_20261214')
source=Image.open(root/'integrated_native_final/latest_source.png')
zone=np.asarray(Image.open(root/'mask_controls/latest_refined.png'))>127
y,x=np.nonzero(zone)
box=_zone_crop_box(x.min(),y.min(),x.max()+1,y.max()+1,source.width,source.height,1.0)
# Latest native render is the most recent saved workflow, fixed below in report.
d=Path('ui/tob/ComfyUI/output')
files=heapq.nlargest(1,(p for p in d.iterdir() if p.name.startswith('FastEdit_') and p.suffix=='.png'),key=lambda p:p.stat().st_mtime)
raw=Image.open(files[0]).convert('RGB').resize((box[2]-box[0],box[3]-box[1]),Image.Resampling.LANCZOS)
write=_dilate(zone,round(0.16*np.sqrt(zone.sum())))[box[1]:box[3],box[0]:box[2]]
torch.set_num_threads(4)
masker=get_clipseg_masker(); masker.device='cpu'
report=[]
for query in ['The woman',load_settings()['edit']['removal_occlusion']['query']]:
    heat=np.asarray(masker.probability(raw,query))
    fg=heat>=0.4
    report.append({'raw':str(files[0]),'query':query,'crop_share':float(fg.mean()),'write_share':float((fg&write).sum()/write.sum()),'min_probability':float(heat.min()),'max_probability':float(heat.max())})
    Image.fromarray(fg.astype('uint8')*255).save(root/('native_latest_subject_'+str(len(report))+'.png'))
print('RESULT',json.dumps(report),flush=True)
(root/'native_subject_queries.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
