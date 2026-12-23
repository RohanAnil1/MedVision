"""Detection worker: runs inside the detection pack's own Python environment.

    python worker.py <job directory>

The backend writes `job.json` plus `volume.npy` (z, y, x) or `image.npy` (rows, columns).
This process writes masks/boxes and `result.json` into the same directory and reports
progress as `@@medvision {json}` lines on stdout. It is a single self-contained file: it must
not import the medvision package, whose pinned dependencies are not installed here.
"""
import ipaddress
import json
import os
import socket
import sys
import time
from pathlib import Path

PREFIX = "@@medvision "


# --- Network isolation -------------------------------------------------------------------
# Applied at import time so that spawned nnU-Net child processes, which re-import this file,
# are covered too. Medical images must never leave the computer from here, and TotalSegmentator
# reports usage statistics by default.
class NetworkBlocked(OSError):
    pass


def _is_loopback(host):
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if host in ("localhost", "", None):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def block_network():
    original_connect, original_connect_ex = socket.socket.connect, socket.socket.connect_ex
    original_sendto, original_lookup = socket.socket.sendto, socket.getaddrinfo

    def check(address):
        if isinstance(address, tuple) and not _is_loopback(address[0]):
            raise NetworkBlocked("Network access is disabled during detection.")

    def connect(self, address):
        check(address)
        return original_connect(self, address)

    def connect_ex(self, address):
        check(address)
        return original_connect_ex(self, address)

    def sendto(self, data, *rest):
        check(rest[-1])
        return original_sendto(self, data, *rest)

    def lookup(host, *args, **kwargs):
        if not _is_loopback(host):
            raise NetworkBlocked("Network access is disabled during detection.")
        return original_lookup(host, *args, **kwargs)

    socket.socket.connect, socket.socket.connect_ex = connect, connect_ex
    socket.socket.sendto, socket.getaddrinfo = sendto, lookup


block_network()

import numpy as np  # noqa: E402  (after the network block on purpose)


def emit(**message):
    sys.__stdout__.write(PREFIX + json.dumps(message) + "\n")
    sys.__stdout__.flush()


def stop_with_parent():
    """The backend holds our stdin open. If it goes away, do not keep the GPU busy."""
    import multiprocessing
    import threading

    # Watch a private copy of the pipe. On Windows a pending read locks the handle, and any child
    # process that inherits it as its own stdin (nnU-Net starts several) would hang at startup.
    watched = os.dup(0)
    os.set_inheritable(watched, False)
    nothing = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nothing, 0)
    os.close(nothing)

    def wait():
        while os.read(watched, 1024):
            pass
        for child in multiprocessing.active_children():
            child.kill()
        os._exit(1)
    threading.Thread(target=wait, daemon=True).start()


def prepare_totalsegmentator(models):
    home = models / "totalseg"
    os.environ["TOTALSEG_HOME_DIR"] = str(home)
    os.environ["TOTALSEG_WEIGHTS_PATH"] = str(home / "nnunet" / "results")
    home.mkdir(parents=True, exist_ok=True)
    # Written before every run: the library creates this file with reporting switched on.
    (home / "config.json").write_text(json.dumps({
        "totalseg_id": "medvision-offline", "send_usage_stats": False, "prediction_counter": 0,
        "statistics_disclaimer_shown": True}))


def lps_to_ras_affine(geometry):
    """Voxel (i, j, k) to RAS millimetres, from DICOM (LPS) geometry."""
    direction = np.array(geometry["direction"], dtype=float).reshape(3, 3).T
    affine = np.eye(4)
    affine[:3, :3] = direction * np.array(geometry["spacing"], dtype=float)
    affine[:3, 3] = geometry["origin"]
    return np.diag([-1.0, -1.0, 1.0, 1.0]) @ affine


def is_out_of_memory(error):
    text = str(error).lower()
    return isinstance(error, MemoryError) or "out of memory" in text or "cuda error" in text


