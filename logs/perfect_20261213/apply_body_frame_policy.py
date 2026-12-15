"""Apply the user's approved whole-body background policy, preserving a baseline."""
from pathlib import Path
import json,shutil
root=Path.cwd();out=root/'logs/perfect_20261213/body_policy_before';out.mkdir(exist_ok=True)
files=['roop/img_editor/img_editor_manager.py','config/editor_selection.json','AGENTS.md','run.py','roop/core.py','spec/00-PRINCIPIOS.md','README.md']
for name in files:
 target=out/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(root/name,target) if not target.exists() else None
p=root/files[0];s=p.read_text(encoding='utf-8')
def change(old,new,count=1):
 global s
 found=s.count(old)
 if found!=count:raise RuntimeError(f'Replacement expected {count}, found {found}: {old[:100]}')
 s=s.replace(old,new)
marker='    def _body_surface_finish(self, source, generated, mask, texts, box, faces):\n'
helper='''    def _use_body_full_frame(self, image, facts, passes, request_region, faces):
        """Use the approved reframe only for a measured whole person."""
        from roop.img_editor.element_selection import load_settings

        settings = load_settings()["edit"]["body_frame_policy"]
        if (not settings["enabled"] or not facts.get("body")
                or facts.get("pose") or facts.get("body_direction") != "change"
                or request_region is not None or len(passes) != 1
                or len(faces or ()) != 1
                or passes[0].get("requested_part")
                or facts.get("local_appearance") or facts.get("local_region")
                or facts.get("structural_add") or facts.get("structural_remove")
                or facts.get("scenario")):
            return False
        mask = passes[0].get("mask")
        if mask is None:
            return False
        measured = np.asarray(mask.convert("L").resize(image.size, Image.Resampling.NEAREST))
        if not self._region_contains_a_face(measured, faces, *image.size):
            return False
        minimum = float(settings["min_person_retention"])
        if not np.isfinite(minimum) or not 0 < minimum <= 1:
            raise ValueError("Invalid body frame person retention")
        person = self._build_clipseg_person_mask(image)
        if person is None:
            return False
        person = np.asarray(person.convert("L").resize(image.size, Image.Resampling.NEAREST)) >= 96
        return bool(person.any() and ((measured >= 96) & person).sum() / person.sum() >= minimum)

    def _body_frame_has_one_face(self, output):
        """A moved face is allowed; an absent or extra detected face is not."""
        from roop.img_editor.element_selection import load_settings

        threshold = float(load_settings()["edit"]["body_frame_policy"]["face_duplicate_iou"])
        if not np.isfinite(threshold) or not 0 < threshold < 1:
            raise ValueError("Invalid body frame face overlap")
        faces = self._detect_edit_faces(output)
        boxes, scores = [], []
        for face in faces:
            x1, y1, x2, y2 = (float(value) for value in face.bbox)
            if not np.isfinite([x1, y1, x2, y2]).all() or x2 <= x1 or y2 <= y1:
                continue
            boxes.append([x1, y1, x2-x1, y2-y1])
            scores.append(float(getattr(face, "det_score", 1.0)))
        return bool(boxes and len(cv2.dnn.NMSBoxes(boxes, scores, 0.0, threshold)) == 1)

'''
change(marker,helper+marker)
change('        pose_change: bool = False,\n    ) -> str:', '        pose_change: bool = False,\n        body_reframe: bool = False,\n    ) -> str:')
change('                    if angle_change or pose_change:\n                        base =', '''                    if body_reframe:
                        from roop.img_editor.element_selection import load_settings
                        base = load_settings()["edit"]["body_frame_policy"]["prompt_template"].format(instruction=raw)
                    elif angle_change or pose_change:
                        base =''')
