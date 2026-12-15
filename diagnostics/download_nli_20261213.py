"""Download the pinned, user-approved NLI trial files and verify them.

Only the five files frozen in nli_benchmark_freeze.json are fetched, from the
pinned Hugging Face revision. Existing files with the right size/SHA are kept;
mismatched files are refused (never silently overwritten).
"""

import argparse
import hashlib
import json
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "logs/perfect_20261213/qwen_surface_policy"
PLAN_PATH = BASE / "nli_trial_plan.json"
FREEZE_PATH = BASE / "nli_benchmark_freeze.json"
OUT_LOG = BASE / "nli_download.json"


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
    freeze_sha = hashlib.sha256(FREEZE_PATH.read_bytes()).hexdigest()
    repo = plan["repo_id"]
    revision = plan["revision"]
    dest_root = ROOT / plan["local_dir"]
    rows = []
    started = time.monotonic()
    for entry in plan["files"]:
        name = entry["name"]
        dest = dest_root / name
        expected_size = entry["size"]
        expected_sha = entry.get("sha256")
        if dest.is_file() and dest.stat().st_size == expected_size:
            digest = sha256_of(dest)
            if expected_sha and digest != expected_sha:
                raise SystemExit(f"SHA mismatch on existing file, refusing: {dest}")
            print(f"KEEP {name} {expected_size} sha256={digest}", flush=True)
            rows.append({"name": name, "bytes": expected_size, "sha256": digest, "source": "existing"})
            continue
        if dest.exists():
            raise SystemExit(f"Unexpected existing path, refusing to overwrite: {dest}")
        url = f"https://huggingface.co/{repo}/resolve/{revision}/{name}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        print(f"GET {url} -> {dest} ({expected_size} bytes)", flush=True)
        req = urllib.request.Request(url, headers={"User-Agent": "AUTOAUTO-nli-trial/1"})
        written = 0
        last_report = 0
        with urllib.request.urlopen(req, timeout=120) as resp, tmp.open("wb") as out:
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                written += len(chunk)
                if written - last_report >= 32 * 1024 * 1024:
                    print(f"  {name}: {written}/{expected_size}", flush=True)
                    last_report = written
        if written != expected_size:
            raise SystemExit(f"Size mismatch for {name}: got {written}, expected {expected_size}")
        digest = sha256_of(tmp)
        if expected_sha and digest != expected_sha:
            raise SystemExit(f"SHA mismatch for {name}: got {digest}, expected {expected_sha}")
        tmp.replace(dest)
        print(f"DONE {name} {written} sha256={digest}", flush=True)
        rows.append({"name": name, "bytes": written, "sha256": digest, "source": "downloaded"})
    total = sum(r["bytes"] for r in rows)
    if total != plan["total_download_bytes"]:
        raise SystemExit(f"Total mismatch: {total} != {plan['total_download_bytes']}")
    evidence = {
        "repo_id": repo,
        "revision": revision,
        "local_dir": plan["local_dir"],
        "freeze_sha256": freeze_sha,
        "rows": rows,
        "total_download_bytes": total,
        "seconds": round(time.monotonic() - started, 3),
        "verified": True,
    }
    if OUT_LOG.exists():
        raise SystemExit(f"Refusing to overwrite evidence: {OUT_LOG}")
    OUT_LOG.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print("NLI_DOWNLOAD_VERIFIED", json.dumps(evidence))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
