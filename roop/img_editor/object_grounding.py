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


def nearby_target_residual(image, result, written, query, subject_query, masker, settings, local):
    """Check for a persistent separate instance outside the local edit in a shared silhouette."""
    box = written.getbbox()
    if not box or not settings["enabled"]:
        return False
    x1, y1, x2, y2 = box
    for context in settings["context_fractions"]:
        pad = round(max(x2 - x1, y2 - y1) * context)
        width = min(image.width, x2 - x1 + 2 * pad)
        height = min(image.height, y2 - y1 + 2 * pad)
        left = max(0, min(x1 - pad, image.width - width))
        top = max(0, min(y1 - pad, image.height - height))
        crop = left, top, left + width, top + height
        original, edited = image.crop(crop), result.crop(crop)
        target = masker.probability(original, query)
        ownership = masker.probability(original, f"{subject_query}'s {query}")
        if target is None or ownership is None:
            continue
        level = local["probability_threshold"]
        count, labels, stats, _ = cv2.connectedComponentsWithStats((target >= level).astype(np.uint8))
        occupied = np.unique(labels[np.asarray(written.crop(crop)) > 0])
        remaining = None
        for index in range(1, count):
            if index in occupied or stats[index, cv2.CC_STAT_AREA] < local["min_pixels"]:
                continue
            region = labels == index
            if (ownership[region] >= level).mean() < local["min_candidate_anchor"]:
                continue
            # A change in the surrounding context can suppress a segmentation
            # score even though every pixel of the other object is identical.
            if np.array_equal(np.asarray(original)[region], np.asarray(edited)[region]):
                return True
            if remaining is None:
                remaining = masker.probability(edited, query)
                if remaining is None:
                    break
            if (remaining[region] >= level).mean() >= settings["min_seed_retention"]:
                return True
    return False


