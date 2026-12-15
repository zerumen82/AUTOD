"""Check the posture concept coverage and the global-route prompt wording.

Measured case (log ui_start_20261215_074930.log, 08:10): «LA MUJER ESTA A
CUATRO PATAS» scored 0.000 on every semantic axis, fell into «Señal semántica
CERO» (mag 0.90, global) and the prompt still said «Edit this exact image
region ... selected element» while the whole photo was regenerated.

No image, no GPU, no generation: only the analyzer and the text composer.
"""

from roop.img_editor.img_editor_manager import ImgEditorManager


def main():
    manager = ImgEditorManager()
    analyzer = manager._get_semantic_analyzer()

    # 1-2. The posture name is part of the measured pose concept, in both
    # languages (the matcher is token overlap, not an embedding).
    spanish_scope = manager._requested_change_scope("LA MUJER ESTA A CUATRO PATAS")
    english_scope = manager._requested_change_scope("The woman is on all fours")
    assert analyzer.score_concepts(spanish_scope or "")["pose"] >= 0.50, spanish_scope
    assert analyzer.score_concepts(english_scope or "")["pose"] >= 0.50, english_scope

    # 3. The raw instruction is a measured posture change.
    facts = manager._prompt_authority_facts(
        "LA MUJER ESTA A CUATRO PATAS", "The woman is on all fours",
    )
    assert facts["pose"] is True, facts
    assert facts["body"] is False, facts

    # 4. An existing posture still measures (no regression on knees).
    assert manager._prompt_authority_facts(
        "LA MUJER ESTA DE RODILLAS", "The woman is kneeling",
    )["pose"] is True

    # 5-7. The new anchors must not steal a clause from structural or body
    # concepts: those keep leading their own sentence.
    assert manager._prompt_authority_facts(
        "AÑADE CUATRO PERSONAS", "add four people",
    )["pose"] is False
    assert manager._prompt_authority_facts(
        "QUITA LAS PATAS DE LA MESA", "remove the table legs",
    )["pose"] is False
    assert manager._prompt_authority_facts("SIN ROPA", "no clothes")["pose"] is False

    # 8. Pose leads the magnitude so the route is the posture regime.
    assert analyzer.get_magnitude("A CUATRO PATAS") >= 0.68

    # 9-10. A measured posture gets the free wrapper, never the region one.
    pose_prompt = manager._compose_generation_prompt(
        "The woman is on all fours", engine="qwen_edit",
        magnitude=0.85, pose_change=True,
    )
    assert "pose, framing and appearance may change" in pose_prompt, pose_prompt
    assert "this exact image region" not in pose_prompt, pose_prompt

    # 11. A global edit without mask describes a whole photo.
    global_prompt = manager._compose_generation_prompt(
        "The woman is on all fours", engine="qwen_edit",
        magnitude=0.90, global_edit=True,
    )
    assert "Edit this exact photo" in global_prompt, global_prompt
    assert "image region" not in global_prompt, global_prompt
    assert "selected element" not in global_prompt, global_prompt

    # 12. The measured-region route keeps its template unchanged.
    region_prompt = manager._compose_generation_prompt(
        "Remove the cup", engine="qwen_edit", magnitude=0.90,
    )
    assert "Edit this exact image region" in region_prompt, region_prompt

    # 13-14. The global wrapper preserves the scene and enforces the change.
    assert "Keep the same room, objects, lighting and composition" in global_prompt
    assert "do not preserve the previous state of what was asked to change" in global_prompt

    # 15. A regional appearance edit (bald) keeps the measured-region template.
    bald_prompt = manager._compose_generation_prompt(
        "The woman must be bald", engine="qwen_edit", magnitude=0.90,
    )
    assert "Edit this exact image region" in bald_prompt, bald_prompt

    # 16. body_transform keeps its own authority even with global_edit set.
    body_prompt = manager._compose_generation_prompt(
        "she must be completely naked", engine="qwen_edit",
        magnitude=0.90, body_transform=True, body_direction="uncover",
        body_intensity=0.9, global_edit=True,
    )
    assert body_prompt.startswith("Instruction:"), body_prompt
    assert "Edit this exact photo" not in body_prompt, body_prompt

    # 17. Measured pose wins over the generic global wording.
    free_prompt = manager._compose_generation_prompt(
        "The woman is on all fours", engine="qwen_edit",
        magnitude=0.90, pose_change=True, global_edit=True,
    )
    assert "pose, framing and appearance may change" in free_prompt, free_prompt

    # 18-19. Los dos wrappers que regeneran el marco nombran el color de la
    # escena: medido el 15/12, la regeneración global devolvió paredes y
    # alfombra un 10 % menos saturadas (sat 0,82) y más frías.
    assert "colours of the room, walls and floor" in free_prompt, free_prompt
    assert "colours of the room, walls and floor" in global_prompt, global_prompt

    # 20-26. Realineado de superficies intactas: devuelve el color de lo que
    # no cambió y no toca el sujeto regenerado. Imagen sintética, sin GPU.
    import numpy as np
    from PIL import Image as _PIL

    rng = np.random.default_rng(7)
    h, w = 96, 128
    base = rng.integers(60, 190, size=(h, w, 3), dtype=np.uint8)
    source = _PIL.fromarray(base, "RGB")
    dull = (base.astype(np.float32) * np.array([0.985, 0.977, 0.960])).clip(0, 255)
    mean = dull.mean(axis=2, keepdims=True)
    dull = ((dull - mean) * 0.90 + mean).clip(0, 255).astype(np.uint8)
    # el sujeto se regenera con contenido distinto (no es una simple copia)
    dull[24:72, 32:88] = (200, 30, 30)
    generated = _PIL.fromarray(dull, "RGB")

    out, note = manager._realign_global_surfaces(source, generated)
    assert note.startswith("aplicado"), note

    kept = np.ones((h, w), bool)
    kept[20:76, 28:92] = False
    src_hsv = np.asarray(source.convert("HSV"), np.float32)
    gen_hsv = np.asarray(generated.convert("HSV"), np.float32)
    out_hsv = np.asarray(out.convert("HSV"), np.float32)
    sat_src = src_hsv[:, :, 1][kept].mean()
    sat_gen = gen_hsv[:, :, 1][kept].mean()
    sat_out = out_hsv[:, :, 1][kept].mean()
    # 21. la saturación de lo intacto vuelve hacia la fuente
    assert abs(sat_out - sat_src) < abs(sat_gen - sat_src), (sat_src, sat_gen, sat_out)
    # 22. y la escena queda más cerca del original que la entrega
    gen_err = np.abs(np.asarray(generated, np.float32) - base)[kept].mean()
    out_err = np.abs(np.asarray(out, np.float32) - base)[kept].mean()
    assert out_err < gen_err, (gen_err, out_err)
    # 23. el sujeto regenerado NO se revierte (interior del bloque intacto)
    inner = slice(34, 62), slice(42, 78)
    moved = np.abs(
        np.asarray(out, np.float32)[inner] - np.asarray(generated, np.float32)[inner]
    ).mean()
    assert moved < 2.0, moved

    # 24-26. Se omite cuando no hay nada que medir o el cambio es intencional.
    assert manager._realign_global_surfaces(source, source)[1].startswith("omitido")
    assert "tamaños distintos" in manager._realign_global_surfaces(
        source, source.resize((64, 48)),
    )[1]
    noise = _PIL.fromarray(rng.integers(0, 255, size=(h, w, 3), dtype=np.uint8), "RGB")
    assert manager._realign_global_surfaces(source, noise)[1].startswith("omitido")

    print("OK: 31/31 — posture measured, global prompt describes a whole photo")


if __name__ == "__main__":
    main()
