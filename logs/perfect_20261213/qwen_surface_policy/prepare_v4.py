import json
from pathlib import Path
folder=Path('logs/perfect_20261213/qwen_surface_policy');cfg=json.loads((folder/'experiment_v3.json').read_text(encoding='utf-8-sig'))
cfg['system_prompt']='Extract the requested edit goals from the entire instruction, in its original language. color_goals must contain the exact words specifying definite requested colors or hue/saturation/lightness goals. noncolor_goals must contain the exact words of EVERY other requested change, including any change to material, finish, opacity, texture, pattern, shape, garment cut, anatomy, pose, view, content or scene. A material or shape qualifier describing a requested new state is an additional goal, not a color. Do not ignore a goal because a color is also requested. Descriptions of the current state and instructions to preserve it are not changes. Copy goal text verbatim from the user; do not translate or explain it. Arrays may be empty. Set uncertain=true for vague instructions with multiple plausible meanings or without a definite color goal. Return only JSON with color_goals, noncolor_goals, uncertain.'
cfg['schema']={'type':'object','properties':{'color_goals':{'type':'array','items':{'type':'string','minLength':1}},'noncolor_goals':{'type':'array','items':{'type':'string','minLength':1}},'uncertain':{'type':'boolean'}},'required':['color_goals','noncolor_goals','uncertain'],'additionalProperties':False}
cfg['decision_mode']='goal_extraction';cfg['max_tokens']=144
cfg['cases'] += [
 {'prompt':'Change the blue linen coat to orange suede','only_color':False},
 {'prompt':'Keep the linen material and make the blue coat orange','only_color':True},
 {'prompt':'Turn the curtains crimson damask','only_color':False},
 {'prompt':'Recolor the existing damask curtains crimson without changing the woven design','only_color':True},
 {'prompt':'Make the scarf green wool','only_color':False},
 {'prompt':'The scarf is wool. Keep it wool and change only its color to green','only_color':True},
 {'prompt':'Change the wall to glossy turquoise tiles','only_color':False},
 {'prompt':'Change the turquoise wall to terracotta, preserving the existing plaster and geometry','only_color':True},
 {'prompt':'Make the dress purple and pleated','only_color':False},
 {'prompt':'Make the pleated dress purple and keep its existing pleats','only_color':True},
 {'prompt':'Haz la chaqueta azul de cuero brillante','only_color':False},
 {'prompt':'Deja el cuero brillante y cambia solo el color de la chaqueta a azul','only_color':True},
 {'prompt':'Put a checkered red pattern on the jacket','only_color':False},
 {'prompt':'Make the jacket red without adding a pattern','only_color':True},
 {'prompt':'Make the uniform blue and cropped at the waist','only_color':False},
 {'prompt':'Make the uniform navy and keep its length unchanged','only_color':True},
 {'prompt':'Change the statue to bronze metal','only_color':False},
 {'prompt':'Only change the statue color to a bronze hue, keeping its original stone material','only_color':True},
 {'prompt':'Haz la camisa amarilla y quita las mangas','only_color':False},
 {'prompt':'Haz la camisa amarilla sin quitar las mangas','only_color':True},
 {'prompt':'Give the silver helmet a scratched black finish','only_color':False},
 {'prompt':'Make the helmet black and keep its existing scratches','only_color':True},
 {'prompt':'Make the photograph darker and blur the background','only_color':False},
 {'prompt':'Darken the photograph without blurring anything','only_color':True}
]
cfg['repeat_indices']=[0,12,14,53,57,72,73]
(folder/'experiment_v4.json').write_text(json.dumps(cfg,indent=2,ensure_ascii=False),encoding='utf-8')
p=Path('diagnostics/probe_qwen_surface_properties_real_20261213.py');s=p.read_text(encoding='utf-8')
needle='''            if experiment.get("decision_mode") == "binary":
'''
replacement='''            if experiment.get("decision_mode") == "goal_extraction":
                color_goals = data.get("color_goals")
                other_goals = data.get("noncolor_goals")
                valid = (
                    choice.get("finish_reason") == "stop"
                    and type(data.get("uncertain")) is bool
                    and isinstance(color_goals, list)
                    and isinstance(other_goals, list)
                    and all(isinstance(value, str) and value.strip() for value in color_goals + other_goals)
                    and all(value.casefold() in case["prompt"].casefold() for value in color_goals)
                )
                predicted = bool(valid and color_goals and not other_goals and not data["uncertain"])
            elif experiment.get("decision_mode") == "binary":
'''
assert s.count(needle)==1;s=s.replace(needle,replacement);p.write_text(s,encoding='utf-8')
