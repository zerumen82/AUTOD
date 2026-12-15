from pathlib import Path
p=Path('diagnostics/probe_editor_local_target_20261214.py')
s=p.read_text(encoding='utf-8-sig').replace('from types import SimpleNamespace\n','from types import SimpleNamespace\nfrom unittest.mock import patch\n')
s=s.replace('from roop.img_editor.selected_region_edit import _measured_state_zone, _zone_crop_box','from roop.img_editor.selected_region_edit import _measured_state_zone, _zone_crop_box\nfrom roop.img_editor import selected_region_edit as sre\nfrom roop.img_editor.element_selection import load_settings')
point='    def state_manager(self):\n'
new='''    def test_one_pixel_neighbor_cannot_be_legitimized_by_valid_component(self):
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

'''
assert s.count(point)==1
p.write_text(s.replace(point,new+point),encoding='utf-8')
p=Path('roop/img_editor/object_grounding.py')
s=p.read_text(encoding='utf-8').replace('Re-measure the same target locally; retain every anchored instance.', 'Re-measure a target locally, anchored to its original components.').replace('A local prediction may contract a coarse mask, but cannot select another\n    instance, drop a substantial original component, or accept a saturated\n    prediction.', 'A local prediction may contract a coarse mask. Every local component must\n    overlap the source evidence, every substantial source component must retain\n    evidence, and saturated predictions are rejected.')
p.write_text(s,encoding='utf-8')
