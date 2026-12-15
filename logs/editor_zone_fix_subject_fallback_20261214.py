from pathlib import Path
p=Path('roop/img_editor/object_grounding.py')
s=p.read_text(encoding='utf-8')
start=s.index('        heat = masker.probability(raw_patch, subject_query)',s.index('def compose_local_subject_surface'))
end=s.index('        crop = image.crop(box).convert("RGB")',start)
new='''        policy = settings["local_target_refinement"]
        surface = settings["measured_silhouette"]
        reach = max(1, int(round(max(raw_patch.size) * surface["reach_fraction"])))
        raw_skin = _skin_pixels(np.asarray(raw_patch.convert("RGB")))
        generated_skin = raw_skin & write_crop
        queries = dict.fromkeys((subject_query, settings["removal_occlusion"]["query"]))
        foreground = None
        measurement_note = "sujeto generado sin medición"
        for measured_query in queries:
            if not measured_query:
                continue
            heat = masker.probability(raw_patch, measured_query)
            if heat is None:
                continue
            heat = np.asarray(heat)
            if heat.shape != write_crop.shape or not np.isfinite(heat).all():
                measurement_note = "medición del sujeto generado no válida"
                continue
            candidate = heat >= policy["probability_threshold"]
            if not (candidate & write_crop).any() or candidate.all():
                measurement_note = "sujeto generado sin separación de fondo"
                continue
            subject_share = int((candidate & write_crop).sum()) / max(1, int(write_crop.sum()))
            if subject_share < policy["min_subject_write_fraction"]:
                measurement_note = "medición insuficiente del sujeto generado; composición omitida"
                continue
            distance = cv2.distanceTransform((~candidate).astype(np.uint8), cv2.DIST_L2, 5)
            candidate |= raw_skin & (distance <= reach)
            if generated_skin.any():
                retained = int((candidate & generated_skin).sum()) / int(generated_skin.sum())
                if retained < policy["min_generated_skin_retention"]:
                    measurement_note = "la composición perdería piel generada; se conserva el bruto"
                    continue
            foreground = candidate
            break
        if foreground is None:
            return patch, measurement_note
'''
s=s[:start]+new+s[end:]
p.write_text(s,encoding='utf-8')
p=Path('diagnostics/probe_editor_local_target_20261214.py')
s=p.read_text(encoding='utf-8')
s=s.replace('manager = SimpleNamespace(_get_clipseg_masker=lambda: SimpleNamespace(probability=lambda image, query: heat))', 'probability = heat if callable(heat) else lambda image, query: heat\n        manager = SimpleNamespace(_get_clipseg_masker=lambda: SimpleNamespace(probability=probability))')
point='    def state_manager(self):\n'
new='''    def test_generic_configured_subject_query_recovers_unmeasured_description(self):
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

'''
assert s.count(point)==1
p.write_text(s.replace(point,new+point),encoding='utf-8')
