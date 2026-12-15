"""Measure generic semantic concepts with the already installed sentence encoder."""
import os,sys,json,time
from pathlib import Path
os.environ['HF_HUB_OFFLINE']='1';os.environ['TRANSFORMERS_OFFLINE']='1'
root=Path(__file__).resolve().parents[2];sys.path.insert(0,str(root))
import numpy as np
import torch
from sentence_transformers import SentenceTransformer
from roop.img_editor.nlp.semantic_analyzer import _resolve_semantic_model
from roop.img_editor.img_editor_manager import ImgEditorManager

torch.set_num_threads(4)
folder=root/'logs/perfect_20261213/qwen_surface_policy'
concepts={
 'color':['A color or a shade.','A hue, saturation or lightness.','The color appearance of a surface.'],
 'material':['A physical substance or material.','The fabric or fiber an object is made from.','The material used to manufacture an object.'],
 'finish':['The surface finish, shine or transparency.','The way a surface reflects or transmits light.','An optical coating or surface texture.'],
 'pattern':['A decorative pattern or spatial design.','A texture, print or ornament.'],
 'shape':['An object shape, dimensions or construction.','The size, form, pose or point of view.']
}
(folder/'property_concepts.json').write_text(json.dumps(concepts,indent=2),encoding='utf-8')
model_ref,_=_resolve_semantic_model();started=time.monotonic();model=SentenceTransformer(model_ref,device='cpu',local_files_only=True);load=time.monotonic()-started
anchors=[(name,text) for name,descriptions in concepts.items() for text in descriptions]
vectors=model.encode([text for _,text in anchors],normalize_embeddings=True)
reports=[]
for path in [folder/'v4/report.json',folder/'consensus_holdout/report.json']:
 data=json.loads(path.read_text(encoding='utf-8'))
 for row in data['rows']:
  if row.get('repeat'):continue
  goals=row.get('result',row.get('extraction',{})).get('color_goals',[])
  for goal in goals:
   if goal and goal not in reports:reports.append(goal)
goals=reports;embeddings=model.encode(goals,normalize_embeddings=True)
result=[]
for goal,embedding in zip(goals,embeddings):
 values=embedding@vectors.T;scores={name:float(max(values[i] for i,(category,_) in enumerate(anchors) if category==name)) for name in concepts}
 result.append(dict(goal=goal,scores=scores,color_margin=scores['color']-max(value for name,value in scores.items() if name!='color')))
report=dict(model_ref=model_ref,model_load_seconds=load,concepts=concepts,rows=result)
(folder/'semantic_goal_scores.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
print('LOAD_SECONDS',round(load,3),flush=True)
for row in result:print(json.dumps(row,ensure_ascii=False),flush=True)