change('                    body_local = bool(\n', '''                    body_full_frame = bool(
                        multi_output is None and body_edit
                        and self._use_body_full_frame(
                            img, authority_facts, subject_passes,
                            body_request_region, detected_faces or source_faces,
                        )
                    )
                    if body_full_frame:
                        frame_note = "cambio corporal completo; encuadre y fondo pueden cambiar"
                    body_local = bool(
''')
change('                        multi_output is None and body_edit\n                        and body_request_region is None and subject_mask is not None\n', '                        multi_output is None and body_edit and not body_full_frame\n                        and body_request_region is None and subject_mask is not None\n')
change('                    if multi_output is None and background_zone is not None:\n', '''                    if body_full_frame:
                        generation_image, generation_mask, local_box = img, None, None
                        print("[ImgEditor] Cuerpo completo medido: se permite ajustar el fondo sin pegado local", flush=True)
                    elif multi_output is None and background_zone is not None:
''')
change('                                    body_intensity=float(authority_facts["body_intensity"]),\n', '                                    body_intensity=float(authority_facts["body_intensity"]),\n                                    body_reframe=body_full_frame,\n')
change('                            if (body_edit and subject_mask is not None\n', '                            if (body_edit and not body_full_frame and subject_mask is not None\n')
change('                            elif body_edit and subject_mask is not None:\n', '''                            elif body_full_frame:
                                output = output.resize(img.size, Image.Resampling.LANCZOS)
                                if not self._body_frame_has_one_face(output):
                                    return img, "Cambio corporal no aplicado: no se pudo confirmar una sola cara en el resultado; foto conservada | cumplimiento visual no verificado", None
                                print("[ImgEditor] Resultado corporal completo, sin costuras de pegado", flush=True)
                            elif body_edit and subject_mask is not None:
''')
change('                                and not self._instruction_moves_people_position(\n                                    edit_text, prompt,\n                                )\n', '                                and not body_full_frame\n                                and not self._instruction_moves_people_position(\n                                    edit_text, prompt,\n                                )\n')
change('                                    if prompt_authority and authority_facts["pose"]:\n', '''                                    if body_full_frame:
                                        retry_prompt = fast_prompt
                                    elif prompt_authority and authority_facts["pose"]:
''')
change('                                    if body_edit and subject_mask is not None:\n', '''                                    if body_full_frame:
                                        output = output.resize(img.size, Image.Resampling.LANCZOS)
                                        if not self._body_frame_has_one_face(output):
                                            return img, "Cambio corporal no aplicado: reintento sin una sola cara confirmada; foto conservada | cumplimiento visual no verificado", None
                                    elif body_edit and subject_mask is not None:
''')
change('                                        if not self._instruction_moves_people_position(\n', '                                        if not body_full_frame and not self._instruction_moves_people_position(\n')
p.write_text(s,encoding='utf-8')
p=root/'config/editor_selection.json';cfg=json.loads(p.read_text(encoding='utf-8'));cfg['edit']['body_frame_policy']={'enabled':True,'min_person_retention':0.9,'face_duplicate_iou':0.5,'prompt_template':'Instruction: {instruction}. Apply the requested change as completely and visibly as possible. The framing and surrounding background may adjust naturally to fit the body change. Keep the same people and scene elements. Do not introduce any person or object. Keep unrelated physical features unchanged. The face of the edited person may change.'};p.write_text(json.dumps(cfg,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
for name in files[2:]:
 p=root/name;s=p.read_text(encoding='utf-8');s=s.replace('v5.1555','v5.1556');
 if name=='AGENTS.md':s=s.replace('Una instrucción que no pide una postura nueva no sustituye el resto de la imagen.', 'Una instrucción que no pide una postura nueva no sustituye el resto de la imagen, salvo cambios fuertes del cuerpo completo: el usuario autorizó el 2026-12-13 ajustar también encuadre/fondo para evitar costuras. La excepción exige persona completa medida y no se extiende a ropa, pelo, partes locales ni otras personas.')
 p.write_text(s,encoding='utf-8')
print('APPLIED v5.1556; baseline preserved in',out)

