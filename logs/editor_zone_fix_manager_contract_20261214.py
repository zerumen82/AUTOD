from pathlib import Path
p=Path('diagnostics/probe_editor_local_target_20261214.py')
s=p.read_text(encoding='utf-8')
s=s.replace("ast.parse('def exercise(self):\\n    pass')", "ast.parse('def exercise(self, described, pass_budget, passes_used, max_passes, img, prompt_raw, prompt):\\n    pass')")
s=s.replace("result = scope['exercise'](manager)", "result = scope['exercise'](manager, **{key: scope[key] for key in ('described', 'pass_budget', 'passes_used', 'max_passes', 'img', 'prompt_raw', 'prompt')})")
p.write_text(s,encoding='utf-8')
