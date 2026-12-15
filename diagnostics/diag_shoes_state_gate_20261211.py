"""Mide la compuerta de banda inferior para 'sin zapatos' (sin generar).

Compara la clausula cruda y las dos formas traducidas que produjeron
zonas distintas con el selector en auto (109.265 px) y en clothing
(objetivo + banda = 137.530 px).
"""
import sys

sys.path.insert(0, ".")
from roop.img_editor.img_editor_manager import (
    _SCOPE_HINT_EVALUATING,
    get_img_editor_manager,
)

manager = get_img_editor_manager()
RAW = "la mujer debe ir sin zapatos"

for text in (RAW, "The woman must go without shoes.", "The woman must go barefoot."):
    tok = _SCOPE_HINT_EVALUATING.set(True)
    try:
        facts = manager._prompt_authority_facts(text, text)
        target = manager._requested_removal_target(text, text)
        scope = manager._requested_change_scope(text)
        extracted = manager._extract_removal_target(text)
    finally:
        _SCOPE_HINT_EVALUATING.reset(tok)
    state = bool(facts.get("body")) and not target
    print(
        f"TEXT={text!r} body={facts.get('body')} "
        f"intensity={facts.get('body_intensity')} "
        f"direction={facts.get('body_direction')} "
        f"target={target!r} scope={scope!r} extracted={extracted!r} "
        f"state_requested={state}",
        flush=True,
    )
print("DONE", flush=True)
