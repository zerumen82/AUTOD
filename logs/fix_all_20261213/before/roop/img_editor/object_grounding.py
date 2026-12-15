"""Complete a named target by measuring it at local image scales.

No object catalogue: every prediction keeps the exact requested noun phrase.
Only components connected to the original semantic evidence can extend it.
"""
import cv2
import numpy as np
from PIL import Image


def target_occlusion(image, mask, query, masker, settings, faces=()):
    """Measure foreground people more strongly supported than this target.

    This is also applied after margin growth. A person already grounded as
    the requested target is exempted by face/component containment.
    """
    probability = getattr(masker, "probability", None)
    if not callable(probability) or not settings["enabled"]:
        return None
    seed = np.asarray(mask.convert("L")) >= 128
    yy, xx = np.where(seed)
    if not yy.size:
        return None
    pad = round(max(int(np.ptp(xx))+1, int(np.ptp(yy))+1) * settings["context_fraction"])
    box = (max(0,int(xx.min())-pad), max(0,int(yy.min())-pad),
           min(image.width,int(xx.max())+1+pad), min(image.height,int(yy.max())+1+pad))
    crop = image.crop(box)
    target = probability(crop, query)
    people = probability(crop, settings["query"])
    if target is None or people is None:
        return None
    target, people = np.asarray(target), np.asarray(people)
    if (target.shape != people.shape or target.shape != (crop.height,crop.width)
            or not np.isfinite(target).all() or not np.isfinite(people).all()):
        return None
    foreground = people >= settings["probability_threshold"]
    count, labels = cv2.connectedComponents(foreground.astype(np.uint8))
    exempt = np.zeros(count, dtype=bool)
    for face in faces or ():
        x1,y1,x2,y2 = (int(value) for value in face.bbox)
        x1,y1,x2,y2 = max(0,x1),max(0,y1),min(image.width,x2),min(image.height,y2)
        if x2 <= x1 or y2 <= y1:
            continue
        if seed[y1:y2,x1:x2].mean() < settings["face_containment_fraction"]:
            continue
        cx,cy = (x1+x2)//2-box[0],(y1+y2)//2-box[1]
        if 0 <= cx < crop.width and 0 <= cy < crop.height and labels[cy,cx]:
            exempt[labels[cy,cx]] = True
    protected = foreground & (people > target)
    if settings["refine_edges"] and protected.any():
        classes = np.full(target.shape, cv2.GC_PR_BGD, dtype=np.uint8)
        classes[protected] = cv2.GC_PR_FGD
        core_probability = float(np.quantile(people[protected], settings["occluder_core_quantile"]))
        classes[protected & (people >= core_probability)] = cv2.GC_FGD
        classes[(target >= settings["confident_probability"])
                | (people < settings["background_probability"])] = cv2.GC_BGD
        if np.any(classes == cv2.GC_FGD) and np.any(classes == cv2.GC_BGD):
            try:
                cv2.grabCut(np.asarray(crop.convert("RGB")), classes, None,
                            np.zeros((1,65)), np.zeros((1,65)),
                            settings["grabcut_iterations"], cv2.GC_INIT_WITH_MASK)
                near = cv2.distanceTransform((~protected).astype(np.uint8), cv2.DIST_L2, 5)
                reach = max(int(np.ptp(xx))+1,int(np.ptp(yy))+1) * settings["edge_fraction"]
                protected = np.isin(classes,(cv2.GC_FGD,cv2.GC_PR_FGD)) & (near <= reach)
            except cv2.error as error:
                print(f"[ImgEditor] Borde de oclusión no refinado: {error}",flush=True)
    # A touching neighbour can share the same connected 'person' component.
    # A target face authorizes only the target's measured support.
    local_seed = seed[box[1]:box[3],box[0]:box[2]]
    protected &= ~(exempt[labels] & local_seed)
    full = np.zeros(seed.shape, dtype=np.uint8)
    full[box[1]:box[3],box[0]:box[2]] = protected.astype(np.uint8)*255
    return Image.fromarray(full,"L")


def refine_target_mask(image, seed, query, masker, settings):
    probability = getattr(masker, "probability", None)
    if not callable(probability) or not settings["enabled"]:
        return seed
    original = np.asarray(seed.convert("L").resize(image.size)) >= 128
    if not original.any():
        return seed
    result = original.copy()
    count, labels = cv2.connectedComponents(original.astype(np.uint8))
    for label in range(1, count):
        component = labels == label
        if component.sum() < original.sum() * settings["min_component_share"]:
            continue
        yy, xx = np.where(component)
        span = max(int(np.ptp(xx)) + 1, int(np.ptp(yy)) + 1)
        for context in settings["context_fractions"]:
            pad = round(span * context)
            box = (max(0, int(xx.min()) - pad), max(0, int(yy.min()) - pad),
                   min(image.width, int(xx.max()) + 1 + pad),
                   min(image.height, int(yy.max()) + 1 + pad))
            if box == (0, 0, image.width, image.height):
                continue
            heat = probability(image.crop(box), query)
            if heat is None:
                continue
            local = np.asarray(heat) >= settings["probability_threshold"]
            local_seed = component[box[1]:box[3], box[0]:box[2]]
            if local.shape != local_seed.shape or not np.isfinite(heat).all():
                continue
            groups, group_labels = cv2.connectedComponents(local.astype(np.uint8))
            selected = np.zeros(groups, dtype=bool)
            overlap = np.bincount(group_labels[local_seed], minlength=groups)
            selected[1:] = overlap[1:] > 0
            connected = selected[group_labels]
            retained = int((connected & local_seed).sum()) / max(1, int(local_seed.sum()))
            if retained < settings["min_seed_retention"]:
                continue
            candidate = result.copy()
            candidate[box[1]:box[3], box[0]:box[2]] |= connected
            if (candidate.mean() > settings["max_photo_coverage"]
                    or candidate.sum() > original.sum() * settings["max_growth_ratio"]):
                continue
            result = candidate
    added = int(result.sum() - original.sum())
    if added:
        print(f"[ImgEditor] Objetivo {query!r}: medición multiescala "
              f"{int(original.sum())} → {int(result.sum())} px; "
              "solo componentes unidos al objetivo", flush=True)
    return Image.fromarray(result.astype(np.uint8) * 255, "L")
