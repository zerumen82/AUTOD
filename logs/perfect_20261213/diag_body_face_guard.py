import os,sys,json
from pathlib import Path
os.environ['HF_HUB_OFFLINE']='1';os.environ['TRANSFORMERS_OFFLINE']='1'
sys.path.insert(0,str(Path.cwd()))
from PIL import Image
from roop.img_editor.img_editor_manager import ImgEditorManager
m=ImgEditorManager()
for path in ['diagnostics/out/editor_repairs_20261213/body_frame_v51556/body_source.png','ui/tob/ComfyUI/output/FastEdit_01707_.png']:
 image=Image.open(path).convert('RGB').resize((512,512));faces=m._detect_edit_faces(image)
 print(json.dumps(dict(path=path,faces=[dict(bbox=f.bbox.tolist(),score=float(f.det_score)) for f in faces]),ensure_ascii=False),flush=True)
