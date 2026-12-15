"""Real reconstruction trial: model sees the filled image, no removed target."""
import json
import os
from pathlib import Path
import sys
import time

os.environ["HF_HUB_OFFLINE"]="1"
os.environ["TRANSFORMERS_OFFLINE"]="1"
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402
from roop.img_editor.flux_edit_comfy_client import get_flux_edit_comfy_client  # noqa: E402
from roop.img_editor.gen_prompt_config import get_longcat_model_config  # noqa: E402
from roop.img_editor.img_editor_manager import ImgEditorManager  # noqa: E402

source=Image.open("img_editor/edit_1797112390.png").convert("RGB")
filled=Image.open("diagnostics/out/removal_20261213/final_grounding/result.png").convert("RGB")
support=Image.fromarray(np.any(np.asarray(source)!=np.asarray(filled),axis=2).astype(np.uint8)*255)
manager=ImgEditorManager()
crop,mask,box=manager._appearance_work_region(filled,support)
client=get_flux_edit_comfy_client()
ok,note=client.load(get_longcat_model_config()["model_file"])
if not ok:
    raise RuntimeError(note)
started=time.monotonic()
result,note=client.generate(
    image=crop,
    prompt="Reconstruct the masked area by seamlessly continuing the surrounding surfaces, patterns, texture and lighting. Replace the blurred filled area with a natural, sharp continuation of its surroundings. Preserve the existing people exactly as shown. Keep the exact same framing and composition.",
    num_inference_steps=12,guidance_scale=1.0,denoise=1.0,no_kontext=True,
    seed=424242,prompt_authority=True,preserve_frame=True,
    mask_image=mask,keep_source_pixels=True)
if result is None:
    raise RuntimeError(note)
out=Path("diagnostics/out/removal_20261213/reconstruction_strong")
out.mkdir(parents=True,exist_ok=True)
result.image.save(out/"raw.png")
output=manager._integrate_local_generation(source,result.image,support,box or (0,0,*source.size),keep_measured_mask=True)
output.save(out/"result.png")
(out/"metrics.json").write_text(json.dumps({"note":note,"seconds":time.monotonic()-started,"box":box}),encoding="utf-8")
print("RESULT",out,note,flush=True)
