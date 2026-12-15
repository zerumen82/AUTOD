from pathlib import Path
import shutil,json
root=Path.cwd()
p=root/'roop/img_editor/img_editor_manager.py'
shutil.copy2(p,root/'logs/editor_zone_fix_20261214/before/roop/img_editor/img_editor_manager.py')
p=root/'roop/img_editor/object_grounding.py'
s=p.read_text(encoding='utf-8')
s=s.replace('def localize_target_mask(image, seed, query, masker, settings):','def localize_target_mask(image, seed, query, masker, settings, protected=None):')
s=s.replace('    original = np.asarray(seed, dtype=bool)\n    probability = getattr(masker, "probability", None)','''    original = np.asarray(seed, dtype=bool)
    if original.shape != (image.height, image.width):
        return original, False
    if protected is not None:
        protected = np.asarray(protected, dtype=bool)
        if protected.shape != original.shape:
            return original, False
        original = original & ~protected
    probability = getattr(masker, "probability", None)''')
s=s.replace('    yy, xx = np.where(original)\n    span = max(int(np.ptp(xx)) + 1, int(np.ptp(yy)) + 1)\n    pad = int(np.ceil(span * settings["measurement_context_fraction"]))','''    try:
        fractions = ("probability_threshold", "min_seed_retention",
                     "min_candidate_anchor", "min_component_share",
                     "max_crop_coverage", "max_photo_coverage")
        for key in fractions:
            value = settings[key]
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not np.isfinite(value) or not 0 < value <= 1):
                raise ValueError(f"invalid local_target_refinement.{key}")
        for key in ("measurement_context_fraction", "generation_context_fraction",
                    "write_margin_fraction", "max_growth_ratio"):
            value = settings[key]
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not np.isfinite(value) or value < 0):
                raise ValueError(f"invalid local_target_refinement.{key}")
        if (isinstance(settings["min_pixels"], bool)
                or not isinstance(settings["min_pixels"], int)
                or settings["min_pixels"] <= 0
                or not isinstance(settings["preserve_original_reference"], bool)):
            raise ValueError("invalid local target policy")
    except (KeyError, ValueError, TypeError) as error:
        print(f"[ImgEditor] Política local inválida; máscara original conservada: {error}", flush=True)
        return original, False
    yy, xx = np.where(original)
    span = max(int(np.ptp(xx)) + 1, int(np.ptp(yy)) + 1)
    pad = int(np.ceil(span * settings["measurement_context_fraction"]))''')
s=s.replace('    local = heat >= settings["probability_threshold"]\n    if (not local.any()', '    local = heat >= settings["probability_threshold"]\n    if protected is not None:\n        local &= ~protected[box[1]:box[3], box[0]:box[2]]\n    if (not local.any()')
s=s.replace('    selected = np.zeros(count, dtype=bool)\n    seed_count, seed_labels = cv2.connectedComponents(local_seed.astype(np.uint8))','''    selected = np.zeros(count, dtype=bool)
    for label in range(1, count):
        component = labels == label
        anchored = int((component & local_seed).sum()) / max(1, int(component.sum()))
        selected[label] = anchored >= settings["min_candidate_anchor"]
    connected = selected[labels]
    seed_count, seed_labels = cv2.connectedComponents(local_seed.astype(np.uint8))''')
s=s.replace('''        overlap = np.bincount(labels[component], minlength=count)
        matched = overlap > 0
        matched[0] = False
        candidate = matched[labels]
        retained = int((candidate & component).sum()) / max(1, area)
        anchored = int((candidate & local_seed).sum()) / max(1, int(candidate.sum()))
        if (retained < settings["min_seed_retention"]
                or anchored < settings["min_candidate_anchor"]):''','''        retained = int((connected & component).sum()) / max(1, area)
        if retained < settings["min_seed_retention"]:''')
s=s.replace('        selected |= matched\n','')
p.write_text(s,encoding='utf-8')
p=root/'config/editor_selection.json'
d=json.loads(p.read_text(encoding='utf-8'))
policy=d['edit']['local_target_refinement']
policy['min_seed_retention']=0.2
policy['write_margin_fraction']=0.16
policy['_doc']+=' Source component recall 0.20 measured on the transparent-heel photo: one coarse component includes the lower leg and its local shoe retains 24.6%; each local component must separately retain >=50% source anchoring. Confirmed local target margin 0.16*sqrt(area) covers thin boundary remnants.'
p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
p=root/'roop/img_editor/selected_region_edit.py'
s=p.read_text(encoding='utf-8')
def replace(old,new):
    global s
    assert s.count(old)==1,(old[:90],s.count(old))
    s=s.replace(old,new)
