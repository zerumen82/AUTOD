"""Contracts for the explicitly approved whole-body reframe; CPU fixtures only."""

import os
import sys
import unittest
import copy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
from PIL import Image
from roop.img_editor.img_editor_manager import ImgEditorManager
from roop.img_editor.element_selection import load_settings


class BodyFramePolicy(unittest.TestCase):
    def setUp(self):
        self.manager = ImgEditorManager()
        self.image = Image.new("RGB", (100, 120))
        self.person = np.zeros((120, 100), np.uint8)
        self.person[10:115, 20:80] = 255
        self.person = Image.fromarray(self.person)
        self.faces = [SimpleNamespace(bbox=[35, 15, 65, 40], det_score=0.9)]
        self.facts = dict(
            body=True, pose=False, body_direction="change", body_intensity=0.8
        )
        self.passes = [dict(mask=self.person)]

    def accepts(self, facts=None, passes=None, region=None, faces=None):
        with patch.object(
            self.manager, "_build_clipseg_person_mask", return_value=self.person
        ):
            return self.manager._use_body_full_frame(
                self.image,
                self.facts if facts is None else facts,
                self.passes if passes is None else passes,
                region,
                self.faces if faces is None else faces,
            )

    def test_measured_whole_person_can_reframe(self):
        self.assertTrue(self.accepts())

    def test_clothing_without_the_face_keeps_local_route(self):
        mask = np.zeros((120, 100), np.uint8)
        mask[45:115, 20:80] = 255
        self.assertFalse(self.accepts(passes=[dict(mask=Image.fromarray(mask))]))

    def test_head_with_face_but_without_body_keeps_local_route(self):
        mask = np.zeros((120, 100), np.uint8)
        mask[10:45, 20:80] = 255
        self.assertFalse(self.accepts(passes=[dict(mask=Image.fromarray(mask))]))

    def test_distinct_part_and_requested_part_keep_local_route(self):
        self.assertFalse(self.accepts(region=self.person))
        self.assertFalse(
            self.accepts(passes=[dict(mask=self.person, requested_part=True)])
        )

    def test_missing_measurement_keeps_local_route(self):
        self.assertFalse(self.accepts(passes=[]))
        self.assertFalse(self.accepts(faces=[]))
        with patch.object(
            self.manager, "_build_clipseg_person_mask", return_value=None
        ):
            self.assertFalse(
                self.manager._use_body_full_frame(
                    self.image, self.facts, self.passes, None, self.faces
                )
            )

    def test_multiple_people_and_passes_keep_existing_routes(self):
        self.assertFalse(self.accepts(faces=self.faces * 2))
        self.assertFalse(self.accepts(passes=self.passes * 2))

    def test_exposure_pose_appearance_and_structural_routes_are_unchanged(self):
        for field in [
            "pose",
            "local_appearance",
            "local_region",
            "structural_add",
            "structural_remove",
            "scenario",
        ]:
            with self.subTest(field=field):
                self.assertFalse(self.accepts(facts={**self.facts, field: True}))
        for direction in ["cover", "uncover"]:
            self.assertFalse(
                self.accepts(facts={**self.facts, "body_direction": direction})
            )

    def test_disabled_policy_and_invalid_config(self):
        settings = copy.deepcopy(load_settings())
        settings["edit"]["body_frame_policy"]["enabled"] = False
        with patch(
            "roop.img_editor.element_selection.load_settings", return_value=settings
        ):
            self.assertFalse(self.accepts())
        settings["edit"]["body_frame_policy"]["enabled"] = True
        settings["edit"]["body_frame_policy"]["min_person_retention"] = float("nan")
        with patch(
            "roop.img_editor.element_selection.load_settings", return_value=settings
        ):
            with self.assertRaises(ValueError):
                self.accepts()

    def test_clothing_hint_with_whole_person_fallback_is_still_local(self):
        from roop.img_editor.img_editor_manager import _SCOPE_HINT, _SCOPE_HINT_APPLIED

        token = _SCOPE_HINT.set("clothing")
        applied = _SCOPE_HINT_APPLIED.set(True)
        try:
            self.assertFalse(self.accepts())
        finally:
            _SCOPE_HINT_APPLIED.reset(applied)
            _SCOPE_HINT.reset(token)

    def test_explicit_body_hint_allows_unmeasured_intensity(self):
        from roop.img_editor.img_editor_manager import _SCOPE_HINT, _SCOPE_HINT_APPLIED

        self.assertFalse(self.accepts(facts={**self.facts, "body_intensity": 0.45}))
        token = _SCOPE_HINT.set("body")
        applied = _SCOPE_HINT_APPLIED.set(True)
        try:
            self.assertTrue(self.accepts(facts={**self.facts, "body_intensity": 0.45}))
        finally:
            _SCOPE_HINT_APPLIED.reset(applied)
            _SCOPE_HINT.reset(token)

    def test_all_body_retry_causes_use_the_approved_template(self):
        import ast

        tree = ast.parse(
            Path("roop/img_editor/img_editor_manager.py").read_text(encoding="utf-8")
        )
        candidates = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.If)
            and ast.unparse(node.test) in ("body_full_frame", "added_face")
            and any(
                isinstance(child, ast.If) and ast.unparse(child.test) == "ghost"
                for child in ast.walk(node)
            )
            and any(
                isinstance(child, ast.Assign)
                and any(
                    isinstance(target, ast.Name) and target.id == "retry_prompt"
                    for target in child.targets
                )
                for child in ast.walk(node)
            )
        ]
        self.assertTrue(candidates)
        branch = max(candidates, key=lambda node: node.end_lineno - node.lineno)
        module = ast.fix_missing_locations(ast.Module(body=[branch], type_ignores=[]))
        for ghost in (False, True):
            namespace = dict(
                body_full_frame=True,
                added_face=False,
                ghost=ghost,
                fast_prompt="approved reframe prompt",
                edit_text="Make the person taller",
                prompt_authority=True,
                authority_facts={"pose": False},
                print=lambda *args, **kwargs: None,
            )
            exec(compile(module, "real_retry_branch", "exec"), namespace)
            self.assertEqual(namespace["retry_prompt"], namespace["fast_prompt"])

    def test_relocated_face_is_accepted_and_duplicates_are_not_people(self):
        faces = [
            SimpleNamespace(bbox=[10, 70, 30, 95], det_score=0.9),
            SimpleNamespace(bbox=[11, 71, 31, 96], det_score=0.85),
        ]
        with patch.object(self.manager, "_detect_edit_faces", return_value=faces):
            self.assertTrue(self.manager._body_frame_has_one_face(self.image))

    def test_real_sized_badge_is_not_an_additional_face(self):
        faces = [
            SimpleNamespace(bbox=[211.855, 41.159, 274.149, 124.696], det_score=0.775),
            SimpleNamespace(bbox=[296.294, 280.022, 311.503, 297.919], det_score=0.247),
        ]
        with patch.object(self.manager, "_detect_edit_faces", return_value=faces):
            self.assertTrue(self.manager._body_frame_has_one_face(self.image))
        with patch.object(self.manager, "_detect_edit_faces", return_value=faces[1:]):
            self.assertFalse(self.manager._body_frame_has_one_face(self.image))

    def test_extra_or_absent_face_is_rejected(self):
        for faces in [
            [],
            self.faces + [SimpleNamespace(bbox=[70, 80, 95, 115], det_score=0.8)],
        ]:
            with patch.object(self.manager, "_detect_edit_faces", return_value=faces):
                self.assertFalse(self.manager._body_frame_has_one_face(self.image))

    def test_body_prompt_allows_background_without_forcing_a_new_pose(self):
        text = self.manager._compose_generation_prompt(
            "Make the measured person taller",
            engine="longcat",
            magnitude=0.85,
            body_transform=True,
            body_reframe=True,
        )
        self.assertIn("framing may adjust", text)
        self.assertNotIn("exact same framing", text)
        local = self.manager._compose_generation_prompt(
            "Change the measured surface",
            engine="longcat",
            magnitude=0.85,
            body_transform=True,
        )
        self.assertIn("exact same framing", local)


if __name__ == "__main__":
    unittest.main()
