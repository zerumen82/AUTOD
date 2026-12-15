"""A/B: preserve prior concise body prompt, explicitly permit required reframing."""
import os,sys,runpy,copy
from pathlib import Path
from unittest.mock import patch
os.environ['HF_HUB_OFFLINE']='1';os.environ['TRANSFORMERS_OFFLINE']='1'
sys.path.insert(0,str(Path.cwd()))
from roop.img_editor.element_selection import load_settings
settings=copy.deepcopy(load_settings())
settings['edit']['body_frame_policy']['prompt_template']='Instruction: {instruction}. Keep the same room, objects and lighting. Preserve existing clothing, accessories and all unrequested details. The framing may adjust only as required by the instruction. The face of the edited person may change. Apply the requested change as completely, strongly and obviously as possible.'
sys.argv=['diagnostics/verify_editor_repairs_real_20261213.py','--tag','body_frame_preserve_scene_v51556','--cases','body']
with patch('roop.img_editor.element_selection.load_settings',return_value=settings):
 runpy.run_path(sys.argv[0],run_name='__main__')
