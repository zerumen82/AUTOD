"""CPU probe for the 2026-12-13 mixed-direction failures (user real log).

Reproduces, without any generation:
- removal-target extraction fused cover clauses into the object
  («shoes and in underwear» as one target);
- the local target prompt adding bare-skin wording even when another
  clause measures cover, while the global prompt already omitted it.
Also guards the unchanged behaviours: pure removals keep the bare-skin
wording, and «and without…» multi-removals stay intact.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from roop.img_editor.img_editor_manager import ImgEditorManager  # noqa: E402

mgr = ImgEditorManager.__new__(ImgEditorManager)
mgr.semantic_analyzer = None  # created lazily by _get_semantic_analyzer, as in __init__
results = []


def check(name, condition, detail=""):
    results.append((name, bool(condition), detail))
    print(f"{'PASS' if condition else 'FAIL'} {name} {detail}", flush=True)


extract_cases = [
    ("the woman must go without shoes and in underwear", "shoes"),
    ("la mujer debe ir sin zapatos y en ropa interior", "zapatos"),
    ("The woman must go without shoes", "shoes"),
    ("la mujer debe ir sin zapatos", "zapatos"),
    ("without shoes and without socks", None),  # preserved multi-removal
    ("sin zapatos y sin medias", None),  # preserved multi-removal
]
for text, expected in extract_cases:
    got = ImgEditorManager._extract_removal_target(text)
    if expected is None:
        check(f"extract preserved: {text}", "and without" in got or "y sin" in got, f"got={got!r}")
    else:
        check(f"extract: {text}", got == expected, f"got={got!r} expected={expected!r}")

mixed_en = "the woman must go without shoes and in underwear"
check("cover clause EN", mgr._has_cover_clause(mixed_en))
mixed_prompt = mgr._compose_local_target_prompt(
    mixed_en, "shoes", lower_body=True, body_transform=True
)
check(
    "local prompt mixed: no bare-skin wording",
    "bare skin" not in mixed_prompt and "nothing covering" not in mixed_prompt,
    mixed_prompt[:160],
)
check(
    "local prompt mixed: neutral reconstruction present",
    "Naturally reconstruct the area it occupied" in mixed_prompt,
)

pure_prompt = mgr._compose_local_target_prompt(
    "the woman must go without shoes", "shoes", lower_body=True, body_transform=True
)
check(
    "local prompt pure: bare-skin wording kept",
    "bare skin with nothing covering it" in pure_prompt
    and "bare skin of the legs and feet" in pure_prompt,
    pure_prompt[:160],
)

# The global route measures the translated instruction (EN), where
# «in underwear» measures cover. The ES fragment «en ropa interior»
# measures "change" in the installed analyzer (pre-existing documented
# limit of _body_state_clause, unchanged by the helper refactor).
en_mixed_suffix = mgr._body_state_clause(
    "the woman must go without shoes and in underwear", "uncover", 0.9
)
check("global suffix mixed EN: omitted", en_mixed_suffix == "", repr(en_mixed_suffix))
es_pure_suffix = mgr._body_state_clause("la mujer debe ir sin zapatos", "uncover", 0.9)
check(
    "global suffix pure ES: local bare wording kept",
    "bare skin" in es_pure_suffix,
    repr(es_pure_suffix),
)

# Component routing (v5.1560): synthetic masks mirroring the real log
# (clothing component 62k px disjoint from the shoes target 12.5k px).
import numpy as np  # noqa: E402

from roop.img_editor.selected_region_edit import _component_prompt_for  # noqa: E402

LOCAL = "LOCAL_PROMPT"
GLOBAL = "GLOBAL_PROMPT"
target_mask = np.zeros((100, 100), dtype=bool)
target_mask[80:100, 40:60] = True  # shoes zone
clothing_comp = np.zeros((100, 100), dtype=bool)
clothing_comp[10:50, 30:70] = True  # disjoint clothing component
shoes_comp = target_mask.copy()
union_comp = clothing_comp | shoes_comp
check(
    "component clothing disjoint -> global prompt",
    _component_prompt_for(clothing_comp, target_mask, LOCAL, GLOBAL) is GLOBAL,
)
check(
    "component shoes overlap -> local prompt",
    _component_prompt_for(shoes_comp, target_mask, LOCAL, GLOBAL) is LOCAL,
)
check(
    "component union majority clothing -> global prompt",
    _component_prompt_for(union_comp, target_mask, LOCAL, GLOBAL) is GLOBAL,
)
check(
    "no target zone -> local prompt (unchanged)",
    _component_prompt_for(clothing_comp, None, LOCAL, GLOBAL) is LOCAL,
)

failed = [r for r in results if not r[1]]
print(f"TOTAL {len(results) - len(failed)}/{len(results)} PASS")
raise SystemExit(1 if failed else 0)
