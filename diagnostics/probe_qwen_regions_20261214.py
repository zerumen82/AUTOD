"""CPU regional contracts with adversarial inference/finish; not visual validation."""
from contextlib import ExitStack
import ast
import copy
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402
from diagnostics.probe_editor_selection_contract_20261019 import fixture  # noqa: E402
from diagnostics.probe_editor_barefoot_state_20261113 import run_described  # noqa: E402
from roop.img_editor import selected_region_edit as sre  # noqa: E402
from roop.img_editor import element_selection as es  # noqa: E402
from roop.img_editor.img_editor_manager import ImgEditorManager  # noqa: E402
from ui.tabs.img_editor import events  # noqa: E402


class AdversarialClient:
    def __init__(self, fail=False):
        self.loads, self.calls, self.fail = [], [], fail

    def load(self, **kwargs):
        self.loads.append(kwargs)
        return True, "CPU adapter double"

    def generate(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            return None, "inference failed"
        return SimpleNamespace(image=Image.new("RGB", kwargs["image"].size, (12, 240, 35))), "CPU inference"


class RegionalContracts(unittest.TestCase):
    def test_only_finish_and_empty_prompt_do_not_load_or_spend_qwen(self):
        source, analysis = fixture()
        for mode in ("painted", "detected"):
            for prompt in ("Edit", ""):
                with self.subTest(mode=mode, prompt=prompt), ExitStack() as stack:
                    manager, client, finishes = ImgEditorManager(), AdversarialClient(), []
                    budget = {"used": 2, "max": 2}
                    manager._active_pass_budget = budget
                    stack.enter_context(patch("roop.img_editor.qwen_edit_comfy_client.get_qwen_edit_comfy_client", return_value=client))
                    stack.enter_context(patch("roop.img_editor.prompt_translator.translate_prompt", side_effect=AssertionError("Only finish must not translate")))
                    def finish(image, **kwargs):
                        finishes.append(kwargs)
                        return Image.new("RGB", (image.width * 2, image.height * 2), "red"), "CPU finish", {}
                    stack.enter_context(patch("roop.img_editor.top_tier_finish.run_top_tier_quality", side_effect=finish))
                    options = dict(mask_image=analysis.regions[3].mask, mask_mode="manual") if mode == "painted" else dict(
                        selection_analysis=analysis, selected_region_ids=["head-right"])
                    output, note, effective = manager.generate_intelligent(source, prompt, engine="qwen_edit",
                        quality_mode=True, quality_steps={"only_finish": bool(prompt)},
                        quality_enhance_style="solo_mejora" if prompt else "auto", **options)
                    self.assertIsNotNone(output, note)
                    self.assertTrue(finishes, note)
                    self.assertEqual(output.size, source.size)
                    self.assertFalse(client.loads + client.calls)
                    self.assertEqual(budget, {"used": 2, "max": 2})
                    keep = np.asarray(effective) == 0
                    np.testing.assert_array_equal(np.asarray(output)[keep], np.asarray(source)[keep])
                    self.assertTrue(np.any(np.asarray(output)[~keep] != np.asarray(source)[~keep]))
                    self.assertIn("Solo acabado", note)

    def test_painted_mask_public_entry_survives_destructive_finish(self):
        source, analysis = fixture()
        mask, client, manager = analysis.regions[3].mask, AdversarialClient(), ImgEditorManager()
        with ExitStack() as stack:
            stack.enter_context(patch("ui.tabs.comfy_launcher.is_comfyui_running", return_value=True))
            stack.enter_context(patch("roop.img_editor.qwen_edit_comfy_client.get_qwen_edit_comfy_client", return_value=client))
            stack.enter_context(patch("roop.img_editor.prompt_translator.translate_prompt", return_value="Edit painted area"))
            stack.enter_context(patch.object(manager, "_release_local_gpu_before_comfy"))
            stack.enter_context(patch("roop.face_util.get_face_analyser", side_effect=AssertionError("Painted region must precede face preflight")))
            stack.enter_context(patch("roop.img_editor.top_tier_finish.run_top_tier_quality",
                side_effect=lambda image, **kw: (Image.new("RGB", (image.width * 2, image.height * 2), "red"), "destructive finish", {})))
            output, note, effective = manager.generate_intelligent(
                source, "Edit", engine="qwen_edit", mask_mode="manual", mask_image=mask, quality_mode=True)
        self.assertTrue(client.calls, note)
        self.assertEqual(output.size, source.size)
        np.testing.assert_array_equal(effective, mask)
        keep = np.asarray(mask) == 0
        np.testing.assert_array_equal(np.asarray(output)[keep], np.asarray(source)[keep])

    def test_painted_mask_invalid_size_keeps_source_without_loading(self):
        source, _ = fixture()
        client = AdversarialClient()
        with patch("roop.img_editor.qwen_edit_comfy_client.get_qwen_edit_comfy_client", return_value=client):
            output, note, _ = ImgEditorManager().generate_intelligent(
                source, "Edit", engine="qwen_edit", mask_mode="manual", mask_image=Image.new("L", (20, 20), 255))
        np.testing.assert_array_equal(output, source)
        self.assertFalse(client.loads + client.calls, note)

    def test_explicit_qwen_survives_category_in_real_ui_callback(self):
        source = Image.new("RGB", (48, 36), (40, 60, 80))
        calls = []
        def generate(**kwargs):
            calls.append(kwargs)
            return Image.fromarray(255 - np.asarray(kwargs["image"])), "CPU inference", None
        manager = SimpleNamespace(generate_intelligent=generate, _last_instruction_compliance=None,
                                  _release_local_gpu_before_comfy=lambda: None)
        with tempfile.TemporaryDirectory() as output, patch.object(events, "get_img_editor_manager", return_value=manager), \
                patch.object(events, "get_img_editor_output_dir", return_value=output), patch.object(events, "_cleanup_vram"):
            result, note, _ = events.on_generate(source, "Edit", "qwen_edit", 0, False, 1, False, "hd",
                progress=lambda *a, **k: None, scope_hint="clothing")
        self.assertIsNotNone(result, note)
        self.assertEqual(calls[0]["engine"], "qwen_edit")
        self.assertEqual(calls[0]["scope_hint"], "clothing")

    def test_ambiguous_described_people_do_not_generate(self):
        manager, client, captured = ImgEditorManager(), AdversarialClient(), {}
        faces = [SimpleNamespace(bbox=np.array(box, dtype=float)) for box in ((170, 50, 210, 110), (220, 55, 260, 115))]
        with patch("roop.img_editor.qwen_edit_comfy_client.get_qwen_edit_comfy_client", return_value=client):
            _, output, note = run_described(manager, captured, engine="qwen_edit", automatic=False, faces=faces)
        self.assertIsNotNone(output, note)
        self.assertFalse(client.loads + client.calls)
        self.assertFalse(captured.get("calls"))

    def test_described_qwen_uses_native_recipe_and_keeps_exterior_after_finish(self):
        manager, client, captured = ImgEditorManager(), AdversarialClient(), {}
        before = None
        def finish(image, **kwargs):
            return Image.new("RGB", (image.width * 2, image.height * 2), "red"), "destructive finish", {}
        # The existing CPU measurement fixture runs the production described route.
        actual = sre.edit_described_subject
        def quality_route(*args, **kwargs):
            nonlocal before
            before = args[1].copy()
            kwargs["quality_mode"] = True
            return actual(*args, **kwargs)
        with ExitStack() as stack:
            stack.enter_context(patch("roop.img_editor.qwen_edit_comfy_client.get_qwen_edit_comfy_client", return_value=client))
            stack.enter_context(patch.object(sre, "edit_described_subject", side_effect=quality_route))
            stack.enter_context(patch.object(manager, "_validate_visual_edit", return_value=(True, "CPU validation")))
            stack.enter_context(patch("roop.img_editor.top_tier_finish.run_top_tier_quality", side_effect=finish))
            captured, output, message = run_described(manager, captured, engine="qwen_edit", automatic=False)
        self.assertIsNotNone(output, message)
        self.assertTrue(client.loads)
        self.assertIn("qwen_version", client.loads[0])
        self.assertTrue(captured.get("calls"), message)
        self.assertIsNotNone(captured["kwargs"].get("write_recorder"))
        self.assertEqual(output.size, before.size)
        protected = ~np.asarray(captured["zone"], dtype=bool)
        np.testing.assert_array_equal(np.asarray(output)[protected], np.asarray(before)[protected])

    def explicit(self, ids, *, finish=False, stale=False, cancel=False, fail=False, head=False, body=False, budget=None):
        photo, analysis = fixture()
        if stale:
            analysis.fingerprint = "another photo"
        manager = ImgEditorManager()
        if budget is not None:
            manager._active_pass_budget = budget
        client = AdversarialClient(fail)
        regime = dict(body=body, direction="uncover" if body else "change", magnitude=0.8 if body else 0.0, intensity=0.0,
                      state_suffix="", negative_prompt="", enforce_clause="", engine={})
        with ExitStack() as stack:
            for name, result in (
                ("ui.tabs.comfy_launcher.is_comfyui_running", True),
                ("roop.img_editor.qwen_edit_comfy_client.get_qwen_edit_comfy_client", client),
                ("roop.img_editor.prompt_translator.translate_prompt", "Edit the selected region"),
            ):
                stack.enter_context(patch(name, return_value=result))
            stack.enter_context(patch("roop.img_editor.flux_edit_comfy_client.get_flux_edit_comfy_client",
                                     side_effect=AssertionError("Qwen must not load another engine")))
            stack.enter_context(patch.object(manager, "_release_local_gpu_before_comfy"))
            stack.enter_context(patch.object(manager, "measured_body_regime", return_value=regime))
            stack.enter_context(patch.object(manager, "_prompt_authority_facts", return_value={"local_appearance": head}))
            stack.enter_context(patch.object(manager, "_measured_removal_left", return_value=""))
            stack.enter_context(patch.object(manager, "_edit_is_nearly_unchanged", return_value=False))
            if body:
                stack.enter_context(patch.object(manager, "measured_full_body_exposure", return_value=False))
                stack.enter_context(patch.object(manager, "measured_uncover_is_whole_person", return_value=False))
                stack.enter_context(patch.object(manager, "_compose_generation_prompt", return_value="Edit the measured body"))
                stack.enter_context(patch.object(sre, "_measured_clothing_zone", return_value=np.asarray(es.union_mask(analysis, ids)) > 0))
            if head:
                stack.enter_context(patch.object(sre, "_zone_prompt", return_value=("Edit head", "")))
                stack.enter_context(patch.object(sre, "_blend_head_boundary", side_effect=lambda image, *a: Image.new("RGB", image.size, "red")))
            if finish:
                stack.enter_context(patch("roop.img_editor.top_tier_finish.run_top_tier_quality",
                    side_effect=lambda image, **kw: (Image.new("RGB", (image.width * 2, image.height * 2), "red"), "destructive finish", {})))
            result = manager.generate_intelligent(
                photo, "Edit region", selection_analysis=analysis, selected_region_ids=ids,
                engine="qwen_edit", quality_mode=finish, cancel_check=lambda: cancel)
        return photo, analysis, client, result

    def test_selected_object_uses_qwen_and_preserves_exterior(self):
        source, _, client, (output, note, mask) = self.explicit(["small-object"])
        self.assertTrue(client.calls, note)
        self.assertIn("qwen_version", client.loads[0])
        allowed = np.asarray(mask) > 0
        self.assertTrue(np.any(np.asarray(output)[allowed] != np.asarray(source)[allowed]))
        np.testing.assert_array_equal(np.asarray(output)[~allowed], np.asarray(source)[~allowed])

    def test_two_selected_regions_and_other_person_stay_protected(self):
        source, analysis, client, (output, note, mask) = self.explicit(["head-right", "small-object"])
        self.assertEqual(len(client.calls), 1, note)
        keep = np.asarray(es.protection_mask(analysis, ["head-right", "small-object"])) > 0
        np.testing.assert_array_equal(np.asarray(output)[keep], np.asarray(source)[keep])
        np.testing.assert_array_equal(np.asarray(output)[np.asarray(mask) == 0], np.asarray(source)[np.asarray(mask) == 0])

    def test_selected_body_keeps_qwen_and_other_person(self):
        source, analysis, client, (output, note, mask) = self.explicit(["object"], body=True)
        self.assertEqual(len(client.calls), 1, note)
        self.assertIn("body", client.calls[0]["prompt"])
        self.assertEqual(client.calls[0]["num_inference_steps"], 8)
        protected = (np.asarray(mask) == 0) | (np.asarray(analysis.regions[0].mask) > 0)
        np.testing.assert_array_equal(np.asarray(output)[protected], np.asarray(source)[protected])

    def test_explicit_qwen_respects_shared_budget(self):
        for used, fail in ((0, False), (0, True), (2, False)):
            with self.subTest(used=used, fail=fail):
                budget = {"used": used, "max": 2}
                _, _, client, (output, note, _) = self.explicit(["small-object"], budget=budget, fail=fail)
                self.assertEqual(budget["used"], used + int(used == 0 and not fail))
                if used == 2:
                    self.assertIsNone(output)
                    self.assertFalse(client.loads + client.calls, note)

    def test_painted_qwen_respects_shared_budget(self):
        source, analysis = fixture()
        for used, fail in ((0, False), (0, True), (2, False)):
            with self.subTest(used=used, fail=fail), ExitStack() as stack:
                manager, client = ImgEditorManager(), AdversarialClient(fail)
                budget = {"used": used, "max": 2}
                manager._active_pass_budget = budget
                stack.enter_context(patch("ui.tabs.comfy_launcher.is_comfyui_running", return_value=True))
                stack.enter_context(patch("roop.img_editor.qwen_edit_comfy_client.get_qwen_edit_comfy_client", return_value=client))
                stack.enter_context(patch("roop.img_editor.prompt_translator.translate_prompt", return_value="Edit"))
                stack.enter_context(patch.object(manager, "_release_local_gpu_before_comfy"))
                output, note, _ = manager.generate_intelligent(source, "Edit", engine="qwen_edit",
                    mask_image=analysis.regions[3].mask, mask_mode="manual")
                self.assertEqual(budget["used"], used + int(used == 0 and not fail))
                if used == 2:
                    self.assertIsNone(output)
                    self.assertFalse(client.loads + client.calls, note)

    def test_source_reference_keeps_geometry_and_skips_harmonization(self):
        yy, xx = np.indices((400, 400))
        source = Image.fromarray(np.stack((xx % 256, yy % 256, (xx + yy) % 256), axis=-1).astype("uint8"))
        zone = np.zeros((400, 400), dtype=bool)
        zone[260:310, 150:230] = True
        writes, calls = [], []
        def generate(**kwargs):
            calls.append(kwargs)
            return SimpleNamespace(image=Image.fromarray(255 - np.asarray(kwargs["image"]))), "CPU inference"
        with ExitStack() as stack:
            for name in ("_harmonize_patch", "_match_edge_skin_tone"):
                stack.enter_context(patch.object(sre, name, side_effect=AssertionError("native result must not be harmonized")))
            stack.enter_context(patch.object(sre, "_body_destruction_reason", return_value=""))
            stack.enter_context(patch.object(sre, "_regenerated_scale_reason", return_value=""))
            stack.enter_context(patch.object(sre, "_measured_residual", return_value=None))
            output, note = sre._vision_zone_pass(
                SimpleNamespace(_release_local_gpu_before_comfy=lambda: None), SimpleNamespace(generate=generate),
                source, zone, np.ones_like(zone), "local prompt", "", 42, es.load_settings()["edit"], None, None,
                faces=[SimpleNamespace(bbox=np.array([50, 20, 90, 60]))], target_query="unlisted target",
                auto_cover=False, write_recorder=writes.append, recipe={"steps": 8, "guidance": 1,
                    "denoise": 1, "regional_reference": "source", "regional_finish": "native", "source_prompt": "full instruction"})
        self.assertIsNotNone(output, note)
        self.assertEqual(calls[0]["image"].size, source.size)
        self.assertEqual(calls[0]["prompt"], "full instruction")
        np.testing.assert_array_equal(np.asarray(output)[280, 180], 255 - np.asarray(source)[280, 180])
        np.testing.assert_array_equal(np.asarray(output)[~writes[0]], np.asarray(source)[~writes[0]])

    def test_measured_qwen_result_cannot_fall_back_to_full_frame(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] / "roop/img_editor/img_editor_manager.py").read_text(encoding="utf-8"))
        branch = next(node for node in ast.walk(tree) if isinstance(node, ast.If)
            and isinstance(node.test, ast.Compare) and isinstance(node.test.left, ast.Name)
            and node.test.left.id == "engine" and any(isinstance(c, ast.Constant)
            and c.value == "qwen_edit" for c in node.test.comparators)
            and any(isinstance(part, ast.Name) and part.id == "out_img" for stmt in node.body for part in ast.walk(stmt)))
        function = ast.parse("def exercise(self, described, img, prompt_raw, prompt):\n out_img, out_note, out_mask = described\n pass").body[0]
        function.body = function.body[:1] + copy.deepcopy(branch.body) + ast.parse("raise AssertionError('global fallback reached')").body
        namespace = {}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[])), "<real measured Qwen return>", "exec"), namespace)
        photo = Image.new("RGB", (40, 40))
        for image, note, left in ((photo, "ok", ""), (photo, sre.TARGET_RESIDUAL_FAIL, ""),
                                  (photo, "ok", "unlisted target"), (None, "Cancelado", "")):
            owner = SimpleNamespace(_measured_removal_left=lambda *a: left)
            result = namespace["exercise"](owner, (image, note, None), photo, "Edit", "Edit")
            self.assertIs(result[0], image)
            if image is not None and (left or sre.TARGET_RESIDUAL_FAIL in note):
                self.assertFalse(owner._last_instruction_compliance["compliant"])
                self.assertIn("sin reintento global", result[1])

    def test_head_clone_and_destructive_finish_restore_exterior(self):
        source, analysis, client, (output, note, mask) = self.explicit(["head-right"], finish=True, head=True)
        self.assertTrue(client.calls, note)
        self.assertEqual(output.size, source.size)
        keep = (np.asarray(mask) == 0) | (np.asarray(analysis.regions[0].mask) > 0)
        np.testing.assert_array_equal(np.asarray(output)[keep], np.asarray(source)[keep])

    def test_stale_selection_never_loads_or_generates(self):
        source, _, client, (output, _, mask) = self.explicit(["small-object"], stale=True)
        self.assertFalse(client.loads + client.calls)
        self.assertIsNone(mask)
        np.testing.assert_array_equal(output, source)

    def test_precancel_never_generates(self):
        _, _, client, (output, note, _) = self.explicit(["small-object"], cancel=True)
        self.assertIsNone(output)
        self.assertIn("Cancelado", note)
        self.assertFalse(client.calls)

    def test_generation_failure_keeps_original_without_another_engine(self):
        source, _, client, (output, note, _) = self.explicit(["small-object"], fail=True)
        self.assertEqual(len(client.calls), 1)
        self.assertIn("no produjo", note)
        np.testing.assert_array_equal(output, source)

    def test_qwen_model_and_recipe_follow_settings(self):
        settings = copy.deepcopy(es.load_settings()["edit"])
        settings["qwen_version"] = "qwen21"
        model, label = sre._regional_model("qwen_edit", settings)
        self.assertEqual(model["steps"], 8)
        self.assertEqual(model["cfg"], 1)
        self.assertEqual(model["model_file"], "qwen-image-2.1-turbo-Q4_K_M.gguf")
        self.assertIn("qwen21", label)

    def test_vision_pass_returns_measured_write_support_and_protects_heads(self):
        size = (400, 400)
        source = Image.new("RGB", size, (120, 110, 100))
        zone = np.zeros((400, 400), dtype=bool)
        zone[260:310, 150:230] = True
        protection = np.zeros_like(zone)
        protection[250:290, 200:250] = True
        manager = SimpleNamespace(_release_local_gpu_before_comfy=lambda: None)
        client, writes = AdversarialClient(), []
        settings = es.load_settings()["edit"]
        with ExitStack() as stack:
            stack.enter_context(patch.object(sre, "_harmonize_patch", side_effect=lambda patch, *a, **k: patch))
            stack.enter_context(patch.object(sre, "_match_edge_skin_tone", side_effect=lambda image, composed, *a: composed))
            stack.enter_context(patch.object(sre, "_body_destruction_reason", return_value=""))
            stack.enter_context(patch.object(sre, "_regenerated_scale_reason", return_value=""))
            stack.enter_context(patch.object(sre, "_measured_residual", return_value=None))
            output, note = sre._vision_zone_pass(
                manager, client, source, zone, np.ones_like(zone), "Edit", "", 42,
                settings, None, None, faces=[SimpleNamespace(bbox=np.array([50, 20, 90, 60]))],
                target_query="unlisted target", auto_cover=False, protected_mask=protection,
                write_recorder=writes.append)
        self.assertIsNotNone(output, note)
        self.assertEqual(len(writes), 1)
        self.assertFalse(writes[0][protection].any())
        np.testing.assert_array_equal(np.asarray(output)[~writes[0]], np.asarray(source)[~writes[0]])
        np.testing.assert_array_equal(np.asarray(output)[protection], np.asarray(source)[protection])


if __name__ == "__main__":
    unittest.main(verbosity=2)
