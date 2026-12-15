"""Download only the two user-approved, pinned official Qwen GGUF shards."""

import hashlib
import json
import time
import urllib.request
from pathlib import Path

root = Path(__file__).resolve().parents[3]
folder = Path(__file__).resolve().parent
plan_path = folder / "model7b_plan.json"
plan = json.loads(plan_path.read_text(encoding="utf-8-sig"))
if plan.get("status") != "approved_by_user":
    raise SystemExit("Explicit user approval has not been recorded")
destination = (root / plan["local_dir"]).resolve()
destination.relative_to(root.resolve())
destination.mkdir(parents=True, exist_ok=True)
report = dict(repo_id=plan["repo_id"], revision=plan["revision"], files=[])
started = time.monotonic()
for spec in plan["files"]:
    target = destination / spec["filename"]
    partial = target.with_suffix(target.suffix + ".partial")
    began = time.monotonic()
    if not target.exists():
        if partial.exists():
            raise SystemExit(f"A partial download already exists; inspect before retry: {partial}")
        url = f"https://huggingface.co/{plan['repo_id']}/resolve/{plan['revision']}/{spec['filename']}?download=true"
        request = urllib.request.Request(url, headers={"User-Agent": "AutoAuto-approved-model-test"})
        print("DOWNLOADING", spec["filename"], "BYTES", spec["size"], flush=True)
        with urllib.request.urlopen(request, timeout=90) as response, partial.open("xb") as output:
            size = 0
            update = time.monotonic()
            while block := response.read(8 * 1024 * 1024):
                output.write(block)
                size += len(block)
                if size > spec["size"]:
                    raise RuntimeError("Downloaded data exceeds pinned artifact size")
                if time.monotonic() - update >= 10:
                    print("PROGRESS", spec["filename"], size, "/", spec["size"], flush=True)
                    update = time.monotonic()
        candidate = partial
    else:
        candidate = target
    digest = hashlib.sha256()
    with candidate.open("rb") as stream:
        while block := stream.read(8 * 1024 * 1024):
            digest.update(block)
    valid = candidate.stat().st_size == spec["size"] and digest.hexdigest() == spec["lfs"]["sha256"]
    row = dict(filename=spec["filename"], bytes=candidate.stat().st_size, sha256=digest.hexdigest(), valid=valid, seconds=round(time.monotonic()-began, 3))
    report["files"].append(row)
    (folder / "model7b_download.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    if not valid:
        raise SystemExit("Artifact verification failed; partial preserved for inspection")
    if candidate == partial:
        partial.rename(target)
    print("VERIFIED", json.dumps(row), flush=True)
report.update(passed=all(row["valid"] for row in report["files"]), seconds=round(time.monotonic()-started, 3))
(folder / "model7b_download.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
print("COMPLETE", report["seconds"], flush=True)
