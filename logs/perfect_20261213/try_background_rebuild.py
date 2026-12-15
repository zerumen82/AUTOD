import os,sys,json,time,urllib.request
os.environ["HF_HUB_OFFLINE"]="1"
os.environ["TRANSFORMERS_OFFLINE"]="1"
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from PIL import Image
import cv2,numpy as np,torch
torch.set_num_threads(4)
from roop.img_editor.flux_edit_comfy_client import get_flux_edit_comfy_client
from roop.img_editor.gen_prompt_config import get_longcat_model_config
from roop.img_editor.element_selection import load_settings
with urllib.request.urlopen("http://127.0.0.1:8188/queue") as r:q=json.load(r)
assert not q["queue_running"] and not q["queue_pending"]
src=Image.open("diagnostics/out/editor_camera_neutral_20261110/before.png").convert("RGB")
mask=np.asarray(Image.open("diagnostics/out/perfect_20261213/boundary_measurement/person_source_0.png"))
r=load_settings()["segmenter"]["person_mask"]["dilation"]
mask=cv2.dilate(mask,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(r*2+1,r*2+1)))
mask=Image.fromarray(mask)
metadata=json.loads(Image.open("ui/tob/ComfyUI/output/FastEdit_01697_.png").info["prompt"])
prompt="Remove the person completely. Reconstruct the hidden background naturally from the surrounding scene. Keep the flag, spacecraft and helmet in their exact original positions, geometry and lighting. Do not add any person or object."
client=get_flux_edit_comfy_client();ok,note=client.load(get_longcat_model_config()["model_file"]);assert ok,note
start=time.monotonic()
result,note=client.generate(image=src,prompt=prompt,seed=424242,num_inference_steps=12,guidance_scale=1.0,denoise=1.0,mask_image=mask,reference_latents_method="index",prompt_authority=True,preserve_frame=True,keep_source_pixels=True)
assert result is not None,note
out=Path("diagnostics/out/perfect_20261213/background_rebuild");out.mkdir(parents=True,exist_ok=False)
result.image.save(out/"raw.png");mask.save(out/"noise_mask.png")
(out/"report.json").write_text(json.dumps(dict(note=note,seconds=time.monotonic()-start),indent=2),encoding="utf-8")
print("RESULT",note,time.monotonic()-start)
