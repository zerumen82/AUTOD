import json
from pathlib import Path
p=Path('config/editor_selection.json');cfg=json.loads(p.read_text(encoding='utf-8'));cfg['edit']['body_frame_policy']['prompt_template']='Instruction: {instruction}. Keep the same room, objects and lighting. Preserve existing clothing, accessories and all unrequested details. The framing may adjust only as required by the instruction. The face of the edited person may change. Apply the requested change as completely, strongly and obviously as possible.'
p.write_text(json.dumps(cfg,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
p=Path('diagnostics/probe_editor_body_frame_policy_20261213.py');s=p.read_text(encoding='utf-8');s=s.replace("self.assertIn('background may adjust',text)","self.assertIn('framing may adjust',text)")
needle=' def test_extra_or_absent_face_is_rejected(self):\n'
addition=''' def test_real_sized_badge_is_not_an_additional_face(self):
  faces=[SimpleNamespace(bbox=[211.855,41.159,274.149,124.696],det_score=.775),SimpleNamespace(bbox=[296.294,280.022,311.503,297.919],det_score=.247)]
  with patch.object(self.manager,'_detect_edit_faces',return_value=faces):self.assertTrue(self.manager._body_frame_has_one_face(self.image))
  with patch.object(self.manager,'_detect_edit_faces',return_value=faces[1:]):self.assertFalse(self.manager._body_frame_has_one_face(self.image))
'''
assert s.count(needle)==1;s=s.replace(needle,addition+needle);p.write_text(s,encoding='utf-8')
