"""CPU reproduction: painted Qwen + only_finish must not edit generatively."""
from contextlib import ExitStack
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path.cwd()))
from diagnostics.probe_qwen_regions_20261214 import fixture, AdversarialClient
from roop.img_editor.img_editor_manager import ImgEditorManager

photo, analysis = fixture()
client, manager = AdversarialClient(), ImgEditorManager()
with ExitStack() as stack:
    stack.enter_context(patch("ui.tabs.comfy_launcher.is_comfyui_running", return_value=True))
    stack.enter_context(patch("roop.img_editor.qwen_edit_comfy_client.get_qwen_edit_comfy_client", return_value=client))
    stack.enter_context(patch("roop.img_editor.prompt_translator.translate_prompt", return_value="Edit the painted region"))
    stack.enter_context(patch.object(manager, "_release_local_gpu_before_comfy"))
    stack.enter_context(patch("roop.img_editor.top_tier_finish.run_top_tier_quality",
                             side_effect=lambda image, **kwargs: (image, "CPU finish", {})))
    result = manager.generate_intelligent(photo, "Edit the painted region", engine="qwen_edit",
        mask_image=analysis.regions[3].mask, mask_mode="manual", quality_mode=True,
        quality_enhance_style="solo_mejora", quality_steps={"only_finish": True})
print("GENERATIVE_CALLS", len(client.calls), "LOADS", len(client.loads), "NOTE", result[1])
