from pathlib import Path
p=Path('diagnostics/probe_editor_body_frame_policy_20261213.py');s=p.read_text(encoding='utf-8');s=s.replace('branch = min(candidates, key=lambda node: node.end_lineno - node.lineno)','branch = max(candidates, key=lambda node: node.end_lineno - node.lineno)');p.write_text(s,encoding='utf-8')
p=Path('diagnostics/probe_qwen_surface_properties_real_20261213.py');s=p.read_text(encoding='utf-8');s=s.replace('# noqa: F401 -- prepares Windows DLL path','# noqa: E402, F401 -- prepares Windows DLL path');s=s.replace('from llama_cpp import Llama, LlamaGrammar\n','from llama_cpp import Llama, LlamaGrammar  # noqa: E402 -- root and offline setup precede local imports\n');p.write_text(s,encoding='utf-8')
p=Path('diagnostics/prototype_qwen_color_recomposition_20261213.py');s=p.read_text(encoding='utf-8');lines=s.splitlines();active=False
for i,line in enumerate(lines):
 if line.startswith('sys.path.insert'):active=True
 elif active and (line.startswith('import ') or line.startswith('from ')):
  lines[i]=line+'  # noqa: E402 -- project root and offline setup'
 elif active and line and not line.startswith(('import ','from ')):
  break
p.write_text('\n'.join(lines)+'\n',encoding='utf-8')
