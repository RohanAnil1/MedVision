"""Runs the detection worker and stores what it finds."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import uuid
from pathlib import Path

import numpy as np
import pydicom

from ..archive import ImagingError
from ..imaging import frame_geometry, pixels, volume_layout
from ..jobs import Jobs
from . import regions
from .registry import BY_ID, candidates

WORKER = Path(__file__).with_name("worker.py")
MANIFEST = Path(__file__).with_name("weights.json")
PREFIX = "@@medvision "


def default_home(data_dir):
    if override := os.environ.get("MEDVISION_DETECT_HOME"):
        return Path(override)
    if getattr(sys, "frozen", False):
        return Path(data_dir) / "detection"
    return Path(__file__).resolve().parents[3] / ".detection"


def stop_tree(process):
    """nnU-Net starts helper processes; end the ones belonging to this worker as well."""
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        import signal
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.wait(timeout=30)


class Detection:
    def __init__(self, archive, volumes, home=None, command=None):
        self.archive, self.volumes = archive, volumes
        self.home = Path(home) if home else default_home(archive.config.data_dir)
        self.python = self.home / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        self.command = command  # Tests substitute a scripted worker.
        self.jobs = Jobs()  # Separate from imports: a scan can take minutes.
        self.manifest = {w["id"]: w for w in json.loads(MANIFEST.read_text(encoding="utf-8"))["weights"]}

    # --- What is available -----------------------------------------------------------------
    def has_weights(self, detector):
        if self.command:
            return True
        for name in detector.weights:
            item = self.manifest[name]
            target = self.home / "models" / item["target"]
            if not (target.is_file() if item["kind"] == "file" else (target / item["creates"] / ".medvision-verified").is_file()):
                return False
        return True

    def installed(self):
        return bool(self.command) or self.python.is_file()

    def kind(self, instances):
        return "volume" if sum(i["frames"] for i in instances) > 1 else "image"

    def options(self, series_uid):
        """Detectors that suit this series, or the reason there are none."""
        instances = self.archive.instances(series_uid)
        if not instances:
            raise KeyError(series_uid)
        modality, kind = instances[0]["modality"], self.kind(instances)
        reason = None
        if not self.installed():
            reason = "The detection pack is not installed. Run scripts/setup-detection.py to add it."
        suited = candidates(modality, kind)
        if not reason and not suited:
            reason = f"There is no detector for {modality} {'images' if kind == 'image' else 'volumes'}."
        if not reason and kind == "volume":
            try:
                volume_layout(self.archive, series_uid)
            except ImagingError as exc:
                reason = f"Detection needs a regular volume. {exc}"
        ready = [d for d in suited if self.has_weights(d)]
        if not reason and not ready:
            reason = "The model weights are missing. Run scripts/setup-detection.py again."
        return {"available": reason is None, "reason": reason, "kind": kind, "detectors": [{**d.public(), "ready": d in ready} for d in suited]}

    # --- Running ---------------------------------------------------------------------------
    def start(self, series_uid, selected=None, device="auto"):
        options = self.options(series_uid)
        if not options["available"]:
            raise ImagingError(options["reason"])
        ready = [d["id"] for d in options["detectors"] if d["ready"]]
        chosen = ready if selected is None else [d for d in ready if d in selected]
        if not chosen:
            raise ImagingError("Select at least one detector that suits this series.")
        with self.jobs.lock:
            if any(j["status"] in ("queued", "running") and j["kind"] == series_uid for j in self.jobs.items.values()):
                raise ImagingError("Detection is already running for this series.")
            return self.jobs.submit(series_uid, lambda cancel, progress: self.run(series_uid, [BY_ID[d] for d in chosen], options["kind"], device, cancel, progress))

    def run(self, series_uid, detectors, kind, device, cancel, progress):
        progress(0, 1, "Preparing images")
        with tempfile.TemporaryDirectory(prefix="medvision-detect-", dir=self.archive.root, ignore_cleanup_errors=True) as name:
            directory = Path(name)
            job = {"kind": kind, "device": device, "models": str(self.home / "models"), "detectors": [d.job() for d in detectors]}
            if kind == "volume":
                volume, geometry = self.volumes.get(series_uid)
                references = [(image, frame) for image, _, frame in volume_layout(self.archive, series_uid)[0]]
                job["modality"], job["geometry"] = self.archive.instances(series_uid)[0]["modality"], geometry
                np.save(directory / "volume.npy", volume)
            else:
                instance = self.archive.instances(series_uid)[0]
                ds, volume, _ = pixels(Path(self.archive.instance(instance["id"])["path"]), 0)
                if volume.ndim != 2:
                    raise ImagingError("Detection needs a monochrome image.")
                geometry, references = None, [(instance["id"], 0)]
                job["modality"], job["invert"] = instance["modality"], str(ds.PhotometricInterpretation) == "MONOCHROME1"
                np.save(directory / "image.npy", volume)
            (directory / "job.json").write_text(json.dumps(job))
            notes = self.execute(directory, cancel, progress)
            if cancel.is_set():
                return None
            result = json.loads((directory / "result.json").read_text())
            found, summary = self.measure(directory, result, volume, geometry, detectors)
        summary["notes"] = notes
        return self.store(series_uid, found, summary, references)

    def execute(self, directory, cancel, progress):
        command = [*(self.command or [str(self.python), "-I", str(WORKER)]), str(directory)]
        environment = {k: v for k, v in os.environ.items() if k not in ("MEDVISION_TOKEN", "GROQ_API_KEY", "PYTHONPATH", "PYTHONHOME")}
        log, notes = directory / "worker.log", []
        with log.open("wb") as errors:
            process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, env=environment,
                                       **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}))

            def watch():
                while process.poll() is None:
                    if cancel.wait(0.25):
                        stop_tree(process)
                        return
            watcher = threading.Thread(target=watch, daemon=True)
            watcher.start()
            try:
                for line in process.stdout:
                    text = line.decode("utf-8", "replace")
                    if not text.startswith(PREFIX):
                        continue
                    message = json.loads(text[len(PREFIX):])
                    if message["event"] == "progress":
                        progress(message["done"], message["total"] + 1, message["label"])
                    elif message["event"] == "note":
                        notes.append(message["message"])
                process.wait()
            finally:
                stop_tree(process)
                watcher.join()
                process.stdin.close()
                process.stdout.close()
        if cancel.is_set():
            return notes
        if process.returncode or not (directory / "result.json").is_file():
            lines = log.read_text("utf-8", "replace").strip().splitlines()
            detail = lines[-1][:300] if lines else f"exit code {process.returncode}"
            raise ImagingError(f"The detection process stopped unexpectedly: {detail}")
        return notes

    def measure(self, directory, result, volume, geometry, detectors):
        """Convert raw worker output into measured findings."""
        anatomy, names, organs = None, {}, []
        if result["anatomy"]:
            with np.load(directory / result["anatomy"]["file"]) as data:
                anatomy = data["mask"]
            if anatomy.shape != volume.shape:
                raise ImagingError("The anatomy map does not match this series.")
            names = {int(k): v for k, v in result["anatomy"]["names"].items()}
            organs = regions.organ_volumes(anatomy, names, geometry)
        known, found, outcomes = {d.id: d for d in detectors}, [], []
        for outcome in result["detectors"]:
            detector, output = known[outcome["id"]], outcome.pop("output")
            count, dropped = 0, 0
            if output:
                if output["kind"] == "mask":
                    with np.load(directory / output["file"]) as data:
                        mask = data["mask"]
                    if mask.shape != volume.shape:
                        raise ImagingError("A detection mask does not match this series.")
                    items, dropped = regions.from_mask(volume, geometry, mask, {int(k): v for k, v in output["names"].items()}, detector.minimum_ml)
                elif output["kind"] == "boxes":
                    kept = [b for b in output["boxes"] if b["score"] >= detector.thresholds["high"]]
                    dropped = len(output["boxes"]) - len(kept) + output["ignored_outside_lungs"]
                    items = regions.from_boxes(volume, geometry, kept)
                else:
                    items = regions.from_scores(volume, output, detector.thresholds["high"])
                for item in items:
                    item["sources"] = [{"detector": detector.id, "name": detector.name, "score": item.get("score")}]
                    item.setdefault("score", None)
                    if detector.kind == "volume":
                        low, high = item["bounds"]
                        shape = [b - a + 1 for a, b in zip(low, high)]
                        item["location"] = regions.locate(anatomy, names, detector.locate, np.ones(shape, bool), low)
                    if outcome["mode"] and outcome["mode"].startswith("cpu, reduced"):
                        item["warnings"].append("Found at reduced resolution because of limited memory.")
                found.extend(items)
                count = len(items)
            outcomes.append({**outcome, "name": detector.name, "count": count, "ignored": dropped, "note": detector.note})
        merged = regions.merge(found)
        merged.sort(key=lambda f: (-len(f["sources"]), -(f["score"] or 0), -f["measurements"].get("volume_ml", 0)))
        return merged, {"device": result["device"], "detectors": outcomes, "organs": organs}

    def store(self, series_uid, found, summary, references):
        run_id = uuid.uuid4().hex
        with self.archive.lock, self.archive.connect() as db:
            # Decisions a person already made survive a repeat run; open suggestions are replaced.
            db.execute("DELETE FROM findings WHERE series_uid=? AND status='proposed'", (series_uid,))
            reviewed = [json.loads(r["body"]) for r in db.execute("SELECT body FROM findings WHERE series_uid=?", (series_uid,))]
            kept = [f for f in found if not any(f["label"] == r["label"] and regions.overlaps(f, r) for r in reviewed)]
            for item in kept:
                shapes = {":".join(map(str, references[int(z)])): polygons for z, polygons in item.pop("outlines").items()}
                image, frame = references[item["key_slice"]]
                item.update(id=uuid.uuid4().hex, series_uid=series_uid, run_id=run_id, note="", second_look=None,
                            instance_id=image, frame=frame, slices=len(shapes), units=self.units(image))
                db.execute("INSERT INTO findings(id,series_uid,status,body,outlines) VALUES(?,?,?,?,?)",
                           (item["id"], series_uid, "proposed", json.dumps(item), json.dumps(shapes)))
            summary.update(id=run_id, found=len(kept), already_reviewed=len(found) - len(kept))
            db.execute("DELETE FROM detection_runs WHERE series_uid=?", (series_uid,))
            db.execute("INSERT INTO detection_runs(id,series_uid,body) VALUES(?,?,?)", (run_id, series_uid, json.dumps(summary)))
        return summary

    def units(self, image_id):
        return "HU" if self.archive.instance(image_id)["modality"] == "CT" else "intensity"

    # --- Findings --------------------------------------------------------------------------
    def findings(self, series_uid):
        with self.archive.connect() as db:
            run = db.execute("SELECT body,created_at FROM detection_runs WHERE series_uid=?", (series_uid,)).fetchone()
            rows = db.execute("SELECT body,status FROM findings WHERE series_uid=? ORDER BY rowid", (series_uid,)).fetchall()
        return {"run": {**json.loads(run["body"]), "created_at": run["created_at"]} if run else None,
                "findings": [{**json.loads(r["body"]), "status": r["status"]} for r in rows]}

    def outlines(self, series_uid):
        with self.archive.connect() as db:
            return {r["id"]: json.loads(r["outlines"]) for r in db.execute("SELECT id,outlines FROM findings WHERE series_uid=?", (series_uid,))}

    def finding(self, finding_id):
        with self.archive.connect() as db:
            row = db.execute("SELECT * FROM findings WHERE id=?", (finding_id,)).fetchone()
        if not row:
            raise KeyError(finding_id)
        return {**json.loads(row["body"]), "status": row["status"]}, json.loads(row["outlines"])

    def update(self, finding_id, **changes):
        with self.archive.lock, self.archive.connect() as db:
            row = db.execute("SELECT * FROM findings WHERE id=?", (finding_id,)).fetchone()
            if not row:
                raise KeyError(finding_id)
            status = changes.pop("status", row["status"])
            body = {**json.loads(row["body"]), **changes}
            db.execute("UPDATE findings SET status=?, body=? WHERE id=?", (status, json.dumps(body), finding_id))
        return {**body, "status": status}

    def annotation(self, finding, outlines):
        """An accepted finding as a saved measurement on its key image."""
        image, frame = finding["instance_id"], finding["frame"]
        polygons = outlines.get(f"{image}:{frame}") or []
        if not polygons:
            raise ImagingError("This finding has no outline to save.")
        polygon = np.array(max(polygons, key=lambda p: abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(p, p[1:] + p[:1])))))[:1024]
        record = self.archive.instance(image)
        polygon = np.clip(polygon, 0, [record["columns"] - 1, record["rows"] - 1])
        ds = pydicom.dcmread(record["path"], stop_before_pixels=True)
        geometry = frame_geometry(ds, frame)
        if geometry["spacing"] and geometry["position"] and geometry["orientation"]:
            axes, (row_mm, column_mm) = np.array(geometry["orientation"]), geometry["spacing"]
            points, units = np.array(geometry["position"]) + polygon[:, :1] * column_mm * axes[:3] + polygon[:, 1:] * row_mm * axes[3:], "mm"
        else:
            points, units = np.column_stack((polygon, np.zeros(len(polygon)))), "pixels"
        text = f"AI-assisted: {finding['label']}" + (f", {finding['location']}" if finding.get("location") else "")
        if finding.get("note"):
            text += f". {finding['note']}"
        return {"id": f"ai-{finding['id']}", "series_uid": finding["series_uid"], "instance_id": image, "frame": frame,
                "tool": "polygon", "points": points.tolist(), "units": units, "text": text, "state": None}

    def close(self):
        self.jobs.close()
