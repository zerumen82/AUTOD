"""CPU contracts on the real Qwen adapter; simulated HTTP, never inference evidence."""
from contextlib import ExitStack
import ast
import copy
import io
import json
from pathlib import Path
import sys
from types import MethodType, SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402
import requests  # noqa: E402
from roop.img_editor import qwen_edit_comfy_client as module  # noqa: E402
from roop.img_editor.edit_execution import begin_execution, end_execution  # noqa: E402
from roop.img_editor.gen_prompt_config import get_qwen_edit_model_config  # noqa: E402


def response(data=None, *, content=None, status=200):
    result = requests.Response()
    result.status_code = status
    result._content = content if content is not None else json.dumps(data).encode()
    return result


class Transport:
    def __init__(self, variant="qwen21"):
        self.client = module.QwenEditComfyClient()
        self.client._loaded = True
        self.client._qwen_version = variant
        self.client._model_paths = self.client.get_model_paths(variant)
        self.posts, self.gets = [], []
        self.workflows, self.waits, self.stops = [], [], []
        self.clock = 0.0
        self.upload_delay = 0
        self.fail_upload = False
        self.cancel_wait = False
        self.lose_prompt_ack = False
        self.ack_queue_delay = 0
        self.never_queued = False
        self.upload_name = "renamed image.png"
        self.stack = ExitStack()

    def __enter__(self):
        self.stack.enter_context(patch.object(module.requests, "post", side_effect=self.post))
        self.stack.enter_context(patch.object(module.requests, "get", side_effect=self.get))
        self.stack.enter_context(patch.object(module, "get_comfyui_url", return_value="http://127.0.0.1:8188", create=True))
        self.stack.enter_context(patch.object(module, "wait_for_comfy_image", side_effect=self.wait, create=True))
        self.stack.enter_context(patch.object(module, "stop_comfy_prompt", side_effect=self.stop, create=True))
        self.stack.enter_context(patch.object(module.time, "sleep", side_effect=self.sleep))
        self.stack.enter_context(patch.object(module.time, "time", return_value=12345))
        self.stack.enter_context(patch.object(module.time, "monotonic", side_effect=lambda: self.clock))
        return self

    def __exit__(self, *exc):
        self.stack.close()

    def sleep(self, duration):
        self.clock += duration

    def post(self, url, **kwargs):
        self.posts.append((url, kwargs))
        if url.endswith("/upload/image"):
            self.upload = Image.open(kwargs["files"]["image"][1]).copy()
            self.clock += self.upload_delay
            return response({"name": self.upload_name, "subfolder": "review folder", "type": "input"},
                            status=500 if self.fail_upload else 200)
        self.workflows.append(kwargs["json"]["prompt"])
        if self.lose_prompt_ack:
            self.queued_client_id = kwargs["json"]["client_id"]
            raise requests.ReadTimeout("POST accepted; acknowledgement lost")
        return response({"prompt_id": "own-prompt"})

    def get(self, url, **kwargs):
        self.gets.append((url, kwargs))
        if url.endswith("/queue") and self.lose_prompt_ack:
            items = [[0, "foreign-prompt", {}, {"client_id": "another-user"}]]
            if not self.never_queued and self.clock >= self.ack_queue_delay:
                items.append([1, "recovered-own", {}, {"client_id": self.queued_client_id}])
            return response({"queue_running": items, "queue_pending": []})
        if "/view" in url:
            buf = io.BytesIO()
            self.upload.save(buf, "PNG")
            return response(content=buf.getvalue())
        if "/history/" in url:
            return response({"own-prompt": {"outputs": {"out": {"images": [self.metadata()]}}}})
        return response({})

    @staticmethod
    def metadata():
        return {"filename": "output ü.png", "subfolder": "folder with spaces", "type": "output"}

    def wait(self, url, prompt_id, **kwargs):
        self.waits.append((url, prompt_id, kwargs))
        if kwargs.get("progress_callback"):
            kwargs["progress_callback"]({"phase": "Muestreando", "progress": 0.5})
        if self.cancel_wait:
            assert kwargs["cancel_check"]()
            return None, "Cancelado"
        return self.metadata(), "OK"

    def stop(self, url, prompt_id, **kwargs):
        self.stops.append((url, prompt_id, kwargs))
        return True

    def generate(self, **kwargs):
        return self.client.generate(Image.new("RGB", (101, 77), "orange"),
                                    "Change the measured object", seed=0, **kwargs)


