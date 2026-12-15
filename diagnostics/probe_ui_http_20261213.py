"""Serve the actual UI on a private temporary port and query its API."""
import argparse
import json
import os
from pathlib import Path
import socket
import sys
import urllib.request

os.environ["GRADIO_ANALYTICS_ENABLED"] = "False"
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ["NO_ALBUMENTATIONS_UPDATE"] = "1"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from gradio_client import Client  # noqa: E402
from ui.main import create_ui, UI_CSS  # noqa: E402
from roop.core import APP_VERSION  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path, default=Path("logs/fix_all_20261213/ui_http_report.json"))
    args = parser.parse_args()
    demo = create_ui()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    client = None
    try:
        demo.queue().launch(server_name="127.0.0.1", server_port=port,
            share=False, inbrowser=False, prevent_thread_lock=True, quiet=True,
            css=UI_CSS, allowed_paths=[str(ROOT)])
        with urllib.request.urlopen(url + "/config", timeout=10) as response:
            config = json.load(response)
        assert APP_VERSION in config["title"], config["title"]
        components = {component["id"]: component for component in config["components"]}
        advanced = next(component for component in components.values() if component.get("props", {}).get("label") == "⚙️ Avanzado")
        def descendants(node):
            return {node["id"]} | set().union(*(descendants(child) for child in node.get("children", [])))
        def find(node, ident):
            if node["id"] == ident:
                return node
            for child in node.get("children", []):
                found = find(child, ident)
                if found is not None:
                    return found
        advanced_ids = descendants(find(config["layout"], advanced["id"]))
        category = next(item for item in components.values() if item.get("props", {}).get("label") == "Tipo de edición")
        editor_motor = next(item for item in components.values() if item.get("props", {}).get("label") == "Motor"
                            and any(choice[1] == "qwen_edit" for choice in item.get("props", {}).get("choices", [])))
        assert category["id"] in advanced_ids and editor_motor["id"] in advanced_ids
        assert advanced["props"]["open"] is False
        assert category["props"]["value"] == "auto" and editor_motor["props"]["value"] == "auto"
        labels = [str(c.get("props", {}).get("label", "")) for c in config["components"] if c.get("type") == "tabitem"]
        for expected in ("Generate", "Editor", "Face", "Animate", "Mejorar", "Settings"):
            assert any(expected.casefold() in label.casefold() for label in labels), (expected, labels)
        with urllib.request.urlopen(url + "/gradio_api/info", timeout=10) as response:
            info = json.load(response)
        endpoints = info["named_endpoints"]
        assert "/edit_options" in endpoints and "/edit" in endpoints
        assert len(endpoints["/edit_options"]["parameters"]) == 9
        assert len(endpoints["/edit"]["parameters"]) == 8
        assert len(endpoints["/generate_image"]["parameters"]) == 10
        client = Client(url, verbose=False)
        result = client.predict(api_name="/generate_engines")
        assert result, "Generate engine discovery returned empty data"
        report = dict(title=config["title"], tabs=labels, editor_advanced_controls=["Motor", "Tipo de edición"],
            editor_engine_choices=editor_motor["props"]["choices"], editor_advanced_open=False,
            dependency_count=len(config["dependencies"]),
            named_endpoints=len(endpoints), generation_engine_response=result,
            android_generate_arguments=10, android_edit_options_arguments=9,
            android_legacy_edit_arguments=8)
        args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print("PASS UI HTTP", json.dumps(report, ensure_ascii=False), flush=True)
    finally:
        if client is not None:
            client.close()
        demo.close()


if __name__ == "__main__":
    main()
