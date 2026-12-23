"""Turn raw model output into measured, located findings.

Everything here is plain geometry on the original volume grid (z, y, x). Measurements are
always computed from the image; no number comes from a language model.
"""
import re

import cv2
import numpy as np
from scipy import ndimage
from scipy.spatial import ConvexHull, QhullError

MAXIMUM_REGIONS = 100  # per detector; beyond this the output is noise, not findings.
ORDINALS = {1: "1st", 2: "2nd", 3: "3rd"}


def readable(name):
    """lung_upper_lobe_right -> right upper lobe; rib_left_3 -> left 3rd rib."""
    if match := re.fullmatch(r"lung_(upper|middle|lower)_lobe_(left|right)", name):
        return f"{match[2]} {match[1]} lobe"
    if match := re.fullmatch(r"rib_(left|right)_(\d+)", name):
        return f"{match[1]} {ORDINALS.get(int(match[2]), match[2] + 'th')} rib"
    if match := re.fullmatch(r"vertebrae_(\w+)", name):
        return f"{match[1]} vertebra"
    if match := re.fullmatch(r"(.+)_(left|right)", name):
        return f"{match[2]} {match[1].replace('_', ' ')}"
    return name.replace("_", " ")


def outline(mask):
    """Closed polygons around a 2D mask, as [[column, row], ...] in pixel-centre coordinates."""
    # Tripling the grid lets a one-pixel region have a visible, non-degenerate boundary.
    enlarged = np.kron(np.pad(mask, 1).astype(np.uint8), np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(enlarged, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    polygons = []
    for contour in contours:
        points = cv2.approxPolyDP(contour, 1.0, True)[:, 0, :].astype(float)
        if len(points) >= 3:
            polygons.append(np.round((points - 1) / 3 - 1, 2).tolist())
    return polygons


def longest_diameter(mask, spacing_xy):
    """Largest in-plane diameter in millimetres."""
    rows, columns = np.nonzero(mask)
    points = np.column_stack((columns * spacing_xy[0], rows * spacing_xy[1]))
    if len(points) > 3:
        try:
            points = points[ConvexHull(points).vertices]
        except QhullError:  # Collinear pixels.
            pass
    distances = np.linalg.norm(points[:, None] - points[None], axis=2)
    # Pixel centres miss half a pixel at each end.
    return float(distances.max() + np.mean(spacing_xy))


def statistics(values):
    return {"mean": float(np.mean(values, dtype=np.float64)), "std": float(np.std(values, dtype=np.float64)),
            "min": float(values.min()), "max": float(values.max())}


def locate(anatomy, names, prefixes, region, low):
    """Name the structure a region lies in, or the nearest one within about a centimetre."""
    if anatomy is None:
        return None
    wanted = np.array([k for k, name in names.items() if name.startswith(tuple(prefixes))] if prefixes else list(names))
    if not wanted.size:
        return None
    for grow in (0, 2, 6):
        window = tuple(slice(max(0, a - grow), a + n + grow) for a, n in zip(low, region.shape))
        around = anatomy[window]
        if grow == 0:
            around = around[region]
        around = around[np.isin(around, wanted)]
        if around.size:
            return readable(names[int(np.bincount(around.ravel()).argmax())])
    return None


def describe(volume, geometry, region, low, **extra):
    """Measure one region given as a boolean block whose first voxel is `low`."""
    spacing = geometry["spacing"]  # x, y, z
    block = tuple(slice(a, a + n) for a, n in zip(low, region.shape))
    areas = region.sum(axis=(1, 2))
    key = int(areas.argmax())
    centre = np.array(ndimage.center_of_mass(region)) + low
    direction = np.array(geometry["direction"]).reshape(3, 3).T
    patient = np.array(geometry["origin"]) + direction @ (centre[::-1] * np.array(spacing))
    outlines = {}
    for z in np.flatnonzero(areas):
        polygons = outline(region[z])
        outlines[int(z) + low[0]] = [[[x + low[2], y + low[1]] for x, y in polygon] for polygon in polygons]
    touching = low[0] == 0 or low[0] + region.shape[0] == volume.shape[0]
    return {
        "centre": [float(c) for c in centre], "patient_centre": [float(p) for p in patient],
        "bounds": [[int(a) for a in low], [int(a + n - 1) for a, n in zip(low, region.shape)]],
        "key_slice": key + low[0], "outlines": outlines,
        "measurements": {"longest_mm": longest_diameter(region[key], spacing[:2]),
                         "volume_ml": float(region.sum() * np.prod(spacing) / 1000), **statistics(volume[block][region])},
        "warnings": ["Reaches the edge of the scan; it may continue outside."] if touching else [], **extra}


def from_mask(volume, geometry, mask, names, minimum_ml, sure=None, low=(0, 0, 0)):
    """Split a label mask into separate measured regions, the surest and largest first.

    `sure` holds the model's probability for every voxel (0 to 255) and `low` the position of the first voxel.
    The outline follows the voxels that are more likely than not. A region without any such voxel is still
    returned, with its low score, so that a person can ask for higher sensitivity.
    """
    voxel_ml = float(np.prod(geometry["spacing"])) / 1000
    regions, dropped, touch = [], 0, np.ones((3, 3, 3))
    for value, name in names.items():
        candidate = mask == value
        firm = candidate if sure is None else candidate & (sure >= 128)
        faint = None
        if sure is not None:
            joined, _ = ndimage.label(candidate, structure=touch)
            faint = candidate & ~np.isin(joined, np.unique(joined[firm]))
        for part in (firm, faint):
            if part is None or not part.any():
                continue
            components, _ = ndimage.label(part, structure=touch)
            sizes = np.bincount(components.ravel())[1:]
            for index, box in enumerate(ndimage.find_objects(components)):
                if sizes[index] * voxel_ml < minimum_ml:
                    dropped += 1
                    continue
                region = components[box] == index + 1
                score = None if sure is None else round(float(sure[box][region].max()) / 255, 3)
                regions.append((score, int(sizes[index]), name, region, [int(s.start + a) for s, a in zip(box, low)]))
    regions.sort(key=lambda r: (-(r[0] or 0), -r[1]))
    dropped += max(0, len(regions) - MAXIMUM_REGIONS)
    return [describe(volume, geometry, region, start, label=name, shape="outline", score=score)
            for score, _, name, region, start in regions[:MAXIMUM_REGIONS]], dropped


def from_boxes(volume, geometry, boxes):
    """Measure the ellipsoid inscribed in each box; the model gives no exact outline."""
    limits = np.array(volume.shape)
    found = []
    for box in sorted(boxes, key=lambda b: -b["score"])[:MAXIMUM_REGIONS]:
        lower, upper = np.array(box["low"])[::-1], np.array(box["high"])[::-1]
        centre, radius = (lower + upper) / 2, np.maximum((upper - lower) / 2, 0.5)
        low = np.clip(np.floor(lower).astype(int), 0, limits - 1)
        high = np.clip(np.ceil(upper).astype(int), low, limits - 1)
        grid = np.indices(high - low + 1).astype(float)
        inside = sum(((g + a - c) / r) ** 2 for g, a, c, r in zip(grid, low, centre, radius)) <= 1
        if not inside.any():
            nearest = np.clip(np.rint(centre).astype(int), low, high) - low
            inside[tuple(nearest)] = True
        # Trim empty borders so that the bounds and key slice describe the region itself.
        trimmed = ndimage.find_objects(inside.astype(int))[0]
        low = [int(a + s.start) for a, s in zip(low, trimmed)]
        item = describe(volume, geometry, inside[trimmed], low, label=box["label"], shape="box", score=box["score"])
        item["measurements"]["estimated"] = True
        found.append(item)
    return found


def overlaps(a, b, slack=1):
    """Whether two findings' bounding boxes meet and either centre lies inside the other box."""
    def inside(centre, bounds):
        return all(low - slack <= c <= high + slack for c, low, high in zip(centre, *bounds))
    return inside(a["centre"], b["bounds"]) or inside(b["centre"], a["bounds"])


def same(a, b):
    return a["label"] == b["label"] and overlaps(a, b)


def merge(findings):
    """Join findings with the same label from different detectors at the same place."""
    merged = []
    # Outlines first: they carry the better measurements, so a matching box joins them.
    for item in sorted(findings, key=lambda f: f["shape"] != "outline"):
        partner = next((m for m in merged if m["label"] == item["label"] and overlaps(m, item)
                        and not {s["detector"] for s in m["sources"]} & {s["detector"] for s in item["sources"]}), None)
        if partner is None:
            merged.append(item)
        else:
            partner["sources"].extend(item["sources"])
            scores = [f["score"] for f in (partner, item) if f.get("score") is not None]
            partner["score"] = max(scores) if scores else None
            partner["warnings"] = list(dict.fromkeys(partner["warnings"] + item["warnings"]))
    return merged


def from_scores(image, output, threshold):
    """Chest X-ray scores with the image area that influenced each one."""
    square, found = output["square"], []
    for entry in output["scores"]:
        if entry["score"] < threshold:
            continue
        heat = cv2.resize(np.array(entry["map"], dtype=np.float32), (224, 224), interpolation=cv2.INTER_CUBIC)
        polygons = []
        if heat.max() > 0:
            scale = square["side"] / 224
            for polygon in outline(heat >= 0.6 * heat.max()):
                polygons.append([[round((x + 0.5) * scale - 0.5 + square["left"], 1), round((y + 0.5) * scale - 0.5 + square["top"], 1)] for x, y in polygon])
        points = np.array([p for polygon in polygons for p in polygon] or [[image.shape[1] / 2, image.shape[0] / 2]])
        low, high = points.min(axis=0), points.max(axis=0)
        centre = points.mean(axis=0)
        found.append({
            "label": entry["name"].replace("_", " ").capitalize(), "shape": "area", "score": entry["score"], "centre": [0.0, float(centre[1]), float(centre[0])],
            "patient_centre": None, "bounds": [[0, int(low[1]), int(low[0])], [0, int(high[1]), int(high[0])]], "key_slice": 0,
            "outlines": {0: polygons}, "measurements": {}, "location": None, "warnings": []})
    return found


def organ_volumes(anatomy, names, geometry):
    counts = np.bincount(anatomy.ravel(), minlength=256)
    voxel_ml = float(np.prod(geometry["spacing"])) / 1000
    edges = np.unique(np.concatenate([anatomy[0].ravel(), anatomy[-1].ravel()]))
    return [{"name": readable(name), "volume_ml": round(float(counts[k] * voxel_ml), 1), "cut_off": bool(k in edges)}
            for k, name in names.items() if counts[k]]
