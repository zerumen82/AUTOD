from pathlib import Path
import json
p=Path('roop/img_editor/object_grounding.py')
s=p.read_text(encoding='utf-8')
s+='''

def compose_local_subject_surface(manager, patch, raw_patch, image, box,
                                  write_crop, subject_query, settings):
    """Keep the measured generated figure and rebuild its surrounding hole.

    LaMa sees the original crop with the entire write zone removed, so old
    target pixels cannot condition the background fill. Only the measured
    figure is taken from the generative output; its invented background is
    replaced by the original surface continuation.
    """
    from roop.img_editor.img_editor_manager import _skin_pixels
    from roop.img_editor.lama_inpaint import is_available, lama_inpaint

    if not subject_query or not is_available():
        return patch, "composición de fondo no disponible"
    try:
        masker = manager._get_clipseg_masker()
        heat = masker.probability(raw_patch, subject_query)
        if heat is None:
            return patch, "sujeto generado sin medición"
        heat = np.asarray(heat)
        if heat.shape != write_crop.shape or not np.isfinite(heat).all():
            return patch, "medición del sujeto generado no válida"
        foreground = heat >= settings["local_target_refinement"]["probability_threshold"]
        if not (foreground & write_crop).any() or foreground.all():
            return patch, "sujeto generado sin separación de fondo"
        surface = settings["measured_silhouette"]
        reach = max(1, int(round(max(raw_patch.size) * surface["reach_fraction"])))
        distance = cv2.distanceTransform((~foreground).astype(np.uint8), cv2.DIST_L2, 5)
        foreground |= _skin_pixels(np.asarray(raw_patch.convert("RGB"))) & (distance <= reach)
        crop = image.crop(box).convert("RGB")
        filled = lama_inpaint(crop, Image.fromarray(write_crop.astype(np.uint8) * 255, "L"))
        alpha = cv2.GaussianBlur(
            foreground.astype(np.float32), (0, 0), surface["edge_feather_sigma"],
        )
        result = Image.composite(
            patch, filled, Image.fromarray((np.clip(alpha, 0, 1) * 255).astype(np.uint8), "L"),
        )
        # The caller owns a separate outward feather. Restore the exact crop
        # outside its authorized write zone before that feather is applied.
        result = Image.composite(result, crop, Image.fromarray(write_crop.astype(np.uint8)*255, "L"))
        print(f"[ImgEditor] Composición de sujeto medido: "
              f"{int((foreground & write_crop).sum())} px de figura; "
              f"{int((~foreground & write_crop).sum())} px de fondo desde la foto", flush=True)
        return result, ""
    except (RuntimeError, ValueError, OSError, AttributeError, cv2.error) as error:
        print(f"[ImgEditor] Composición de fondo no aplicada: {error}", flush=True)
        return patch, "composición de fondo no verificada"
'''
p.write_text(s,encoding='utf-8')
p=Path('config/editor_selection.json')
d=json.loads(p.read_text(encoding='utf-8'))
d['edit']['local_target_refinement']['restore_background']=True
p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
p=Path('roop/img_editor/selected_region_edit.py')
s=p.read_text(encoding='utf-8')
s=s.replace('                      protected_mask=None):','                      protected_mask=None, subject_query="",\n                      restore_background=False):',1)
point='    soft_zone = Image.fromarray(write_crop.astype(np.uint8) * 255, "L")\n'
new='''    if restore_background:
        from roop.img_editor.object_grounding import compose_local_subject_surface

        patch, composition_note = compose_local_subject_surface(
            manager, patch, raw_patch, image, box, write_crop, subject_query, settings,
        )
        if composition_note:
            note = f"{note} | {composition_note}"
'''
assert s.count(point)==1,s.count(point)
s=s.replace(point,new+point)
s=s.replace('                    protected_mask=target_protection if local_target_confirmed else None,\n                )','                    protected_mask=target_protection if local_target_confirmed else None,\n                    subject_query=query,\n                    restore_background=local_target_confirmed and local_target_settings["restore_background"],\n                )')
p.write_text(s,encoding='utf-8')
p=Path('diagnostics/verify_editor_zone_fix_real_20261214.py')
s=p.read_text(encoding='utf-8-sig').replace("Path('.autodeep_temp/da85813d66a01254e94ada700cfa0f4762ef16d750fd69078a664acdf96206ca/.trashed-1770561061-grok_image_xrgwdtt.jpg')", "Path('diagnostics/out/editor_zone_fix_20261214/mask_controls/first_source.png')")
p.write_text(s,encoding='utf-8')
print('Integrated measured figure / original background composition; generation recipe and budget unchanged')
