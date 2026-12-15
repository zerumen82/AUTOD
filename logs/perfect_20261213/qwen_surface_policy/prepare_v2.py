import json
from pathlib import Path
folder=Path('logs/perfect_20261213/qwen_surface_policy');cfg=json.loads((folder/'experiment.json').read_text(encoding='utf-8-sig'))
cfg['system_prompt']='Read the complete image-editing instruction in its original language. First restate ONLY the explicitly requested changes in one brief English sentence as requested_change; statements describing the input and constraints to keep things unchanged are not changes. Then classify ALL requested properties. color means a definite requested hue, saturation or lightness change on existing surfaces. material means physical material, surface finish or optical properties. pattern means texture, printed design or spatial pattern. geometry means shape, size, anatomy, pose or camera view. content means adding, removing or replacing entities or changing the scene. other means any other requested change. Multiple changed properties require multiple categories. Apply the same definitions in every language and when multiple existing targets are named. Preserve negation. Do not invent a material change from a description of the current material. Do not infer a color goal from a vague stylistic, evaluative or temperature instruction with multiple plausible meanings: mark uncertain=true instead. If the requested changes cannot be identified unambiguously, uncertain must be true. Return only the specified JSON.'
schema=cfg['schema'];schema['properties']={'requested_change':{'type':'string','minLength':1},**schema['properties']};schema['required']=['requested_change','changes','uncertain'];cfg['max_tokens']=160
cfg['cases'] += [
 {'prompt':'Change the table finish to satin blue','only_color':False},
 {'prompt':'Paint the wooden frame sage, keeping its grain','only_color':True},
 {'prompt':'Cambia el color de la piel a oliva sin alterar su textura','only_color':True},
 {'prompt':'Make the image warm','only_color':False},
 {'prompt':'Warm up the white balance of the photo','only_color':True},
 {'prompt':'Turn the daytime scenery into night','only_color':False},
 {'prompt':'Haz el vestido azul y con brillos','only_color':False},
 {'prompt':'Only make the bag maroon; keep its leather material','only_color':True},
 {'prompt':'Change the plain jeans to denim with blue flowers','only_color':False},
 {'prompt':'Haz el traje azul y sin mangas','only_color':False},
 {'prompt':'Add black gloves','only_color':False},
 {'prompt':'Make the hat a darker shade of its current color','only_color':True}
]
(folder/'experiment_v2.json').write_text(json.dumps(cfg,indent=2,ensure_ascii=False),encoding='utf-8')
p=Path('diagnostics/probe_qwen_surface_properties_real_20261213.py');s=p.read_text(encoding='utf-8');s=s.replace('import os,sys,json,time,statistics','import os,sys,json,time,statistics,argparse')
s=s.replace("out=root/'logs/perfect_20261213/qwen_surface_policy'\nexperiment=json.loads((out/'experiment.json').read_text(encoding='utf-8-sig'))", "parser=argparse.ArgumentParser();parser.add_argument('--experiment',type=Path,default=root/'logs/perfect_20261213/qwen_surface_policy/experiment.json');parser.add_argument('--out',type=Path,default=root/'logs/perfect_20261213/qwen_surface_policy');args=parser.parse_args()\nout=args.out;out.mkdir(parents=True,exist_ok=True)\nexperiment=json.loads(args.experiment.read_text(encoding='utf-8-sig'))")
p.write_text(s,encoding='utf-8')
