import json
from pathlib import Path
folder=Path('logs/perfect_20261213/qwen_surface_policy');cfg=json.loads((folder/'experiment_v2.json').read_text(encoding='utf-8-sig'))
cfg['system_prompt']='You are a conservative semantic gate for a photo editor. Read the complete user instruction in its language. Set color_only=true ONLY when changing hue, saturation or lightness of existing target surfaces, while preserving all source geometry, material, texture, pattern, entities, pose and viewpoint, would completely satisfy EVERY explicitly requested change. Any requested alteration to those other properties makes color_only=false. Do not invent extra changes. Constraints to preserve a property and descriptions of the current material are not requests to change them. Several existing targets may all receive color changes without changing their materials or identity. If the intended color goal is not definite, or the instruction has multiple plausible stylistic, evaluative or temperature meanings, set uncertain=true and color_only=false. Return only JSON with color_only and uncertain.'
cfg['schema']={'type':'object','properties':{'color_only':{'type':'boolean'},'uncertain':{'type':'boolean'}},'required':['color_only','uncertain'],'additionalProperties':False}
cfg['decision_mode']='binary';cfg['max_tokens']=48
cfg['cases'] += [
 {'prompt':'Change the metal knob to matte gold','only_color':False},
 {'prompt':'Make the uniform pink corduroy','only_color':False},
 {'prompt':'Swap the helmet for a red hat','only_color':False},
 {'prompt':'Paint the helmet black and keep its existing gloss','only_color':True},
 {'prompt':'Reduce only the saturation of the uniform','only_color':True},
 {'prompt':'The red silk dress must become blue; keep its silk and cut','only_color':True},
 {'prompt':'Haz el traje azul bordado','only_color':False},
 {'prompt':'Make the fabric blue and shiny','only_color':False},
 {'prompt':'Recolor the existing blue velvet charcoal, preserving the velvet','only_color':True},
 {'prompt':'Make the eyes amber','only_color':True},
 {'prompt':'Make the eyes larger and amber','only_color':False},
 {'prompt':'Remove the blue paint stains from the fabric','only_color':False},
 {'prompt':'Remove the blue color cast from the photo','only_color':True},
 {'prompt':'Make the scenery less blue without moving anything','only_color':True},
 {'prompt':'Haz el vestido azul y transparente','only_color':False},
 {'prompt':'Deja el satinado como esta y cambia solo el color a verde','only_color':True}
]
cfg['repeat_indices']=[0,12,16,38,41,44]
(folder/'experiment_v3.json').write_text(json.dumps(cfg,indent=2,ensure_ascii=False),encoding='utf-8')
p=Path('diagnostics/probe_qwen_surface_properties_real_20261213.py');s=p.read_text(encoding='utf-8')
a="   valid=choice.get('finish_reason')=='stop' and type(data.get('uncertain')) is bool and isinstance(data.get('changes'),list) and bool(data['changes']) and all(isinstance(v,str) for v in data['changes'])\n   predicted=bool(valid and not data['uncertain'] and set(data['changes'])=={'color'})"
b="   if experiment.get('decision_mode')=='binary':\n    valid=choice.get('finish_reason')=='stop' and type(data.get('uncertain')) is bool and type(data.get('color_only')) is bool\n    predicted=bool(valid and not data['uncertain'] and data['color_only'])\n   else:\n    valid=choice.get('finish_reason')=='stop' and type(data.get('uncertain')) is bool and isinstance(data.get('changes'),list) and bool(data['changes']) and all(isinstance(v,str) for v in data['changes'])\n    predicted=bool(valid and not data['uncertain'] and set(data['changes'])=={'color'})"
assert s.count(a)==1;s=s.replace(a,b);p.write_text(s,encoding='utf-8')
