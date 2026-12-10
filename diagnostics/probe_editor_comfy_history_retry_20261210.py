"""History fetch must retry instead of discarding a finished generation.

Real failure (log ui_start_20261210_133337, 2026-12-10): ComfyUI finished the
prompt in 335 s, but the client's single /history read timed out at 15 s and
the completed image was lost («el motor no produjo una imagen»).

No server: WsProgress and requests.get are faked.
"""
import sys
from pathlib import Path
from unittest.mock import patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from roop.img_editor import comfy_progress as cp  # noqa: E402

PID = "probe-prompt-1"
HIST = {
    PID: {
        "status": {
            "status_str": "success",
            "messages": [
                ["execution_start", {"timestamp": 1000}],
                ["execution_success", {"timestamp": 61000}],
            ],
        },
        "outputs": {
            "9": {"images": [{"filename": "x.png", "subfolder": "", "type": "output"}]},
        },
    }
}


class FakeResp:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload


class FakeWs:
    def __init__(self, base_url, prompt_id, node_names=None, client_id=None):
        pass

    def start(self):
        pass

    def stop(self):
        pass

    def snapshot(self):
        return {
            "done": True,
            "error": "",
            "phase": "Completado",
            "step": 24,
            "total": 24,
            "ws_event_age_seconds": 0.1,
            "ws_connected": True,
        }

    def seconds_per_step(self):
        return 2.0

    def summary(self):
        return ""


def run(get_side_effect, budget=None, interval=None):
    patches = [patch.object(cp, "WsProgress", FakeWs),
               patch.object(cp.requests, "get", side_effect=get_side_effect)]
    if budget is not None:
        patches.append(patch.object(cp, "_HISTORY_FETCH_BUDGET", budget))
    if interval is not None:
        patches.append(patch.object(cp, "_HISTORY_FETCH_INTERVAL", interval))
    for p in patches:
        p.start()
    try:
        return cp.wait_for_comfy_image(
            "http://127.0.0.1:8188", PID, timeout=120, steps_hint=24,
        )
    finally:
        for p in reversed(patches):
            p.stop()


def check(name, condition, detail=""):
    print(f"{'PASS' if condition else 'FAIL'} {name}" + (f" — {detail}" if detail else ""))
    return bool(condition)


def main():
    ok = []

    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise requests.exceptions.ReadTimeout("read timeout=15")
        return FakeResp(HIST)

    meta, msg = run(flaky)
    ok.append(check(
        "A: dos timeouts de lectura y luego éxito recuperan la imagen",
        meta is not None and meta.get("filename") == "x.png" and calls["n"] == 3,
        f"calls={calls['n']} msg={msg}",
    ))

    empty_calls = {"n": 0}

    def lagging(*args, **kwargs):
        empty_calls["n"] += 1
        if empty_calls["n"] <= 2:
            return FakeResp({})
        return FakeResp(HIST)

    meta, msg = run(lagging)
    ok.append(check(
        "B: historial aún vacío reintenta hasta que aparece",
        meta is not None and meta.get("filename") == "x.png",
        f"calls={empty_calls['n']} msg={msg}",
    ))

    dead_calls = {"n": 0}

    def always_dead(*args, **kwargs):
        dead_calls["n"] += 1
        raise requests.exceptions.ReadTimeout("read timeout=30")

    meta, msg = run(always_dead, budget=5.0, interval=0.5)
    ok.append(check(
        "C: fallo persistente agota el presupuesto y devuelve error (no cuelga)",
        meta is None and dead_calls["n"] >= 3 and "timeout" in str(msg).lower(),
        f"calls={dead_calls['n']} msg={msg}",
    ))

    http_calls = {"n": 0}

    def http_flaky(*args, **kwargs):
        http_calls["n"] += 1
        if http_calls["n"] <= 2:
            return FakeResp({}, status_code=500)
        return FakeResp(HIST)

    meta, msg = run(http_flaky)
    ok.append(check(
        "D: HTTP no-200 reintenta hasta recuperar el historial",
        meta is not None and meta.get("filename") == "x.png",
        f"calls={http_calls['n']} msg={msg}",
    ))

    print(f"\n{sum(ok)}/{len(ok)} comprobaciones")
    return 0 if all(ok) else 1


if __name__ == "__main__":
    raise SystemExit(main())
