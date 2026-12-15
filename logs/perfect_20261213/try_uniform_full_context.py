"""A/B hypothesis: retain full photographic context while keeping the local paste."""
import os,sys,runpy
from pathlib import Path
from unittest.mock import patch
os.environ['HF_HUB_OFFLINE']='1';os.environ['TRANSFORMERS_OFFLINE']='1'
sys.path.insert(0,str(Path.cwd()))
from roop.img_editor.img_editor_manager import ImgEditorManager

def full_context(image, mask, *args, **kwargs):
 return image,mask,(0,0,*image.size)

sys.argv=['diagnostics/verify_editor_repairs_real_20261213.py','--tag','uniform_full_context_v51556','--cases','uniform']
with patch.object(ImgEditorManager,'_appearance_work_region',staticmethod(full_context)):
 runpy.run_path(sys.argv[0],run_name='__main__')
