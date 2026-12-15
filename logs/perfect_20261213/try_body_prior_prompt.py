"""Replay the known prior prompt with the approved full-frame delivery policy."""
import os,sys,runpy,json
from pathlib import Path
from unittest.mock import patch
from PIL import Image
os.environ['HF_HUB_OFFLINE']='1';os.environ['TRANSFORMERS_OFFLINE']='1'
sys.path.insert(0,str(Path.cwd()))
from roop.img_editor.img_editor_manager import ImgEditorManager
meta=json.loads(Image.open('ui/tob/ComfyUI/output/FastEdit_01697_.png').info['prompt'])
prior=next(v['inputs']['prompt'] for v in meta.values() if 'prompt' in v.get('inputs',{}))
print('PRIOR_PROMPT',prior,flush=True)
original=ImgEditorManager._compose_generation_prompt

def compose(self,user_prompt,**kwargs):
 return prior if kwargs.get('body_reframe') else original(self,user_prompt,**kwargs)

sys.argv=['diagnostics/verify_editor_repairs_real_20261213.py','--tag','body_frame_prior_prompt_v51556','--cases','body']
with patch.object(ImgEditorManager,'_compose_generation_prompt',compose):
 runpy.run_path(sys.argv[0],run_name='__main__')
