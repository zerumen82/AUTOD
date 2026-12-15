"""Print measured facts/regime for the two removal prompts (no inference)."""
import os
import sys
from pathlib import Path

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", NO_ALBUMENTATIONS_UPDATE="1")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from roop.img_editor.img_editor_manager import ImgEditorManager  # noqa: E402

m = ImgEditorManager()
for raw, en in [
    ("la mujer debe ir sin zapatos", "the woman must go without shoes"),
    ("la mujer debe ir sin el casco negro en la mano", "the woman must go without the black helmet in her hand"),
    ("sin medias", "without stockings"),
    ("Change the astronaut suit to blue", "Change the astronaut suit to blue"),
]:
    facts = m._prompt_authority_facts(raw, en)
    regime = m.measured_body_regime(raw, en, engine="qwen_edit")
    print("PROMPT:", raw)
    print(" facts:", {k: facts.get(k) for k in ("body", "body_direction", "body_intensity", "pose", "structural_remove", "local_appearance")})
    print(" regime:", {k: regime.get(k) for k in ("body", "direction", "intensity", "magnitude")})
    print(" removal_target:", m._requested_removal_target(raw, en), "| has_cover:", m._has_cover_clause(en))
