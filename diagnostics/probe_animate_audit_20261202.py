"""CPU contracts plus real AV concat; does not run LTX generation."""
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

import cv2
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from roop.animate.animate_manager import AnimateManager  # noqa: E402
from roop.utils import get_ffmpeg_path  # noqa: E402


def main():
    manager = AnimateManager()
    action = "A car turns left, then stops by the tree. The camera stays fixed."
    with patch('roop.img_editor.prompt_translator.translate_prompt', return_value=action), patch.object(manager, '_get_semantic_analyzer', side_effect=RuntimeError('CPU test')):
        first = manager.rewrite_prompt('prueba')
        first_action = manager._last_user_motion_prompt
        second = manager.rewrite_prompt('prueba')
        assert first == second and first_action == manager._last_user_motion_prompt == action
    print('PASS cache: same translated action on repeated request')
    source = ROOT / 'animate/video_1796163015.mp4'
    assert source.is_file()
    output_root = ROOT / 'diagnostics/out'
    output_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='animate_audit_', dir=output_root) as tmp:
        output = str(Path(tmp) / 'concat.mp4')
        assert manager._concat_video_chunks([str(source), str(source)], output, 25, preserve_audio=True)
        cap = cv2.VideoCapture(output)
        count, fps = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)), cap.get(cv2.CAP_PROP_FPS)
        cap.release()
        assert count == 193 and fps == 25, (count, fps)
        result = subprocess.run([get_ffmpeg_path(), '-v', 'error', '-i', output, '-map', '0:a:0', '-f', 'null', '-'], capture_output=True)
        assert result.returncode == 0, result.stderr
        assert manager._extract_last_frame(output) is not None
        print('PASS real concat: 193 frames, 7.72s, native audio decodes (same fixture twice; no generated continuation)')
        calls = []
        def generation(input_path, prompt, output_path, **kwargs):
            calls.append((Image.open(input_path).copy(), prompt))
            return str(source), 'fixture'
        manager._last_user_motion_prompt = action
        with patch.object(manager, 'rewrite_prompt', return_value=action), patch.object(manager, '_check_models', return_value=[]), patch('roop.animate.animate_manager.get_animate_output_dir', return_value=tmp), patch('roop.animate.ltx2_audio.generate', side_effect=generation):
            path, message = manager.generate_video(Image.new('RGB', (32, 32), 'black'), action, engine='ltx2_audio', frames=97, autoregressive_chunks=2)
            assert path and len(calls) == 2, message
            assert calls[1][0].size == (960, 544)
            assert all(call[1] == action for call in calls)
        print('PASS dispatcher contract: 2 calls, next input is real last frame, complete prompt and global constraint in every block')
        with patch.object(manager, 'rewrite_prompt', return_value=action), patch.object(manager, '_check_models', return_value=[]), patch('roop.animate.animate_manager.get_animate_output_dir', return_value=tmp), patch('roop.animate.ltx2_audio.generate') as generator:
            path, _ = manager.generate_video(Image.new('RGB', (32, 32)), action, engine='ltx2_audio', autoregressive_chunks=2, cancel_check=lambda: True)
            assert path is None and not generator.called
        print('PASS cancellation before first block')
        with patch.object(manager, 'rewrite_prompt', return_value=action), patch.object(manager, '_check_models', return_value=[]), patch('roop.animate.animate_manager.get_animate_output_dir', return_value=tmp), patch('roop.animate.ltx2_audio.generate', return_value=(None, 'failure')) as generator:
            path, message = manager.generate_video(Image.new('RGB', (32, 32)), action, engine='ltx2_audio', autoregressive_chunks=2)
            assert path is None and generator.call_count == 1 and 'failure' in message
        print('PASS block failure stops chain')
        with patch.object(manager, '_concat_video_chunks_ffmpeg', return_value=False), patch('cv2.VideoWriter') as writer:
            assert not manager._concat_video_chunks([str(source)], output, 25, preserve_audio=True)
            assert not writer.called
        print('PASS no silent-video fallback for audio route')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
