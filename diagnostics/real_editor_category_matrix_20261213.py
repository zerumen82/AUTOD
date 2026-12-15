"""Fresh real category renders; successful execution is not visual acceptance."""
import json
import os
from pathlib import Path
import sys
import time

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402
import torch  # noqa: E402
from roop.img_editor.img_editor_manager import ImgEditorManager  # noqa: E402

CASES = (
    ("pose", "Raise the astronaut's right arm"),
    ("clothing", "Change the astronaut suit to blue"),
    ("body", "Make the astronaut taller"),
    ("features", "Change the astronaut's hair to black"),
    ("background", "Change the background to a forest"),
    ("camera", "Show the astronaut from a high camera angle"),
    ("add", "Add a small flag beside the astronaut"),
    ("remove", "Remove the black helmet from the photo"),
    ("people", "Add another astronaut beside the first one"),
)


def main():
    torch.set_num_threads(4)
    source_path=Path("diagnostics/out/editor_camera_neutral_20261110/before.png")
    source=Image.open(source_path).convert("RGB")
    output=Path("diagnostics/out/editor_categories_20261213")
    output.mkdir(parents=True,exist_ok=True)
    wanted=set(sys.argv[1:])
    if wanted:
        output=output/("rerun_"+"_".join(sorted(wanted)))
        output.mkdir(parents=True,exist_ok=True)
    report=[]
    manager=ImgEditorManager()
    for category,prompt in CASES:
        if wanted and category not in wanted:
            continue
        started=time.monotonic()
        row={"category":category,"prompt":prompt,"source":str(source_path)}
        print("CASE",category,prompt,flush=True)
        try:
            image,note,mask=manager.generate_intelligent(
                source,prompt,engine="auto",scope_hint=category,seed=424242,
                use_semantic=False,use_rewriter=False,enhance_faces=False,
                auto_upscale=False,quality_mode=False)
            row["note"]=note
            row["compliance"]=manager._last_instruction_compliance
            if image is not None:
                image.save(output/f"{category}.png")
                row["output"]=str(output/f"{category}.png")
                row["changed_pixels"]=int(np.any(np.asarray(image)!=np.asarray(source),axis=2).sum()) if image.size==source.size else None
                if mask is not None:
                    mask.save(output/f"{category}_mask.png")
            else:
                row["error"]="No image"
        except Exception as error:
            row["error"]=f"{type(error).__name__}: {error}"
        row["seconds"]=round(time.monotonic()-started,2)
        report.append(row)
        (output/"report.json").write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
        print("RESULT",row,flush=True)
    manager._release_local_gpu_before_comfy()


if __name__ == "__main__":
    main()
