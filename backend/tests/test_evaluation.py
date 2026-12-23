"""The arithmetic behind scripts/detect-eval.py. No detector runs here."""
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("detect_eval", Path(__file__).resolve().parents[2] / "scripts/detect-eval.py")
evaluate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evaluate)


def finding(x, *sources, label="Lung nodule"):
    return {"label": label, "patient_centre": [x, 0, 0], "sources": [{"detector": d, "score": s} for d, s in sources]}


def lesion(x, diameter=10, label="Lung nodule"):
    return {"label": label, "centre": [x, 0, 0], "diameter": diameter}


def test_a_hit_needs_the_centre_inside_the_lesion_and_counts_once():
    assert evaluate.compare([finding(4.9), finding(-3), finding(5.1), finding(50)], [lesion(0)]) == (1, 2)
    assert evaluate.compare([], [lesion(0)]) == (0, 0)
    assert evaluate.compare([finding(0)], []) == (0, 1)


def test_summary_follows_the_sensitivity_setting_and_counts_clean_scans():
    thresholds = {"nodule-box": {"high": 0.15, "balanced": 0.35, "strict": 0.6}}
    scans = [([finding(0, ("nodule-box", 0.4), ("nodule-seg", None)), finding(30, ("nodule-box", 0.4)), finding(90, ("nodule-box", 0.2))], [lesion(0), lesion(30), lesion(60)]),
             ([finding(0, ("nodule-box", 0.9))], [])]
    rows = {(r["sensitivity_setting"], r["detectors_agreeing"]): r for r in evaluate.summarise(scans, thresholds)}
    assert [(rows[k, 1]["found"], rows[k, 1]["false_alarms_per_scan"]) for k in evaluate.LEVELS] == [(2, 1.0), (2, 0.5), (1, 0.5)]
    assert rows["strict", 2]["found"] == 1 and rows["strict", 2]["false_alarms_per_scan"] == 0 and rows["high", 1]["lesions"] == 3
    other = evaluate.summarise([([finding(0, ("effusion", None), label="Pleural effusion")], [lesion(0)])], thresholds)
    assert {(r["label"], r["found"], r["false_alarms_per_scan"]) for r in other} >= {("Pleural effusion", 0, 1.0), ("Lung nodule", 0, 0.0)}


def test_interval_matches_published_wilson_values():
    assert evaluate.interval(4, 4) == pytest.approx((0.5101, 1.0), abs=1e-3)  # Four out of four proves little.
    assert evaluate.interval(8, 10) == pytest.approx((0.4902, 0.9433), abs=1e-3)
    assert evaluate.interval(0, 0) is None


def test_labels_keep_clean_scans(tmp_path):
    (tmp_path / "labels.csv").write_text("series_uid,label,x,y,z,diameter_mm\n1.2,Lung nodule,1,2,3,8\n1.2,Lung nodule,4,5,6,9\n1.3,,,,,\n")
    labels = evaluate.read_labels(tmp_path / "labels.csv")
    assert len(labels["1.2"]) == 2 and labels["1.2"][0]["centre"] == [1, 2, 3] and labels["1.3"] == []
