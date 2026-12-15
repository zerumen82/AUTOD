from pathlib import Path
import json
p=Path('config/editor_selection.json')
d=json.loads(p.read_text(encoding='utf-8'))
d['edit']['local_target_refinement']['group_small_components']=True
p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
p=Path('roop/img_editor/selected_region_edit.py')
s=p.read_text(encoding='utf-8')
point='    substantial = [p for p in parts if p["area"] >= min_share * total]\n'
new='''    min_native = settings.get("component_split_min_native_side", 0)
    if isinstance(min_native, bool) or not isinstance(min_native, int) or min_native < 0:
        raise ValueError("edit.component_split_min_native_side debe ser un entero no negativo")
'''
assert s.count(point)==1
s=s.replace(point,new+point)
point='    xs = [p["bbox"][0] for p in substantial]\n'
new='''    if any(min(p["bbox"][2:]) < min_native for p in substantial):
        print("[ImgEditor] Componentes pequeños: se conserva el contexto conjunto", flush=True)
        return [zone]
'''
assert s.count(point)==1
s=s.replace(point,new+point)
point='            settings["target_write_margin_fraction"] = local_target_settings["write_margin_fraction"]\n'
new='''            if local_target_settings["group_small_components"]:
                settings["component_split_min_native_side"] = int(settings["minimum_reference_side"])
'''
assert s.count(point)==1
s=s.replace(point,point+new)
p.write_text(s,encoding='utf-8')
p=Path('roop/img_editor/object_grounding.py')
s=p.read_text(encoding='utf-8').replace('or not isinstance(settings.get("restore_background", False), bool)):', 'or not isinstance(settings.get("restore_background", False), bool)\n                or not isinstance(settings.get("group_small_components", False), bool)):')
p.write_text(s,encoding='utf-8')
p=Path('diagnostics/probe_editor_local_target_20261214.py')
s=p.read_text(encoding='utf-8')
point='    def state_manager(self):\n'
new='''    def test_small_separated_components_keep_context_without_affecting_legacy_split(self):
        zone = np.zeros_like(self.seed)
        zone[50:100, 40:70] = True
        zone[170:220, 210:240] = True
        settings = dict(load_settings()['edit'])
        legacy = sre._split_zone_components(zone, settings)
        self.assertEqual(len(legacy), 2)
        settings['component_split_min_native_side'] = settings['minimum_reference_side']
        grouped = sre._split_zone_components(zone, settings)
        self.assertEqual(len(grouped), 1)
        np.testing.assert_array_equal(grouped[0], zone)

    def test_large_separated_components_still_split_with_local_context_policy(self):
        zone = np.zeros((600,600), dtype=bool)
        zone[40:180, 40:140] = True
        zone[350:490, 400:500] = True
        settings = dict(load_settings()['edit'])
        settings['component_split_min_native_side'] = settings['minimum_reference_side']
        self.assertEqual(len(sre._split_zone_components(zone, settings)), 2)

'''
assert s.count(point)==1
p.write_text(s.replace(point,new+point),encoding='utf-8')
