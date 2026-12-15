import os
os.environ['NO_ALBUMENTATIONS_UPDATE']='1'
import sys
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from PIL import Image
import numpy as np,cv2
from roop.img_editor.selected_region_edit import _harmonize_patch
from roop.img_editor.img_editor_manager import _skin_pixels
rgb=np.full((300,300,3),(220,220,220),dtype=np.uint8)
rgb[30:250,80:220]=(210,170,155)
image=Image.fromarray(rgb)
box=(80,140,220,260)
write=np.ones((120,140),dtype=bool)
patch=np.full((120,140,3),(198,198,198),dtype=np.uint8)
patch[:,:100]=(180,154,146)
support=np.zeros((300,300),dtype=bool); support[30:250,80:220]=True
for enabled in (True,False):
    out=_harmonize_patch(Image.fromarray(patch),image,box,write,_skin_pixels(rgb),person_mask=support,harmonize_background=enabled)
    arr=np.asarray(out); print(enabled,'pixel',arr[50,50].tolist(),'skinshare',float(_skin_pixels(arr[:,:90]).mean()),'L',float(cv2.cvtColor(arr,cv2.COLOR_RGB2LAB)[:,:90,0].mean()),flush=True)