class Contracts(unittest.TestCase):
    def test_roundtrip_preserves_non_aligned_geometry(self):
        image = Image.new("RGB", (101, 77), "white")
        ImageDraw.Draw(image).rectangle((20, 10, 70, 50), fill="red")
        with Transport() as transport:
            result, note = transport.client.generate(image, "Edit", seed=0)
            self.assertIsNotNone(result, note)
            self.assertEqual(result.image.size, image.size)
            error = np.abs(np.asarray(result.image).astype(float) - np.asarray(image)).mean()
            self.assertLess(error, 2.0)

    def test_upload_uses_server_returned_name(self):
        with Transport() as transport:
            transport.generate()
            self.assertEqual(transport.workflows[0]["1"]["inputs"]["image"],
                             "review folder/renamed image.png")

    def test_upload_names_do_not_collide_with_same_clock(self):
        with Transport() as transport:
            transport.generate()
            transport.generate()
            names = [kwargs["files"]["image"][0] for url, kwargs in transport.posts if url.endswith("/upload/image")]
            self.assertEqual(len(set(names)), 2)

    def test_precancel_has_no_http_effects(self):
        with Transport() as transport:
            result, note = transport.generate(cancel_check=lambda: True)
            self.assertIsNone(result)
            self.assertIn("Cancelado", note)
            self.assertEqual(transport.posts + transport.gets, [])

    def test_cancel_after_upload_does_not_publish(self):
        with Transport() as transport:
            result, _ = transport.generate(cancel_check=lambda: bool(transport.posts))
            self.assertIsNone(result)
            self.assertEqual(len(transport.posts), 1)
            self.assertEqual(transport.workflows, [])

    def test_cancel_during_wait_cleans_only_own_prompt(self):
        with Transport() as transport:
            transport.cancel_wait = True
            result, note = transport.generate(cancel_check=lambda: bool(transport.waits))
            self.assertIsNone(result)
            self.assertIn("Cancelado", note)
            self.assertTrue(transport.stops)
            self.assertTrue(all(call[1] == "own-prompt" for call in transport.stops))

    def test_bad_upload_metadata_does_not_publish(self):
        with Transport() as transport:
            transport.upload_name = ""
            result, _ = transport.generate()
            self.assertIsNone(result)
            self.assertFalse(transport.workflows)

    def test_lost_submission_ack_recovers_only_own_client_id(self):
        with Transport() as transport:
            transport.lose_prompt_ack = True
            result, note = transport.generate()
            self.assertIsNotNone(result)
            self.assertEqual([call[1] for call in transport.waits], ["recovered-own"])
            self.assertFalse(transport.stops)
            self.assertEqual(len(transport.workflows), 1)

    def test_lost_ack_waits_for_late_queue_acceptance(self):
        with Transport() as transport:
            transport.lose_prompt_ack = True
            transport.ack_queue_delay = 2
            result, _ = transport.generate()
            self.assertIsNotNone(result)
            self.assertGreaterEqual(transport.clock, 2)
            self.assertEqual([call[1] for call in transport.waits], ["recovered-own"])
            self.assertFalse(transport.stops)
            self.assertEqual(len(transport.workflows), 1)

    def test_unconfirmed_submission_is_bounded_and_never_stops_foreign_work(self):
        with Transport() as transport:
            transport.lose_prompt_ack = True
            transport.never_queued = True
            result, note = transport.generate()
            self.assertIsNone(result)
            self.assertIn("no se pudo confirmar", note)
            self.assertLessEqual(transport.clock, 45)
            self.assertFalse(transport.stops)

    def test_callback_failure_cleans_own_prompt(self):
        def broken_callback(_status):
            raise RuntimeError("UI callback failed")
        with Transport() as transport:
            result, note = transport.generate(progress_callback=broken_callback)
            self.assertIsNone(result)
            self.assertIn("UI callback failed", note)
            self.assertEqual(transport.stops[0][1], "own-prompt")

    def test_progress_and_client_id_reach_shared_waiter(self):
        events = []
        with Transport() as transport:
            result, note = transport.generate(progress_callback=events.append)
            self.assertIsNotNone(result, note)
            self.assertTrue(events)
            wait = transport.waits[0][2]
            self.assertEqual(wait["client_id"], transport.posts[-1][1]["json"]["client_id"])
            self.assertEqual(wait["steps_hint"], 8)

    def test_http_and_wait_have_finite_positive_timeouts(self):
        with Transport() as transport:
            transport.generate()
            for _, kwargs in transport.posts + transport.gets:
                self.assertGreater(kwargs.get("timeout", 0), 0)
                self.assertLessEqual(kwargs["timeout"], 30)
            self.assertEqual(transport.waits[0][2]["timeout"], 1800)

    def test_deadline_is_elapsed_time_not_poll_count(self):
        with Transport() as transport:
            transport.upload_delay = 1801
            result, note = transport.generate()
            self.assertIsNone(result)
            self.assertIn("Timeout", note)
            self.assertFalse(transport.workflows)

    def test_seed_zero_and_40_steps_are_preserved_for_2511(self):
        with Transport("2511") as transport:
            result, note = transport.generate(num_inference_steps=40)
            self.assertIsNotNone(result, note)
            sampler = next(node for node in transport.workflows[0].values() if node["class_type"] == "KSampler")
            self.assertEqual(sampler["inputs"]["seed"], 0)
            self.assertEqual(sampler["inputs"]["steps"], 40)

    def test_recipe_changes_are_read_from_configuration(self):
        config = copy.deepcopy(get_qwen_edit_model_config("qwen21"))
        config["model"].update(steps=6, cfg=2.0, resolution=768)
        with Transport() as transport, patch.object(module, "get_qwen_edit_model_config", return_value=config, create=True):
            result, note = transport.generate(num_inference_steps=30)
            self.assertIsNotNone(result, note)
            graph = transport.workflows[0]
            self.assertEqual(graph["6"]["inputs"]["steps"], 6)
            self.assertEqual(graph["6"]["inputs"]["cfg"], 2.0)
            self.assertEqual(graph["5"]["inputs"]["resolution"], 768)

    def test_policy_rejection_precedes_external_effects(self):
        execution, token = begin_execution("kontext")
        try:
            with Transport() as transport:
                result, _ = transport.generate()
                self.assertIsNone(result)
                self.assertTrue(execution.rejection)
                self.assertFalse(transport.posts + transport.gets)
        finally:
            end_execution(token)

    def test_success_records_actual_model(self):
        execution, token = begin_execution("qwen_edit")
        try:
            with Transport() as transport:
                result, note = transport.generate()
                self.assertIsNotNone(result, note)
                self.assertEqual(len(execution.models), 1)
                self.assertEqual(execution.models[0].model_file, "qwen-image-2.1-turbo-Q4_K_M.gguf")
        finally:
            end_execution(token)

    def test_upload_error_does_not_publish_or_record(self):
        with Transport() as transport:
            transport.fail_upload = True
            result, _ = transport.generate()
            self.assertIsNone(result)
            self.assertFalse(transport.workflows)

    def test_download_metadata_is_encoded_as_parameters(self):
        with Transport() as transport:
            transport.generate()
            view = next(kwargs for url, kwargs in transport.gets if "/view" in url)
            self.assertEqual(view.get("params"), transport.metadata())

    def test_real_manager_branch_counts_one_success_and_no_failed_pass(self):
        # Execute actual Qwen branch + common accounting; isolate only generation/GPU.
        tree = ast.parse((Path(__file__).resolve().parents[1] / "roop/img_editor/img_editor_manager.py").read_text(encoding="utf-8"))
        branch = next(node for node in ast.walk(tree) if isinstance(node, ast.If)
                      and isinstance(node.test, ast.Compare) and isinstance(node.test.left, ast.Name)
                      and node.test.left.id == "engine" and any(isinstance(c, ast.Constant)
                      and c.value == "qwen_edit" for c in node.test.comparators)
                      and any(isinstance(part, ast.Assign) and any(isinstance(target, ast.Name)
                              and target.id == "qwen_prompt" for target in part.targets) for part in node.body))
        common = min((node for node in ast.walk(tree) if isinstance(node, ast.If)
                      and isinstance(node.test, ast.Name) and node.test.id == "result_obj"
                      and node.lineno > branch.end_lineno), key=lambda node: node.lineno)
        signature = ast.parse("def exercise(self, client, img, params, progress_callback, cancel_check, prompt_enhanced, prompt, final_mask): pass").body[0]
        signature.body = copy.deepcopy(branch.body) + [ast.If(
            test=copy.deepcopy(common.test), body=copy.deepcopy(common.body[:1]), orelse=[])]
        spend = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
                     and node.name == "_spend_active_pass")
        compiled = ast.fix_missing_locations(ast.Module(body=[signature, copy.deepcopy(spend)], type_ignores=[]))
        namespace = {}
        exec(compile(compiled, "<actual Qwen branch + common accounting>", "exec"), namespace)
        for delivered in (False, True):
            with self.subTest(delivered=delivered):
                calls = []
                owner = SimpleNamespace(_active_pass_budget={"used": 0, "max": 2},
                    _release_local_gpu_before_comfy=lambda: None, _active_budget_left=lambda: True,
                    _generate_after_gpu_release=lambda client, **kwargs: (
                        calls.append(kwargs) or SimpleNamespace(image=None) if delivered else None, "result"))
                owner._spend_active_pass = MethodType(namespace["_spend_active_pass"], owner)
                progress, cancel = lambda status: None, lambda: False
                namespace["exercise"](owner, SimpleNamespace(load=lambda **kwargs: (True, "OK")),
                    None, {}, progress, cancel, "Edit", "Edit", None)
                self.assertEqual(owner._active_pass_budget["used"], int(delivered))
                if delivered:
                    self.assertIs(calls[0]["progress_callback"], progress)
                    self.assertIs(calls[0]["cancel_check"], cancel)


if __name__ == "__main__":
    unittest.main(verbosity=2)
