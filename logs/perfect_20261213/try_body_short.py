"""Real short-instruction A/B; no production configuration change."""
import os,sys,runpy,copy
from pathlib import Path
from unittest.mock import patch
os.environ['HF_HUB_OFFLINE']='1';os.environ['TRANSFORMERS_OFFLINE']='1'
sys.path.insert(0,str(Path.cwd()))
from roop.img_editor.element_selection import load_settings
settings=copy.deepcopy(load_settings())
settings['edit']['body_frame_policy']['prompt_template']='Instruction: {instruction}. Preserve the existing clothing, accessories and all other unrequested details. Allow natural adjustments to the framing only as needed for this body change.'
sys.argv=['diagnostics/verify_editor_repairs_real_20261213.py','--tag','body_frame_short_v51556','--cases','body']
with patch('roop.img_editor.element_selection.load_settings',return_value=settings):
 runpy.run_path(sys.argv[0],run_name='__main__')
