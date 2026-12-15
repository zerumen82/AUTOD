import ast,difflib,hashlib,json,pathlib
root=pathlib.Path(__file__).resolve().parents[2]
work=root/'logs/fix_all_20261213'
candidate=work/'manager_candidate.py'
text=candidate.read_text(encoding='utf-8-sig')
ast.parse(text)
# Restore imports whose effects are required before inference.
for name in ['roop/analyser.py','roop/batch_processor.py','roop/processors/Enhance_GFPGAN.py']:
    p=root/name;s=p.read_text(encoding='utf-8-sig')
    line='import roop.globals  # noqa: F401  # initialize config and console encoding\n'
    s=s.replace(line, '')
    if 'import roop.globals' not in s:
        parsed=ast.parse(s)
        offset=parsed.body[0].end_lineno if parsed.body and isinstance(parsed.body[0],ast.Expr) and isinstance(parsed.body[0].value,ast.Constant) and isinstance(parsed.body[0].value.value,str) else 0
        lines=s.splitlines(keepends=True)
        lines.insert(offset,line)
        s=''.join(lines)
    p.write_text(s,encoding='utf-8',newline='\n')
(root/'roop/img_editor/img_editor_manager.py').write_text(text,encoding='utf-8',newline='\n')
client_candidate=work/'client_candidate.py'
if client_candidate.exists():
    client_text=client_candidate.read_text(encoding='utf-8-sig')
    ast.parse(client_text)
    (root/'roop/img_editor/flux_edit_comfy_client.py').write_text(client_text,encoding='utf-8',newline='\n')
# Apply prepared documentation/version changes only against their reviewed base.
doc_manifest=work/'prepared/manifest.json'
if doc_manifest.exists():
    for row in json.loads(doc_manifest.read_text(encoding='utf-8')):
        rel=pathlib.Path(row['path'])
        if rel.is_absolute() or '..' in rel.parts or rel.parts[0].startswith('.'):
            raise ValueError('Unsafe prepared document path')
        destination=root/rel
        data=(work/'prepared'/rel).read_bytes()
        current=destination.read_bytes() if destination.exists() else None
        if current==data:continue
        sha=hashlib.sha256(current).hexdigest() if current is not None else None
        # A previous application may have restored native newline/BOM.
        if current is not None and current.decode('utf-8-sig').replace('\r\n','\n')==data.decode('utf-8-sig').replace('\r\n','\n'):
            continue
        if sha!=row['before']:raise RuntimeError('Document changed since preparation: '+str(rel))
        destination.parent.mkdir(parents=True,exist_ok=True)
        destination.write_bytes(data)
# Keep original encoding and line endings; avoid full-file changes from lint.
manifest=json.loads((work/'baseline_manifest.json').read_text(encoding='utf-8'))
changed=[]
for name,oldsha in manifest.items():
    p=root/name
    if p.suffix not in ('.py','.md','.json') or not p.exists():continue
    data=p.read_bytes()
    if hashlib.sha256(data).hexdigest()==oldsha:continue
    baseline=(work/'before'/name).read_bytes()
    text=data.decode('utf-8-sig').replace('\r\n','\n')
    old_lines=baseline.decode('utf-8-sig').replace('\r\n','\n').splitlines(keepends=True)
    lines=text.splitlines(keepends=True)
    for tag,a,b,c,d in reversed(list(difflib.SequenceMatcher(None,old_lines,lines,autojunk=False).get_opcodes())):
        if tag in ('insert','replace'):
            lines[c:d]=[line.rstrip()+'\n' for line in lines[c:d]]
    text=''.join(lines)
    newline='\r\n' if baseline.count(b'\r\n')>baseline.count(b'\n')/2 else '\n'
    encoded=text.replace('\n',newline).encode('utf-8')
    if baseline.startswith(b'\xef\xbb\xbf'):encoded=b'\xef\xbb\xbf'+encoded
    p.write_bytes(encoded);changed.append(name)
print('PREPARED_REPAIRS_APPLIED',len(changed))
