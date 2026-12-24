import json
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pydicom
import pytest
from fastapi.testclient import TestClient
from pydicom.uid import generate_uid

from medvision.app import create_app
from medvision.archive import Archive
from medvision.detect.registry import BY_ID, DETECTORS, PAIRS, grade
from medvision.detect.service import MANIFEST, WORKER, Detection

FAKE = [sys.executable, str(Path(__file__).with_name("fake_detection_worker.py"))]


@pytest.fixture
def client(config):
    app = create_app(config, lambda archive, volumes: Detection(archive, volumes, command=FAKE))
    with TestClient(app, base_url="http://127.0.0.1:8000", headers={"Authorization": f"Bearer {config.token}"}) as session:
        session.archive = app.state.archive
        yield session


@pytest.fixture
def scan(client, phantom):
    """Air with one bright block, so the expected finding is known exactly."""
    for index, source in enumerate(phantom["files"]):
        ds = pydicom.dcmread(source)
        stored = np.full((32, 32), 0, np.int16)
        if index in (1, 2, 3):
            stored[10:16, 4:10] = 520
        ds.Rows = ds.Columns = 32
        ds.PixelData = stored.tobytes()
        ds.save_as(source, enforce_file_format=True)
        client.archive.import_file(source)
    return phantom["series"]


def wait(client, job, *, until=("completed", "failed", "cancelled")):
    for _ in range(300):
        job = client.get(f"/api/v1/detections/{job['id']}").json()
        if job["status"] in until:
            return job
        time.sleep(0.05)
    raise AssertionError(job)


def detect(client, series, **body):
    response = client.post(f"/api/v1/series/{series}/detections", json=body)
    assert response.status_code == 202, response.text
    return wait(client, response.json())


def test_findings_are_measured_merged_and_tied_to_images(client, scan):
    job = detect(client, scan)
    assert job["status"] == "completed", job
    outcomes = {o["id"]: o for o in job["result"]["detectors"]}
    assert outcomes["nodule-seg"]["count"] == 1 and outcomes["nodule-box"]["count"] == 2
    assert outcomes["nodule-box"]["ignored"] == 2  # One low score, one outside the lungs.
    assert outcomes["effusion"]["status"] == "failed" and outcomes["effusion"]["reason"] == "Not enough memory."
    assert outcomes["bleed"]["status"] == "skipped"
    found = client.get(f"/api/v1/series/{scan}/findings").json()["findings"]
    assert len(found) == 2
    top = found[0]
    assert {s["detector"] for s in top["sources"]} == {"nodule-seg", "nodule-box"} and top["score"] == pytest.approx(0.25 * 250 / 255 + 0.75 * 0.9, abs=0.001)
    assert top["level"] == "strict"
    assert top["location"] == "right upper lobe" and top["slices"] == 3 and top["units"] == "HU"
    # Stored 520 * slope 2 - 1000.
    assert top["measurements"]["mean"] == 40
    assert top["measurements"]["volume_ml"] == pytest.approx(3 * 36 * 3 * 2 * 4 / 1000)
    # The key image is the acquired slice at that position, not a volume index.
    image = client.archive.instance(top["instance_id"])
    assert image["position"][2] in (34, 38, 42)
    shapes = client.get(f"/api/v1/series/{scan}/findings/outlines").json()[top["id"]]
    points = np.array(shapes[f"{top['instance_id']}:{top['frame']}"][0])
    assert points.min(axis=0) == pytest.approx([4, 10], abs=0.5) and points.max(axis=0) == pytest.approx([9, 15], abs=0.5)


def test_accepting_saves_a_marked_measurement_and_undo_removes_it(client, scan):
    detect(client, scan)
    finding = client.get(f"/api/v1/series/{scan}/findings").json()["findings"][0]
    accepted = client.put(f"/api/v1/findings/{finding['id']}", json={"status": "accepted", "note": "Check prior scan"})
    assert accepted.status_code == 200, accepted.text
    saved = client.get(f"/api/v1/series/{scan}/annotations").json()
    assert len(saved) == 1 and saved[0]["text"] == "AI-assisted: Lung nodule, right upper lobe. Check prior scan"
    assert saved[0]["units"] == "mm" and saved[0]["result"]["mean"] == 40
    assert client.get(f"/api/v1/series/{scan}/exports/measurements?format=pdf").content.startswith(b"%PDF")
    # A repeat run keeps the decision and does not suggest the same thing again.
    assert detect(client, scan)["result"]["already_reviewed"] == 1
    assert [f["status"] for f in client.get(f"/api/v1/series/{scan}/findings").json()["findings"]].count("accepted") == 1
    # Deleting the measurement reopens the finding; rejecting an accepted one deletes the measurement.
    client.delete(f"/api/v1/annotations/{saved[0]['id']}")
    states = {f["id"]: f["status"] for f in client.get(f"/api/v1/series/{scan}/findings").json()["findings"]}
    assert states[finding["id"]] == "proposed"
    client.put(f"/api/v1/findings/{finding['id']}", json={"status": "accepted"})
    client.put(f"/api/v1/findings/{finding['id']}", json={"status": "rejected"})
    assert client.get(f"/api/v1/series/{scan}/annotations").json() == []


