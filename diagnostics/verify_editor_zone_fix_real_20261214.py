"""Real production renders for the approved local mask/context correction."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import urllib.request

os.environ['HF_HUB_OFFLINE'] = '1'
os.environ['TRANSFORMERS_OFFLINE'] = '1'
os.environ['NO_ALBUMENTATIONS_UPDATE'] = '1'
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
from PIL import Image
import torch
from roop.img_editor.img_editor_manager import ImgEditorManager


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--cases', nargs='+', required=True)
    args = parser.parse_args()
    root = Path('diagnostics/out/editor_zone_real_20261214')
    cases = {
        'latest': (root/'v51564/source.png', 'la mujer debe ir sin zapatos', 'clothing'),
        'first': (Path('diagnostics/out/editor_zone_fix_20261214/mask_controls/first_source.png'), 'la mujer debe ir sin zapatos', 'clothing'),
        'dog': (Path('img_editor/edit_1797112390.png'), 'elimina al perro', 'remove'),
        'helmet': (Path('diagnostics/out/editor_camera_neutral_20261110/before.png'), 'Remove the black helmet from the photo', 'remove'),
    }
    args.output.mkdir(parents=True, exist_ok=False)
    torch.set_num_threads(4)
    manager = ImgEditorManager()
    code_snapshot = {name: hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in ('roop/img_editor/selected_region_edit.py', 'roop/img_editor/object_grounding.py', 'roop/img_editor/img_editor_manager.py', 'config/editor_selection.json')}
    report = []
    try:
        for name in args.cases:
            with urllib.request.urlopen('http://127.0.0.1:8188/queue', timeout=5) as response:
                queue = json.load(response)
            if queue.get('queue_running') or queue.get('queue_pending'):
                raise RuntimeError('ComfyUI busy; no diagnostic submitted')
            path, prompt, scope = cases[name]
            source = Image.open(path).convert('RGB')
            source.save(args.output/(name+'_source.png'))
            started = time.monotonic()
            row = {'case': name, 'source': str(path), 'source_sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'prompt': prompt, 'scope': scope, 'seed': 424242, 'user_visual_acceptance': 'pending', 'code_snapshot': code_snapshot}
            print('CASE', name, flush=True)
            try:
                result, note, mask = manager.generate_intelligent(source, prompt, engine='auto', scope_hint=scope, seed=424242, use_semantic=False, use_rewriter=False, enhance_faces=False, auto_upscale=False, quality_mode=False)
                row['note'] = note
                row['compliance'] = manager._last_instruction_compliance
                if result is None:
                    raise RuntimeError('No image: '+str(note))
                result.save(args.output/(name+'.png'))
                row['result_size'] = list(result.size)
                if result.size == source.size:
                    changed = np.any(np.asarray(result) != np.asarray(source), axis=2)
                    row['changed_pixels'] = int(changed.sum())
                    yy, xx = np.nonzero(changed)
                    row['changed_bbox'] = [int(xx.min()), int(yy.min()), int(xx.max()+1), int(yy.max()+1)] if xx.size else None
                if mask is not None:
                    mask.save(args.output/(name+'_mask.png'))
            except Exception as error:
                row['error'] = type(error).__name__+': '+str(error)
                raise
            finally:
                row['seconds'] = round(time.monotonic()-started, 2)
                report.append(row)
                (args.output/'report.json').write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
                print('RESULT', json.dumps(row, ensure_ascii=False), flush=True)
    finally:
        manager._release_local_gpu_before_comfy()


if __name__ == '__main__':
    main()
