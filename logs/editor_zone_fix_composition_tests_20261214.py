from pathlib import Path
p=Path('roop/img_editor/object_grounding.py')
s=p.read_text(encoding='utf-8').replace('or not isinstance(settings["preserve_original_reference"], bool)):', 'or not isinstance(settings["preserve_original_reference"], bool)\n                or not isinstance(settings.get("restore_background", False), bool)):')
s=s.replace('except (RuntimeError, ValueError, OSError, AttributeError, cv2.error) as error:', 'except (RuntimeError, ValueError, TypeError, KeyError, OSError, AttributeError, cv2.error) as error:')
p.write_text(s,encoding='utf-8')
p=Path('diagnostics/probe_editor_local_target_20261214.py')
s=p.read_text(encoding='utf-8').replace('from roop.img_editor.object_grounding import localize_target_mask', 'from roop.img_editor.object_grounding import localize_target_mask, compose_local_subject_surface')
point='    def state_manager(self):\n'
new='''    def composition_fixture(self, heat=None, failed_fill=False):
        image = Image.new('RGB', (120, 120), (120, 120, 120))
        pixels = np.full((120, 120, 3), (30, 40, 190), dtype=np.uint8)
        pixels[40:80, 40:80] = (205, 155, 135)
        generated = Image.fromarray(pixels)
        write = np.zeros((120, 120), dtype=bool)
        write[20:100, 20:100] = True
        if heat is None:
            heat = np.zeros((120, 120), dtype=np.float32)
            heat[40:80, 40:80] = 0.9
        manager = SimpleNamespace(_get_clipseg_masker=lambda: SimpleNamespace(probability=lambda image, query: heat))
        filled_masks = []
        def fill(crop, mask):
            filled_masks.append(np.asarray(mask)>127)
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

'''
assert s.count(point)==1
p.write_text(s.replace(point,new+point),encoding='utf-8')
p=Path('diagnostics/verify_editor_zone_fix_real_20261214.py')
s=p.read_text(encoding='utf-8')
s=s.replace("    manager = ImgEditorManager()\n    report = []", "    manager = ImgEditorManager()\n    code_snapshot = {name: hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in ('roop/img_editor/selected_region_edit.py', 'roop/img_editor/object_grounding.py', 'roop/img_editor/img_editor_manager.py', 'config/editor_selection.json')}\n    report = []")
s=s.replace("'user_visual_acceptance': 'pending'}", "'user_visual_acceptance': 'pending', 'code_snapshot': code_snapshot}")
p.write_text(s,encoding='utf-8')
