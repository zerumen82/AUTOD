import json
from pathlib import Path
import cv2,numpy as np
from PIL import Image
folder=Path('diagnostics/out/perfect_20261213/qwen_color_prototype')
for name,raw in [('uniform','ui/tob/ComfyUI/output/FastEdit_01706_.png'),('clothing','ui/tob/ComfyUI/output/FastEdit_01702_.png')]:
 src=Image.open(folder/(name+'_source.png')).convert('RGB');gen=Image.open(raw).convert('RGB').resize(src.size)
 mask=np.asarray(Image.open(folder/(name+'_mask.png')))>=96
 labs=[cv2.cvtColor(np.asarray(x),cv2.COLOR_RGB2LAB).astype(np.float32) for x in [src,gen]]
 vals=labs[0][mask];center=np.median(vals,axis=0);d=np.linalg.norm(vals-center,axis=1);dc=np.linalg.norm(vals[:,1:]-center[1:],axis=1)
 print(json.dumps(dict(case=name,source_median=center.tolist(),target_median=np.median(labs[1][mask],axis=0).tolist(),chroma=float(np.linalg.norm(center[1:]-128)),distance_percentiles=np.percentile(d,[25,50,75,90]).tolist(),mad=float(np.median(np.abs(d-np.median(d)))),chroma_distance_percentiles=np.percentile(dc,[25,50,75,90]).tolist(),chroma_mad=float(np.median(np.abs(dc-np.median(dc)))))))
