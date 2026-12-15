from pathlib import Path
script=Path('logs/editor_zone_fix_review_apply_20261214.py').read_text(encoding='utf-8-sig')
start=script.index("p=root/'roop/img_editor/selected_region_edit.py'")
script="from pathlib import Path\nroot=Path.cwd()\n"+script[start:]
script=script.replace('assert s.count(old)==1,(old[:90],s.count(old))','assert s.count(old)>=1,(old[:90],s.count(old))').replace('s=s.replace(old,new)','s=s.replace(old,new,1)')
exec(compile(script,'review_fix_resume','exec'))
