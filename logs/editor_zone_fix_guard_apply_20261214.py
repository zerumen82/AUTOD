from pathlib import Path
p=Path('roop/img_editor/selected_region_edit.py')
s=p.read_text(encoding='utf-8')
s=s.replace('def _body_destruction_metrics(original, edited, zone) -> dict:', 'def _body_destruction_metrics(original, edited, zone, write_support=None) -> dict:')
point='    # Mismo criterio a <=1024 px: coste acotado y medidas comparables.\n'
new='''    exterior_support = mask
    if write_support is not None:
        exterior_support = np.asarray(write_support, dtype=bool)
        if exterior_support.shape != before.shape[:2]:
            raise ValueError("El soporte de escritura no corresponde a la foto")

'''
assert s.count(point)==1
s=s.replace(point,new+point)
s=s.replace('''        mask_s = cv2.resize(mask.astype(np.uint8), size,
                            interpolation=cv2.INTER_NEAREST) > 0
    else:
        before_s, after_s, mask_s = before, after, mask''','''        mask_s = cv2.resize(mask.astype(np.uint8), size,
                            interpolation=cv2.INTER_NEAREST) > 0
        exterior_s = cv2.resize(exterior_support.astype(np.uint8), size,
                                interpolation=cv2.INTER_NEAREST) > 0
    else:
        before_s, after_s, mask_s = before, after, mask
        exterior_s = exterior_support''')
s=s.replace('    allowed = cv2.dilate(mask_s.astype(np.uint8), kernel) > 0','    allowed = cv2.dilate(exterior_s.astype(np.uint8), kernel) > 0')
s=s.replace('def _body_destruction_reason(original, edited, zone) -> str:', 'def _body_destruction_reason(original, edited, zone, write_support=None) -> str:')
s=s.replace('    metrics = _body_destruction_metrics(original, edited, zone)','    metrics = _body_destruction_metrics(original, edited, zone, write_support=write_support)')
old='''    destroyed = _body_destruction_reason(
        image, composed, write_limit & original_zone,
    )'''
assert s.count(old)==1
s=s.replace(old,'''    destroyed = _body_destruction_reason(
        image, composed, write_limit & original_zone,
        write_support=write_limit if target_query else None,
    )''')
p.write_text(s,encoding='utf-8')
p=Path('diagnostics/probe_editor_local_target_20261214.py')
s=p.read_text(encoding='utf-8').replace('import json\n','import ast\nimport copy\nimport json\n')
s=s.replace('from roop.img_editor.element_selection import load_settings','from roop.img_editor.element_selection import load_settings\nfrom roop.img_editor.img_editor_manager import ImgEditorManager')
point='    def state_manager(self):\n'
new='''    def test_external_guard_still_rejects_writes_outside_authorized_support(self):
        source = Image.new('RGB', (300, 300), (120, 120, 120))
        edited = np.asarray(source).copy()
        edited[:25, :25] = (20, 40, 200)
        reason = sre._body_destruction_reason(source, Image.fromarray(edited), self.seed, write_support=self.seed)
        self.assertIn('fuera de la zona', reason)

    def test_global_contradiction_keeps_candidate_with_false_compliance_and_budget(self):
        tree = ast.parse(Path('roop/img_editor/img_editor_manager.py').read_text(encoding='utf-8'))
        manager_class = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'ImgEditorManager')
        method = next(node for node in manager_class.body if isinstance(node, ast.FunctionDef) and node.name == '_generate_intelligent')
        branch = next(node for node in ast.walk(method) if isinstance(node, ast.If) and ast.unparse(node.test) == 'described is not None')
        function = ast.parse('def exercise(self):\\n    pass').body[0]
        function.body = [copy.deepcopy(branch), ast.Return(value=ast.Constant(None))]
        module = ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[]))
        source = self.image
        candidate = Image.new('RGB', source.size, (20, 40, 120))
        budget = {'used': 1, 'max': 2}
        calls = []
        def global_gate(*args):
            calls.append(args)
            return 'unlisted target'
        manager = SimpleNamespace(
            _last_instruction_compliance={'source': 'described_subject', 'local_target_confirmed': True},
            _measured_removal_left=global_gate,
        )
        scope = {'described': (candidate, 'OK', Image.fromarray(self.seed.astype(np.uint8)*255)), 'pass_budget': budget,
                 'passes_used': 0, 'max_passes': 2, 'img': source, 'prompt_raw': 'remove target', 'prompt': 'remove target'}
        exec(compile(module, 'real_manager_acceptance_branch', 'exec'), scope)
        result = scope['exercise'](manager)
        self.assertIs(result[0], candidate)
        self.assertFalse(manager._last_instruction_compliance['compliant'])
        self.assertIn('sin otra pasada', result[1])
        self.assertEqual(len(calls), 1)
        self.assertEqual(budget, {'used': 1, 'max': 2})

'''
assert s.count(point)==1
s=s.replace(point,new+point)
s=s.replace('from roop.img_editor.img_editor_manager import ImgEditorManager\n','')
p.write_text(s,encoding='utf-8')
