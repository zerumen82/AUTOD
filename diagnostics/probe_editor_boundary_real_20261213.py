"""Measure local SAM2 contours for recorded source/body; no generation or product edits."""
import os
os.environ["HF_HUB_OFFLINE"]="1"
os.environ["TRANSFORMERS_OFFLINE"]="1"
import sys,json,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import cv2,numpy as np,torch
from PIL import Image
from transformers import Sam2Model,Sam2Processor
from roop.img_editor.img_editor_manager import ImgEditorManager
from diagnostics.probe_editor_object_complete_real import spread_points

def main():
 torch.set_num_threads(4)
 out=Path("diagnostics/out/perfect_20261213/boundary_measurement"); out.mkdir(parents=True,exist_ok=False)
 manager=ImgEditorManager(); masker=manager._get_clipseg_masker()
 proc=Sam2Processor.from_pretrained("models/sam2/sam2.1-hiera-tiny",local_files_only=True)
 model=Sam2Model.from_pretrained("models/sam2/sam2.1-hiera-tiny",local_files_only=True).eval()
 report=[]
 for name,path,query in [("person_source","diagnostics/out/editor_camera_neutral_20261110/before.png","person"),("person_body","ui/tob/ComfyUI/output/FastEdit_01697_.png","person"),("suit_source","diagnostics/out/editor_camera_neutral_20261110/before.png","astronaut suit")]:
  start=time.monotonic(); img=Image.open(path).convert("RGB").resize((512,512)); heat=masker.probability(img,query)
  assert heat is not None
  core=heat>=.5; broad=heat>=.25
  points=spread_points(core,3); ys,xs=np.where(broad)
  box=[int(xs.min()),int(ys.min()),int(xs.max()+1),int(ys.max()+1)]
  inputs=proc(images=img,input_points=[[points]],input_labels=[[[1]*len(points)]],input_boxes=[[box]],return_tensors="pt")
  sizes=inputs.pop("original_sizes")
  with torch.inference_mode(): pred=model(**inputs,multimask_output=True)
  masks=proc.post_process_masks(pred.pred_masks,sizes)[0][0].numpy()
  Image.fromarray((heat*255).astype(np.uint8)).save(out/(name+"_heat.png"))
  for index,mask in enumerate(masks):
   Image.fromarray(mask.astype(np.uint8)*255).save(out/f"{name}_{index}.png")
   overlay=np.asarray(img).copy(); overlay[mask]=(overlay[mask]*.45+np.array([30,220,70])*.55).astype(np.uint8)
   Image.fromarray(overlay).save(out/f"{name}_{index}_overlay.png")
   report.append(dict(name=name,index=index,score=float(pred.iou_scores[0,0,index]),core_recall=float(mask[core].mean()),pixels=int(mask.sum()),seconds=round(time.monotonic()-start,2),points=points,box=box))
  print(json.dumps(report[-3:]),flush=True)
 (out/"report.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
if __name__=="__main__": main()
