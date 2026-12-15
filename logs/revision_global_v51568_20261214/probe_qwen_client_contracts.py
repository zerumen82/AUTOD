"""CPU reproductions against the real Qwen client; no model inference or HTTP."""
import io,json,sys
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
sys.path.insert(0,str(Path.cwd()))
from PIL import Image
from roop.img_editor.qwen_edit_comfy_client import QwenEditComfyClient
from roop.img_editor.edit_execution import begin_execution, end_execution, format_execution_status


def exercise(version, steps=8, cancel=False):
    captured={'posts':[],'uploaded_size':None,'workflow':None,'cancel_calls':0}
    image=Image.new('RGB',(101,77),(180,130,100))
    output=io.BytesIO(); Image.new('RGB',(128,96),(120,80,40)).save(output,'PNG')
    def post(url,**kwargs):
        captured['posts'].append({'url':url,'timeout':kwargs.get('timeout')})
        if url.endswith('/upload/image'):
            captured['uploaded_size']=list(Image.open(kwargs['files']['image'][1]).size)
            return SimpleNamespace(status_code=200,json=lambda:{'name':'renamed_by_server.png','subfolder':'isolated_review','type':'input'})
        captured['workflow']=kwargs['json']['prompt']
        return SimpleNamespace(status_code=200,json=lambda:{'prompt_id':'review'})
    def get(url,**kwargs):
        if '/history/' in url:
            data={'review':{'status':{'status_str':'success'},'outputs':{'out':{'images':[{'filename':'recorded.png','subfolder':'','type':'output'}]}}}}
            return SimpleNamespace(status_code=200,json=lambda:data)
        if '/view?' in url:
            return SimpleNamespace(status_code=200,content=output.getvalue())
        return SimpleNamespace(status_code=200,json=lambda:{})
    def cancelled():
        captured['cancel_calls']+=1
        return cancel
    client=QwenEditComfyClient(); client._loaded=True; client._qwen_version=version; client._model_paths=client.get_model_paths(version)
    with patch('roop.img_editor.qwen_edit_comfy_client.requests.post',side_effect=post),patch('roop.img_editor.qwen_edit_comfy_client.requests.get',side_effect=get),patch('roop.img_editor.qwen_edit_comfy_client.time.sleep'),patch('roop.img_editor.qwen_edit_comfy_client.time.time',return_value=12345):
        execution, token = begin_execution('qwen_edit')
        try:
            result,note=client.generate(image,'unlisted target edit',num_inference_steps=steps,seed=0,cancel_check=cancelled)
            captured['execution_models_recorded'] = len(execution.models)
            captured['formatted_execution_status'] = format_execution_status(execution, None, has_instruction=True)
        finally:
            end_execution(token)
    workflow=captured.pop('workflow')
    captured['mode']='CPU contract with simulated HTTP replies; not inference evidence'
    captured['variant']=version
    captured['input_size']=list(image.size)
    captured['returned_size']=list(result.image.size) if result else None
    captured['workflow_image_name']=workflow['1']['inputs']['image']
    sampler=next(n for n in workflow.values() if n['class_type']=='KSampler')
    captured['requested_steps']=steps
    captured['actual_workflow_steps']=sampler['inputs']['steps']
    captured['actual_workflow_seed']=sampler['inputs']['seed']
    return captured

rows=[exercise('qwen21',cancel=True),exercise('2511',steps=40)]
assert rows[0]['returned_size'] != rows[0]['input_size']
assert rows[0]['uploaded_size'] == [64,64]
assert rows[0]['workflow_image_name'] != 'isolated_review/renamed_by_server.png'
assert rows[0]['cancel_calls'] == 0 and len(rows[0]['posts'])==2
assert rows[1]['actual_workflow_steps']==8
assert rows[1]['actual_workflow_seed']!=0
assert rows[0]['execution_models_recorded'] == 0
p=Path('logs/revision_global_v51568_20261214/qwen_client_contract_findings.json')
p.write_text(json.dumps(rows,indent=2),encoding='utf-8')
print('REPRODUCED CONTRACT DEFECTS',json.dumps(rows),flush=True)
