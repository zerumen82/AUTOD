"""Real A/B of source anchoring; sampling override is diagnostic, not production."""
import os,sys,runpy
from pathlib import Path
from unittest.mock import patch
os.environ['HF_HUB_OFFLINE']='1';os.environ['TRANSFORMERS_OFFLINE']='1'
sys.path.insert(0,str(Path.cwd()))
from roop.img_editor.img_editor_manager import ImgEditorManager
original=ImgEditorManager._measured_sampling

def sampling(self,kind):
 recipe=original(kind)
 if kind=='surface':recipe={**recipe,'denoise':.85}
 return recipe

sys.argv=['diagnostics/verify_editor_repairs_real_20261213.py','--tag','body_frame_denoise85_v51556','--cases','body']
with patch.object(ImgEditorManager,'_measured_sampling',sampling):
 runpy.run_path(sys.argv[0],run_name='__main__')