class Session:
    def __init__(self, directory):
        self.directory = directory
        self.job = json.loads((directory / "job.json").read_text())
        self.models = Path(self.job["models"])
        self.anatomy = None
        self.anatomy_names = {}
        import torch
        self.torch = torch
        self.cuda = torch.cuda.is_available() and self.job.get("device", "auto") != "cpu"
        if self.cuda:
            # Windows drivers silently spill into slow shared memory; fail fast and fall back instead.
            torch.cuda.set_per_process_memory_fraction(0.95)

    def load_volume(self):
        import nibabel as nib
        self.volume = np.load(self.directory / "volume.npy")
        self.affine = lps_to_ras_affine(self.job["geometry"])
        self.nifti = nib.Nifti1Image(self.volume.transpose(2, 1, 0), self.affine)

    def attempt(self, choices):
        """Run the first choice that fits in memory. Returns (value, mode, peak MB)."""
        torch, last = self.torch, None
        for mode, device, call in choices:
            if device == "gpu" and not self.cuda:
                continue
            if self.cuda:
                torch.cuda.empty_cache()
                torch.cuda.reset_peak_memory_stats()
            try:
                value = call(device)
                peak = round(torch.cuda.max_memory_allocated() / 1e6) if self.cuda and device == "gpu" else None
                return value, mode, peak
            except Exception as error:
                if not is_out_of_memory(error):
                    raise
                last = error
                emit(event="note", message=f"Not enough memory for {mode}; trying a lighter setting.")
        raise last or RuntimeError("No device is available.")

    # --- Volume detectors ----------------------------------------------------------------
    def segment(self, task, device, **options):
        from totalsegmentator.python_api import totalsegmentator
        image = totalsegmentator(self.nifti, None, ml=True, task=task, device=device, quiet=True,
                                 nr_thr_resamp=1, nr_thr_saving=1, skip_saving=True, **options)
        labels = np.asarray(image.dataobj).astype(np.uint8)
        if labels.shape != self.nifti.shape:
            raise RuntimeError("The model returned a mask on a different grid.")
        return labels.transpose(2, 1, 0)

    def names(self, task):
        from totalsegmentator.map_to_binary import class_map
        return {int(k): v for k, v in class_map[task].items()}

    def map_anatomy(self):
        task = "total_mr" if self.job["modality"] == "MR" else "total"
        choices = [("gpu", "gpu", lambda d: self.segment(task, d, fast=True))]
        if task == "total":
            choices.append(("cpu, reduced resolution", "cpu", lambda d: self.segment(task, d, fastest=True)))
        else:
            choices.append(("cpu", "cpu", lambda d: self.segment(task, d, fast=True)))
        self.anatomy, mode, peak = self.attempt(choices)
        self.anatomy_names = self.names(task)
        np.savez_compressed(self.directory / "anatomy.npz", mask=self.anatomy)
        return mode, peak

    def organ_mask(self, prefixes):
        wanted = [k for k, name in self.anatomy_names.items() if name.startswith(tuple(prefixes))]
        return np.isin(self.anatomy, wanted)

    def run_segmentation(self, spec):
        task = spec["task"]
        labels, mode, peak = self.attempt([
            ("gpu", "gpu", lambda d: self.segment(task, d)),
            ("gpu, in parts", "gpu", lambda d: self.segment(task, d, force_split=True)),
            ("cpu", "cpu", lambda d: self.segment(task, d)),
        ])
        names = self.names(task)
        wanted = {k: spec["labels"][name] for k, name in names.items() if name in spec["labels"]}
        mask = np.zeros_like(labels)
        for value in wanted:
            mask[labels == value] = value
        filename = f"{spec['id']}.npz"
        np.savez_compressed(self.directory / filename, mask=mask)
        return {"kind": "mask", "file": filename, "names": {str(k): v for k, v in wanted.items()}}, mode, peak

    def run_nodule_boxes(self, spec):
        """MONAI model-zoo RetinaNet (LUNA16), configured as in the bundle's inference.json."""
        import nibabel as nib
        from monai.apps.detection.networks.retinanet_detector import RetinaNetDetector
        from monai.apps.detection.networks.retinanet_network import RetinaNet, resnet_fpn_feature_extractor
        from monai.apps.detection.utils.anchor_utils import AnchorGeneratorWithAnchorShape
        from monai.data import MetaTensor
        from monai.networks.nets.resnet import resnet50
        from monai.transforms import Orientation, ScaleIntensityRange, Spacing
        torch = self.torch

        lungs = self.organ_mask(["lung_"])
        where = [np.flatnonzero(lungs.any(axis=tuple(a for a in range(3) if a != axis))) for axis in range(3)]
        margin = [int(np.ceil(10 / s)) for s in self.job["geometry"]["spacing"][::-1]]
        low = [max(0, int(w[0]) - m) for w, m in zip(where, margin)]
        high = [min(n, int(w[-1]) + m + 1) for w, m, n in zip(where, margin, self.volume.shape)]
        crop = tuple(slice(a, b) for a, b in zip(low, high))
        affine = self.affine.copy()
        affine[:3, 3] = (self.affine @ np.array([low[2], low[1], low[0], 1.0]))[:3]
        image = MetaTensor(torch.as_tensor(self.volume[crop].transpose(2, 1, 0).copy())[None], affine=torch.as_tensor(affine))
        image = Spacing(pixdim=(0.703125, 0.703125, 1.25))(Orientation(axcodes="RAS")(image))
        resampled = np.asarray(image.affine, dtype=float)
        image = ScaleIntensityRange(-1024.0, 300.0, 0.0, 1.0, clip=True)(image).as_tensor().float()

        def detect(device_name, patch):
            device = torch.device("cuda" if device_name == "gpu" else "cpu")
            backbone = resnet50(spatial_dims=3, n_input_channels=1, conv1_t_stride=[2, 2, 1], conv1_t_size=[7, 7, 7])
            network = RetinaNet(spatial_dims=3, num_classes=1, num_anchors=3, size_divisible=[16, 16, 8],
                                feature_extractor=resnet_fpn_feature_extractor(backbone, 3, False, [1, 2], None))
            network.load_state_dict(torch.load(self.models / "monai" / "lung_nodule_ct_detection.pt", map_location="cpu", weights_only=True))
            detector = RetinaNetDetector(network=network.to(device), spatial_dims=3, num_classes=1, size_divisible=[16, 16, 8], debug=False,
                anchor_generator=AnchorGeneratorWithAnchorShape(feature_map_scales=(1, 2, 4), base_anchor_shapes=((6, 8, 4), (8, 6, 5), (10, 10, 6))))
            detector.set_target_keys(box_key="box", label_key="label")
            detector.set_box_selector_parameters(score_thresh=0.02, topk_candidates_per_level=1000, nms_thresh=0.22, detections_per_img=300)
            detector.set_sliding_window_inferer(roi_size=patch, overlap=0.25, sw_batch_size=1, mode="constant", device="cpu")
            detector.eval()
            large = any(n > p for n, p in zip(image.shape[1:], patch))
            with torch.no_grad(), torch.autocast(device.type, enabled=device.type == "cuda"):
                output = detector([image.to(device)], use_inferer=large)[0]
            return output["box"].float().cpu().numpy(), output["label_scores"].float().cpu().numpy()

        (boxes, scores), mode, peak = self.attempt([
            ("gpu", "gpu", lambda d: detect(d, (256, 256, 128))),
            ("gpu, in small parts", "gpu", lambda d: detect(d, (192, 192, 80))),
            ("cpu", "cpu", lambda d: detect(d, (192, 192, 80))),
        ])
        # Resampled voxels -> RAS millimetres -> voxels of the original volume.
        to_original = np.linalg.inv(self.affine) @ resampled
        found, outside = [], 0
        from scipy.ndimage import binary_dilation
        near_lungs = binary_dilation(lungs, iterations=2)
        for box, score in zip(boxes, scores):
            corners = np.array([[x, y, z, 1] for x in box[[0, 3]] for y in box[[1, 4]] for z in box[[2, 5]]])
            voxels = (to_original @ corners.T).T[:, :3]
            lower, upper = voxels.min(axis=0), voxels.max(axis=0)
            i, j, k = np.clip(np.rint((lower + upper) / 2).astype(int), 0, np.array(self.nifti.shape) - 1)
            if not near_lungs[k, j, i]:
                outside += 1
                continue
            found.append({"low": lower.tolist(), "high": upper.tolist(), "score": float(score), "label": spec["labels"]["nodule"]})
        return {"kind": "boxes", "boxes": found, "ignored_outside_lungs": outside}, mode, peak

    # --- Chest radiograph ----------------------------------------------------------------
    def run_chest_xray(self, spec):
        import torch.nn.functional as F
        import torchxrayvision as xrv
        torch = self.torch
        image = np.load(self.directory / "image.npy").astype(np.float32)
        low, high = np.percentile(image, [0.5, 99.5])
        image = np.clip((image - low) / max(float(high - low), 1e-6), 0, 1)
        if self.job.get("invert"):
            image = 1 - image
        rows, columns = image.shape
        side = min(rows, columns)
        top, left = (rows - side) // 2, (columns - side) // 2
        square = ((image[top:top + side, left:left + side] * 2 - 1) * 1024).astype(np.float32)  # The library's expected range.

        def classify(device_name):
            device = torch.device("cuda" if device_name == "gpu" else "cpu")
            model = xrv.models.DenseNet(weights="densenet121-res224-all", cache_dir=str(self.models / "xrv") + os.sep).to(device).eval()
            tensor = F.interpolate(torch.as_tensor(square)[None, None].to(device), size=(224, 224), mode="bilinear", antialias=True, align_corners=False)
            features = model.features(tensor)
            features.retain_grad()
            pooled = F.adaptive_avg_pool2d(F.relu(features), (1, 1)).view(1, -1)
            logits = model.classifier(pooled)
            scores = xrv.models.op_norm(torch.sigmoid(logits), model.op_threshs)[0]
            found = []
            for n, name in enumerate(model.targets):
                if not name:
                    continue
                gradient = torch.autograd.grad(logits[0, n], features, retain_graph=True)[0]
                cam = F.relu((gradient.mean(dim=(2, 3), keepdim=True) * features).sum(dim=1))[0]
                cam = cam / cam.max().clamp(min=1e-8)
                found.append({"name": name, "score": float(scores[n]), "map": np.round(cam.detach().cpu().numpy(), 3).tolist()})
            return found

        found, mode, peak = self.attempt([("gpu", "gpu", classify), ("cpu", "cpu", classify)])
        return {"kind": "scores", "scores": found, "square": {"left": left, "top": top, "side": side}}, mode, peak

    # --- Orchestration -------------------------------------------------------------------
    def missing_organs(self, spec):
        """Detectors run only where their organ is actually visible, whatever the DICOM tags say."""
        voxel_ml = float(np.prod(self.job["geometry"]["spacing"])) / 1000
        for organ in spec["requires"]:
            volume = float(self.organ_mask([organ["prefix"]]).sum()) * voxel_ml
            if volume < organ["minimum_ml"]:
                return f"No {organ['label']} found in this scan."
        return None

    def run(self):
        runners = {"segmentation": self.run_segmentation, "nodule-boxes": self.run_nodule_boxes, "chest-xray": self.run_chest_xray}
        specs, outcomes = self.job["detectors"], []
        volumetric = self.job["kind"] == "volume"
        total = len(specs) + (1 if volumetric else 0)
        result = {"device": self.torch.cuda.get_device_name() if self.cuda else "CPU", "detectors": outcomes, "anatomy": None}
        if volumetric:
            emit(event="progress", done=0, total=total, label="Mapping anatomy")
            started = time.monotonic()
            self.load_volume()
            prepare_totalsegmentator(self.models)
            mode, peak = self.map_anatomy()
            result["anatomy"] = {"file": "anatomy.npz", "names": {str(k): v for k, v in self.anatomy_names.items()},
                                 "mode": mode, "peak_mb": peak, "seconds": round(time.monotonic() - started, 1)}
        for position, spec in enumerate(specs):
            emit(event="progress", done=position + (1 if volumetric else 0), total=total, label=spec["name"])
            started = time.monotonic()
            outcome = {"id": spec["id"], "status": "completed", "reason": None, "mode": None, "peak_mb": None, "output": None}
            try:
                reason = self.missing_organs(spec) if volumetric else None
                if reason:
                    outcome.update(status="skipped", reason=reason)
                else:
                    outcome["output"], outcome["mode"], outcome["peak_mb"] = runners[spec["runner"]](spec)
            except Exception as error:  # One failing model must not hide the others' findings.
                import traceback
                traceback.print_exc()
                outcome.update(status="failed", reason="Not enough memory." if is_out_of_memory(error) else f"The model could not run ({type(error).__name__}).")
            outcome["seconds"] = round(time.monotonic() - started, 1)
            outcomes.append(outcome)
        (self.directory / "result.json").write_text(json.dumps(result))
        emit(event="progress", done=total, total=total, label="Measuring findings")


if __name__ == "__main__":
    # Library output goes to stderr so that stdout carries only the progress protocol.
    sys.stdout = sys.stderr
    stop_with_parent()
    Session(Path(sys.argv[1])).run()
