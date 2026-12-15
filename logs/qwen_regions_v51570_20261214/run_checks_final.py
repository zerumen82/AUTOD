import json,os,subprocess,sys,time
from pathlib import Path
root=Path.cwd()
out=root/'logs/qwen_regions_v51570_20261214/regressions_final'
env=dict(os.environ,NO_ALBUMENTATIONS_UPDATE='1',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',CUDA_VISIBLE_DEVICES='-1',OMP_NUM_THREADS='4',MKL_NUM_THREADS='4',PYTHONPATH=str(root))
checks=["probe_qwen_regions_20261214.py","probe_qwen_client_contracts_20261214.py","probe_editor_selection_contract_20261019.py","probe_editor_selection_body_regime_20261021.py","probe_editor_selection_ui_contract_20261019.py","probe_editor_barefoot_state_20261113.py","probe_editor_local_target_20261214.py","probe_editor_zone_delivery_budget_20261214.py","probe_editor_versatility_integrity_20261105.py","probe_editor_uncover_cover_20261212.py","probe_faceswap_preview_callbacks_20261213.py","probe_faceswap_grain_guard_20261204.py","probe_gen_default_engine_20261018.py","probe_animate_audit_20261202.py","probe_ltx2_audio_contract_20261110.py","probe_enhance_audit_20261202.py","probe_comfy_memory_config_20261213.py"]
report=[]
for name in checks:
    started=time.monotonic()
    with (out/(name+'.txt')).open('w',encoding='utf-8') as stream:
        try:
            result=subprocess.run([sys.executable,'-u','diagnostics/run_editor_contract_cpu.py',str(Path('diagnostics')/name)],env=env,stdout=stream,stderr=subprocess.STDOUT,timeout=240)
            row={'probe':name,'exit_code':result.returncode,'seconds':round(time.monotonic()-started,2)}
        except subprocess.TimeoutExpired:
            row={'probe':name,'exit_code':'timeout','seconds':round(time.monotonic()-started,2)}
    report.append(row)
    (out/'cpu_report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(row),flush=True)
sys.exit(1 if any(row['exit_code'] for row in report) else 0)
