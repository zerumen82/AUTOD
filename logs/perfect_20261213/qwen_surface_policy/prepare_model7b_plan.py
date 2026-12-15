import json,urllib.request
from pathlib import Path
url='https://huggingface.co/api/models/Qwen/Qwen2.5-7B-Instruct-GGUF?blobs=true'
with urllib.request.urlopen(url,timeout=20) as response:data=json.load(response)
names=['qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf','qwen2.5-7b-instruct-q4_k_m-00002-of-00002.gguf']
files=[]
for item in data['siblings']:
 if item['rfilename'] in names:files.append(dict(filename=item['rfilename'],size=item.get('size'),lfs=item.get('lfs')))
assert len(files)==2
plan=dict(status='pending_explicit_user_approval',repo_id=data['id'],revision=data['sha'],files=files,total_bytes=sum(item['size'] for item in files),local_dir='models/llm/qwen2.5-7b-instruct',runtime='existing llama-cpp-python 0.3.4; test compatibility without updating packages',gpu_layers=0,context_size=2048,threads=4,network='download weights only; inference remains local',benchmark='same frozen negative/positive sets, record memory and elapsed time before production routing')
Path('logs/perfect_20261213/qwen_surface_policy/model7b_plan.json').write_text(json.dumps(plan,indent=2),encoding='utf-8');print(json.dumps(plan,indent=2))