def test_a_crashed_worker_reports_why_and_keeps_old_findings(client, scan, monkeypatch):
    detect(client, scan)
    monkeypatch.setenv("FAKE_DETECTION", "crash")
    job = detect(client, scan)
    assert job["status"] == "failed" and "simulated failure" in job["error"]
    assert len(client.get(f"/api/v1/series/{scan}/findings").json()["findings"]) == 2


def test_cancel_stops_the_process_promptly(client, scan, monkeypatch):
    monkeypatch.setenv("FAKE_DETECTION", "hang")
    job = client.post(f"/api/v1/series/{scan}/detections", json={}).json()
    wait(client, job, until=("running",))
    assert client.post(f"/api/v1/series/{scan}/detections", json={}).status_code == 422  # Already running.
    started = time.monotonic()
    client.post(f"/api/v1/detections/{job['id']}/cancel")
    assert wait(client, job)["status"] == "cancelled" and time.monotonic() - started < 10
    assert client.get(f"/api/v1/series/{scan}/findings").json()["run"] is None
    assert not list(client.archive.root.glob("medvision-detect-*"))


def test_secrets_are_not_passed_to_the_worker(client, scan, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_secret")  # The scripted worker asserts it is absent.
    monkeypatch.setenv("MEDVISION_TOKEN", "x" * 40)
    assert detect(client, scan)["status"] == "completed"


def test_single_radiograph_uses_the_image_detector(client, phantom):
    ds = pydicom.dcmread(phantom["files"][0])
    ds.Modality, ds.SeriesInstanceUID, ds.Rows, ds.Columns = "DX", generate_uid(), 64, 64
    for tag in ("PixelSpacing", "ImagePositionPatient", "ImageOrientationPatient"):
        delattr(ds, tag)
    ds.PixelData = np.arange(64 * 64, dtype=np.int16).tobytes()
    ds.save_as(phantom["files"][0], enforce_file_format=True)
    client.archive.import_file(phantom["files"][0])
    series = str(ds.SeriesInstanceUID)
    assert detect(client, series)["status"] == "completed"
    found = client.get(f"/api/v1/series/{series}/findings").json()["findings"]
    assert [(f["label"], f["shape"]) for f in found] == [("Pleural thickening", "area")]
    accepted = client.put(f"/api/v1/findings/{found[0]['id']}", json={"status": "accepted"})
    assert accepted.status_code == 200, accepted.text
    assert client.get(f"/api/v1/series/{series}/annotations").json()[0]["units"] == "pixels"


def test_missing_pack_and_unsuitable_series_explain_themselves(config, phantom, tmp_path):
    app = create_app(config, lambda archive, volumes: Detection(archive, volumes, home=tmp_path / "nothing"))
    with TestClient(app, base_url="http://127.0.0.1:8000", headers={"Authorization": f"Bearer {config.token}"}) as session:
        app.state.archive.import_file(phantom["files"][0])
        app.state.archive.import_file(phantom["files"][1])
        options = session.get(f"/api/v1/series/{phantom['series']}/detectors").json()
        assert not options["available"] and "setup-detection" in options["reason"]
        assert session.post(f"/api/v1/series/{phantom['series']}/detections", json={}).status_code == 422
        assert session.get("/api/v1/series/1.2.3/detectors").status_code == 404


def test_registry_refers_to_known_weights():
    known = {w["id"] for w in json.loads(MANIFEST.read_text())["weights"]}
    assert all(set(d.weights) <= known for d in DETECTORS)
    assert len({d.id for d in DETECTORS}) == len(DETECTORS)


def test_worker_refuses_network_access():
    """Runs the real worker module's guard, including for name lookups."""
    script = f"""
import importlib.util, socket, urllib.request
spec = importlib.util.spec_from_file_location("worker", r"{WORKER}")
worker = importlib.util.module_from_spec(spec); spec.loader.exec_module(worker)
for attempt in (lambda: urllib.request.urlopen("https://stats.totalsegmentator.com", timeout=3),
                lambda: socket.create_connection(("93.184.216.34", 443), 3),
                lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("8.8.8.8", 53))):
    try:
        attempt()
    except OSError as error:
        assert "disabled during detection" in str(error), error
    else:
        raise SystemExit("a connection was allowed")
server = socket.socket(); server.bind(("127.0.0.1", 0)); server.listen()
socket.create_connection(server.getsockname(), 3)
print("blocked")
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60)
    assert result.stdout.strip() == "blocked", result.stderr


def test_version_1_archive_upgrades_and_newer_is_refused(config, phantom):
    archive = Archive(config)
    archive.import_file(phantom["files"][0])
    with sqlite3.connect(archive.db_path) as db:
        for table in ("detection_runs", "findings", "ai_log"):
            db.execute(f"DROP TABLE {table}")
        db.execute("PRAGMA user_version=1")
    upgraded = Archive(config)
    assert len(upgraded.instances(phantom["series"])) == 1
    with upgraded.connect() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 0
        db.execute("PRAGMA user_version=99")
    with pytest.raises(RuntimeError, match="newer version"):
        Archive(config)


def test_organ_findings_outside_their_organ_are_dropped(client, scan, monkeypatch):
    """Regression: the real liver model marked a lung nodule as a liver lesion."""
    monkeypatch.setenv("FAKE_DETECTION", "misplaced")
    outcome = next(d for d in detect(client, scan)["result"]["detectors"] if d["id"] == "liver-lesion")
    assert (outcome["status"], outcome["count"], outcome["ignored"]) == ("completed", 0, 1)
    assert {f["label"] for f in client.get(f"/api/v1/series/{scan}/findings").json()["findings"]} == {"Lung nodule"}


@pytest.mark.parametrize("damage", ["wrong shape", "damaged file", "missing file", "nonsense"])
def test_an_unusable_result_costs_only_that_detector(client, scan, monkeypatch, damage):
    monkeypatch.setenv("FAKE_DETECTION", damage)
    job = detect(client, scan)
    assert job["status"] == "completed", job
    outcome = next(d for d in job["result"]["detectors"] if d["id"] == "liver-lesion")
    assert outcome["status"] == "failed" and outcome["reason"] == "Its result could not be read." and outcome["count"] == 0
    assert "Lung nodule" in {f["label"] for f in client.get(f"/api/v1/series/{scan}/findings").json()["findings"]}


def test_findings_are_ranked_by_agreement_then_size(client, scan):
    detect(client, scan)
    service = client.app.state.detection
    template, outlines = service.finding(client.get(f"/api/v1/series/{scan}/findings").json()["findings"][0]["id"])
    order = [("groq", ["groq-review"], 40), ("one-small", ["nodule-box"], 5), ("one-large", ["nodule-box"], 30),
             ("two-small", ["nodule-box", "nodule-seg"], 4), ("two-large", ["nodule-box", "nodule-seg"], 9), ("unsized", ["effusion"], None)]
    with service.archive.connect() as db:
        db.execute("DELETE FROM findings WHERE series_uid=?", (scan,))
    for name, sources, size in order:
        item = {**template, "id": name, "sources": [{**template["sources"][0], "detector": s} for s in sources],
                "measurements": {**template["measurements"], "longest_mm": size}}
        item.pop("status")
        with service.archive.connect() as db:
            db.execute("INSERT INTO findings(id,series_uid,status,body,outlines) VALUES(?,?,?,?,?)",
                       (name, scan, "proposed", json.dumps(item), json.dumps(outlines)))
    ranked = [f["id"] for f in service.findings(scan)["findings"]]
    assert ranked == ["two-large", "two-small", "one-large", "one-small", "unsized", "groq"]


CHILD_SCRIPT = """
import multiprocessing, sys
sys.path.insert(0, {directory!r})
import worker

def child(queue):
    queue.put("child ran")

if __name__ == "__main__":
    worker.stop_with_parent()
    context = multiprocessing.get_context("spawn")
    queue = context.Queue()
    process = context.Process(target=child, args=(queue,))
    process.start()
    print(queue.get(timeout=20), flush=True)
    process.join()
    import time
    time.sleep(60)
"""


def test_worker_can_start_children_and_stops_with_the_backend(tmp_path):
    """Regression: watching stdin directly froze every nnU-Net child process on Windows."""
    script = tmp_path / "script.py"
    script.write_text(CHILD_SCRIPT.format(directory=str(WORKER.parent)))
    process = subprocess.Popen([sys.executable, str(script)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert process.stdout.readline().strip() == b"child ran"
        process.stdin.close()
        assert process.wait(timeout=20) == 1
    finally:
        process.kill()
        process.stdout.close()


def isolated(code):
    """Runs a few lines with worker.py loaded. Loading it blocks networking, so it gets a process of its own."""
    start = f'import importlib.util\nspec = importlib.util.spec_from_file_location("worker", r"{WORKER}")\nworker = importlib.util.module_from_spec(spec); spec.loader.exec_module(worker)\nimport numpy as np\n'
    done = subprocess.run([sys.executable, "-c", start + code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr


def test_mirrored_views_are_fused_and_lone_boxes_count_for_little():
    isolated("""
near = [np.array([[10., 10, 10, 20, 20, 20]]) + shift for shift in (0, 1, -1, 0)]
views = [(box, np.array([0.8])) for box in near]
views[2] = (np.vstack([near[2], [[50, 50, 50, 60, 60, 60]]]), np.array([0.8, 0.8]))
boxes, scores = worker.fuse(views)
assert np.allclose(scores, [0.8, 0.2]) and np.allclose(boxes[0], [10, 10, 10, 20, 20, 20], atol=0.01), (boxes, scores)
twice = [(np.vstack([near[0], near[1]]), np.array([0.9, 0.8]))]
assert np.allclose(worker.fuse(twice)[1], [0.9])  # The same view cannot support itself.
assert len(worker.fuse([(np.zeros((0, 6)), np.zeros(0))] * 8)[1]) == 0
""")


def test_tiles_shrink_to_the_free_memory_in_whole_steps():
    isolated("""
assert worker.tile_size([512, 432, 264], 1e9) == (512, 432, 264)
for room in (40e6, 20e6, 4e6):
    tile = worker.tile_size([512, 432, 264], room)
    assert np.prod(tile) <= room and all(n % s == 0 for n, s in zip(tile, (16, 16, 8))), tile
""")


def test_faint_regions_are_offered_at_high_sensitivity_only(client, scan, monkeypatch):
    monkeypatch.setenv("FAKE_DETECTION", "faint")
    assert detect(client, scan)["status"] == "completed"
    detect(client, scan, detectors=["nodule-seg"])
    found = client.get(f"/api/v1/series/{scan}/findings").json()["findings"]
    assert [(f["level"], f["score"]) for f in found] == [("strict", 0.98), ("high", 0.314)]


def test_likelier_findings_come_before_larger_ones(client, scan):
    detect(client, scan)
    with client.archive.connect() as db:
        for number, (level, size, sources) in enumerate([("high", 30, 1), ("strict", 5, 1), ("strict", 9, 1), (None, 7, 1), ("balanced", 12, 1), ("high", 4, 2)]):
            body = {"id": str(number), "label": "Lung nodule", "level": level, "measurements": {"longest_mm": size}, "sources": [{"detector": "nodule-box", "score": 0.5}] * sources}
            db.execute("INSERT INTO findings(id,series_uid,status,body,outlines) VALUES(?,'1.2.3','proposed',?,'{}')", (str(number), json.dumps(body)))
    assert [f["id"] for f in client.app.state.detection.findings("1.2.3")["findings"]] == ["5", "2", "3", "1", "4", "0"]


def test_two_models_for_one_thing_are_judged_together():
    def judged(completed, size=8, **scores):
        finding = {"label": "Lung nodule", "measurements": {"longest_mm": size}, "sources": [{"detector": d.replace("_", "-"), "score": s} for d, s in scores.items()]}
        return grade(finding, completed), finding["score"]
    both, cuts = ["nodule-seg", "nodule-box", "liver-lesion"], PAIRS[0].thresholds
    assert judged(both, nodule_seg=0.9, nodule_box=0.7) == ("strict", 0.75)
    assert judged(both, nodule_seg=0.92) == ("high", 0.23)  # The other model saw nothing here, which counts against it.
    assert judged(["nodule-seg"], nodule_seg=0.92) == ("strict", 0.92)  # The other one did not run, which says nothing.
    assert judged(both, size=45, nodule_seg=0.92) == ("strict", 0.92)  # Too large for the other model to know.
    assert judged(both, nodule_box=cuts["high"])[0] is None
    assert cuts["high"] < cuts["balanced"] < cuts["strict"]
    assert all(BY_ID[d].cutoff <= cuts["high"] for d in PAIRS[0].weights) and sum(PAIRS[0].weights.values()) == 1  # Weak ones are passed on: the other may confirm them.
