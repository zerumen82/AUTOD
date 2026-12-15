"""CPU contracts for local target correspondence and independent state clauses."""
import ast
import copy
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch
import unittest

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from roop.img_editor.object_grounding import localize_target_mask, compose_local_subject_surface
from roop.img_editor.selected_region_edit import _measured_state_zone, _zone_crop_box
from roop.img_editor import selected_region_edit as sre
from roop.img_editor.element_selection import load_settings


class LocalTargetContracts(unittest.TestCase):
    def setUp(self):
        self.settings = json.loads(Path('config/editor_selection.json').read_text(encoding='utf-8'))['edit']['local_target_refinement']
        self.image = Image.new('RGB', (300, 300))
        self.seed = np.zeros((300, 300), dtype=bool)
        self.seed[100:180, 100:160] = True

    def run_mask(self, candidate, seed=None, settings=None):
        seed = self.seed if seed is None else seed
        yy, xx = np.where(seed)
        box = _zone_crop_box(xx.min(), yy.min(), xx.max()+1, yy.max()+1, 300, 300, self.settings['measurement_context_fraction'])
        def probability(crop, query):
            self.assertEqual(query, 'unlisted target')
            self.assertEqual(crop.size, (box[2]-box[0], box[3]-box[1]))
            return np.asarray(candidate, dtype=float)[box[1]:box[3], box[0]:box[2]]
        return localize_target_mask(self.image, seed, 'unlisted target', SimpleNamespace(probability=probability), settings or self.settings)

    def test_tighter_connected_prediction_replaces_coarse_background(self):
        candidate = np.zeros_like(self.seed)
        candidate[120:180, 105:155] = True
        result, confirmed = self.run_mask(candidate)
        self.assertTrue(confirmed)
        np.testing.assert_array_equal(result, candidate)

    def test_other_instance_is_rejected(self):
        candidate = np.zeros_like(self.seed)
        candidate[75:95, 75:95] = True
        result, confirmed = self.run_mask(candidate)
        self.assertFalse(confirmed)
        np.testing.assert_array_equal(result, self.seed)

    def test_disconnected_neighbor_is_not_added(self):
        candidate = self.seed.copy()
        candidate[75:85, 75:85] = True
        result, confirmed = self.run_mask(candidate)
        self.assertTrue(confirmed)
        np.testing.assert_array_equal(result, self.seed)

    def test_one_missing_source_component_rejects_replacement(self):
        seed = np.zeros_like(self.seed)
        seed[80:110, 80:110] = True
        seed[160:190, 160:190] = True
        candidate = np.zeros_like(seed)
        candidate[80:110, 80:110] = True
        result, confirmed = self.run_mask(candidate, seed)
        self.assertFalse(confirmed)
        np.testing.assert_array_equal(result, seed)

    def test_weakly_attached_larger_object_is_rejected(self):
        candidate = np.zeros_like(self.seed)
        candidate[75:130, 75:180] = True
        result, confirmed = self.run_mask(candidate)
        self.assertFalse(confirmed)
        np.testing.assert_array_equal(result, self.seed)

    def test_saturated_prediction_is_rejected(self):
        result, confirmed = self.run_mask(np.ones_like(self.seed))
        self.assertFalse(confirmed)
        np.testing.assert_array_equal(result, self.seed)

    def test_invalid_predictions_and_inference_failure_preserve_seed(self):
        def broken(*args):
            raise RuntimeError('measured failure')
        for prediction in (None, np.zeros((1, 1)), np.full((136, 116), np.nan), broken):
            probability = prediction if callable(prediction) else lambda *args: prediction
            result, confirmed = localize_target_mask(self.image, self.seed, 'unlisted target', SimpleNamespace(probability=probability), self.settings)
            self.assertFalse(confirmed)
            np.testing.assert_array_equal(result, self.seed)

    def test_disabled_or_empty_mask_never_runs_inference(self):
        def forbidden(*args):
            self.fail('unexpected inference')
        for seed, settings in ((self.seed, dict(self.settings, enabled=False)), (np.zeros_like(self.seed), self.settings)):
            result, confirmed = localize_target_mask(self.image, seed, 'unlisted target', SimpleNamespace(probability=forbidden), settings)
            self.assertFalse(confirmed)
            np.testing.assert_array_equal(result, seed)

    def test_missing_probability_preserves_existing_masker_contract(self):
        result, confirmed = localize_target_mask(self.image, self.seed, 'unlisted target', object(), self.settings)
        self.assertFalse(confirmed)
        np.testing.assert_array_equal(result, self.seed)

    def test_tiny_local_prediction_cannot_drop_almost_entire_target(self):
        candidate = np.zeros_like(self.seed)
        candidate[120:130, 120:130] = True
        result, confirmed = self.run_mask(candidate)
        self.assertFalse(confirmed)
        np.testing.assert_array_equal(result, self.seed)

    def test_one_pixel_neighbor_cannot_be_legitimized_by_valid_component(self):
        candidate = np.zeros_like(self.seed)
        candidate[120:170, 110:150] = True
        candidate[75:101, 75:101] = True
        result, confirmed = self.run_mask(candidate)
        self.assertTrue(confirmed)
        self.assertEqual(int(result[75:101, 75:101].sum()), 0)
        self.assertEqual(int(result.sum()), 2000)

    def test_local_measurement_cannot_reintroduce_protected_region(self):
        protected = np.zeros_like(self.seed)
        protected[80:120, 110:150] = True
        seed = self.seed & ~protected
        yy, xx = np.where(seed)
        box = _zone_crop_box(xx.min(), yy.min(), xx.max()+1, yy.max()+1, 300, 300, self.settings['measurement_context_fraction'])
        candidate = self.seed | protected
        masker = SimpleNamespace(probability=lambda image, query: candidate[box[1]:box[3], box[0]:box[2]].astype(float))
        result, confirmed = localize_target_mask(self.image, seed, 'unlisted target', masker, self.settings, protected=protected)
        self.assertTrue(confirmed)
        self.assertFalse((result & protected).any())

    def test_invalid_configuration_preserves_seed(self):
        for key, value in (('min_seed_retention', float('nan')), ('generation_context_fraction', -1), ('write_margin_fraction', True), ('min_pixels', 0), ('preserve_original_reference', 'yes')):
            with self.subTest(key=key):
                settings = dict(self.settings, **{key: value})
                result, confirmed = self.run_mask(self.seed, settings=settings)
                self.assertFalse(confirmed)
                np.testing.assert_array_equal(result, self.seed)

    def test_protection_survives_write_margin_feather_and_poisson(self):
        source = Image.new('RGB', (300, 300), (120, 120, 120))
        zone = self.seed.copy()
        protected = np.zeros_like(zone)
        protected[80:130, 110:150] = True
        settings = dict(load_settings()['edit'])
        settings['target_write_margin_fraction'] = self.settings['write_margin_fraction']
        def generate(**options):
            width, height = options['image'].size
            yy, xx = np.indices((height, width))
            pixels = np.zeros((height, width, 3), dtype=np.uint8)
            pixels[..., 0] = 20
            pixels[..., 1] = 40
            pixels[..., 2] = 120 + (xx % 32).astype(np.uint8)*3
            return SimpleNamespace(image=Image.fromarray(pixels)), 'CPU composition fixture'
        manager = SimpleNamespace(_release_local_gpu_before_comfy=lambda: None)
        with patch.object(sre, '_measured_residual', return_value=0), patch.object(sre, '_regenerated_scale_reason', return_value=''):
            result, note = sre._vision_zone_pass(
                manager, SimpleNamespace(generate=generate), source, zone,
                np.ones_like(zone), 'remove unlisted target', '', 1, settings,
                lambda *args, **kwargs: None, lambda: False,
                target_query='unlisted target', auto_cover=False,
                protected_mask=protected,
                faces=[SimpleNamespace(bbox=np.array([0, 0, 10, 10]))],
            )
        self.assertIsNotNone(result, note)
        rgb = np.asarray(result)
        np.testing.assert_array_equal(rgb[protected], np.asarray(source)[protected])
        self.assertTrue(np.any(rgb[zone & ~protected] != np.asarray(source)[zone & ~protected]))
        np.testing.assert_array_equal(rgb[:20, :20], np.asarray(source)[:20, :20])

    def test_external_guard_still_rejects_writes_outside_authorized_support(self):
        source = Image.new('RGB', (300, 300), (120, 120, 120))
        edited = np.asarray(source).copy()
        edited[:25, :25] = (20, 40, 200)
        reason = sre._body_destruction_reason(source, Image.fromarray(edited), self.seed, write_support=self.seed)
        self.assertIn('fuera de la zona', reason)

    def test_global_contradiction_keeps_candidate_with_false_compliance_and_budget(self):
        tree = ast.parse(Path('roop/img_editor/img_editor_manager.py').read_text(encoding='utf-8'))
        manager_class = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'ImgEditorManager')
        method = next(node for node in manager_class.body if isinstance(node, ast.FunctionDef) and node.name == '_generate_intelligent')
        branch = next(node for node in ast.walk(method) if isinstance(node, ast.If) and ast.unparse(node.test) == 'described is not None')
        function = ast.parse('def exercise(self, described, pass_budget, passes_used, max_passes, img, prompt_raw, prompt):\n    pass').body[0]
        function.body = [copy.deepcopy(branch), ast.Return(value=ast.Constant(None))]
        module = ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[]))
        source = self.image
        candidate = Image.new('RGB', source.size, (20, 40, 120))
        budget = {'used': 1, 'max': 2}
        calls = []
        def global_gate(*args):
            calls.append(args)
            return 'unlisted target'
        manager = SimpleNamespace(
            _last_instruction_compliance={'source': 'described_subject', 'local_target_confirmed': True},
            _measured_removal_left=global_gate,
        )
        scope = {'described': (candidate, 'OK', Image.fromarray(self.seed.astype(np.uint8)*255)), 'pass_budget': budget,
                 'passes_used': 0, 'max_passes': 2, 'img': source, 'prompt_raw': 'remove target', 'prompt': 'remove target',
                 'engine': 'longcat'}
        exec(compile(module, 'real_manager_acceptance_branch', 'exec'), scope)
        result = scope['exercise'](manager, **{key: scope[key] for key in ('described', 'pass_budget', 'passes_used', 'max_passes', 'img', 'prompt_raw', 'prompt')})
        self.assertIs(result[0], candidate)
        self.assertFalse(manager._last_instruction_compliance['compliant'])
        self.assertIn('sin otra pasada', result[1])
        self.assertEqual(len(calls), 1)
        self.assertEqual(budget, {'used': 1, 'max': 2})

    def composition_fixture(self, heat=None, failed_fill=False):
        image = Image.new('RGB', (120, 120), (120, 120, 120))
        pixels = np.full((120, 120, 3), (30, 40, 190), dtype=np.uint8)
        pixels[40:80, 40:80] = (205, 155, 135)
        generated = Image.fromarray(pixels)
        write = np.zeros((120, 120), dtype=bool)
        write[20:100, 20:100] = True
        if heat is None:
            heat = np.zeros((120, 120), dtype=np.float32)
            heat[40:80, 40:80] = 0.9
        probability = heat if callable(heat) else lambda image, query: heat
        manager = SimpleNamespace(_get_clipseg_masker=lambda: SimpleNamespace(probability=probability))
        filled_masks = []
        def fill(crop, mask):
            filled_masks.append(np.asarray(mask)>127)
            if isinstance(failed_fill, Exception):
                raise failed_fill
            if failed_fill:
                raise RuntimeError('measured LaMa failure')
            return Image.new('RGB', crop.size, (120, 120, 120))
        with patch('roop.img_editor.lama_inpaint.is_available', return_value=True), patch('roop.img_editor.lama_inpaint.lama_inpaint', side_effect=fill):
            result, note = compose_local_subject_surface(manager, generated, generated, image, (0, 0, 120, 120), write, 'unlisted subject', load_settings()['edit'])
        return image, generated, write, result, note, filled_masks

    def test_composition_keeps_figure_and_original_background(self):
        image, generated, write, result, note, fills = self.composition_fixture()
        self.assertEqual(note, '')
        rgb = np.asarray(result)
        np.testing.assert_array_equal(rgb[60,60], np.asarray(generated)[60,60])
        np.testing.assert_array_equal(rgb[25,25], np.asarray(image)[25,25])
        np.testing.assert_array_equal(rgb[~write], np.asarray(image)[~write])
        self.assertEqual(len(fills), 1)
        np.testing.assert_array_equal(fills[0], write)
        self.assertTrue(fills[0][60,60], 'fill must erase the old object even beneath the new figure')

    def test_composition_rejects_saturated_or_invalid_subject_predictions(self):
        for heat in (np.ones((120,120)), np.full((120,120), np.nan), np.zeros((1,1)), np.zeros((120,120))):
            image, generated, write, result, note, fills = self.composition_fixture(heat)
            self.assertTrue(note)
            self.assertEqual(fills, [])
            np.testing.assert_array_equal(result, generated)

    def test_composition_failure_keeps_actual_model_image_and_warning(self):
        image, generated, write, result, note, fills = self.composition_fixture(failed_fill=True)
        self.assertIn('no verificada', note)
        np.testing.assert_array_equal(result, generated)

    def test_measured_nearby_skin_fills_small_semantic_hole(self):
        heat = np.zeros((120,120), dtype=np.float32)
        heat[40:80,40:80] = 0.9
        heat[59:61,40:80] = 0
        image, generated, write, result, note, fills = self.composition_fixture(heat)
        self.assertEqual(note, '')
        self.assertGreater(int(np.asarray(result)[60,60,0]), 190)

    def test_sparse_nonempty_subject_prediction_preserves_whole_model_figure(self):
        heat = np.zeros((120,120), dtype=np.float32)
        heat[60,60] = 0.9
        image, generated, write, result, note, fills = self.composition_fixture(heat)
        self.assertIn('insuficiente', note)
        self.assertEqual(fills, [])
        np.testing.assert_array_equal(result, generated)

    def test_partial_subject_cannot_discard_generated_skin(self):
        heat = np.zeros((120,120), dtype=np.float32)
        heat[40:80,40:60] = 0.9
        image, generated, write, result, note, fills = self.composition_fixture(heat)
        self.assertIn('perdería piel', note)
        self.assertEqual(fills, [])
        np.testing.assert_array_equal(result, generated)

    def test_actual_onnxruntime_exception_keeps_model_result_and_warning(self):
        from onnxruntime.capi.onnxruntime_pybind11_state import Fail
        image, generated, write, result, note, fills = self.composition_fixture(failed_fill=Fail('measured ORT failure'))
        self.assertIn('no verificada', note)
        np.testing.assert_array_equal(result, generated)

    def test_small_separated_components_keep_context_without_affecting_legacy_split(self):
        zone = np.zeros_like(self.seed)
        zone[50:100, 40:70] = True
        zone[170:220, 210:240] = True
        settings = dict(load_settings()['edit'])
        legacy = sre._split_zone_components(zone, settings)
        self.assertEqual(len(legacy), 2)
        self.assertEqual(len(sre._split_zone_components(zone)), 2)
        settings['component_split_min_native_side'] = settings['minimum_reference_side']
        grouped = sre._split_zone_components(zone, settings)
        self.assertEqual(len(grouped), 1)
        np.testing.assert_array_equal(grouped[0], zone)

    def test_large_separated_components_still_split_with_local_context_policy(self):
        zone = np.zeros((600,600), dtype=bool)
        zone[40:180, 40:140] = True
        zone[350:490, 400:500] = True
        settings = dict(load_settings()['edit'])
        settings['component_split_min_native_side'] = settings['minimum_reference_side']
        self.assertEqual(len(sre._split_zone_components(zone, settings)), 2)

    def test_background_tone_shift_cannot_turn_pale_skin_into_gray_floor(self):
        from roop.img_editor.img_editor_manager import _skin_pixels
        import cv2
        rgb = np.full((300,300,3), (220,220,220), dtype=np.uint8)
        rgb[30:250,80:220] = (210,170,155)
        image = Image.fromarray(rgb)
        generated = np.full((120,140,3), (198,198,198), dtype=np.uint8)
        generated[:,:100] = (180,154,146)
        support = np.zeros((300,300), dtype=bool)
        support[30:250,80:220] = True
        kwargs = dict(person_mask=support)
        before = sre._harmonize_patch(Image.fromarray(generated), image, (80,140,220,260), np.ones((120,140), dtype=bool), _skin_pixels(rgb), **kwargs)
        after = sre._harmonize_patch(Image.fromarray(generated), image, (80,140,220,260), np.ones((120,140), dtype=bool), _skin_pixels(rgb), harmonize_background=False, **kwargs)
        self.assertLess(float(_skin_pixels(np.asarray(before)[:,:90]).mean()), 0.1)
        self.assertGreater(float(_skin_pixels(np.asarray(after)[:,:90]).mean()), 0.9)
        ref = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)[60,100,0]
        delivered = cv2.cvtColor(np.asarray(after), cv2.COLOR_RGB2LAB)[:,:90,0].mean()
        self.assertLess(abs(float(ref)-float(delivered)), 12)

    def test_confirmed_local_route_uses_configured_model_recipe(self):
        from diagnostics.probe_editor_barefoot_state_20261113 import run_described, FakeMasker
        from roop.img_editor.img_editor_manager import ImgEditorManager
        from roop.img_editor.gen_prompt_config import get_longcat_model_config
        manager = ImgEditorManager()
        with patch('roop.img_editor.object_grounding.localize_target_mask', side_effect=lambda image, seed, *args, **kwargs: (seed, True)):
            captured, result, note = run_described(manager, {}, raw_prompt='la mujer debe ir sin medias', translated='The woman must go without stockings', masker=FakeMasker())
        self.assertIsNotNone(result, note)
        options = captured['kwargs']
        model = get_longcat_model_config()
        self.assertEqual(options['recipe']['steps'], model['steps'])
        self.assertEqual(options['recipe']['guidance'], model['cfg'])
        self.assertTrue(options['restore_background'])
        self.assertFalse(options['auto_cover'])

    def test_generic_configured_subject_query_recovers_unmeasured_description(self):
        valid = np.zeros((120,120), dtype=np.float32)
        valid[40:80,40:80] = 0.9
        fallback = load_settings()['edit']['removal_occlusion']['query']
        queries = []
        def probability(image, query):
            queries.append(query)
            return valid if query == fallback else np.zeros_like(valid)
        image, generated, write, result, note, fills = self.composition_fixture(probability)
        self.assertEqual(note, '')
        self.assertEqual(queries, ['unlisted subject', fallback])
        self.assertEqual(len(fills), 1)
        np.testing.assert_array_equal(np.asarray(result)[60,60], np.asarray(generated)[60,60])

    def state_manager(self):
        queries = []
        state = self.seed.copy()
        def generate(image, query):
            queries.append(query)
            return Image.fromarray(state.astype(np.uint8)*255)
        manager = SimpleNamespace(
            _get_clipseg_masker=lambda: SimpleNamespace(generate_mask=generate),
            _requested_removal_target=lambda raw, en: 'target' if raw == 'remove target' else '',
            _requested_change_scope=lambda clause: clause,
            _visual_request_queries=lambda texts: texts,
        )
        return manager, queries

    def test_named_target_does_not_reenter_via_coarse_state(self):
        manager, queries = self.state_manager()
        result, _, _ = _measured_state_zone(manager, self.image, np.ones_like(self.seed), 'remove target', 'remove target', exclude_named_targets=True)
        self.assertIsNone(result)
        self.assertEqual(queries, [])

    def test_independent_state_clause_is_still_measured(self):
        manager, queries = self.state_manager()
        result, _, _ = _measured_state_zone(manager, self.image, np.ones_like(self.seed), 'remove target and state request', '', exclude_named_targets=True)
        self.assertIsNotNone(result)
        self.assertIn('state request', queries)
        self.assertNotIn('remove target', queries)


if __name__ == '__main__':
    unittest.main()
