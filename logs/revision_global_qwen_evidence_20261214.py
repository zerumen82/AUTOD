import json,sys
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from PIL import Image,ImageDraw
import numpy as np,cv2
out=Path('logs/revision_global_v51568_20261214')
out.mkdir(parents=True,exist_ok=False)
seed=np.asarray(Image.open('diagnostics/out/editor_zone_fix_20261214/mask_controls/latest_refined.png').convert('L'))>127
allowed=cv2.dilate(seed.astype('uint8'),cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(41,41)))>0
rows=[]
canvas=Image.new('RGB',(960,760),'white'); draw=ImageDraw.Draw(canvas)
for i,(name,folder) in enumerate([('Qwen 2.1','qwen21_full'),('Qwen 2511','qwen2511')]):
    root=Path('logs/editor_zone_fix_20261214')/folder
    source=Image.open(root/'source.png').convert('RGB')
    result=Image.open(root/'latest.png').convert('RGB')
    if result.size!=source.size:
        result=result.resize(source.size,Image.Resampling.LANCZOS)
    a,b=np.asarray(source),np.asarray(result)
    delta=np.abs(a.astype('int16')-b.astype('int16')).max(axis=2)
    row={'engine':name,'source_size':list(source.size),'outside_foot_write_area':int((~allowed).sum()),'thresholds':{}}
    for threshold in (0,8,16,32):
        changed=delta>threshold
        row['thresholds'][str(threshold)]={'all':int(changed.sum()),'outside_foot':int((changed&~allowed).sum()),'upper_700_rows':int(changed[:700].sum())}
    rows.append(row)
    for j,(label,im) in enumerate([('Source',source),('Full output',result)]):
        copy=im.copy(); copy.thumbnail((240,350)); canvas.paste(copy,(i*480+j*240,30)); draw.text((i*480+j*240+5,10),name+' '+label,fill='black')
    aa=source.crop((300,780,580,1050)).resize((240,240)); bb=result.crop((300,780,580,1050)).resize((240,240))
    canvas.paste(aa,(i*480,410));canvas.paste(bb,(i*480+240,410))
canvas.save(out/'qwen_existing_evidence_comparison.png')
(out/'qwen_existing_evidence_metrics.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
print(json.dumps(rows),flush=True)
