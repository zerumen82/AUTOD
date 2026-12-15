import os
os.environ['HF_HUB_OFFLINE']='1'
os.environ['TRANSFORMERS_OFFLINE']='1'
os.environ['NO_ALBUMENTATIONS_UPDATE']='1'
import sys,json,time
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from PIL import Image,ImageDraw
import torch,numpy as np,cv2
from roop.img_editor.clipseg_masker import get_clipseg_masker
from roop.img_editor.lama_inpaint import lama_inpaint
from roop.img_editor.selected_region_edit import _zone_crop_box,_dilate,_harmonize_patch
from roop.img_editor.img_editor_manager import _skin_pixels
root=Path('diagnostics/out/editor_zone_fix_20261214')
out=root/'subject_composition_experiment_full_fill'
out.mkdir(parents=True,exist_ok=False)
torch.set_num_threads(4)
source=Image.open('diagnostics/out/editor_zone_real_20261214/v51564/source.png').convert('RGB')
zone=np.asarray(Image.open(root/'mask_controls/latest_refined.png'))>127
support=np.asarray(Image.open('diagnostics/out/editor_zone_real_20261214/local_mask_context/support.png'))>127
y,x=np.nonzero(zone)
box=_zone_crop_box(x.min(),y.min(),x.max()+1,y.max()+1,source.width,source.height,1.0)
crop=source.crop(box)
raw=Image.open('ui/tob/ComfyUI/output/FastEdit_01742_.png').convert('RGB').resize(crop.size,Image.Resampling.LANCZOS)
write=_dilate(zone,round(0.16*np.sqrt(zone.sum())))[box[1]:box[3],box[0]:box[2]]
masker=get_clipseg_masker()
masker.device='cpu'
heat=masker.probability(raw,'The woman')
foreground=np.asarray(heat)>=0.4
foreground |= _skin_pixels(np.asarray(raw)) & _dilate(foreground,round(max(crop.size)*0.02))
Image.fromarray(foreground.astype('uint8')*255).save(out/'foreground.png')
raw.save(out/'raw.png')
hole=write&~foreground
fill=lama_inpaint(crop,Image.fromarray(write.astype('uint8')*255))
fill.save(out/'background_fill.png')
patch=_harmonize_patch(raw,source,box,write,_skin_pixels(np.asarray(source)),person_mask=support)
alpha=cv2.GaussianBlur(foreground.astype('float32'),(0,0),1.2)
composed=Image.composite(patch,fill,Image.fromarray((alpha*255).astype('uint8')))
mask=Image.fromarray(write.astype('uint8')*255)
composed=Image.composite(composed,crop,mask)
full=source.copy(); full.paste(composed,box); full.save(out/'result.png')
canvas=Image.new('RGB',(900,340),'white'); draw=ImageDraw.Draw(canvas)
for i,(label,im) in enumerate([('Original',source),('Current integrated',Image.open(root/'integrated_review/latest.png')),('Measured subject + fill',full)]):
    canvas.paste(im.crop((300,780,580,1050)).resize((300,290)),(i*300,30)); draw.text((i*300+5,10),label,fill='black')
canvas.save(out/'comparison.png')
report={'mode':'real local segmentation and LaMa recomposition of recorded engine output, not fresh generation','box':[int(v) for v in box],'foreground_pixels':int((foreground&write).sum()),'fill_pixels':int(hole.sum())}
(out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8'); print('RESULT',json.dumps(report),flush=True)

