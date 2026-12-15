from pathlib import Path
p=Path('roop/img_editor/selected_region_edit.py')
s=p.read_text(encoding='utf-8')
s=s.replace('def _harmonize_patch(patch, image, box, write_crop, skin, ring_px=28, person_mask=None):', 'def _harmonize_patch(patch, image, box, write_crop, skin, ring_px=28, person_mask=None,\n                     harmonize_background=True):')
point='    if _bg_like.any():\n'
assert s.count(point)==1
s=s.replace(point,'    if harmonize_background and _bg_like.any():\n')
old='    patch = _harmonize_patch(patch, image, box, write_crop, skin, ring_px=28, person_mask=support)'
assert s.count(old)==1
s=s.replace(old,'''    patch = _harmonize_patch(
        patch, image, box, write_crop, skin, ring_px=28, person_mask=support,
        harmonize_background=not restore_background,
    )''')
point='''        print(
            f"[ImgEditor] Sin selección: motor con visión (LongCat) denoise={_vision_denoise:.2f}, guidance=3.5",
            flush=True,
        )'''
assert s.count(point)==1
s=s.replace(point,'''        if local_target_confirmed:
            model_recipe = get_longcat_model_config()
            vision_recipe["steps"] = int(model_recipe["steps"])
            vision_recipe["guidance"] = float(model_recipe["cfg"])
        print(
            f"[ImgEditor] Sin selección: motor con visión (LongCat) "
            f"pasos={vision_recipe['steps']}, denoise={_vision_denoise:.2f}, "
            f"guidance={vision_recipe['guidance']}",
            flush=True,
        )''')
p.write_text(s,encoding='utf-8')
