from pathlib import Path
p=Path('roop/img_editor/img_editor_manager.py');s=p.read_text(encoding='utf-8')
a='''        threshold = float(load_settings()["edit"]["body_frame_policy"]["face_duplicate_iou"])
''';b='''        edit_settings = load_settings()["edit"]
        threshold = float(edit_settings["body_frame_policy"]["face_duplicate_iou"])
        minimum_side = float(edit_settings["regenerated_face_min_side_px"])
        if not np.isfinite(minimum_side) or minimum_side <= 0:
            raise ValueError("Invalid regenerated face minimum side")
'''
assert s.count(a)==1;s=s.replace(a,b)
a='''            boxes.append([x1, y1, x2-x1, y2-y1])
''';b='''            if min(x2-x1, y2-y1) < minimum_side:
                continue
            boxes.append([x1, y1, x2-x1, y2-y1])
''';assert s.count(a)==1;s=s.replace(a,b);p.write_text(s,encoding='utf-8')