def localize_target_mask(image, seed, query, masker, settings, protected=None):
    """Re-measure a target locally, anchored to its original components.

    A local prediction may contract a coarse mask. Every local component must
    overlap the source evidence, every substantial source component must retain
    evidence, and saturated predictions are rejected. Failed or ambiguous measurements leave the original intact.
    Returns (boolean mask, confirmed_local_measurement).
    """
    original = np.asarray(seed, dtype=bool)
    if original.shape != (image.height, image.width):
        return original, False
    if protected is not None:
        protected = np.asarray(protected, dtype=bool)
        if protected.shape != original.shape:
            return original, False
        original = original & ~protected
    probability = getattr(masker, "probability", None)
    if (not settings.get("enabled", False) or not callable(probability)
            or not original.any()):
        return original, False
    try:
        fractions = ("probability_threshold", "min_seed_retention",
                     "min_candidate_anchor", "min_component_share",
                     "max_crop_coverage", "max_photo_coverage",
                     "min_subject_write_fraction", "min_generated_skin_retention")
        for key in fractions:
            value = settings[key]
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not np.isfinite(value) or not 0 < value <= 1):
                raise ValueError(f"invalid local_target_refinement.{key}")
        for key in ("measurement_context_fraction", "generation_context_fraction",
                    "write_margin_fraction", "max_growth_ratio"):
            value = settings[key]
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not np.isfinite(value) or value < 0):
                raise ValueError(f"invalid local_target_refinement.{key}")
        if (isinstance(settings["min_pixels"], bool)
                or not isinstance(settings["min_pixels"], int)
                or settings["min_pixels"] <= 0
                or not isinstance(settings["preserve_original_reference"], bool)
                or not isinstance(settings.get("restore_background", False), bool)
                or not isinstance(settings.get("group_small_components", False), bool)):
            raise ValueError("invalid local target policy")
    except (KeyError, ValueError, TypeError) as error:
        print(f"[ImgEditor] Política local inválida; máscara original conservada: {error}", flush=True)
        return original, False
    yy, xx = np.where(original)
    span = max(int(np.ptp(xx)) + 1, int(np.ptp(yy)) + 1)
    pad = int(np.ceil(span * settings["measurement_context_fraction"]))
    box = (max(0, int(xx.min()) - pad), max(0, int(yy.min()) - pad),
           min(image.width, int(xx.max()) + 1 + pad),
           min(image.height, int(yy.max()) + 1 + pad))
    try:
        heat = probability(image.crop(box), query)
    except Exception as error:
        print(f"[ImgEditor] Medición local no disponible: {error}", flush=True)
        return original, False
    if heat is None:
        return original, False
    heat = np.asarray(heat)
    local_seed = original[box[1]:box[3], box[0]:box[2]]
    if heat.shape != local_seed.shape or not np.isfinite(heat).all():
        return original, False
    local = heat >= settings["probability_threshold"]
    if protected is not None:
        local &= ~protected[box[1]:box[3], box[0]:box[2]]
    if (not local.any() or local.mean() >= settings["max_crop_coverage"]):
        return original, False
    count, labels = cv2.connectedComponents(local.astype(np.uint8))
    selected = np.zeros(count, dtype=bool)
    for label in range(1, count):
        component = labels == label
        anchored = int((component & local_seed).sum()) / max(1, int(component.sum()))
        selected[label] = anchored >= settings["min_candidate_anchor"]
    connected = selected[labels]
    seed_count, seed_labels = cv2.connectedComponents(local_seed.astype(np.uint8))
    substantial = False
    for label in range(1, seed_count):
        component = seed_labels == label
        area = int(component.sum())
        if area < int(original.sum()) * settings["min_component_share"]:
            continue
        substantial = True
        retained = int((connected & component).sum()) / max(1, area)
        if retained < settings["min_seed_retention"]:
            print("[ImgEditor] Medición local ambigua: se conserva el objetivo original", flush=True)
            return original, False
    if not substantial:
        return original, False
    connected = selected[labels]
    result = np.zeros(original.shape, dtype=bool)
    result[box[1]:box[3], box[0]:box[2]] = connected
    if (int(result.sum()) < settings["min_pixels"]
            or result.mean() > settings["max_photo_coverage"]
            or result.sum() > original.sum() * settings["max_growth_ratio"]):
        return original, False
    print(f"[ImgEditor] Objetivo {query!r}: correspondencia local confirmada "
          f"{int(original.sum())} -> {int(result.sum())} px", flush=True)
    return result, True


def compose_local_subject_surface(manager, patch, raw_patch, image, box,
                                  write_crop, subject_query, settings):
    """Keep the measured generated figure and rebuild its surrounding hole.

    LaMa sees the original crop with the entire write zone removed, so old
    target pixels cannot condition the background fill. Only the measured
    figure is taken from the generative output; its invented background is
    replaced by the original surface continuation.
    """
    from roop.img_editor.img_editor_manager import _skin_pixels
    from roop.img_editor.lama_inpaint import is_available, lama_inpaint

    if not subject_query or not is_available():
        return patch, "composición de fondo no disponible"
    try:
        masker = manager._get_clipseg_masker()
        policy = settings["local_target_refinement"]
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
        crop = image.crop(box).convert("RGB")
        filled = lama_inpaint(crop, Image.fromarray(write_crop.astype(np.uint8) * 255, "L"))
        alpha = cv2.GaussianBlur(
            foreground.astype(np.float32), (0, 0), surface["edge_feather_sigma"],
        )
        result = Image.composite(
            patch, filled, Image.fromarray((np.clip(alpha, 0, 1) * 255).astype(np.uint8), "L"),
        )
        # The caller owns a separate outward feather. Restore the exact crop
        # outside its authorized write zone before that feather is applied.
        result = Image.composite(result, crop, Image.fromarray(write_crop.astype(np.uint8)*255, "L"))
        print(f"[ImgEditor] Composición de sujeto medido: "
              f"{int((foreground & write_crop).sum())} px de figura; "
              f"{int((~foreground & write_crop).sum())} px de fondo desde la foto", flush=True)
        return result, ""
    except Exception as error:
        print(f"[ImgEditor] Composición de fondo no aplicada: {error}", flush=True)
        return patch, "composición de fondo no verificada"
