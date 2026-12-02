"""CPU regression: RAW follows translated/rotated face geometry; Editor ROI ceiling."""
from pathlib import Path
import json
import sys
import time

import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from roop.ProcessMgr import ProcessMgr  # noqa: E402
from roop.img_editor.img_editor_manager import ImgEditorManager  # noqa: E402


def main():
    out = ROOT / 'diagnostics/out' / f'detail_geometry_{time.time_ns()}'
    out.mkdir(parents=True)
    raw = cv2.imread(str(ROOT / 'testdata/test_face.webp'))
    assert raw is not None
    raw = cv2.resize(raw, (128, 128))
    base = np.full((400, 500, 3), 128, np.uint8)
    manager = ProcessMgr.__new__(ProcessMgr)
    rotation = cv2.getRotationMatrix2D((64, 64), 23, 1.0)
    results = []
    for dx, dy in ((70, 80), (220, 180)):
        inverse = rotation.copy()
        inverse[:, 2] += (dx, dy)
        matrix = cv2.invertAffineTransform(inverse)
        mask = cv2.warpAffine(np.ones((128, 128), np.float32), inverse, (500, 400))
        result = manager._reinject_raw_detail(base, raw, mask, aligned_matrix=matrix, aligned_shape=raw.shape)
        assert np.array_equal(result[mask == 0], base[mask == 0])
        assert np.count_nonzero(result != base) > 100
        results.append(result)
    shift_error = np.abs(results[0][40:240, 30:230].astype(float) - results[1][140:340, 180:380]).mean()
    print('Translation interpolation error:', shift_error)
    assert shift_error < 0.1, 'Detail must move with face, not frame coordinates'
    assert np.array_equal(manager._reinject_raw_detail(base, raw, np.ones(base.shape[:2]), aligned_matrix=None, aligned_shape=raw.shape), base)
    cv2.imwrite(str(out / 'projected_detail.png'), results[1])
    # Real neutral photograph, deliberately reduced like the generator output.
    source = Image.open(ROOT / 'testdata/test_face.webp').convert('RGB').resize((768, 768))
    generated = source.resize((256, 256), Image.Resampling.LANCZOS)
    mask = np.zeros((768, 768), np.uint8)
    mask[180:588, 180:588] = 255
    editor = ImgEditorManager.__new__(ImgEditorManager)
    result = editor._integrate_local_generation(source, generated, Image.fromarray(mask), (0, 0, 768, 768), keep_measured_mask=True, exact_paste=True)
    src = np.asarray(source)
    dst = np.asarray(result)
    assert np.array_equal(src[mask == 0], dst[mask == 0]), 'Editor writes outside measured support'
    region = mask > 0
    def sharp(arr):
        return float(cv2.Laplacian(cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY), cv2.CV_64F)[region].var())
    before = np.asarray(generated.resize(source.size, Image.Resampling.LANCZOS))
    # Exclude paste boundary when measuring the integrated artifact.
    region[180:184] = False
    region[584:588] = False
    region[:, 180:184] = False
    region[:, 584:588] = False
    ratio = sharp(dst) / sharp(src)
    assert sharp(dst) > sharp(before)
    assert ratio < 0.80, ratio
    result.save(out / 'editor_neutral.png')
    source.save(out / 'editor_source.png')
    report = {'geometry_translation_pass': True, 'outside_unchanged': True, 'editor_ratio': ratio, 'output': str(out)}
    (out / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))


if __name__ == '__main__':
    main()
