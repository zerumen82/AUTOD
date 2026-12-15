import json,os,sys
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
os.environ['HF_HUB_OFFLINE']='1';os.environ['TRANSFORMERS_OFFLINE']='1'
from roop.img_editor.img_editor_manager import ImgEditorManager
m=ImgEditorManager()
for text in ['Make the astronaut taller','Change the astronaut suit to blue','Change the uniform to burgundy','Make her more muscular','Make her legs longer','Make the astronaut nude','Make the man thinner']:
 print(json.dumps(dict(text=text,facts=m._prompt_authority_facts(text,text),subjects=m._visual_subject_descriptions(text),parts=m._body_part_queries([text]),queries=m._subject_queries(text,text)),ensure_ascii=False),flush=True)
