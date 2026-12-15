import sys,json
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from roop.img_editor.img_editor_manager import ImgEditorManager
for text in ['Change the uniform to burgundy','Change the astronaut suit to blue','Haz la ropa de cuadros azules','Make the dress red silk','Haz el traje azul y sin mangas','Make the uniform pink corduroy','Cambia el uniforme a burdeos','Make the jacket cerulean','Ponle el pelo rojo']:
 print(json.dumps(dict(prompt=text,scope=ImgEditorManager._requested_change_scope(text),clauses=ImgEditorManager._instruction_clauses(text)),ensure_ascii=False))
