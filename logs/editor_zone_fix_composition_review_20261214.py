from pathlib import Path
import json
p=Path('config/editor_selection.json')
d=json.loads(p.read_text(encoding='utf-8'))
d['edit']['local_target_refinement']['min_subject_write_fraction']=0.1
d['edit']['local_target_refinement']['min_generated_skin_retention']=0.8
p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
p=Path('roop/img_editor/object_grounding.py')
s=p.read_text(encoding='utf-8')
s=s.replace('"max_crop_coverage", "max_photo_coverage")','"max_crop_coverage", "max_photo_coverage",\n                     "min_subject_write_fraction", "min_generated_skin_retention")')
s=s.replace('''        surface = settings["measured_silhouette"]
        reach =''','''        policy = settings["local_target_refinement"]
        subject_share = int((foreground & write_crop).sum()) / max(1, int(write_crop.sum()))
        if subject_share < policy["min_subject_write_fraction"]:
            return patch, "medición insuficiente del sujeto generado; composición omitida"
        surface = settings["measured_silhouette"]
        reach =''')
s=s.replace('''        foreground |= _skin_pixels(np.asarray(raw_patch.convert("RGB"))) & (distance <= reach)
        crop =''','''        raw_skin = _skin_pixels(np.asarray(raw_patch.convert("RGB")))
        foreground |= raw_skin & (distance <= reach)
        generated_skin = raw_skin & write_crop
        if generated_skin.any():
            retained = int((foreground & generated_skin).sum()) / int(generated_skin.sum())
            if retained < policy["min_generated_skin_retention"]:
                return patch, "la composición perdería piel generada; se conserva el bruto"
        crop =''')
s=s.replace('    except (RuntimeError, ValueError, TypeError, KeyError, OSError, AttributeError, cv2.error) as error:', '    except Exception as error:')
p.write_text(s,encoding='utf-8')
p=Path('diagnostics/probe_editor_local_target_20261214.py')
s=p.read_text(encoding='utf-8')
s=s.replace("            if failed_fill:\n                raise RuntimeError('measured LaMa failure')", "            if isinstance(failed_fill, Exception):\n                raise failed_fill\n            if failed_fill:\n                raise RuntimeError('measured LaMa failure')")
point='    def state_manager(self):\n'
new='''    def test_sparse_nonempty_subject_prediction_preserves_whole_model_figure(self):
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

'''
assert s.count(point)==1
p.write_text(s.replace(point,new+point),encoding='utf-8')
