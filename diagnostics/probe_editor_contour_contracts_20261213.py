"""Boundary invariants and real local semantic scores; no backend generation."""
import os,sys,unittest,copy
os.environ["HF_HUB_OFFLINE"]="1"
os.environ["TRANSFORMERS_OFFLINE"]="1"
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import numpy as np,torch
from PIL import Image
from unittest.mock import patch
from types import SimpleNamespace
from roop.img_editor.element_selection import load_settings
from roop.img_editor.measured_contour import _spread_points,_seed_components,measure_contour
from roop.img_editor.img_editor_manager import ImgEditorManager

torch.set_num_threads(4)
class ContourContracts(unittest.TestCase):
 def test_points_never_leave_disconnected_evidence(self):
  seed=np.zeros((80,120),bool);seed[10:30,10:40]=True;seed[50:70,80:110]=True
  points=_spread_points(seed,3)
  self.assertEqual(len(points),3)
  self.assertTrue(all(seed[y,x] for x,y in points))
  self.assertTrue(any(x>80 for x,y in points))
 def test_disconnected_neighbour_is_not_part_of_the_selected_instance(self):
  seed=np.zeros((80,140),bool);seed[20:50,10:45]=True
  candidates=seed.copy();candidates[20:50,90:125]=True
  keep=_seed_components(candidates,seed,.1)
  self.assertTrue(np.array_equal(keep,seed))
 def test_connected_neighbour_core_abstains_before_model_load(self):
  img=Image.new("RGB",(140,80));seed=np.zeros((80,140),np.uint8);seed[20:50,10:45]=255
  heat=np.zeros((80,140),np.float32);heat[20:50,10:45]=.9;heat[20:50,90:125]=.9;heat[34,45:90]=.9
  cfg=load_settings()["edit"]["measured_contour"]
  with patch("roop.img_editor.measured_contour._local_model",side_effect=AssertionError("ambiguous instance must abstain")):
   self.assertIsNone(measure_contour(img,Image.fromarray(seed),"surface",lambda *_:heat,cfg))
 def test_final_union_cannot_multiply_the_growth_budget(self):
  manager=ImgEditorManager();img=Image.new("RGB",(100,100));seed=np.zeros((100,100),np.uint8);seed[20:30,20:40]=255
  source=np.zeros_like(seed);source[20:40,20:45]=255
  target=np.zeros_like(seed);target[20:45,20:70]=255
  with patch("roop.img_editor.measured_contour.measure_contour",side_effect=[(Image.fromarray(source),[]),(Image.fromarray(target),[])]),patch.object(manager,"_get_clipseg_masker",return_value=SimpleNamespace(probability=lambda *_:None)),patch.object(manager,"_request_change_queries",return_value=["surface"]):
   self.assertIsNone(manager._body_surface_finish(img,img,Image.fromarray(seed),["Change the surface material"],None,[]))
 def test_second_person_without_instance_ownership_uses_existing_route(self):
  img=Image.new("RGB",(140,80));seed=Image.new("L",img.size,255)
  faces=[SimpleNamespace(bbox=[5,5,20,20]),SimpleNamespace(bbox=[110,5,125,20])]
  cfg=load_settings()["edit"]["measured_contour"]
  with patch("roop.img_editor.measured_contour._local_model",side_effect=AssertionError("uncertain instance must abstain")):
   self.assertIsNone(measure_contour(img,seed,"surface",lambda *_:np.ones((80,140)),cfg,faces))
 def test_material_pattern_pixels_come_from_generation(self):
  manager=ImgEditorManager();source=Image.new("RGB",(120,100),(90,90,90))
  generated=np.zeros((100,120,3),np.uint8);generated[:]=(20,40,210);generated[:,::2]=(240,240,240)
  support=np.zeros((100,120),np.uint8);support[20:80,25:95]=255
  with patch("roop.img_editor.measured_contour.measure_contour",return_value=(Image.fromarray(support),[])),patch.object(manager,"_get_clipseg_masker",return_value=SimpleNamespace(probability=lambda *_:None)),patch.object(manager,"_request_change_queries",return_value=["measured surface"]):
   result=manager._body_surface_finish(source,Image.fromarray(generated),Image.fromarray(support),["Change the surface material and pattern"],None,[])
  self.assertIsNotNone(result)
  self.assertTrue(np.array_equal(np.asarray(result)[35:65,40:80],generated[35:65,40:80]))
  self.assertTrue(np.array_equal(np.asarray(result)[:10],np.asarray(source)[:10]))
 def test_compound_colour_and_geometry_does_not_take_texture_shortcut(self):
  manager=ImgEditorManager()
  with patch.object(manager,"_instruction_clauses",return_value=["change colour","change shape"]):
   self.assertIsNone(manager._body_surface_finish(Image.new("RGB",(80,60)),Image.new("RGB",(80,60)),Image.new("L",(80,60)),["full compound"],None,[]))
 def test_nonfinite_contour_evidence_abstains_before_loading_model(self):
  cfg=load_settings()["edit"]["measured_contour"]
  self.assertIsNone(measure_contour(Image.new("RGB",(80,60)),Image.new("L",(80,60)),"surface",lambda *_:np.full((60,80),np.nan),cfg))
 def test_partial_face_contact_is_protected(self):
  from roop.img_editor import measured_contour as module
  img=Image.new("RGB",(100,100));seed=Image.new("L",img.size,255)
  heat=np.zeros((100,100),np.float32);heat[40:90,20:80]=.9
  candidate=np.zeros((100,100),bool);candidate[20:95,15:85]=True
  face=SimpleNamespace(bbox=[35,10,65,35])
  pred=SimpleNamespace(pred_masks=torch.tensor(candidate[None,None,None]),iou_scores=torch.tensor([[[.95]]]))
  class Processor:
   def __call__(self,**kwargs):return {"original_sizes":torch.tensor([[100,100]])}
   def post_process_masks(self,masks,sizes):return masks
  cfg=copy.deepcopy(load_settings()["edit"]["measured_contour"])
  with patch.object(module,"_local_model",return_value=(Processor(),lambda **_:pred)):
   found=measure_contour(img,seed,"surface",lambda *_:heat,cfg,[face])
  self.assertIsNotNone(found);mask,protected=found
  self.assertEqual(protected,[(35,10,65,35)])
  self.assertFalse(np.asarray(mask)[10:35,35:65].any())
if __name__=="__main__":unittest.main()
