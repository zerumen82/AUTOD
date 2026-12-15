from pathlib import Path
import json,shutil
root=Path.cwd()
backup=root/'logs/editor_zone_fix_20261214/before'
backup.mkdir(parents=True,exist_ok=False)
files=['roop/img_editor/selected_region_edit.py','roop/img_editor/object_grounding.py','config/editor_selection.json','run.py','roop/core.py','AGENTS.md','spec/00-PRINCIPIOS.md','README.md']
for name in files:
    dest=backup/name
    dest.parent.mkdir(parents=True,exist_ok=True)
    shutil.copy2(root/name,dest)
helper='''

def localize_target_mask(image, seed, query, masker, settings):
    """Re-measure the same target locally; retain every anchored instance.

    A local prediction may contract a coarse mask, but cannot select another
    instance, drop a substantial original component, or accept a saturated
    prediction. Failed or ambiguous measurements leave the original intact.
    Returns (boolean mask, confirmed_local_measurement).
    """
    original = np.asarray(seed, dtype=bool)
    probability = getattr(masker, "probability", None)
    if (not settings.get("enabled", False) or not callable(probability)
            or not original.any()):
        return original, False
    yy, xx = np.where(original)
    span = max(int(np.ptp(xx)) + 1, int(np.ptp(yy)) + 1)
    pad = int(np.ceil(span * settings["measurement_context_fraction"]))
    box = (max(0, int(xx.min()) - pad), max(0, int(yy.min()) - pad),
           min(image.width, int(xx.max()) + 1 + pad),
           min(image.height, int(yy.max()) + 1 + pad))
    try:
        heat = probability(image.crop(box), query)
    except Exception as error:
        print(f"[ImgEditor] Medición local no disponible: {error}", flush=True)
        return original, False
    if heat is None:
        return original, False
    heat = np.asarray(heat)
    local_seed = original[box[1]:box[3], box[0]:box[2]]
    if heat.shape != local_seed.shape or not np.isfinite(heat).all():
        return original, False
    local = heat >= settings["probability_threshold"]
    if (not local.any() or local.mean() >= settings["max_crop_coverage"]):
        return original, False
    count, labels = cv2.connectedComponents(local.astype(np.uint8))
    selected = np.zeros(count, dtype=bool)
    seed_count, seed_labels = cv2.connectedComponents(local_seed.astype(np.uint8))
    substantial = False
    for label in range(1, seed_count):
        component = seed_labels == label
        area = int(component.sum())
        if area < int(original.sum()) * settings["min_component_share"]:
            continue
        substantial = True
        overlap = np.bincount(labels[component], minlength=count)
        matched = overlap > 0
        matched[0] = False
        candidate = matched[labels]
        retained = int((candidate & component).sum()) / max(1, area)
        anchored = int((candidate & local_seed).sum()) / max(1, int(candidate.sum()))
        if (retained < settings["min_seed_retention"]
                or anchored < settings["min_candidate_anchor"]):
            print("[ImgEditor] Medición local ambigua: se conserva el objetivo original", flush=True)
            return original, False
        selected |= matched
    if not substantial:
        return original, False
    connected = selected[labels]
    result = np.zeros(original.shape, dtype=bool)
    result[box[1]:box[3], box[0]:box[2]] = connected
    if (int(result.sum()) < settings["min_pixels"]
            or result.mean() > settings["max_photo_coverage"]
            or result.sum() > original.sum() * settings["max_growth_ratio"]):
        return original, False
    print(f"[ImgEditor] Objetivo {query!r}: correspondencia local confirmada "
          f"{int(original.sum())} -> {int(result.sum())} px", flush=True)
    return result, True
'''
p=root/'roop/img_editor/object_grounding.py'
p.write_text(p.read_text(encoding='utf-8')+helper,encoding='utf-8')
p=root/'config/editor_selection.json'
data=json.loads(p.read_text(encoding='utf-8'))
data['edit']['local_target_refinement']={
    'enabled':True,'measurement_context_fraction':0.35,'generation_context_fraction':1.0,
    'probability_threshold':0.4,'min_seed_retention':0.35,'min_candidate_anchor':0.5,
    'min_component_share':0.01,'max_crop_coverage':0.9,'max_photo_coverage':0.5,
    'max_growth_ratio':8.0,'min_pixels':400,'preserve_original_reference':True,
    '_doc':'v5.1565: local measurement keeps every substantial anchored source component; ambiguous instance selection retains the original mask. Confirmed local targets use wider generation context and the original photo instead of a LaMa cover, measured on real source photos. No class or vocabulary rules; budget unchanged.'}
