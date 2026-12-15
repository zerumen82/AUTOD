from pathlib import Path
p=Path('diagnostics/probe_editor_body_frame_policy_20261213.py');s=p.read_text(encoding='utf-8')
a='''  candidates=[node for node in ast.walk(tree) if isinstance(node,ast.If) and ast.unparse(node.test)=='body_full_frame' and node.body and isinstance(node.body[0],ast.Assign) and ast.unparse(node.body[0])=='retry_prompt = fast_prompt']
  self.assertTrue(candidates)
  branch=candidates[0]
  self.assertTrue(branch.orelse and isinstance(branch.orelse[0],ast.If))
  self.assertEqual(ast.unparse(branch.orelse[0].test),'added_face')
'''
b='''  candidates=[node for node in ast.walk(tree) if isinstance(node,ast.If) and ast.unparse(node.test) in ('body_full_frame','added_face') and any(isinstance(child,ast.If) and ast.unparse(child.test)=='ghost' for child in ast.walk(node)) and any(isinstance(child,ast.Assign) and any(isinstance(target,ast.Name) and target.id=='retry_prompt' for target in child.targets) for child in ast.walk(node))]
  self.assertTrue(candidates)
  branch=min(candidates,key=lambda node:node.end_lineno-node.lineno)
  module=ast.fix_missing_locations(ast.Module(body=[branch],type_ignores=[]))
  for ghost in (False,True):
   namespace=dict(body_full_frame=True,added_face=False,ghost=ghost,fast_prompt='approved reframe prompt',edit_text='Make the person taller',prompt_authority=True,authority_facts={'pose':False},print=lambda *args,**kwargs:None)
   exec(compile(module,'real_retry_branch','exec'),namespace)
   self.assertEqual(namespace['retry_prompt'],namespace['fast_prompt'])
'''
assert s.count(a)==1;s=s.replace(a,b);p.write_text(s,encoding='utf-8')
p=Path('diagnostics/probe_qwen_surface_properties_real_20261213.py');s=p.read_text(encoding='utf-8').replace('from roop.img_editor import prompt_rewriter\n','from roop.img_editor import prompt_rewriter  # noqa: F401 -- prepares Windows DLL path\n');p.write_text(s,encoding='utf-8')
