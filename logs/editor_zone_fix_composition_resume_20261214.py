from pathlib import Path
script=Path('logs/editor_zone_fix_composition_apply_20261214.py').read_text(encoding='utf-8-sig')
start=script.index("p=Path('roop/img_editor/selected_region_edit.py')")
script="from pathlib import Path\n"+script[start:]
script=script.replace('assert s.count(point)==1,s.count(point)','assert s.count(point)==2,s.count(point)').replace('s=s.replace(point,new+point)','s=s.replace(point,new+point,1)')
exec(compile(script,'composition_apply_resume','exec'))
