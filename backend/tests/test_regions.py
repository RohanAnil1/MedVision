import numpy as np
import pytest

from medvision.detect import regions

IDENTITY = [1, 0, 0, 0, 1, 0, 0, 0, 1]


def geometry(spacing=(0.8, 0.8, 1.5), origin=(-100, -90, 40), direction=IDENTITY):
    return {"spacing": list(spacing), "origin": list(origin), "direction": list(direction)}


def sphere(shape, centre, radius_mm, spacing):
    z, y, x = np.indices(shape)
    return ((x - centre[2]) * spacing[0]) ** 2 + ((y - centre[1]) * spacing[1]) ** 2 + ((z - centre[0]) * spacing[2]) ** 2 <= radius_mm ** 2


def test_sphere_size_volume_position_and_density():
    g = geometry()
    mask = sphere((30, 80, 80), (15, 40, 30), 10, g["spacing"])
    volume = np.where(mask, 35, -850).astype(np.float32)
    found, dropped = regions.from_mask(volume, g, mask.astype(np.uint8), {1: "Lung nodule"}, 0.01)
    assert dropped == 0 and len(found) == 1
    item = found[0]
    assert item["measurements"]["longest_mm"] == pytest.approx(20, abs=1.0)
    assert item["measurements"]["volume_ml"] == pytest.approx(4 / 3 * np.pi, rel=0.03)
    assert item["measurements"]["mean"] == 35 and item["measurements"]["std"] == 0
    assert item["centre"] == pytest.approx([15, 40, 30]) and item["key_slice"] == 15
    assert item["patient_centre"] == pytest.approx([-100 + 30 * 0.8, -90 + 40 * 0.8, 40 + 15 * 1.5])
    assert set(item["outlines"]) == set(np.flatnonzero(mask.any(axis=(1, 2))))


def test_patient_position_follows_a_rotated_acquisition():
    angle = np.radians(30)
    x, y = [np.cos(angle), np.sin(angle), 0], [-np.sin(angle), np.cos(angle), 0]
    g = geometry((1, 2, 3), (5, 6, 7), [*x, *y, *np.cross(x, y)])
    mask = np.zeros((9, 20, 20), np.uint8)
    mask[4, 10, 12] = 1
    item = regions.from_mask(mask.astype(np.float32), g, mask, {1: "x"}, 0)[0][0]
    assert item["patient_centre"] == pytest.approx(np.array([5, 6, 7]) + 12 * np.array(x) + 20 * np.array(y) + 12 * np.array([0, 0, 1]))


def test_outline_encloses_exactly_the_pixels_of_the_region():
    import cv2
    mask = sphere((1, 60, 60), (0, 22, 31), 9, (1, 1, 1))[0]
    polygon = np.array(regions.outline(mask)[0], dtype=np.float32)
    drawn = np.array([[cv2.pointPolygonTest(polygon, (float(x), float(y)), False) >= 0 for x in range(60)] for y in range(60)])
    assert (drawn != mask).sum() <= 0.03 * mask.sum()
    single = np.zeros((5, 5), bool)
    single[2, 3] = True
    points = np.array(regions.outline(single)[0])
    assert points.min(axis=0) == pytest.approx([2.67, 1.67]) and points.max(axis=0) == pytest.approx([3.33, 2.33])


def test_separate_regions_are_split_and_specks_dropped():
    g = geometry((1, 1, 1))
    mask = np.zeros((20, 40, 40), np.uint8)
    mask[2:6, 2:6, 2:6] = 1
    mask[10:14, 20:28, 20:28] = 1
    mask[18, 38, 38] = 1
    found, dropped = regions.from_mask(mask.astype(np.float32), g, mask, {1: "Cyst"}, 0.01)
    assert [round(f["measurements"]["volume_ml"], 3) for f in found] == [0.256, 0.064] and dropped == 1
    edge = np.zeros_like(mask)
    edge[0:3, 4:9, 4:9] = 1
    assert "edge of the scan" in regions.from_mask(mask, g, edge, {1: "Cyst"}, 0)[0][0]["warnings"][0]


