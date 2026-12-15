import os
os.environ['HF_HUB_OFFLINE']='1'
os.environ['TRANSFORMERS_OFFLINE']='1'
os.environ['NO_ALBUMENTATIONS_UPDATE']='1'
import sys,json,time
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from PIL import Image,ImageDraw
import torch,numpy as np
from roop.img_editor.clipseg_masker import get_clipseg_masker
from roop.img_editor.selected_region_edit import _zone_crop_box
source=Image.open('diagnostics/out/editor_zone_real_20261214/v51564/source.png').convert('RGB')
out=Path('diagnostics/out/editor_zone_real_20261214/local_mask')
out.mkdir(parents=True,exist_ok=False)
torch.set_num_threads(4)
masker=get_clipseg_masker()
masker.device='cpu'
mask=masker.generate_mask(source,'shoes')
mask.save(out/'full.png')
arr=np.asarray(mask)>127
y,x=np.nonzero(arr)
box=_zone_crop_box(x.min(),y.min(),x.max()+1,y.max()+1,source.width,source.height,0.35)
crop=source.crop(box)
heat=masker.probability(crop,'shoes')
local=np.asarray(heat)>=0.4
refined=np.zeros(arr.shape,dtype=bool)
refined[box[1]:box[3],box[0]:box[2]]=local
Image.fromarray(refined.astype('uint8')*255).save(out/'local.png')
report={'box':[int(v) for v in box],'full_pixels':int(arr.sum()),'local_pixels':int(refined.sum()),'intersection':int((refined&arr).sum()),'query':'shoes','threshold':0.4}
(out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
canvas=Image.new('RGB',(900,330),'white')
draw=ImageDraw.Draw(canvas)
for i,(label,m) in enumerate([('Original',np.zeros_like(arr)),('Full photo mask',arr),('Local measurement',refined)]):
    rgb=np.asarray(source).copy()
    rgb[m]=(rgb[m].astype(float)*0.4+np.array([255,0,0])*0.6).astype('uint8')
    canvas.paste(Image.fromarray(rgb).crop((300,780,580,1050)).resize((300,290)),(i*300,30))
    draw.text((i*300+5,10),label,fill='black')
canvas.save(out/'comparison.png')
print('RESULT',json.dumps(report),flush=True)
