"""Measure protected-face seam blending on a real failed local composition."""
import os,sys,json
from pathlib import Path
os.environ['HF_HUB_OFFLINE']='1';os.environ['TRANSFORMERS_OFFLINE']='1'
sys.path.insert(0,str(Path.cwd()))
import cv2,numpy as np
from PIL import Image,ImageDraw
from roop.img_editor.img_editor_manager import ImgEditorManager
root=Path.cwd();out=root/'diagnostics/out/perfect_20261213/uniform_face_transition_credible';out.mkdir(exist_ok=True)
source=Image.open('diagnostics/out/editor_repairs_20261213/perfect_final/uniform_source.png').convert('RGB')
composed=Image.open('diagnostics/out/editor_repairs_20261213/uniform_full_context_v51556/uniform.png').convert('RGB')
manager=ImgEditorManager();faces=manager._credible_faces(manager._detect_edit_faces(source));print('FACES',[(f.bbox.tolist(),float(f.det_score)) for f in faces],flush=True)
report=[]
for fraction in [.05,.10,.15]:
 result=np.array(composed);original=np.asarray(source)
 for face in faces:
  x1,y1,x2,y2=[int(v) for v in face.bbox]
  radius=max(1,int(round(min(x2-x1,y2-y1)*fraction)))
  left,top,right,bottom=max(0,x1-radius),max(0,y1-radius),min(source.width,x2+radius),min(source.height,y2+radius)
  outside=np.ones((bottom-top,right-left),np.uint8);outside[max(0,y1-top):min(bottom-top,y2-top),max(0,x1-left):min(right-left,x2-left)]=0
  alpha=np.clip(cv2.distanceTransform(outside,cv2.DIST_L2,5)/radius,0,1)[...,None]
  result[top:bottom,left:right]=np.rint(original[top:bottom,left:right]*(1-alpha)+result[top:bottom,left:right]*alpha).astype(np.uint8)
 path=out/f'fraction_{fraction:.2f}.png';Image.fromarray(result).save(path)
 delta=np.any(result!=np.asarray(composed),axis=2)
 report.append(dict(fraction=fraction,changed_pixels=int(delta.sum()),output=str(path)))
(out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report),flush=True)

