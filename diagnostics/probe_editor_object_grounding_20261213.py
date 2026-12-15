"""CPU support/protection contracts; these do not certify rendered quality."""
import copy
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from roop.img_editor.object_grounding import refine_target_mask, target_occlusion
from roop.img_editor.img_editor_manager import ImgEditorManager


class GroundingContracts(unittest.TestCase):
    def setUp(self):
        self.settings = json.loads(Path("config/editor_selection.json").read_text(encoding="utf-8"))["edit"]["removal_grounding"]
        self.image = Image.new("RGB", (200, 200))
        self.seed = np.zeros((200, 200), np.uint8)
        self.seed[90:110, 90:110] = 255

    def run_refine(self, probability, settings=None):
        return np.asarray(refine_target_mask(
            self.image, Image.fromarray(self.seed), "unlisted element",
            SimpleNamespace(probability=probability), settings or self.settings)) > 0

    def test_connected_target_grows_but_disconnected_neighbor_is_excluded(self):
        def probability(crop, query):
            self.assertEqual(query, "unlisted element")
            heat = np.zeros((crop.height, crop.width), np.float32)
            center = crop.height // 2
            heat[center-10:center+20, center-10:center+10] = .9
            heat[1:4, 1:4] = .99
            return heat
        result = self.run_refine(probability)
        self.assertTrue(result[90:120,90:110].all())
        self.assertEqual(int(result.sum()), 600)

    def test_saturated_response_cannot_expand_to_frame(self):
        result = self.run_refine(lambda crop, _query: np.ones((crop.height,crop.width)))
        self.assertTrue(np.array_equal(result, self.seed > 0))

    def test_nan_or_missing_prediction_preserves_seed(self):
        for value in (None, float("nan")):
            result = self.run_refine(lambda crop,_query: None if value is None else np.full((crop.height,crop.width),value))
            self.assertTrue(np.array_equal(result, self.seed > 0))

    def test_empty_seed_never_invents_region(self):
        self.seed[:] = 0
        def forbidden(*_args):
            self.fail("No semantic seed can authorize a prediction")
        self.assertFalse(self.run_refine(forbidden).any())

    def test_no_seed_retention_rejects_unrelated_surface(self):
        def probability(crop,_query):
            heat=np.zeros((crop.height,crop.width))
            heat[:2,:2]=1
            return heat
        self.assertTrue(np.array_equal(self.run_refine(probability),self.seed > 0))

    def test_disable_is_reversible_and_keeps_source_mask(self):
        settings=copy.deepcopy(self.settings)
        settings["enabled"]=False
        def forbidden(*_args):
            self.fail("Disabled refinement performed inference")
        self.assertTrue(np.array_equal(self.run_refine(forbidden,settings),self.seed > 0))

    def test_without_human_faces_disconnected_parts_survive(self):
        self.seed[130:140,130:140]=255
        result=ImgEditorManager._removal_face_component(
            self.seed,[SimpleNamespace(bbox=(10,10,20,20))])
        np.testing.assert_array_equal(result,self.seed)

    def test_face_bbox_grazing_one_pixel_cannot_discard_other_parts(self):
        self.seed[:]=0
        self.seed[50:70,50:70]=255
        self.seed[100:110,100:110]=255
        result=ImgEditorManager._removal_face_component(
            self.seed,[SimpleNamespace(bbox=(20,20,51,51))])
        np.testing.assert_array_equal(result,self.seed)

    def test_semantically_stronger_occluder_is_preserved(self):
        settings=json.loads(Path("config/editor_selection.json").read_text(encoding="utf-8"))["edit"]["removal_occlusion"]
        def probability(crop,query):
            heat=np.full((crop.height,crop.width),.2)
            cy,cx=crop.height//2,crop.width//2
            if query==settings["query"]:
                heat[cy-2:cy+2,cx-3:cx]=.9
            else:
                heat[cy-10:cy+10,cx-10:cx+10]=.7
            return heat
        mask=target_occlusion(self.image,Image.fromarray(self.seed),"unlisted element",SimpleNamespace(probability=probability),settings)
        protected=np.asarray(mask)>0
        self.assertEqual(int(protected.sum()),12)
        self.assertTrue(protected[98:102,97:100].all())
        self.assertFalse(protected[100,105])

    def test_target_face_does_not_exempt_touching_neighbour(self):
        settings=json.loads(Path("config/editor_selection.json").read_text(encoding="utf-8"))["edit"]["removal_occlusion"]
        def probability(crop,query):
            return np.full((crop.height,crop.width), .9 if query==settings["query"] else .1)
        protected=target_occlusion(self.image,Image.fromarray(self.seed),"named subject",
            SimpleNamespace(probability=probability),settings,[SimpleNamespace(bbox=(95,95,105,105))])
        protected=np.asarray(protected)>0
        self.assertFalse(protected[self.seed>0].any())
        self.assertTrue(protected[85,100],"touching neighbour outside the target became writable")

    def test_compound_clause_excludes_its_protected_pixels(self):
        manager=ImgEditorManager()
        veto=np.zeros_like(self.seed)
        veto[95:105,95:105]=255
        with patch.object(manager,"_measured_region_passes",return_value=[{
            "mask":Image.fromarray(self.seed),"protected":Image.fromarray(veto)}]):
            result=manager._compound_clause_zone(self.image,"Remove the element","Remove the element",{"structural_remove":True},[])
        self.assertEqual(int((np.asarray(result)>0).sum()),300)
        self.assertFalse((np.asarray(result)[veto>0]>0).any())

    def test_added_face_does_not_prove_named_object_was_added(self):
        manager=ImgEditorManager()
        with patch.object(manager,"_prompt_authority_facts",return_value={"structural_add":True}), \
             patch.object(manager,"_detect_edit_faces",side_effect=[[],[object()]]), \
             patch.object(manager,"_get_clipseg_masker",return_value=None):
            result=manager._measure_requested_change(self.image,self.image,"Add a dog","Add a dog")
        self.assertIsNotNone(result)
        self.assertFalse(result["ok"])

    def test_missing_appearance_zone_is_unknown_not_success(self):
        manager=ImgEditorManager()
        with patch.object(manager,"_prompt_authority_facts",return_value={"local_appearance":True}):
            result=manager._measure_requested_change(self.image,self.image,"Change the feature","Change the feature")
        self.assertIsNone(result)

    def test_legacy_named_person_can_be_removed_with_measured_face(self):
        manager=ImgEditorManager()
        def probability(crop,query):
            return np.full((crop.height,crop.width), .9 if query=="person" else .1)
        masker=SimpleNamespace(generate_mask=lambda *_args: Image.fromarray(self.seed), probability=probability)
        with patch.object(manager,"_get_clipseg_masker",return_value=masker):
            result=manager._build_object_removal_mask(self.image,"named subject",faces=[SimpleNamespace(bbox=(95,95,105,105))])
        self.assertIsNotNone(result)
        self.assertTrue((np.asarray(result)[self.seed>0]>0).all())

    def test_comfy_preflight_runs_after_late_measurement_without_changing_request(self):
        manager=ImgEditorManager()
        order=["late face measurement"]
        marker=object()
        def generate(*args,**kwargs):
            order.append("generate")
            self.assertEqual(args,("image argument",))
            self.assertEqual(kwargs,{"seed":37})
            return marker
        client=SimpleNamespace(generate=generate)
        with patch.object(manager,"_release_local_gpu_before_comfy",side_effect=lambda: order.append("release")):
            result=manager._generate_after_gpu_release(client,"image argument",seed=37)
        self.assertIs(result,marker)
        self.assertEqual(order,["late face measurement","release","generate"])

    def test_result_face_verification_uses_cpu_analyser(self):
        face=SimpleNamespace(bbox=(10,10,30,30),det_score=.95)
        analyser=SimpleNamespace(get=lambda _image:[face])
        with patch("roop.face_util.get_face_analyser_cpu",return_value=analyser) as cpu, \
             patch("roop.face_util.get_face_analyser",side_effect=AssertionError("late verifier reloaded CUDA")) as cuda:
            found=ImgEditorManager._detect_edit_faces(self.image)
        self.assertEqual(found,[face])
        cpu.assert_called_once()
        cuda.assert_not_called()

    def test_removal_complements_preserve_unlisted_targets_across_grammar(self):
        for prompt,target in (("elimina al perro","perro"),
                              ("eliminates the dog","dog"),
                              ("deletes the striped container","striped container"),
                              ("quita al elemento desconocido","elemento desconocido"),
                              ("Remove the cobalt vessel beside the cup","cobalt vessel")):
            self.assertEqual(ImgEditorManager._extract_removal_target(prompt),target)


if __name__ == "__main__":
    unittest.main()
