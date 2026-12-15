"""Benchmark an approved isolated CPU server against frozen semantic fixtures."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import statistics
import subprocess
import time
import urllib.error
import urllib.request

import psutil


def validate_fixture_shape(value, schema):
    """Validate the finite JSON shapes used by these frozen diagnostic fixtures."""
    supported = {
        "type",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "minItems",
        "uniqueItems",
        "enum",
        "minLength",
    }
    if set(schema) - supported:
        raise ValueError("Fixture contains unsupported validation constraints")
    kind = schema["type"]
    if kind == "object":
        if not isinstance(value, dict):
            raise ValueError("Expected an object")
        if set(schema.get("required", [])) - set(value):
            raise ValueError("Response omits required fields")
        properties = schema.get("properties", {})
        if schema.get("additionalProperties") is False and set(value) - set(properties):
            raise ValueError("Response includes unconfigured fields")
        for key, item in value.items():
            if key in properties:
                validate_fixture_shape(item, properties[key])
    elif kind == "array":
        if not isinstance(value, list) or len(value) < schema.get("minItems", 0):
            raise ValueError("Invalid array")
        if schema.get("uniqueItems") and len(
            {json.dumps(item, sort_keys=True) for item in value}
        ) != len(value):
            raise ValueError("Duplicate array items")
        for item in value:
            validate_fixture_shape(item, schema["items"])
    elif kind == "boolean":
        if type(value) is not bool:
            raise ValueError("Expected a boolean")
    elif kind == "string":
        if not isinstance(value, str) or len(value) < schema.get("minLength", 0):
            raise ValueError("Invalid string")
    else:
        raise ValueError(f"Unsupported fixture type: {kind}")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError("Value outside configured enum")


def decision(data, mode, prompt, finish_reason):
    if finish_reason != "stop" or type(data.get("uncertain")) is not bool:
        return False
    if mode == "binary":
        return data.get("color_only") is True and not data["uncertain"]
    if mode == "goal_extraction":
        colors, others = data.get("color_goals"), data.get("noncolor_goals")
        valid = (
            isinstance(colors, list)
            and isinstance(others, list)
            and all(
                isinstance(value, str) and value.strip() for value in colors + others
            )
            and all(value.casefold() in prompt.casefold() for value in colors)
        )
        return bool(valid and colors and not others and not data["uncertain"])
    changes = data.get("changes")
    return bool(
        isinstance(changes, list)
        and changes
        and all(isinstance(value, str) for value in changes)
        and set(changes) == {"color"}
        and not data["uncertain"]
    )


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--experiment", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--context", type=int, default=2048)
    parser.add_argument("--unconstrained", action="store_true")
    args = parser.parse_args()
    if args.context <= 0:
        raise SystemExit("Context size must be positive")
    args.out.mkdir(parents=True, exist_ok=True)
    report_path = args.out / "report.json"
    if report_path.exists():
        raise SystemExit(
            "Refusing to overwrite evidence; choose a fresh --out directory"
        )
    plan = json.loads(args.plan.read_text(encoding="utf-8-sig"))
    if plan["status"] != "approved_by_user":
        raise SystemExit("This model/runtime has not been explicitly approved")
    download = json.loads(
        (args.plan.parent / plan["download_evidence"]).read_text(encoding="utf-8-sig")
    )
    if not download.get("passed"):
        raise SystemExit("Verified download evidence is required")
    runtime = (root / plan["runtime"]["local_dir"]).resolve()
    model = (root / plan["model"]["local_dir"] / plan["model"]["filename"]).resolve()
    runtime.relative_to(root)
    model.relative_to(root)
    expected_artifacts = [
        (model, plan["model"]["size"], plan["model"]["sha256"]),
        (
            root / "diagnostics/runtime" / plan["runtime"]["name"],
            plan["runtime"]["bytes"],
            plan["runtime"]["digest"].removeprefix("sha256:"),
        ),
    ]
    for path, size, digest in expected_artifacts:
        rows = [
            row
            for row in download["files"]
            if (root / row["path"]).resolve() == path.resolve()
        ]
        if (
            len(rows) != 1
            or not rows[0].get("valid")
            or rows[0]["bytes"] != size
            or rows[0]["sha256"] != digest
        ):
            raise SystemExit(
                "Verified download evidence does not match the approved model/runtime"
            )
    executables = list(runtime.rglob("llama-server.exe"))
    if len(executables) != 1 or not model.is_file():
        raise SystemExit("One local portable server and the local model are required")
    executable = executables[0]
    experiment = json.loads(args.experiment.read_text(encoding="utf-8-sig"))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    command = [
        str(executable),
        "--model",
        str(model),
        "--ctx-size",
        str(args.context),
        "--threads",
        str(experiment["threads"]),
        "--threads-batch",
        str(experiment["threads"]),
        "--gpu-layers",
        "0",
        "--parallel",
        "1",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--jinja",
        "--reasoning",
        "off",
        "--chat-template-kwargs",
        '{"enable_thinking":false}',
    ]
    report = dict(
        model=str(model),
        model_bytes=model.stat().st_size,
        command=command,
        runtime_tag=plan["runtime"]["tag"],
        executable_sha256=hashlib.sha256(executable.read_bytes()).hexdigest(),
        experiment_sha256=hashlib.sha256(args.experiment.read_bytes()).hexdigest(),
        probe_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        context_size=args.context,
        threads=experiment["threads"],
        gpu_layers=0,
        thinking_enabled=False,
        constrained=not args.unconstrained,
        measurement_scope="Separate CPU inference server process; runtime differs from legacy Python probes; not integrated editor latency.",
        rows=[],
    )

    def save():
        report_path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    def request(endpoint, payload=None):
        body = (
            json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if payload is not None
            else None
        )
        call = urllib.request.Request(
            url + endpoint, data=body, headers={"Content-Type": "application/json"}
        )
        with opener.open(call, timeout=60 if body else 3) as response:
            return json.load(response)

    started = time.monotonic()
    with (args.out / "server.txt").open("w", encoding="utf-8") as log:
        child = subprocess.Popen(
            command,
            cwd=runtime,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        report["server_pid"] = child.pid
        save()
        process = psutil.Process(child.pid)
        try:
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                if child.poll() is not None:
                    raise RuntimeError(
                        f"Owned server exited {child.returncode}; inspect server.txt"
                    )
                try:
                    health = request("/health")
                    if health.get("status") == "ok":
                        break
                except (OSError, urllib.error.URLError):
                    pass
                time.sleep(1)
            else:
                raise TimeoutError("Owned inference server did not become ready")
            report["load_seconds"] = round(time.monotonic() - started, 3)
            if not any(
                connection.laddr.port == port
                for connection in process.net_connections(kind="tcp")
                if connection.laddr
            ):
                raise RuntimeError(
                    "The local inference port is not owned by the child server"
                )
            report["memory_loaded_bytes"] = process.memory_info()._asdict()
            print("READY", report["load_seconds"], flush=True)
            cases = [
                dict(case_index=i, repeat=False, **case)
                for i, case in enumerate(experiment["cases"])
            ]
            cases += [
                dict(case_index=i, repeat=True, **experiment["cases"][i])
                for i in experiment["repeat_indices"]
            ]
            for case in cases:
                began = time.monotonic()
                row = dict(**case)
                payload = dict(
                    messages=[
                        dict(role="system", content=experiment["system_prompt"]),
                        dict(role="user", content=case["prompt"]),
                    ],
                    temperature=experiment["temperature"],
                    max_tokens=experiment["max_tokens"],
                    repeat_penalty=experiment["repeat_penalty"],
                    stop=experiment["stop"],
                    chat_template_kwargs=dict(enable_thinking=False),
                    stream=False,
                )
                if not args.unconstrained:
                    payload["response_format"] = dict(
                        type="json_schema",
                        json_schema=dict(
                            name="edit_properties",
                            strict=True,
                            schema=experiment["schema"],
                        ),
                    )
                try:
                    answer = request("/v1/chat/completions", payload)
                    choice = answer["choices"][0]
                    message = choice["message"]
                    raw = message.get("content") or ""
                    row.update(
                        raw=raw,
                        refusal=message.get("refusal"),
                        finish_reason=choice.get("finish_reason"),
                        usage=answer.get("usage"),
                        timings=answer.get("timings"),
                        reasoning_characters=len(
                            message.get("reasoning_content") or ""
                        ),
                    )
                    data = json.loads(raw)
                    if not isinstance(data, dict):
                        raise ValueError("Response JSON must be an object")
                    validate_fixture_shape(data, experiment["schema"])
                    predicted = decision(
                        data,
                        experiment.get("decision_mode"),
                        case["prompt"],
                        choice.get("finish_reason"),
                    )
                    completion_valid = choice.get(
                        "finish_reason"
                    ) == "stop" and not message.get("refusal")
                    row.update(
                        result=data,
                        predicted=predicted,
                        completion_valid=bool(completion_valid),
                        passed=predicted == case["only_color"] and completion_valid,
                    )
                except Exception as error:
                    row.update(
                        error=f"{type(error).__name__}: {error}",
                        predicted=False,
                        passed=False,
                    )
                row["seconds"] = round(time.monotonic() - began, 3)
                row["process_memory_bytes"] = process.memory_info()._asdict()
                report["rows"].append(row)
                save()
                print(
                    json.dumps(
                        {
                            key: value
                            for key, value in row.items()
                            if key != "process_memory_bytes"
                        },
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
            rows = [row for row in report["rows"] if not row["repeat"]]
            report["summary"] = dict(
                cases=len(rows),
                passed=sum(row["passed"] for row in rows),
                false_color=sum(
                    row["predicted"] and not row["only_color"] for row in rows
                ),
                missed_color=sum(
                    not row["predicted"] and row["only_color"] for row in rows
                ),
                errors=sum("error" in row for row in rows),
                declared_refusals=sum(bool(row.get("refusal")) for row in rows),
                invalid_completions=sum(
                    not row.get("completion_valid", False) for row in rows
                ),
                median_seconds=statistics.median(row["seconds"] for row in rows),
                max_seconds=max(row["seconds"] for row in rows),
            )
            report["memory_before_close_bytes"] = process.memory_info()._asdict()
            print("SUMMARY", json.dumps(report["summary"]), flush=True)
        except Exception as error:
            report["fatal_error"] = f"{type(error).__name__}: {error}"
            raise
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=10)
            report["total_seconds"] = round(time.monotonic() - started, 3)
            report["server_stopped"] = child.poll() is not None
            save()


if __name__ == "__main__":
    main()
