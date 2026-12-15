from pathlib import Path
p=Path('roop/img_editor/selected_region_edit.py')
s=p.read_text(encoding='utf-8')
point='    min_share, max_components, min_gain = _component_split_policy(settings)\n'
assert s.count(point)==1
s=s.replace(point,'    settings = selection.load_settings()["edit"] if settings is None else settings\n'+point)
p.write_text(s,encoding='utf-8')
p=Path('diagnostics/probe_editor_local_target_20261214.py')
s=p.read_text(encoding='utf-8')
point='        self.assertEqual(len(legacy), 2)\n'
assert s.count(point)==1
s=s.replace(point,point+'        self.assertEqual(len(sre._split_zone_components(zone)), 2)\n')
p.write_text(s,encoding='utf-8')
