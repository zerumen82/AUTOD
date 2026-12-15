"""Refine semantic evidence with the installed local SAM2 contour model."""
from functools import lru_cache
from pathlib import Path
from threading import RLock

import cv2
import numpy as np
from PIL import Image

_LOCK = RLock()


@lru_cache(maxsize=1)
def _local_model(path):
    from transformers import Sam2Model, Sam2Processor

    root = Path(__file__).resolve().parents[2]
    model_path = Path(path)
    if not model_path.is_absolute():
        model_path = root / model_path
    if not model_path.is_dir():
        raise FileNotFoundError(model_path)
    processor = Sam2Processor.from_pretrained(str(model_path), local_files_only=True)
    model, loading = Sam2Model.from_pretrained(
        str(model_path), local_files_only=True, output_loading_info=True,
    )
    if any(loading.get(key) for key in ("missing_keys", "mismatched_keys", "error_msgs")):
        raise RuntimeError("Installed contour model has incompatible or missing weights")
    return processor, model.eval()


def _spread_points(mask, count):
    depth = cv2.distanceTransform(np.pad(mask.astype(np.uint8), 1), cv2.DIST_L2, 5)[1:-1, 1:-1]
    yy, xx = np.indices(mask.shape)
    nearest = np.full(mask.shape, np.inf)
    points = []
    for _ in range(count):
        scores = depth if not points else np.sqrt(nearest) * np.sqrt(depth)
        scores = np.where(mask, scores, 0)
        if points:
            for x, y in points:
                scores[y, x] = 0
        if scores.max() <= 0:
            break
        y, x = np.unravel_index(scores.argmax(), scores.shape)
        points.append([int(x), int(y)])
        nearest = np.minimum(nearest, (xx - x) ** 2 + (yy - y) ** 2)
    return points


def _seed_components(candidate, seed, minimum_overlap):
    """Only components anchored to the selected instance can contribute."""
    count, labels = cv2.connectedComponents(candidate.astype(np.uint8))
    keep = np.zeros_like(candidate, dtype=bool)
    for label in range(1, count):
        component = labels == label
        if (component & seed).sum() / max(1, int(component.sum())) >= minimum_overlap:
            keep |= component
    return keep


def measure_contour(image, seed, query, probability, settings, faces=()):
    """Return a contour and protected face boxes, or abstain on weak evidence.

    Neither points nor boxes come from a noun catalogue. Semantic evidence
    locates the surface; SAM measures its photographed boundary. A candidate
    must retain its semantic core and cannot absorb neighbouring faces.
    """
    if not settings["enabled"] or not callable(probability):
        return None
    maximum_faces = int(settings["max_faces_without_instance_mask"])
    if maximum_faces < 0:
        raise ValueError("Invalid contour instance policy")
    if len(faces or ()) > maximum_faces:
        # A face box cannot establish ownership of touching clothes or limbs.
        # Without a separate instance mask, leave this request on its existing
        # editor route rather than extend a contour onto a second person.
        return None
    photo = image.convert("RGB")
    maximum = int(settings["work_side"])
    if maximum <= 0 or int(settings["positive_points"]) <= 0:
        raise ValueError("Invalid measured contour work size/point count")
    for key in ("core_probability", "support_probability", "min_seed_overlap",
                "min_core_retention", "max_photo_coverage", "face_core_coverage",
                "min_model_score", "min_component_seed_overlap", "min_candidate_seed_overlap"):
        if not 0 < float(settings[key]) <= 1:
            raise ValueError(f"Invalid measured contour policy: {key}")
    growth = float(settings["max_growth_ratio"])
    if (not np.isfinite(growth) or growth < 1
            or float(settings["support_probability"]) >= float(settings["core_probability"])):
        raise ValueError("Invalid measured contour growth/probability policy")
    scale = min(1.0, maximum / max(photo.size))
    size = (max(1, round(photo.width * scale)), max(1, round(photo.height * scale)))
    small = photo.resize(size, Image.Resampling.BOX)
    heat = probability(small, query)
    if heat is None:
        return None
    heat = np.asarray(heat)
    if heat.shape != (size[1], size[0]) or not np.isfinite(heat).all():
        return None
    core = heat >= float(settings["core_probability"])
    broad = heat >= float(settings["support_probability"])
    original = np.asarray(seed.convert("L").resize(size, Image.Resampling.NEAREST)) >= 96
    broad = _seed_components(broad, original, float(settings["min_component_seed_overlap"]))
    core &= broad
    if int(core.sum()) < int(settings["min_core_pixels"]) or not broad.any():
        return None
    if (core & original).sum() / core.sum() < float(settings["min_seed_overlap"]):
        return None
    protected = []
    for face in faces or ():
        x1, y1, x2, y2 = (int(value) for value in face.bbox)
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(photo.width, x2), min(photo.height, y2)
        patch = core[round(y1 * scale):round(y2 * scale), round(x1 * scale):round(x2 * scale)]
        if patch.size and patch.mean() < float(settings["face_core_coverage"]):
            protected.append((x1, y1, x2, y2))
    points = _spread_points(core, int(settings["positive_points"]))
    ys, xs = np.where(broad)
    box = [int(xs.min()), int(ys.min()), int(xs.max() + 1), int(ys.max() + 1)]
    import torch

    with _LOCK:
        processor, model = _local_model(settings["model_path"])
        inputs = processor(images=small, input_points=[[points]],
                           input_labels=[[[1] * len(points)]], input_boxes=[[box]],
                           return_tensors="pt")
        sizes = inputs.pop("original_sizes")
        with torch.inference_mode():
            prediction = model(**inputs, multimask_output=True)
        masks = processor.post_process_masks(prediction.pred_masks, sizes)[0][0].numpy()
    best = None
    best_score = -np.inf
    for candidate, score in zip(masks, prediction.iou_scores[0, 0].tolist()):
        candidate = _seed_components(candidate.astype(bool), original,
                                     float(settings["min_component_seed_overlap"]))
        retention = float(candidate[core].mean())
        if (retention < float(settings["min_core_retention"])
                or (candidate & original).sum() / max(1, int(candidate.sum()))
                < float(settings["min_candidate_seed_overlap"])
                or candidate.mean() > float(settings["max_photo_coverage"])
                or candidate.sum() > max(1, int(original.sum())) * float(settings["max_growth_ratio"])
                or score < float(settings["min_model_score"])):
            continue
        # Partial contact with a face is enough to protect it. A garment
        # prediction extending onto a chin does not authorize editing the face.
        for x1, y1, x2, y2 in protected:
            candidate[round(y1 * scale):round(y2 * scale), round(x1 * scale):round(x2 * scale)] = False
        if float(candidate[core].mean()) < float(settings["min_core_retention"]):
            continue
        if score > best_score:
            best, best_score = candidate, score
    if best is None:
        return None
    result = Image.fromarray(best.astype(np.uint8) * 255).resize(photo.size, Image.Resampling.NEAREST)
    print(f"[ImgEditor] Contorno local medido: {query!r}, {int(best.sum())} px, score={best_score:.3f}", flush=True)
    return result, protected


