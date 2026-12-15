"""Measure semantic occlusion at the same local scale as the target."""
# ruff: noqa: E402
import json
import os
from pathlib import Path
import sys

os.environ["HF_HUB_OFFLINE"]="1"
os.environ["TRANSFORMERS_OFFLINE"]="1"
import numpy as np
from PIL import Image
import torch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from roop.img_editor.clipseg_masker import CLIPSegMasker

torch.set_num_threads(4)
source=Image.open("img_editor/edit_1797112390.png").convert("RGB")
seed=np.asarray(Image.open("diagnostics/out/removal_20261213/baseline/mask_2.png"))>0
yy,xx=np.where(seed)
pad=2*max(np.ptp(xx)+1,np.ptp(yy)+1)
box=(max(0,int(xx.min())-pad),max(0,int(yy.min())-pad),min(source.width,int(xx.max())+1+pad),min(source.height,int(yy.max())+1+pad))
settings=json.loads(Path("config/editor_selection.json").read_text(encoding="utf-8"))
masker=CLIPSegMasker(backbone_path=os.path.expanduser(settings["segmenter"]["backbone_path"]))
masker.device="cpu"
output=Path("diagnostics/out/removal_20261213/occlusion")
output.mkdir(parents=True,exist_ok=True)
maps={}
for query in ("dog","person","hand","man","woman"):
    heat=masker.probability(source.crop(box),query)
    full=np.zeros((source.height,source.width),np.float32)
    full[box[1]:box[3],box[0]:box[2]]=heat
    maps[query]=full
    Image.fromarray((full*255).astype(np.uint8)).save(output/f"{query}.png")
    print(query,"hand ROI",float(full[625:675,245:285].mean()),"dog ROI",float(full[670:730,290:340].mean()),flush=True)
for query in ("person","hand","man","woman"):
    protection=(maps[query] > maps["dog"]) & (maps[query]>.4)
    Image.fromarray(protection.astype(np.uint8)*255).save(output/f"protect_{query}.png")
