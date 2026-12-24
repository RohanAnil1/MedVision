"""The arithmetic behind scripts/detect-eval.py, and the scans scripts/convert-lndb.py prepares for it. No detector runs here."""
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pydicom
import pytest
import SimpleITK


def script(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), Path(__file__).resolve().parents[2] / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


evaluate, convert = script("detect-eval"), script("convert-lndb")


def finding(x, level="strict", sources=1, label="Lung nodule"):
    return {"label": label, "patient_centre": [x, 0, 0], "level": level, "sources": [{}] * sources}


def lesion(x, diameter=10, label="Lung nodule"):
    return {"label": label, "centre": [x, 0, 0], "diameter": diameter}


def test_a_hit_needs_the_centre_inside_the_lesion_and_counts_once():
    assert evaluate.compare([finding(4.9), finding(-3), finding(5.1), finding(50)], [lesion(0)]) == (1, 2)
    assert evaluate.compare([], [lesion(0)]) == (0, 0)
    assert evaluate.compare([finding(0)], []) == (0, 1)
    assert evaluate.compare([finding(2.9)], [lesion(0, diameter=3)]) == (1, 0)  # Tiny ones allow 3 mm.
    assert evaluate.compare([finding(7), finding(8)], [lesion(0, diameter=20), lesion(10, diameter=20)]) == (1, 0)  # The nearest one.


def test_uncertain_marks_are_neither_hits_nor_false_alarms():
    doubtful = {**lesion(30), "uncertain": True}
    assert evaluate.compare([finding(0), finding(30)], [lesion(0), doubtful]) == (1, 0)
    row = evaluate.summarise([([finding(0), finding(30)], [lesion(0), doubtful])])[0]
    assert (row["lesions"], row["found"], row["false_alarms_per_scan"]) == (1, 1, 0)


def test_summary_follows_the_sensitivity_setting_and_counts_clean_scans():
    scans = [([finding(0, "strict", 2), finding(30, "balanced"), finding(90, "high")], [lesion(0), lesion(30), lesion(60)]), ([finding(0)], [])]
    rows = {(r["sensitivity_setting"], r["detectors_agreeing"]): r for r in evaluate.summarise(scans)}
    assert [(rows[k, 1]["found"], rows[k, 1]["false_alarms_per_scan"]) for k in evaluate.LEVELS] == [(2, 1.0), (2, 0.5), (1, 0.5)]
    assert rows["strict", 2]["found"] == 1 and rows["strict", 2]["false_alarms_per_scan"] == 0 and rows["high", 1]["lesions"] == 3
    other = evaluate.summarise([([finding(0, label="Pleural effusion")], [lesion(0)])])
    assert {(r["label"], r["found"], r["false_alarms_per_scan"]) for r in other} >= {("Pleural effusion", 0, 1.0), ("Lung nodule", 0, 0.0)}


def test_interval_matches_published_wilson_values():
    assert evaluate.interval(4, 4) == pytest.approx((0.5101, 1.0), abs=1e-3)  # Four out of four proves little.
    assert evaluate.interval(8, 10) == pytest.approx((0.4902, 0.9433), abs=1e-3)
    assert evaluate.interval(0, 0) is None


def test_labels_keep_clean_scans(tmp_path):
    (tmp_path / "labels.csv").write_text("series_uid,label,x,y,z,diameter_mm\n1.2,Lung nodule,1,2,3,8\n1.2,Lung nodule,4,5,6,9\n1.3,,,,,\n")
    labels = evaluate.read_labels(tmp_path / "labels.csv")
    assert len(labels["1.2"]) == 2 and labels["1.2"][0]["centre"] == [1, 2, 3] and labels["1.3"] == []


def test_converted_scans_keep_pixels_places_and_votes(tmp_path, monkeypatch):
    scans = tmp_path / "scans"
    scans.mkdir()
    pixels = np.arange(4 * 5 * 6, dtype=np.int16).reshape(4, 5, 6) - 1000
    for number in (7, 8, 9):
        image = SimpleITK.GetImageFromArray(pixels)
        image.SetSpacing((0.6, 0.7, 1.5))
        image.SetOrigin((-150.25, -300.5, -40))
        SimpleITK.WriteImage(image, str(scans / f"LNDb-{number:04d}.mhd"))
    (tmp_path / "answers.csv").write_text("LNDbID,Nodule,x,y,z,DiamEq_Rad,Where\n" + "\n".join([
        '8,"1,1,0",-149,-299,-38,7.123,TextReport+RadAnnotation', "8,1,-148,-298,-37,4,RadAnnotation",
        '8,"0,0",-148,-298,-36,,RadAnnotation', "8,,-148,-298,-37,,TextReport"]) + "\n")
    monkeypatch.setattr(sys, "argv", ["convert", str(scans), str(tmp_path / "answers.csv"), str(tmp_path / "out"), "--every", "2", "--start", "1"])
    convert.main()
    files = [pydicom.dcmread(f) for f in sorted((tmp_path / "out" / "LNDb-0008").glob("*.dcm"))]
    assert [p.name for p in (tmp_path / "out").iterdir() if p.is_dir()] == ["LNDb-0008"]
    assert np.array_equal(np.stack([f.pixel_array for f in files]), pixels)
    assert list(files[3].ImagePositionPatient) == [-150.25, -300.5, -35.5] and list(files[0].PixelSpacing) == [0.7, 0.6]
    lesions = evaluate.read_labels(tmp_path / "out" / "labels.csv")[str(files[0].SeriesInstanceUID)]
    # Two of three readers agree on the first. One reader is not enough, and a place without a mark is left out.
    assert [(item["diameter"], item["uncertain"]) for item in lesions] == [(7.12, False), (4, True), (3, True)]
