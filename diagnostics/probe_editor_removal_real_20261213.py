"""Measure real target masks and save full production edits for inspection."""
import argparse
import faulthandler
import json
import os
from pathlib import Path
import sys
import time

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
faulthandler.dump_traceback_later(45, repeat=True)

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402
import torch  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from roop.img_editor.clipseg_masker import CLIPSegMasker  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", default="img_editor/edit_1797112390.png")
    parser.add_argument("--output", default="diagnostics/out/removal_20261213")
    parser.add_argument("--queries", nargs="+", default=["al perro", "perro", "dog", "the dog", "a photo of dog"])
    parser.add_argument("--edit", action="store_true")
    parser.add_argument("--prompt", default="elimina al perro")
    parser.add_argument("--tag", default="baseline")
    args = parser.parse_args()
    torch.set_num_threads(4)
    output = Path(args.output) / args.tag
    output.mkdir(parents=True, exist_ok=True)
    source = Image.open(args.source).convert("RGB")
    settings = json.loads(Path("config/editor_selection.json").read_text(encoding="utf-8"))
    masker = CLIPSegMasker(backbone_path=os.path.expanduser(settings["segmenter"]["backbone_path"]))
    masker.device = "cpu"
    report = {}
    for index, query in enumerate(args.queries):
        started = time.monotonic()
        heat = masker.probability(source, query)
        if heat is None:
            raise RuntimeError(f"Segmentation unavailable: {query}")
        mask = heat > 0.4
        yy, xx = np.where(mask)
        report[query] = {"pixels": int(mask.sum()), "bbox": [int(xx.min()), int(yy.min()), int(xx.max()+1), int(yy.max()+1)] if mask.any() else None,
                         "seconds": time.monotonic()-started}
        Image.fromarray((mask*255).astype(np.uint8)).save(output / f"mask_{index}.png")
        Image.fromarray((heat*255).astype(np.uint8)).save(output / f"heat_{index}.png")
        print(query, report[query], flush=True)
    # Compare scale using only the actual semantic seed, never annotations.
    first = np.asarray(Image.open(output / "mask_0.png")) > 0
    yy, xx = np.where(first)
    for fraction in (0.5, 1.0, 2.0):
        pad = round(max(np.ptp(xx)+1, np.ptp(yy)+1)*fraction)
        box = (max(0,int(xx.min())-pad), max(0,int(yy.min())-pad), min(source.width,int(xx.max())+1+pad), min(source.height,int(yy.max())+1+pad))
        crop = source.crop(box)
        heat = masker.probability(crop, args.queries[-1])
        full = Image.new("L",source.size)
        full.paste(Image.fromarray((heat>0.4).astype(np.uint8)*255), box[:2])
        full.save(output / f"crop_{fraction}.png")
        print("crop",fraction,box,int((np.asarray(full)>0).sum()),flush=True)
    masker.unload()
    if args.edit:
        from roop.img_editor.img_editor_manager import ImgEditorManager
        manager = ImgEditorManager()
        started = time.monotonic()
        result, note, mask = manager.generate_intelligent(
            source, args.prompt, engine="auto", seed=424242,
            use_semantic=False, use_rewriter=False, enhance_faces=False,
            scope_hint="remove",
        )
        if result is None:
            raise RuntimeError(note)
        result.save(output / "result.png")
        if mask is not None:
            mask.save(output / "write_mask.png")
        changed = np.any(np.asarray(result) != np.asarray(source), axis=2)
        yy, xx = np.where(changed)
        report["edit"] = {"note": note, "seconds": time.monotonic()-started,
                          "changed": int(changed.sum()), "bbox": [int(xx.min()), int(yy.min()), int(xx.max()+1), int(yy.max()+1)] if changed.any() else None}
        print(report["edit"], flush=True)
    (output / "metrics.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
