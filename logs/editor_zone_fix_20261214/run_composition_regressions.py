import json,os,subprocess,sys,time
from pathlib import Path
root=Path.cwd()
out=root/'logs/editor_zone_fix_20261214/composition_regressions'
out.mkdir(parents=True,exist_ok=False)
env=dict(os.environ,HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',NO_ALBUMENTATIONS_UPDATE='1',CUDA_VISIBLE_DEVICES='-1',OMP_NUM_THREADS='4',MKL_NUM_THREADS='4',PYTHONPATH=str(root))
checks=['probe_editor_local_target_20261214.py','probe_editor_zone_delivery_budget_20261214.py','probe_editor_object_grounding_20261213.py','probe_editor_versatility_integrity_20261105.py','probe_editor_category_selector_20261113.py','probe_editor_category_camera_20261113.py','probe_editor_only_finish_20261113.py','probe_editor_barefoot_state_20261113.py','probe_editor_component_split_20261212.py','probe_editor_uncover_cover_20261212.py','probe_editor_target_zone_global_20261210.py','probe_editor_remove_skip_focal_20261211.py','probe_editor_direct_removal_gate_20261211.py','probe_editor_compound_fast_dispatch.py','probe_editor_viewpoint_dispatch.py','probe_editor_body_destruction_20261110.py','probe_faceswap_preview_callbacks_20261213.py']
report=[]
checks=[n for n in checks if n in ['probe_editor_local_target_20261214.py','probe_editor_zone_delivery_budget_20261214.py','probe_editor_barefoot_state_20261113.py','probe_editor_component_split_20261212.py','probe_editor_direct_removal_gate_20261211.py','probe_editor_body_destruction_20261110.py']]
for name in checks:
    started=time.monotonic()
    with (out/(name+'.txt')).open('w',encoding='utf-8') as stream:
        result=subprocess.run([sys.executable,'-u','diagnostics/run_editor_contract_cpu.py',str(Path('diagnostics')/name)],env=env,stdout=stream,stderr=subprocess.STDOUT,timeout=300)
    row={'probe':name,'exit_code':result.returncode,'seconds':round(time.monotonic()-started,2)}
    report.append(row)
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(row),flush=True)
sys.exit(1 if any(row['exit_code'] for row in report) else 0)