replace('                      no_hole=False, auto_cover=True, write_mask=None):','                      no_hole=False, auto_cover=True, write_mask=None,\n                      protected_mask=None):')
replace('    zone = np.asarray(zone, dtype=bool).copy()\n    if support is not None:', '''    zone = np.asarray(zone, dtype=bool).copy()
    if protected_mask is not None:
        protected_mask = np.asarray(protected_mask, dtype=bool)
        if protected_mask.shape != zone.shape:
            return None, "la protección no corresponde a la zona medida"
        zone &= ~protected_mask
    if support is not None:''')
replace('    # Compute write_zone (same logic as _kontext_zone_pass)\n    skin = _skin_pixels', '''    if protected_mask is not None:
        protected_big = np.asarray(Image.fromarray(
            protected_mask[box[1]:box[3], box[0]:box[2]].astype(np.uint8) * 255,
            "L").resize(size, Image.Resampling.NEAREST)) > 127
        zone_big &= ~protected_big
    # Compute write_zone (same logic as _kontext_zone_pass)
    skin = _skin_pixels''')
replace('    print(\n        f"[ImgEditor] Sin selección: {label} en el recorte de la "','    if protected_mask is not None:\n        write_zone &= ~protected_mask\n    print(\n        f"[ImgEditor] Sin selección: {label} en el recorte de la "')
replace('    del soft_zone\n    # El guard', '''    if protected_mask is not None:
        composed = Image.composite(
            image, composed,
            Image.fromarray(protected_mask.astype(np.uint8) * 255, "L"),
        )
    del soft_zone
    # El guard''')
replace('    local_target_confirmed = False\n    local_target_settings', '    local_target_confirmed = False\n    target_protection = np.zeros_like(subject, dtype=bool)\n    for protected_face in people:\n        protected_head = _head_ellipse(protected_face, target_protection.shape)\n        if protected_head is not None:\n            target_protection |= _head_with_hair(protected_head, subject)\n    local_target_settings')
replace('                    local_target_settings,\n                )\n                zone = target_zone','                    local_target_settings, protected=target_protection,\n                )\n                zone = target_zone')
replace('            settings["crop_context_fraction"] = local_target_settings["generation_context_fraction"]','            settings["crop_context_fraction"] = local_target_settings["generation_context_fraction"]\n            settings["target_write_margin_fraction"] = local_target_settings["write_margin_fraction"]')
replace('                        "preserve_original_reference"]),\n                )','                        "preserve_original_reference"]),\n                    protected_mask=target_protection if local_target_confirmed else None,\n                )')
replace('        "note": f"{zone_label}; el resto de la foto se conserva",\n    }','        "note": f"{zone_label}; el resto de la foto se conserva",\n        "local_target_confirmed": local_target_confirmed,\n    }')
p.write_text(s,encoding='utf-8')
p=root/'roop/img_editor/img_editor_manager.py'
s=p.read_text(encoding='utf-8')
old='''                        if _budget_spent:
                            self._last_instruction_compliance = {
                                "compliant": False,
                                "source": "measured_removal",
                                "detail": (
                                    f"el objetivo «{_acc_left}» sigue "'''
new='''                        _local_evidence = self._last_instruction_compliance or {}
                        _confirmed_local = (
                            _local_evidence.get("source") == "described_subject"
                            and _local_evidence.get("local_target_confirmed") is True
                        )
                        if _confirmed_local and not _budget_spent:
                            self._last_instruction_compliance = {
                                "compliant": False, "source": "measured_removal",
                                "detail": "la medida global contradice la zona local; candidato conservado sin repetir",
                            }
                            return (
                                out_img,
                                f"{out_note} | Aviso: el objetivo «{_acc_left}» sigue medido "
                                "globalmente; cumplimiento visual no verificado; se conserva "
                                "el candidato local sin otra pasada",
                                out_mask,
                            )
                        if _budget_spent:
                            self._last_instruction_compliance = {
                                "compliant": False,
                                "source": "measured_removal",
                                "detail": (
                                    f"el objetivo «{_acc_left}» sigue "'''
assert s.count(old)==1,s.count(old)
p.write_text(s.replace(old,new),encoding='utf-8')
print('Applied reviewer fixes, source component recall calibration, boundary margin and honest candidate preservation')
