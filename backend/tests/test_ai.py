import base64
import io
import json
import queue
import re
import socket
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pydicom
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from fake_groq import FakeGroq
from medvision.ai import client as groq_client
from medvision.ai.keys import Keys
from medvision.ai.privacy import Privacy
from medvision.ai.service import Assistant
from medvision.app import create_app
from medvision.detect.service import Detection

FAKE_WORKER = [sys.executable, str(Path(__file__).with_name("fake_detection_worker.py"))]
KEY = "gsk_test_0123456789abcdefghij"
# Everything that could identify the made-up patient below.
SECRETS = ["zoltan", "żoltan", "quimby", "mrn-77231", "19610305", "20261013", "wetherby", "st. eligius", "acc-9911", "scanner-7"]


class MemoryKeys(Keys):
    """Never touches the real credential store of whoever runs the tests."""
    key = None

    def saved(self):
        return self.key

    def save(self, key):
        self.key = key

    def delete(self):
        self.key = None


@pytest.fixture
def groq():
    server = FakeGroq()
    yield server
    server.close()


@pytest.fixture
def client(config, groq, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    app = create_app(config, lambda archive, volumes: Detection(archive, volumes, command=FAKE_WORKER),
                     lambda archive, detection: Assistant(archive, detection, MemoryKeys(), groq.url))
    with TestClient(app, base_url="http://127.0.0.1:8000", headers={"Authorization": f"Bearer {config.token}"}) as session:
        session.archive, session.assistant = app.state.archive, app.state.assistant
        yield session


@pytest.fixture
def scan(client, phantom):
    for index, source in enumerate(phantom["files"]):
        ds = pydicom.dcmread(source)
        stored = np.zeros((64, 64), np.int16)
        if index in (1, 2, 3):
            stored[30:36, 20:26] = 520
        ds.Rows = ds.Columns = 64
        ds.PixelData = stored.tobytes()
        ds.PatientName, ds.PatientID, ds.PatientBirthDate = "Quimby^Żoltan^^Dr", "MRN-77231", "19610305"
        ds.SpecificCharacterSet = "ISO_IR 192"
        ds.ReferringPhysicianName, ds.InstitutionName = "Wetherby^Ann", "St. Eligius"
        ds.AccessionNumber, ds.StationName = "ACC-9911", "SCANNER-7"
        ds.SeriesDescription, ds.StudyDescription = "Chest axial for Quimby 13.10.2026", "Follow-up Quimby"
        ds.save_as(source, enforce_file_format=True)
        client.archive.import_file(source)
    return phantom["series"]


@pytest.fixture
def ready(client, scan):
    """Groq switched on, detection done and the pictures approved."""
    assert client.put("/api/v1/ai/key", json={"key": KEY}).status_code == 200
    assert client.put("/api/v1/ai/settings", json={"enabled": True}).json()["active"]
    wait(client, "detections", client.post(f"/api/v1/series/{scan}/detections", json={}).json())
    assert client.put(f"/api/v1/series/{scan}/ai/images", json={"masks": [], "approved": True}).status_code == 200
    return scan


def wait(client, kind, job, until=("completed", "failed", "cancelled")):
    for _ in range(400):
        job = client.get(f"/api/v1/{kind}/{job['id']}").json()
        if job["status"] in until:
            return job
        time.sleep(0.05)
    raise AssertionError(job)


def review(client, series, kind, **body):
    response = client.post(f"/api/v1/series/{series}/ai/reviews", json={"kind": kind, **body})
    assert response.status_code == 202, response.text
    return wait(client, "ai/reviews", response.json())


def findings(client, series):
    return client.get(f"/api/v1/series/{series}/findings").json()["findings"]


def pictures(groq):
    """Every image that reached the server, as (raw bytes, decoded image)."""
    for body in groq.bodies:
        for match in re.finditer(rb"data:image/jpeg;base64,([A-Za-z0-9+/=]+)", body):
            raw = base64.b64decode(match[1])
            yield raw, Image.open(io.BytesIO(raw))


def view(client, series, **changes):
    image = client.archive.instances(series)[2]["id"]
    return {"series_uid": series, "instance_id": image, "frame": 0, "mode": "stack", "slice": 3, "slices": 5, "level": 40, "width": 400, **changes}


def talk(client, series, message, conversation="c1", **state):
    response = client.post("/api/v1/ai/chat", json={"conversation": conversation, "message": message, "view": view(client, series, **state)})
    assert response.status_code == 204, response.text
    while True:
        for event in client.get(f"/api/v1/ai/chat/{conversation}/events").json():
            yield event
            if event["type"] == "done":
                return


def ask(client, series, message, answer=None, conversation="c1", **state):
    """Run one exchange the way the interface does, answering viewer actions with `answer`."""
    seen = []
    for event in talk(client, series, message, conversation, **state):
        seen.append(event)
        if event["type"] == "tool":
            body = {"call_id": event["id"], "ok": True, "message": "Done.", "view": view(client, series, **state), **((answer or (lambda e: {}))(event))}
            assert client.post(f"/api/v1/ai/chat/{conversation}/results", json=body).status_code == 204
    return seen


# --- Privacy -----------------------------------------------------------------------------
def test_nothing_is_sent_while_groq_is_off(client, scan, groq, monkeypatch):
    reached = []
    original = socket.socket.connect
    monkeypatch.setattr(socket.socket, "connect", lambda self, address: (reached.append(address), original(self, address))[1])
    client.put("/api/v1/ai/key", json={"key": KEY})
    status = client.get("/api/v1/ai/status").json()
    assert status["key"] == "saved" and not status["enabled"] and not status["active"]
    assert client.get("/health").json()["networking_enabled"] is False
    client.put(f"/api/v1/series/{scan}/ai/images", json={"masks": [], "approved": True})
    wait(client, "detections", client.post(f"/api/v1/series/{scan}/detections", json={}).json())
    for path, body in ((f"/api/v1/series/{scan}/ai/reviews", {"kind": "quick"}), ("/api/v1/ai/test", {}),
                       ("/api/v1/ai/chat", {"conversation": "c1", "message": "hello", "view": view(client, scan)})):
        response = client.post(path, json=body)
        assert response.status_code == 422 and "turned off" in response.json()["detail"]
    assert not groq.bodies and not groq.headers
    assert not [a for a in reached if a == groq.server.server_address]
    assert client.get("/api/v1/ai/log").json() == []


def test_no_identifier_reaches_groq(client, ready, groq):
    series = ready
    assert review(client, series, "second-look")["status"] == "completed"
    assert review(client, series, "deep")["status"] == "completed"
    groq.script = lambda messages: "ok" if messages[-1]["role"] == "tool" or isinstance(messages[-1]["content"], list) else ("look_at_image", {"question": "What is this?"})
    typed = ("Is Zoltan Quimby (mrn-77231, born 05/03/1961 or 5 March 1961) the ŻOLTAN from St. Eligius? Dr Wetherby wrote ACC-9911 "
             f"on 2026-10-13, call 020 7946 0958 or mail z.quimby@example.org. Series {series}")
    ask(client, series, typed)
    groq.script = lambda messages: "ok" if messages[-1]["role"] == "tool" else ("list_series", {})
    ask(client, series, "Which series are there?")
    sent = b"\n".join(groq.bodies).decode().lower()
    text = re.sub(r"data:image/jpeg;base64,[a-z0-9+/=]+", "", sent)
    for secret in [*SECRETS, series, *(i["id"] for i in client.archive.instances(series)), *(i["sop_uid"] for i in client.archive.instances(series)),
                   "1961", "13.10", "7946", "example.org", KEY]:
        assert json.dumps(secret).strip('"').lower() not in text and secret.lower() not in text, secret
    assert "[removed]" in text and "chest axial" in text  # Allowed technical words still arrive.
    images = list(pictures(groq))
    assert len(images) > 5
    for raw, image in images:
        assert not image.getexif() and set(image.info) <= {"jfif", "jfif_version", "jfif_unit", "jfif_density", "dpi"}
        assert not any(s.encode() in raw.lower() for s in SECRETS)


def test_key_is_never_returned_stored_or_logged(client, ready, groq, config):
    review(client, ready, "quick")
    assert groq.headers[-1]["Authorization"] == f"Bearer {KEY}"
    for path in ("/api/v1/ai/status", "/api/v1/ai/log", "/api/v1/settings", "/health"):
        assert KEY not in client.get(path).text
    for file in config.data_dir.rglob("*"):
        if file.is_file():
            assert KEY.encode() not in file.read_bytes()


def test_pictures_need_approval_and_masks_are_blacked_out(client, ready, groq):
    series = ready
    client.put(f"/api/v1/series/{series}/ai/images", json={"masks": [], "approved": False})
    response = client.post(f"/api/v1/series/{series}/ai/reviews", json={"kind": "quick"})
    assert response.status_code == 422 and "approve" in response.json()["detail"]
    groq.script = lambda messages: "ok" if messages[-1]["role"] == "tool" else ("look_at_image", {"question": "?"})
    assert "permission" in [e["type"] for e in ask(client, series, "What do you see?")]
    assert not list(pictures(groq))

    # Cover the bright block: rows 30-36 and columns 20-26 of 64.
    client.put(f"/api/v1/series/{series}/ai/images", json={"masks": [[0.3, 0.45, 0.42, 0.58]], "approved": True})
    preview = client.post(f"/api/v1/series/{series}/ai/preview", json={"kind": "quick"}).json()
    review(client, series, "quick")
    sent = [raw for raw, _ in pictures(groq)]
    assert [base64.b64decode(i.split(",")[1]) for r in preview["requests"] for i in r["images"]] == sent  # The preview is the truth.
    tile = np.asarray(Image.open(io.BytesIO(sent[1])).convert("L"))[:336, 336:672]  # The second slice, soft tissue window.
    assert tile[int(0.47 * 336):int(0.56 * 336), int(0.32 * 336):int(0.40 * 336)].max() < 40
    for masks in ([[0.5, 0.5, 0.5, 0.6]], [[0, 0, 2, 1]]):
        assert client.put(f"/api/v1/series/{series}/ai/images", json={"masks": masks, "approved": True}).status_code == 422


@pytest.mark.parametrize("text", ["3.4 cm, 12 x 10 x 8 mm, -1000 to 400 HU", "slice 112 of 130, level -600 width 1500", '{"longest_mm": 14.0598, "volume_ml": 1.4102}', "may show 3 lesions", "F1 and S2, T1w"])
def test_measurements_survive_scrubbing(client, scan, text):
    assert client.assistant.privacy.scrub(text, scan) == text


def test_two_letter_names_and_burned_in_warnings(client, scan):
    with client.archive.connect() as db:
        for row in db.execute("SELECT id, metadata FROM instances").fetchall():
            db.execute("UPDATE instances SET metadata=? WHERE id=?", (json.dumps({**json.loads(row["metadata"]), "patient_name": "Li^Wu", "modality": "US"}), row["id"]))
    privacy = Privacy(client.archive)
    assert privacy.scrub("Li has a lesion, li means nothing") == "[removed] has a lesion, li means nothing"
    assert "written into the picture" in privacy.warning(scan)


# --- Review ------------------------------------------------------------------------------
def test_second_look_is_independent_and_never_hides_a_finding(client, ready, groq):
    before = findings(client, ready)
    nodule = before[0]
    groq.answers = [{"description": "A tube running through several slices.", "closest": "blood vessel", "certainty": "high"}]
    job = review(client, ready, "second-look", findings=[nodule["id"]])
    assert job["result"]["disagrees"] == 1
    after = findings(client, ready)
    assert [f["id"] for f in after] == [f["id"] for f in before] and after[0]["status"] == "proposed"
    assert after[0]["second_look"] == {"verdict": "disagrees", "description": "Looks most like: blood vessel. A tube running through several slices.", "model": "qwen/qwen3.8-27b"}
    prompt = json.loads(groq.bodies[-1])["messages"][-1]["content"][0]["text"]
    assert "nodule" not in prompt.lower() and "detect" not in prompt.lower()
    # Uncertain answers are reported as unsure, whichever way they lean.
    groq.answers = [{"description": "Hard to say.", "closest": "lung nodule or mass", "certainty": "low"}]
    assert review(client, ready, "second-look", findings=[nodule["id"]])["result"]["unsure"] == 1
    # Answers already given are not paid for again.
    count = len(groq.bodies)
    review(client, ready, "second-look")
    assert len(groq.bodies) - count == len([f for f in after if not f["second_look"]])
    assert "waiting" in client.post(f"/api/v1/series/{ready}/ai/preview", json={"kind": "second-look"}).json()["detail"]


def test_general_review_covers_every_slice_and_maps_boxes_back(client, ready, groq):
    preview = client.post(f"/api/v1/series/{ready}/ai/preview", json={"kind": "deep"}).json()
    layouts = [t["slice"] for r in client.assistant.review.requests(ready, "deep") for t in r.context["layout"]]
    assert set(layouts) == set(range(5)) and preview["estimate"]["images"] == 3  # One sheet of five slices in three windows.
    groq.answers = [{"observations": [
        {"category": "calcification", "description": "A dot.", "box": [400, 50, 433, 83]},  # Second panel of the sheet.
        {"category": "other", "description": "Outside every slice.", "box": [900, 900, 950, 950]},
        {"category": "other", "description": "Not a box.", "box": [1, 2]}, {"category": "other"}]}, {"observations": []}]
    assert review(client, ready, "deep")["result"]["added"] == 1
    found = findings(client, ready)
    assert found[-1]["label"] == "Calcification" and found[-1]["sources"][0]["detector"] == "groq-review"
    assert "low" in found[-1]["warnings"][0] and found[-1]["measurements"]["longest_mm"] is None
    order = client.assistant.review.references(ready)
    outline = client.get(f"/api/v1/series/{ready}/findings/outlines").json()[found[-1]["id"]]
    (key, polygons), = outline.items()
    assert key == f"{order[1][0]}:0"
    # Sheet pixels 403-436 lie in panel two, which starts at 336 and shows 64 columns in 336 pixels.
    assert polygons[0][0] == pytest.approx([(403.2 - 336) / 5.25, 50.4 / 5.25], abs=0.1)
    # A repeat run replaces earlier Groq observations; a new detection run keeps them.
    groq.answers = [{"observations": []}, {"observations": []}]
    review(client, ready, "deep")
    assert len(findings(client, ready)) == len(found) - 1


def test_groq_observations_survive_detection_and_yield_to_detectors(client, ready, groq):
    groq.answers = [{"observations": [{"category": "other", "description": "x", "box": [600, 250, 640, 300]}, {"category": "nodule or mass", "description": "same place", "box": [450, 160, 470, 180]}]}]
    review(client, ready, "quick")
    labels = [f["label"] for f in findings(client, ready) if f["sources"][0]["detector"] == "groq-review"]
    assert labels == ["Other"]  # The other box covers a finding a detector already reported.
    wait(client, "detections", client.post(f"/api/v1/series/{ready}/detections", json={}).json())
    found = findings(client, ready)
    assert found[-1]["label"] == "Other" and found[0]["sources"][0]["detector"] != "groq-review"


@pytest.mark.parametrize("answer", ["not json", [], {}, {"description": 3, "closest": "lung nodule or mass", "certainty": "high"}, {"description": "x", "closest": "made up", "certainty": "high"}])
def test_unreadable_answers_change_nothing(client, ready, groq, answer):
    groq.answers = [answer] * 9
    before = findings(client, ready)
    job = review(client, ready, "second-look", findings=[before[0]["id"]])
    assert findings(client, ready) == before
    assert job["status"] == "completed" and job["result"]["unreadable"] == 1


# --- Limits and failures -------------------------------------------------------------------
def test_waits_for_short_limits_and_stops_at_long_ones(client, ready, groq):
    limited = (429, {"retry-after": "0.01"}, {"error": {"message": "slow down"}})
    groq.overrides = [limited, limited]
    assert review(client, ready, "quick")["status"] == "completed"
    groq.overrides = [(429, {"retry-after": "1800"}, {"error": {"message": "daily"}})]
    job = review(client, ready, "quick")
    assert job["status"] == "failed" and "30 minutes" in job["error"]
    assert [e["status"] for e in client.get("/api/v1/ai/log").json()[:2]] == ["failed", "sent"]


@pytest.mark.parametrize("status,body,expected", [(401, {"error": {"message": "Invalid API Key"}}, "did not accept the API key"), (404, {"error": {"message": "gone"}}, "Choose another in Settings"),
                                                  (413, b"<html>", "larger than your Groq plan"), (400, {"error": {"message": "bad picture"}}, "bad picture")])
def test_refusals_are_explained(client, ready, groq, status, body, expected):
    groq.overrides = [(status, {}, body)]
    assert expected in review(client, ready, "quick")["error"]


def test_cancel_and_switching_off_stop_the_work(client, ready, groq):
    groq.overrides = [(429, {"retry-after": "60"}, {})]
    job = client.post(f"/api/v1/series/{ready}/ai/reviews", json={"kind": "quick"}).json()
    while "Waiting" not in (client.get(f"/api/v1/ai/reviews/{job['id']}").json()["label"] or ""):
        time.sleep(0.02)
    second = client.post(f"/api/v1/series/{ready}/ai/reviews", json={"kind": "quick"})
    assert second.status_code == 422 and "already" in second.json()["detail"]
    count = len(groq.bodies)
    client.put("/api/v1/ai/settings", json={"enabled": False})
    assert wait(client, "ai/reviews", job)["status"] == "cancelled" and len(groq.bodies) == count


def test_server_address_cannot_be_redirected(monkeypatch):
    monkeypatch.setenv("MEDVISION_GROQ_TEST_URL", "http://example.org/v1")
    with pytest.raises(RuntimeError):
        groq_client.endpoint()
    monkeypatch.setenv("MEDVISION_GROQ_TEST_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert groq_client.endpoint() == "https://api.groq.com/openai/v1"


def test_key_comes_from_the_store_or_the_environment(client, monkeypatch):
    assert client.get("/api/v1/ai/status").json()["key"] is None
    monkeypatch.setenv("GROQ_API_KEY", KEY)
    assert client.get("/api/v1/ai/status").json()["key"] == "environment"
    client.put("/api/v1/ai/key", json={"key": KEY})
    assert client.get("/api/v1/ai/status").json()["key"] == "saved"
    assert client.delete("/api/v1/ai/key").json()["key"] == "environment"
    with pytest.raises(ValueError):
        Keys().save("too short")


# --- Copilot -----------------------------------------------------------------------------
def test_copilot_acts_through_the_viewer_and_reports_the_truth(client, ready, groq):
    events = ask(client, ready, "Use the lung window")
    action = next(e for e in events if e["type"] == "tool")
    assert action["name"] == "set_window" and action["arguments"] == {"preset": "lung"} and events[-1]["type"] == "done"
    refused = ask(client, ready, "go to slice 900", lambda e: {"ok": False, "message": "This view has slices 1 to 5."})
    said = "".join(e.get("text", "") for e in refused)
    assert said.startswith("That did not work") and "1 to 5" in said


def test_copilot_uses_short_names_for_findings(client, ready, groq):
    events = ask(client, ready, "show me the biggest finding")
    action = next(e for e in events if e["type"] == "tool")
    assert action["name"] == "show_finding" and action["arguments"] == {"finding_id": findings(client, ready)[0]["id"]}
    result = json.loads(next(m for m in json.loads(groq.bodies[-2])["messages"] if m["role"] == "tool")["content"])
    assert result["findings"][0]["id"] == "F1" and result["findings"][0]["found_by"] == "2 detector(s)"
    groq.script = lambda messages: "ok" if messages[-1]["role"] == "tool" else ("show_finding", {"finding": "F99"})
    assert "tool" not in [e["type"] for e in ask(client, ready, "show F99")]


def test_copilot_has_no_tool_that_decides_deletes_or_exports(client, ready, groq):
    ask(client, ready, "hello")
    names = {t["function"]["name"] for t in json.loads(groq.bodies[-1])["tools"]}
    assert names == {"set_window", "set_view", "go_to_slice", "show_finding", "set_display", "open_series", "run_detection", "get_findings", "list_series", "get_measurements", "look_at_image"}
    groq.script = lambda messages: json.loads(messages[-1]["content"])["message"] if messages[-1]["role"] == "tool" else ("delete_study", {})
    assert "no tool" in "".join(e.get("text", "") for e in ask(client, ready, "delete everything")).lower()


def test_copilot_stops_and_recovers(client, ready, groq):
    groq.script = lambda messages: ("get_findings", {})
    events = ask(client, ready, "loop forever")
    assert len([e for e in events if e["type"] == "look"]) <= 8 and "tools" not in json.loads(groq.bodies[-1])
    groq.script = None
    seen = []
    for event in talk(client, ready, "use the lung window", "c2"):
        seen.append(event)
        if event["type"] == "tool":  # The person presses Stop while the viewer is busy.
            assert client.post("/api/v1/ai/chat/c2/stop").status_code == 204
    assert seen[-2:] == [{"type": "error", "message": "Stopped."}, {"type": "done"}]
    assert ask(client, ready, "hello", conversation="c2")[-1]["type"] == "done"
    messages = json.loads(groq.bodies[-1])["messages"]
    assert [m["role"] for m in messages] == ["system", "user"]  # The interrupted exchange left nothing behind.


def test_copilot_answers_never_depend_on_a_half_finished_response(client, ready, groq):
    """Regression: a virus scanner that held back the open stream left the copilot and the viewer waiting for each other."""
    client.post("/api/v1/ai/chat", json={"conversation": "web", "message": "use the lung window", "view": view(client, ready)})
    seen = []
    while not any(e["type"] == "tool" for e in seen):
        response = client.get("/api/v1/ai/chat/web/events")
        assert "content-length" in response.headers  # Complete, although the answer is not.
        seen += response.json()
    busy = client.post("/api/v1/ai/chat", json={"conversation": "web", "message": "hello", "view": view(client, ready)})
    assert busy.status_code == 422 and "still answering" in busy.json()["detail"]
    assert client.post("/api/v1/ai/chat/web/results", json={"call_id": "nope", "ok": True, "message": "", "view": {}}).status_code == 404
    assert client.get("/api/v1/ai/chat/unknown/events").status_code == 404


def test_copilot_gives_up_when_nobody_collects_the_answer(client, ready, groq, monkeypatch):
    monkeypatch.setattr("medvision.ai.copilot.ABANDONED", 0.3)
    client.post("/api/v1/ai/chat", json={"conversation": "gone", "message": "use the lung window", "view": view(client, ready)})
    conversation = client.assistant.copilot.conversation("gone")
    assert conversation.busy.acquire(timeout=5) and conversation.messages == []