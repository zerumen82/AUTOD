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
from roop.img_editor.selected_region_edit import _zone_crop_box
root=Path('diagnostics/out/editor_zone_real_20261214/local_mask_controls')
root.mkdir(parents=True,exist_ok=False)
torch.set_num_threads(4)
masker=get_clipseg_masker()
masker.device='cpu'
cases=[('transparent_shoes','.autodeep_temp/da85813d66a01254e94ada700cfa0f4762ef16d750fd69078a664acdf96206ca/.trashed-1770561061-grok_image_xrgwdtt.jpg','shoes'),('dog','img_editor/edit_1797112390.png','dog'),('helmet','diagnostics/out/editor_camera_neutral_20261110/before.png','black helmet')]
report=[]
for name,path,query in cases:
    source=Image.open(path).convert('RGB')
    mask=masker.generate_mask(source,query)
    if mask is None:
        report.append({'case':name,'error':'empty full-photo mask'})
        continue
    arr=np.asarray(mask)>127
    y,x=np.nonzero(arr)
    box=_zone_crop_box(x.min(),y.min(),x.max()+1,y.max()+1,source.width,source.height,0.35)
    local=np.asarray(masker.probability(source.crop(box),query))>=0.4
    refined=np.zeros(arr.shape,dtype=bool)
    refined[box[1]:box[3],box[0]:box[2]]=local
    Image.fromarray(refined.astype('uint8')*255).save(root/(name+'_local.png'))
    canvas=Image.new('RGB',(800,480),'white')
    draw=ImageDraw.Draw(canvas)
    for i,(label,m) in enumerate([('Full photo mask',arr),('Local mask',refined)]):
        rgb=np.asarray(source).copy()
        rgb[m]=(rgb[m].astype(float)*0.4+np.array([255,0,0])*0.6).astype('uint8')
        crop=Image.fromarray(rgb).crop(box)
        crop.thumbnail((400,440))
        canvas.paste(crop,(i*400,30))
        draw.text((i*400+5,10),label,fill='black')
    canvas.save(root/(name+'_comparison.png'))
    report.append({'case':name,'query':query,'full_pixels':int(arr.sum()),'local_pixels':int(refined.sum()),'full_retention':float((refined&arr).sum()/arr.sum())})
(root/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
print(json.dumps(report),flush=True)
