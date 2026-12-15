"""Inspect the uniform crop without loading neural models or using the GPU."""
from pathlib import Path
from PIL import Image
import json,sys
sys.path.insert(0,str(Path.cwd()))
from roop.img_editor.element_selection import load_settings
root=Path.cwd();out=root/'diagnostics/out/perfect_20261213/uniform_alignment';out.mkdir(exist_ok=True)
src=Image.open('diagnostics/out/editor_repairs_20261213/perfect_final/uniform_source.png').convert('RGB')
gen=Image.open('ui/tob/ComfyUI/output/FastEdit_01704_.png')
meta=json.loads(gen.info['prompt']);(out/'workflow.json').write_text(json.dumps(meta,indent=2),encoding='utf-8')
for key,value in meta.items():
 if 'prompt' in value.get('inputs',{}):print('PROMPT',value['inputs']['prompt'])
src.crop((0,176,512,600)).save(out/'crop_source.png');gen.convert('RGB').resize((512,424),Image.Resampling.LANCZOS).save(out/'crop_generated.png')
print('CONFIG',load_settings()['edit']['measured_contour'])
