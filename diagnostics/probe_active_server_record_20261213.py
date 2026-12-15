"""Validate active-server metadata against a real local HTTP service."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from roop import core  # noqa: E402


def main():
    class Handler(BaseHTTPRequestHandler):
        title = "AutoAuto - AI Editor " + core.APP_VERSION

        def do_GET(self):
            data = json.dumps({"title": self.title}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        with tempfile.TemporaryDirectory(dir=ROOT / "diagnostics") as folder:
            path = Path(folder) / "active.json"
            record = {"version": core.APP_VERSION, "url": f"http://127.0.0.1:{server.server_port}"}
            path.write_text(json.dumps(record), encoding="utf-8")
            with patch.object(core, "_active_server_path", return_value=str(path)):
                assert core._read_active_server() == record
                old_version = record["version"]
                record["version"] = "previous-version"
                Handler.title = "AutoAuto - AI Editor previous-version"
                path.write_text(json.dumps(record), encoding="utf-8")
                assert core._read_active_server() == record
                record["version"] = old_version
                path.write_text(json.dumps(record), encoding="utf-8")
                Handler.title = "Another application"
                assert core._read_active_server() is None
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1", 0))
                    dead = sock.getsockname()[1]
                record["url"] = f"http://127.0.0.1:{dead}"
                path.write_text(json.dumps(record), encoding="utf-8")
                assert core._read_active_server() is None
                record["url"] = "https://example.com"
                path.write_text(json.dumps(record), encoding="utf-8")
                with patch("roop.core.requests.get", side_effect=AssertionError("remote request")) as request:
                    assert core._read_active_server() is None
                    request.assert_not_called()
                path.write_text("invalid json", encoding="utf-8")
                assert core._read_active_server() is None
        print("PASS: live UI record, unrelated service, dead port and invalid JSON")
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


if __name__ == "__main__":
    main()
