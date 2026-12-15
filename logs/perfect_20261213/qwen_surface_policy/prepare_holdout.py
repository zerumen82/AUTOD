import json
from pathlib import Path
folder=Path('logs/perfect_20261213/qwen_surface_policy');v3=json.loads((folder/'experiment_v3.json').read_text(encoding='utf-8-sig'));v4=json.loads((folder/'experiment_v4.json').read_text(encoding='utf-8-sig'));v3['cases']=v4['cases'][72:];v3['repeat_indices']=[];v3['purpose']='Frozen v3 question on24 previously unused cases introduced in v4, to test consensus without changing either prompt.'
(folder/'experiment_v3_holdout.json').write_text(json.dumps(v3,indent=2,ensure_ascii=False),encoding='utf-8')
