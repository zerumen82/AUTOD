from pathlib import Path
import json,hashlib
from PIL import Image,ImageDraw
import numpy as np
root=Path.cwd();out=root/'diagnostics/out/perfect_20261213';photo_root=root/'diagnostics/out/editor_repairs_20261213'
current=Image.open(photo_root/'body_frame_production_final_v51556/body.png').convert('RGB');candidate=Image.open(photo_root/'body_frame_preserve_scene_v51556/body.png').convert('RGB')
metrics=dict(body=dict(matches_inspected_candidate=bool(np.array_equal(np.asarray(current),np.asarray(candidate))),different_pixels_to_candidate=int(np.any(np.asarray(current)!=np.asarray(candidate),axis=2).sum())),palette=[])
base=json.loads((out/'qwen_color_prototype/report.json').read_text(encoding='utf-8'))
for row in base:
 image=Image.open(out/'qwen_palette_prototype'/(row['name']+'.png')).convert('RGB');source=Image.open(root/row['source']).convert('RGB');arr=np.asarray(image);original=np.asarray(source)
 record=dict(name=row['name'],source=row['source'],output=str(out/'qwen_palette_prototype'/(row['name']+'.png')))
 if row['pure_color']:
  support=np.asarray(Image.open(out/'qwen_color_prototype'/(row['name']+'_mask.png')))>0
  record['outside_changes']=int(np.any(arr[~support]!=original[~support],axis=1).sum());record['faces']=[]
  for face in row['protected_face_rois']:
   x1,y1,x2,y2=face['bbox'];record['faces'].append(dict(bbox=face['bbox'],changed_pixels=int(np.any(arr[y1:y2,x1:x2]!=original[y1:y2,x1:x2],axis=2).sum())))
 else:
  previous=np.asarray(Image.open(root/row['previous']).convert('RGB'));record['difference_to_previous_rgb']=int(np.any(arr!=previous,axis=2).sum())
 metrics['palette'].append(record)
(out/'visual_evidence_v51557.json').write_text(json.dumps(metrics,indent=2),encoding='utf-8')
items=[
 ['body_frame_production_final_v51556/body_source.png','final_body_seed_retained/body.png','body_frame_production_final_v51556/body.png'],
 ['perfect_final/uniform_source.png','perfect_final/uniform.png',None],
 ['perfect_final/clothing_source.png','perfect_final/clothing.png',None]
]
labels=[['Original','Antes: pegado con cortes','Produccion: cuerpo completo'],['Original','Antes: uniforme generado','EXPERIMENTO: color sobre foto'],['Original','Produccion: traje azul','EXPERIMENTO: paleta medida']]
width=512;height=600;bar=35;canvas=Image.new('RGB',(width*3,(height+bar)*3),'white');draw=ImageDraw.Draw(canvas)
for row,paths in enumerate(items):
 for col,path in enumerate(paths):
  image=(Image.open(photo_root/path).convert('RGB') if path else Image.open(out/'qwen_palette_prototype'/('uniform.png' if row==1 else 'clothing.png')).convert('RGB'))
  image.thumbnail((width,height));x=col*width+(width-image.width)//2;y=row*(height+bar)+bar
  canvas.paste(image,(x,y));draw.text((col*width+10,row*(height+bar)+10),labels[row][col],fill='black')
canvas.save(out/'comparativa_v51557.png');print(json.dumps(metrics,ensure_ascii=False))
