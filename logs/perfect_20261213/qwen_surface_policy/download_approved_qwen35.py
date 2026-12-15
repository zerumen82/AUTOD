"""Fetch only the explicitly approved pinned model and isolated CPU runtime."""

import hashlib
import argparse
import json
import stat
import time
import urllib.request
import zipfile
from pathlib import Path

folder = Path(__file__).resolve().parent
root = folder.parents[2].resolve()
parser = argparse.ArgumentParser()
parser.add_argument("--plan", type=Path, default=folder / "qwen35_trial_plan.json")
args = parser.parse_args()
plan = json.loads(args.plan.read_text(encoding="utf-8-sig"))
report_path = folder / plan["download_evidence"]
if report_path.exists():
    raise SystemExit("Refusing to overwrite verified download evidence")
if plan["status"] != "approved_by_user":
    raise SystemExit("Explicit model and portable runtime approval is required")
report = dict(files=[], started=time.time())
model = plan["model"]
runtime = plan["runtime"]
artifacts = [
    dict(
        path=root / model["local_dir"] / model["filename"],
        url=f"https://huggingface.co/{model['repo_id']}/resolve/{model['revision']}/{model['filename']}?download=true",
        size=model["size"], sha256=model["sha256"],
    ),
    dict(
        path=root / "diagnostics/runtime" / runtime["name"],
        url=runtime["url"], size=runtime["bytes"],
        sha256=runtime["digest"].removeprefix("sha256:"),
    ),
]
for spec in artifacts:
    target = spec["path"].resolve()
    target.relative_to(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(target.suffix + ".partial")
    started = time.monotonic()
    if not target.exists():
        if partial.exists():
            raise SystemExit(f"Inspect existing partial download before retry: {partial}")
        request = urllib.request.Request(spec["url"], headers={"User-Agent": "AutoAuto-approved-model-probe"})
        print("DOWNLOADING", target.name, spec["size"], flush=True)
        size = 0
        update = time.monotonic()
        with urllib.request.urlopen(request, timeout=90) as response, partial.open("xb") as output:
            while block := response.read(8 * 1024 * 1024):
                output.write(block)
                size += len(block)
                if size > spec["size"]:
                    raise RuntimeError("Data exceeds pinned artifact size")
                if time.monotonic() - update >= 10:
                    print("PROGRESS", target.name, size, "/", spec["size"], flush=True)
                    update = time.monotonic()
        candidate = partial
    else:
        candidate = target
    digest = hashlib.sha256()
    with candidate.open("rb") as stream:
        while block := stream.read(8 * 1024 * 1024):
            digest.update(block)
    valid = candidate.stat().st_size == spec["size"] and digest.hexdigest() == spec["sha256"]
    row = dict(path=str(target.relative_to(root)), bytes=candidate.stat().st_size, sha256=digest.hexdigest(), valid=valid, seconds=round(time.monotonic()-started, 3))
    report["files"].append(row)
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    if not valid:
        raise SystemExit("Hash/size verification failed; artifact preserved for inspection")
    if candidate == partial:
        partial.rename(target)
    print("VERIFIED", json.dumps(row), flush=True)

destination = (root / runtime["local_dir"]).resolve()
destination.relative_to(root)
reused = destination.exists()
archive = artifacts[1]["path"]
with zipfile.ZipFile(archive) as package:
    for member in package.infolist():
        (destination / member.filename).resolve().relative_to(destination)
        if stat.S_ISLNK(member.external_attr >> 16):
            raise SystemExit("Archive symlinks are not allowed")
    if reused:
        for member in package.infolist():
            if member.is_dir():
                continue
            existing = destination / member.filename
            if not existing.is_file() or hashlib.sha256(existing.read_bytes()).digest() != hashlib.sha256(package.read(member)).digest():
                raise SystemExit("Existing portable runtime differs from its verified archive")
    else:
        destination.mkdir(parents=True)
        package.extractall(destination)
report.update(passed=True, runtime_dir=str(destination), runtime_reused=reused, finished=time.time())
report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
print("COMPLETE", destination, flush=True)
