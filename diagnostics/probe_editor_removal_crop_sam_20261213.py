"""Real multiscale semantic seed + local SAM2 completion experiment."""
# ruff: noqa: E402
import json
import os
from pathlib import Path
import sys

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
import numpy as np
from PIL import Image
import torch
from transformers import Sam2Model, Sam2Processor

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from diagnostics.probe_editor_object_complete_real import spread_points

torch.set_num_threads(4)
source=Image.open("img_editor/edit_1797112390.png").convert("RGB")
seed=np.asarray(Image.open("diagnostics/out/removal_20261213/multiscale/mask_0.png"))>0
yy,xx=np.where(seed)
span=max(np.ptp(xx)+1,np.ptp(yy)+1)
pad=round(span*1.0)
box=(max(0,int(xx.min())-pad),max(0,int(yy.min())-pad),min(source.width,int(xx.max())+1+pad),min(source.height,int(yy.max())+1+pad))
crop=source.crop(box)
local=np.asarray(Image.open("diagnostics/out/removal_20261213/multiscale/crop_1.0.png").crop(box))>0
processor=Sam2Processor.from_pretrained("models/sam2/sam2.1-hiera-tiny",local_files_only=True)
model=Sam2Model.from_pretrained("models/sam2/sam2.1-hiera-tiny",local_files_only=True).eval()
out=Path("diagnostics/out/removal_20261213/crop_sam")
out.mkdir(parents=True,exist_ok=True)
report=[]
for count in (1,3,5):
    points=spread_points(local,count)
    inputs=processor(images=crop,input_points=[[points]],input_labels=[[[1]*len(points)]],return_tensors="pt")
    sizes=inputs.pop("original_sizes")
    with torch.inference_mode():
        outputs=model(**inputs,multimask_output=True)
        masks=processor.post_process_masks(outputs.pred_masks,sizes)[0][0].numpy()
    for index,mask in enumerate(masks):
        full=Image.new("L",source.size)
        full.paste(Image.fromarray(mask.astype(np.uint8)*255),box[:2])
        full.save(out/f"mask_{count}_{index}.png")
        entry={"count":count,"index":index,"score":float(outputs.iou_scores[0,0,index]),"recall":float(mask[local].mean()),"pixels":int(mask.sum())}
        print(entry,flush=True)
        report.append(entry)
(out/"metrics.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