def test_box_is_measured_and_joined_with_the_matching_outline():
    g = geometry((1, 1, 1))
    mask = sphere((40, 60, 60), (20, 30, 30), 6, (1, 1, 1))
    volume = np.where(mask, 40, -800).astype(np.float32)
    outlined = regions.from_mask(volume, g, mask.astype(np.uint8), {1: "Lung nodule"}, 0)[0]
    boxes = regions.from_boxes(volume, g, [
        {"low": [24, 24, 14], "high": [36, 36, 26], "score": 0.8, "label": "Lung nodule"},
        {"low": [2, 2, 2], "high": [8, 8, 8], "score": 0.4, "label": "Lung nodule"}])
    assert boxes[0]["measurements"]["longest_mm"] == pytest.approx(13, abs=1) and boxes[0]["measurements"]["mean"] == 40
    for item in outlined:
        item["sources"] = [{"detector": "a", "score": None}]
    for item in boxes:
        item["sources"] = [{"detector": "b", "score": item["score"]}]
    merged = regions.merge(boxes + outlined)
    assert len(merged) == 2
    joined = next(m for m in merged if len(m["sources"]) == 2)
    assert joined["shape"] == "outline" and [s["score"] for s in joined["sources"]] == [None, 0.8]


def test_different_labels_never_merge():
    base = {"shape": "outline", "centre": [1, 1, 1], "bounds": [[0, 0, 0], [2, 2, 2]], "warnings": []}
    a = {**base, "label": "Pleural effusion", "sources": [{"detector": "a"}]}
    b = {**base, "label": "Lung nodule", "sources": [{"detector": "b"}]}
    assert len(regions.merge([a, b])) == 2


def test_location_uses_the_containing_or_nearest_structure():
    anatomy = np.zeros((20, 20, 20), np.uint8)
    anatomy[:, :, :8] = 3
    names = {3: "lung_lower_lobe_right", 4: "liver"}
    region = np.ones((2, 2, 2), bool)
    assert regions.locate(anatomy, names, ("lung_",), region, [5, 5, 2]) == "right lower lobe"
    assert regions.locate(anatomy, names, ("lung_",), region, [5, 5, 10]) == "right lower lobe"
    assert regions.locate(anatomy, names, ("lung_",), region, [5, 5, 17]) is None
    assert regions.locate(anatomy, names, ("liver",), region, [5, 5, 2]) is None
    assert [regions.readable(n) for n in ("rib_left_3", "vertebrae_L1", "kidney_left", "urinary_bladder")] == ["left 3rd rib", "L1 vertebra", "left kidney", "urinary bladder"]


def test_radiograph_heatmap_maps_back_to_the_uncropped_image():
    heat = np.zeros((7, 7))
    heat[1, 5] = 1
    image = np.zeros((1000, 1400))
    output = {"square": {"left": 200, "top": 0, "side": 1000}, "scores": [{"name": "Lung Opacity", "score": 0.7, "map": heat.tolist()}, {"name": "Mass", "score": 0.2, "map": heat.tolist()}]}
    found = regions.from_scores(image, output, 0.4)
    assert [f["label"] for f in found] == ["Lung opacity"]
    # Cell (row 1, column 5) of a 7x7 grid covers x 714-857 and y 143-286 of the square.
    assert found[0]["centre"][1:] == pytest.approx([214, 200 + 786], abs=25)


def test_unlikely_regions_keep_their_low_score_and_do_not_widen_likely_ones():
    volume, g = np.zeros((6, 40, 40), np.float32), geometry()
    mask, sure = np.zeros((3, 40, 40), np.uint8), np.zeros((3, 40, 40), np.uint8)
    mask[1, 5:15, 5:15], sure[1, 5:15, 5:15] = 1, 60  # A faint rim around a likely centre.
    sure[1, 8:12, 8:12] = 240
    mask[1, 25:30, 25:30], sure[1, 25:30, 25:30] = 1, 90  # Faint throughout.
    found, dropped = regions.from_mask(volume, g, mask, {1: "Lung nodule"}, 0, sure, (2, 0, 0))
    assert dropped == 0 and [f["score"] for f in found] == [round(240 / 255, 3), round(90 / 255, 3)]
    assert found[0]["bounds"] == [[3, 8, 8], [3, 11, 11]] and found[0]["key_slice"] == 3
    assert found[1]["bounds"] == [[3, 25, 25], [3, 29, 29]]


def test_two_likely_regions_joined_by_a_faint_bridge_stay_two():
    mask, sure = np.zeros((1, 10, 30), np.uint8), np.zeros((1, 10, 30), np.uint8)
    mask[0, 4:7, 2:28], sure[0, 4:7, 2:28] = 1, 50
    sure[0, 4:7, 2:8] = sure[0, 4:7, 20:28] = 255
    assert len(regions.from_mask(mask.astype(np.float32), geometry(), mask, {1: "Cyst"}, 0, sure)[0]) == 2
