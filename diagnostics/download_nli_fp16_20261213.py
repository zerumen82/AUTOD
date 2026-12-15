"""Download the user-approved pinned fp16 NLI ONNX file and verify it."""

import argparse
import hashlib
import json
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "logs/perfect_20261213/qwen_surface_policy"
PLAN_PATH = BASE / "nli_fp16_trial_plan.json"
OUT_LOG = BASE / "nli_fp16_download.json"


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", type=Path, default=PLAN_PATH)
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text(encoding="utf-8-sig"))
    entry = plan["file"]
    dest = ROOT / plan["local_path"]
    if OUT_LOG.exists():
        raise SystemExit(f"Refusing to overwrite evidence: {OUT_LOG}")
    if dest.is_file() and dest.stat().st_size == entry["size"]:
        digest = sha256_of(dest)
        if digest != entry["sha256"]:
            raise SystemExit(f"SHA mismatch on existing file, refusing: {dest} got {digest}")
        source = "existing"
        seconds = 0.0
    else:
        if dest.exists():
            raise SystemExit(f"Unexpected existing path, refusing to overwrite: {dest}")
        url = (
            f"https://huggingface.co/{plan['repo_id']}/resolve/"
            f"{plan['revision']}/{entry['name']}"
        )
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".onnx.part")
        print(f"GET {url} -> {dest} ({entry['size']} bytes)", flush=True)
        req = urllib.request.Request(url, headers={"User-Agent": "AUTOAUTO-nli-fp16-trial/1"})
        written = 0
        last_report = 0
        started = time.monotonic()
        with urllib.request.urlopen(req, timeout=120) as resp, tmp.open("wb") as out:
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                written += len(chunk)
                if written - last_report >= 32 * 1024 * 1024:
                    print(f"  {entry['name']}: {written}/{entry['size']}", flush=True)
                    last_report = written
        seconds = time.monotonic() - started
        if written != entry["size"]:
            raise SystemExit(f"Size mismatch: got {written}, expected {entry['size']}")
        digest = sha256_of(tmp)
        if digest != entry["sha256"]:
            raise SystemExit(f"SHA mismatch: got {digest}, expected {entry['sha256']}")
        tmp.replace(dest)
        source = "downloaded"
    evidence = {
        "repo_id": plan["repo_id"],
        "revision": plan["revision"],
        "name": entry["name"],
        "local_path": plan["local_path"],
        "bytes": entry["size"],
        "sha256": digest,
        "seconds": round(seconds, 3),
        "source": source,
        "verified": True,
    }
    OUT_LOG.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print("NLI_FP16_DOWNLOAD_VERIFIED", json.dumps(evidence))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
