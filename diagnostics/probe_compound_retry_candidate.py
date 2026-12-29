"""Regression for a retry that loses part of a compound edit."""
from unittest.mock import patch

from PIL import Image

from ui.tabs.img_editor import events


def check(ranks, expected):
    images = [Image.new("RGB", (8, 8), color) for color in ("red", "green")]
    replies = iter(zip(images, ranks))

    class Manager:
        def generate_intelligent(self, **kwargs):
            image, (confirmed, applied) = next(replies)
            self._last_instruction_compliance = dict(
                source="compound_clauses", compliant=False,
                confirmed_clauses=confirmed, applied_clauses=applied,
            )
            return image, f"{applied}/2", None

        def _release_local_gpu_before_comfy(self):
            pass

    with (patch.object(events, "get_img_editor_manager", return_value=Manager()),
          patch.object(events, "_cleanup_vram"),
          patch.object(events, "get_img_editor_output_dir", return_value="diagnostics"),
          patch.object(Image.Image, "save")):
        result, msg, _ = events.on_generate(
            Image.new("RGB", (8, 8)), "change two objects",
            "qwen_edit", 0.0, False, 1, False, "hd",
        )
    assert result is images[expected], msg


if __name__ == "__main__":
    check([(0, 2), (0, 1)], 0)
    check([(0, 1), (0, 2)], 1)
    check([(1, 1), (0, 2)], 0)
    check([(0, 2), (1, 1)], 1)
    print("Compound retry preserves measured clauses: PASS")
