"""Check illumination transfer, bounded writes and configuration contracts."""
from pathlib import Path
import sys
import unittest
import copy
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from roop.img_editor.img_editor_manager import ImgEditorManager  # noqa: E402
from roop.img_editor.element_selection import load_settings  # noqa: E402


class MeasuredRepairs(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(51554)
        self.source = rng.integers(60, 200, (120, 200, 3), dtype=np.uint8)
        self.mask = np.zeros((120, 200), np.uint8)
        self.mask[30:90, 70:150] = 255
        self.box = (60, 20, 160, 100)

    def transfer(self, value):
        generated = Image.new("RGB", (100, 80), (value, value, value))
        result = ImgEditorManager._recolor_source_texture(
            Image.fromarray(self.source), generated, Image.fromarray(self.mask), self.box)
        self.assertIsNotNone(result)
        out = np.asarray(result)
        exterior = cv2.dilate(self.mask, np.ones((13, 13), np.uint8)) == 0
        self.assertTrue(np.array_equal(out[exterior], self.source[exterior]))
        return out

    def test_darkening_changes_luminance_instead_of_only_chroma(self):
        out = self.transfer(15)
        self.assertLess(float(out[40:80, 80:140].mean()), float(self.source[40:80, 80:140].mean()) * .6)

    def test_lightening_changes_luminance_without_moving_source_details(self):
        out = self.transfer(245)
        self.assertGreater(float(out[40:80, 80:140].mean()), float(self.source[40:80, 80:140].mean()) + 40)

    def body_zone(self, candidate, faces=()):
        source = Image.new("RGB", (100, 100), (100, 100, 100))
        generated = Image.new("RGB", (100, 100), (160, 160, 160))
        seed = np.zeros((100, 100), np.uint8)
        seed[20:80, 20:60] = 255
        manager = ImgEditorManager()
        masker = SimpleNamespace(generate_mask=lambda *_args: Image.fromarray(candidate))
        with patch.object(manager, "_request_region_on_subject", return_value=None), patch.object(manager, "_get_clipseg_masker", return_value=masker):
            result = manager._body_paste_zone(source, generated, Image.fromarray(seed), None,
                ["Make the measured subject larger"], (0, 0, 100, 100), faces=faces)
        self.assertIsNotNone(result)
        return np.asarray(result)

    def test_full_subject_union_copies_readonly_pil_array(self):
        candidate = np.zeros((100, 100), np.uint8)
        candidate[15:85, 15:70] = 255
        result = self.body_zone(candidate)
        self.assertGreater(int((result > 0).sum()), 2400)

    def test_single_person_fallback_includes_generated_head(self):
        manager = ImgEditorManager()
        source = Image.new("RGB", (100, 100), (100, 100, 100))
        generated = Image.new("RGB", (100, 100), (160, 160, 160))
        seed = np.zeros((100, 100), np.uint8)
        seed[20:80, 20:60] = 255
        before = seed.copy()
        before[10:20, 20:60] = 255
        after = np.zeros_like(seed)
        after[15:85, 30:70] = 255
        face = SimpleNamespace(bbox=(25, 30, 35, 40))
        masker = SimpleNamespace(generate_mask=lambda *_args: None)
        with patch.object(manager, "_request_region_on_subject", return_value=None), patch.object(manager, "_get_clipseg_masker", return_value=masker), patch.object(manager, "_build_clipseg_person_mask", side_effect=[Image.fromarray(before), Image.fromarray(after)]), patch.object(manager, "_detect_edit_faces", return_value=[face]):
            result = manager._body_paste_zone(source, generated, Image.fromarray(seed), None,
                ["Make the measured subject larger"], (0, 0, 100, 100), faces=[face])
        arr = np.asarray(result)
        self.assertGreater(int(arr[12, 25]), 0)
        self.assertGreater(int(arr[75, 65]), 0)
        self.assertEqual(int(arr[50, 90]), 0)

    def test_person_measurement_failure_preserves_optional_result_contract(self):
        manager = ImgEditorManager()
        def failed_segment(*_args, **_kwargs):
            raise RuntimeError("measurement failed")
        segmenter = SimpleNamespace(device="cpu", model=SimpleNamespace(to=lambda *_args: None),
                                    is_available=lambda: True, segment_with_prompt=failed_segment)
        with patch.object(manager, "_get_clothing_segmenter", return_value=segmenter):
            self.assertIsNone(manager._build_clipseg_person_mask(Image.new("RGB", (100, 100))))

    def test_generic_person_fallback_never_discards_measured_seed(self):
        manager = ImgEditorManager()
        source = Image.new("RGB", (100, 100), (100, 100, 100))
        generated = Image.new("RGB", (100, 100), (160, 160, 160))
        seed = np.zeros((100, 100), np.uint8)
        seed[20:80, 20:60] = 255
        before = np.zeros_like(seed)
        before[20:60, 20:50] = 255
        after = np.zeros_like(seed)
        after[20:60, 30:70] = 255
        face = SimpleNamespace(bbox=(25, 30, 35, 40))
        masker = SimpleNamespace(generate_mask=lambda *_args: None)
        with patch.object(manager, "_request_region_on_subject", return_value=None), patch.object(manager, "_get_clipseg_masker", return_value=masker), patch.object(manager, "_build_clipseg_person_mask", side_effect=[Image.fromarray(before), Image.fromarray(after)]), patch.object(manager, "_detect_edit_faces", return_value=[face]):
            result = manager._body_paste_zone(source, generated, Image.fromarray(seed), None,
                ["Make the measured subject larger"], (0, 0, 100, 100), faces=[face])
        arr = np.asarray(result)
        self.assertTrue(np.all(arr[seed > 0] > 0))
        self.assertEqual(int(arr[50, 90]), 0)

    def test_saturated_geometry_cannot_make_background_writable(self):
        candidate = np.full((100, 100), 255, np.uint8)
        candidate[:5] = 0
        result = self.body_zone(candidate)
        self.assertEqual(int(result[50, 90]), 0)

    def test_connected_neighbor_face_cannot_expand_target_support(self):
        candidate = np.zeros((100, 100), np.uint8)
        candidate[15:85, 15:90] = 255
        result = self.body_zone(candidate, [SimpleNamespace(bbox=(75, 30, 85, 40))])
        self.assertEqual(int(result[35, 80]), 0)

    def test_people_restore_handles_larger_model_output(self):
        manager = ImgEditorManager()
        source = Image.new("RGB", (100, 100), (35, 75, 110))
        generated = Image.new("RGB", (200, 200), (150, 200, 180))
        foreground = np.zeros((100, 100), np.uint8)
        foreground[20:80, 20:80] = 255
        output = manager._restore_measured_people(source, generated, Image.fromarray(foreground))
        self.assertEqual(output.size, source.size)
        np.testing.assert_array_equal(np.asarray(output)[40:60, 40:60], np.asarray(source)[40:60, 40:60])
        np.testing.assert_array_equal(np.asarray(output)[0, 0], np.array([150, 200, 180]))

    def test_whole_subject_is_not_reclassified_as_body_part(self):
        manager = ImgEditorManager()
        self.assertEqual(manager._body_part_queries(["Make the astronaut taller"]), [])
        self.assertEqual(manager._body_part_queries(["Change the astronaut suit to blue"]), [])

    def test_all_body_compositors_receive_face_references(self):
        import ast
        tree = ast.parse((ROOT / "roop/img_editor/img_editor_manager.py").read_text(encoding="utf-8-sig"))
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Attribute) and node.func.attr == "_body_paste_zone"]
        self.assertGreaterEqual(len(calls), 4)
        for call in calls:
            self.assertTrue(any(keyword.arg == "faces" for keyword in call.keywords),
                            f"body compositor at line {call.lineno} lost neighbor references")

    def test_sampling_preserves_spatial_reference_for_every_measured_recipe(self):
        for name in ("surface", "removal", "background"):
            recipe = ImgEditorManager._measured_sampling(name)
            self.assertFalse(recipe["no_kontext"])
            self.assertGreater(recipe["num_inference_steps"], 0)

    def test_sampling_rejects_invalid_strength(self):
        settings = copy.deepcopy(load_settings())
        settings["edit"]["measured_sampling"]["surface"]["denoise"] = 0
        with patch("roop.img_editor.element_selection.load_settings", return_value=settings):
            with self.assertRaises(ValueError):
                ImgEditorManager._measured_sampling("surface")


if __name__ == "__main__":
    unittest.main()
