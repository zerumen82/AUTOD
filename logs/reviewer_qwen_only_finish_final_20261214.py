"""CPU-only independent matrix: regional finish never invokes generative Qwen."""
from contextlib import ExitStack
from pathlib import Path
import sys
from unittest.mock import patch
import numpy as np
from PIL import Image

sys.path.insert(0, str(Path.cwd()))
from diagnostics.probe_qwen_regions_20261214 import fixture, AdversarialClient
from roop.img_editor.img_editor_manager import ImgEditorManager

count = 0
for mode in ("painted", "detected"):
    for flavor in ("only_finish", "solo_mejora", "empty"):
        photo, analysis = fixture()
        client, manager = AdversarialClient(), ImgEditorManager()
        budget = {"used": 2, "max": 2}
        manager._active_pass_budget = budget
        finish_calls = []
        def finish(image, **kwargs):
            finish_calls.append(kwargs)
            return Image.new("RGB", (image.width * 2, image.height * 2), "red"), "CPU finish", {}
        options = dict(mask_image=analysis.regions[3].mask, mask_mode="manual") if mode == "painted" else dict(
            selection_analysis=analysis, selected_region_ids=["small-object"])
        with ExitStack() as stack:
            stack.enter_context(patch("roop.img_editor.qwen_edit_comfy_client.get_qwen_edit_comfy_client", return_value=client))
            stack.enter_context(patch("roop.img_editor.prompt_translator.translate_prompt", side_effect=AssertionError("finish must not translate")))
            stack.enter_context(patch.object(manager, "_release_local_gpu_before_comfy", side_effect=AssertionError("finish must not prepare a generative model")))
            stack.enter_context(patch("roop.img_editor.top_tier_finish.run_top_tier_quality", side_effect=finish))
            output, note, effective = manager.generate_intelligent(photo, "" if flavor == "empty" else "Edit",
                engine="qwen_edit", quality_mode=True,
                quality_enhance_style="solo_mejora" if flavor == "solo_mejora" else "auto",
                quality_steps={"only_finish": flavor == "only_finish"}, **options)
        assert output is not None, note
        assert len(finish_calls) == 1 and not client.loads and not client.calls, (mode, flavor)
        assert budget == {"used": 2, "max": 2}
        assert output.size == photo.size
        keep = np.asarray(effective) == 0
        np.testing.assert_array_equal(np.asarray(output)[keep], np.asarray(photo)[keep])
        assert finish_calls[0]["quality_steps"]["upscale"] is False
        count += 1
        print("PASS", mode, flavor, "no translation/load/generation/budget use, exterior exact")
print("REGIONAL FINISH", count, "/", count, "PASS")