p.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
p=root/'roop/img_editor/selected_region_edit.py'
s=p.read_text(encoding='utf-8')
def replace(old,new):
    global s
    assert s.count(old)==1,(old[:90],s.count(old))
    s=s.replace(old,new)
replace('def _measured_state_zone(manager, image, subject_mask, raw_prompt, instruction):','def _measured_state_zone(manager, image, subject_mask, raw_prompt, instruction,\n                         exclude_named_targets=False):')
replace('    queries, clause_queries, seen = [], [], set()\n    for text in (raw_prompt, instruction):','    queries, clause_queries, seen = [], [], set()\n    state_clauses = []\n    for text in (raw_prompt, instruction):')
replace('            if not clause:\n                continue\n            try:\n                scope = manager._requested_change_scope(clause)','            if not clause:\n                continue\n            if exclude_named_targets and manager._requested_removal_target(clause, clause):\n                continue\n            state_clauses.append(clause)\n            try:\n                scope = manager._requested_change_scope(clause)')
replace('    try:\n        queries.extend(manager._visual_request_queries([raw_prompt, instruction]))\n    except Exception:\n        pass\n    for extra in (instruction, raw_prompt):','    if exclude_named_targets and not state_clauses:\n        return None, "", 0.0\n    query_texts = state_clauses if exclude_named_targets else [raw_prompt, instruction]\n    try:\n        queries.extend(manager._visual_request_queries(query_texts))\n    except Exception:\n        pass\n    for extra in (state_clauses if exclude_named_targets else (instruction, raw_prompt)):')
replace('    initial_target_zone = None\n    # v5.1255','    initial_target_zone = None\n    local_target_confirmed = False\n    local_target_settings = selection.load_settings()["edit"].get(\n        "local_target_refinement", {})\n    # v5.1255')
replace('            if target_zone is not None:\n                zone = target_zone\n                zone_label = f"zona medida de «{target_query}»"','            if target_zone is not None:\n                from roop.img_editor.object_grounding import localize_target_mask\n\n                target_zone, local_target_confirmed = localize_target_mask(\n                    image, target_zone, target_query, manager._get_clipseg_masker(),\n                    local_target_settings,\n                )\n                zone = target_zone\n                zone_label = f"zona medida de «{target_query}»"')
replace('            _state_zone, _state_query, _state_part = _measured_state_zone(\n                manager, image, subject, raw_prompt, instruction)\n            if _state_zone is not None:', '            state_options = {"exclude_named_targets": True} if local_target_confirmed else {}\n            _state_zone, _state_query, _state_part = _measured_state_zone(\n                manager, image, subject, raw_prompt, instruction, **state_options)\n            if _state_zone is not None:')
replace('        settings = selection.load_settings()["edit"]\n        # denoise=1.0', '        settings = selection.load_settings()["edit"]\n        if local_target_confirmed:\n            settings = dict(settings)\n            settings["crop_context_fraction"] = local_target_settings["generation_context_fraction"]\n            print("[ImgEditor] Objetivo local confirmado: contexto ampliado y referencia original", flush=True)\n        # denoise=1.0')
replace('                    check_state_skin=_check_state_skin,\n                )','                    check_state_skin=_check_state_skin,\n                    auto_cover=not (local_target_confirmed and local_target_settings[\n                        "preserve_original_reference"]),\n                )')
replace('    # For vision zone (clothing), use exposed skin (support & ~zone) as reference\n    # For vision zone (clothing), use boundary ring (28px) for harmonization reference\n','')
p.write_text(s,encoding='utf-8')
print('Updated target localization, state union and generation context/reference; baseline backed up',backup)
