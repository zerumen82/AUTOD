"""Start local ComfyUI cleanly, run verify_qwen_regions_real_20261214.py, and stop ComfyUI."""
import os
from pathlib import Path
import subprocess
import sys

for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
    os.environ.pop(key, None)
os.environ["NO_PROXY"] = "127.0.0.1,localhost"

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ui.tabs import comfy_launcher


def main():
    out_dir = ROOT / "logs/qwen_regions_v51570_20261214/explicit_final_resumed"
    log_path = ROOT / "logs/recovery_20261214/explicit_final_resumed.txt"
    ok, msg, port = comfy_launcher.start(directly_run=True)
    if not ok:
        print(f"ComfyUI start failed: {msg}", flush=True)
        return 1
    env = dict(
        os.environ,
        NO_ALBUMENTATIONS_UPDATE="1",
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        PYTHONIOENCODING="utf-8",
        PYTHONPATH=str(ROOT),
        NO_PROXY="127.0.0.1,localhost",
    )
    try:
        with log_path.open("w", encoding="utf-8") as stream:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-u",
                    "diagnostics/verify_qwen_regions_real_20261214.py",
                    "--output",
                    str(out_dir),
                ],
                cwd=ROOT,
                env=env,
                stdout=stream,
                stderr=subprocess.STDOUT,
                timeout=600,
            )
        print(f"verify_qwen_regions_real exit_code={proc.returncode}", flush=True)
        return proc.returncode
    finally:
        comfy_launcher.stop()


if __name__ == "__main__":
    raise SystemExit(main())
