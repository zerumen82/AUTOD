from pathlib import Path
p=Path('diagnostics/probe_editor_local_target_20261214.py')
s=p.read_text(encoding='utf-8')
point='    def state_manager(self):\n'
new='''    def test_background_tone_shift_cannot_turn_pale_skin_into_gray_floor(self):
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

'''
assert s.count(point)==1
p.write_text(s.replace(point,new+point),encoding='utf-8')
