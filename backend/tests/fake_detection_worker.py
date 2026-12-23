"""Scripted stand-in for detect/worker.py: same files and messages, no models."""
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

directory = Path(sys.argv[1])
behaviour = os.environ.get("FAKE_DETECTION", "")
job = json.loads((directory / "job.json").read_text())


def emit(**message):
    print("@@medvision " + json.dumps(message), flush=True)


emit(event="progress", done=0, total=2, label="Mapping anatomy")
print("library chatter that must be ignored")
if behaviour == "crash":
    print("RuntimeError: simulated failure", file=sys.stderr)
    raise SystemExit(3)
if behaviour == "hang":
    time.sleep(60)
assert "GROQ_API_KEY" not in os.environ and "MEDVISION_TOKEN" not in os.environ
outcomes, anatomy = [], None
base = {"status": "completed", "reason": None, "mode": "gpu", "peak_mb": 100, "seconds": 0.1, "output": None}
if job["kind"] == "volume":
    volume = np.load(directory / "volume.npy")
    organs = np.zeros(volume.shape, np.uint8)
    organs[:, :, : volume.shape[2] // 2], organs[:, :, volume.shape[2] // 2:] = 1, 2
    np.savez_compressed(directory / "anatomy.npz", mask=organs)
    anatomy = {"file": "anatomy.npz", "names": {"1": "lung_upper_lobe_right", "2": "lung_lower_lobe_left"}, "mode": "gpu", "peak_mb": 100, "seconds": 0.1}
    bright = np.argwhere(volume > volume.min() + 0.5 * (volume.max() - volume.min()))
    low, high = bright.min(axis=0), bright.max(axis=0)
    for detector in job["detectors"]:
        outcome = {**base, "id": detector["id"]}
        if detector["id"] == "nodule-seg":
            mask = np.zeros(volume.shape, np.uint8)
            mask[tuple(bright.T)] = 1
            sure = mask * 250
            if behaviour == "faint":  # A second, unlikely region.
                mask[0, :3, :3], sure[0, :3, :3] = 1, 80
            np.savez_compressed(directory / "nodule-seg.npz", mask=mask, sure=sure, low=[0, 0, 0])
            outcome["output"] = {"kind": "mask", "file": "nodule-seg.npz", "names": {"1": "Lung nodule"}}
        elif detector["id"] == "nodule-box":
            outcome["output"] = {"kind": "boxes", "ignored_outside_lungs": 1, "boxes": [
                {"low": low[::-1].tolist(), "high": high[::-1].tolist(), "score": 0.9, "label": "Lung nodule"},
                {"low": [0, 0, 0], "high": [2, 2, 1], "score": 0.2, "label": "Lung nodule"},
                {"low": [0, 0, 0], "high": [2, 2, 1], "score": 0.05, "label": "Lung nodule"}]}
        elif detector["id"] == "liver-lesion" and behaviour in ("wrong shape", "damaged file", "missing file", "nonsense"):
            outcome["output"] = {"kind": "mask", "file": "bad.npz", "names": {"1": "Liver lesion"}}
            if behaviour == "wrong shape":
                np.savez_compressed(directory / "bad.npz", mask=np.ones((2, 2, 2), np.uint8), sure=np.ones((2, 2, 2), np.uint8), low=[10**6, 0, 0])
            elif behaviour == "damaged file":
                (directory / "bad.npz").write_bytes(b"PK\x03\x04 cut off")
            elif behaviour == "nonsense":
                outcome["output"] = {"kind": "boxes", "boxes": [{"box": None}]}
        elif detector["id"] == "liver-lesion" and behaviour == "misplaced":
            mask = np.zeros(volume.shape, np.uint8)
            mask[tuple(bright.T)] = 1
            np.savez_compressed(directory / "liver-lesion.npz", mask=mask, sure=mask * 250, low=[0, 0, 0])
            outcome["output"] = {"kind": "mask", "file": "liver-lesion.npz", "names": {"1": "Liver lesion"}}
        elif detector["id"] == "effusion":
            outcome.update(status="failed", reason="Not enough memory.")
        else:
            outcome.update(status="skipped", reason="Organ not found in this scan.")
        outcomes.append(outcome)
else:
    heat = np.zeros((7, 7))
    heat[1, 5] = 1
    outcomes.append({**base, "id": "chest-xray", "output": {"kind": "scores", "square": {"left": 0, "top": 0, "side": 64}, "scores": [
        {"name": "Pleural_Thickening", "score": 0.8, "map": heat.tolist()}, {"name": "Mass", "score": 0.1, "map": heat.tolist()}]}})
(directory / "result.json").write_text(json.dumps({"device": "Fake GPU", "detectors": outcomes, "anatomy": anatomy}))
