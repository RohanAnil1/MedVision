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


CANDIDATE = 0.1  # Voxels less likely than this are never reported.
BYTES_PER_VOXEL = 215  # What the box detector needs on the GPU, measured, with some room.
# How the box detector looks at a scan: voxel size relative to its training, and the axes mirrored in each look.
# On real scans three magnifications found more than eight mirrored copies at one (docs/VALIDATION.md).
LOOKS = {1.0: [()], 0.8: [()], 1.2: [()]}


def load_engine():
    """engine.py lies next to this file. The process runs isolated, so that folder is not searched for modules."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("medvision_engine", Path(__file__).with_name("engine.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def lps_to_ras_affine(geometry):
    """Voxel (i, j, k) to RAS millimetres, from DICOM (LPS) geometry."""
    direction = np.array(geometry["direction"], dtype=float).reshape(3, 3).T
    affine = np.eye(4)
    affine[:3, :3] = direction * np.array(geometry["spacing"], dtype=float)
    affine[:3, 3] = geometry["origin"]
    return np.diag([-1.0, -1.0, 1.0, 1.0]) @ affine


def centred_anchors():
    """MONAI now places its reference boxes half a step further along than when this model was trained, which
    moves every result by 2.5 to 6 mm on each axis. This puts them back, whichever way the library does it."""
    import torch
    from monai.apps.detection.utils.anchor_utils import AnchorGeneratorWithAnchorShape

    class Anchors(AnchorGeneratorWithAnchorShape):
        def grid_anchors(self, grid_sizes, strides):
            result = []
            for anchors in super().grid_anchors(grid_sizes, strides):
                middle = (anchors[0, :3] + anchors[0, 3:]) / 2
                result.append(anchors - torch.cat([middle, middle]))
            return result
    return Anchors(feature_map_scales=(1, 2, 4), base_anchor_shapes=((6, 8, 4), (8, 6, 5), (10, 10, 6)))


def stretch(image, affine, spacing):
    """Linear resampling to a new voxel size, one axis after another: the same result as MONAI's Spacing with a
    fifth of the memory. Returns the image and its affine; the first voxel stays where it is."""
    import torch
    old = np.linalg.norm(affine[:3, :3], axis=0)
    for axis, (have, want) in enumerate(zip(old, spacing), start=1):
        last = image.shape[axis] - 1
        at = (torch.arange(int(round(last * have / want)) + 1, device=image.device, dtype=torch.float64) * (want / have)).clamp(max=last)
        low = at.floor().long()
        share = (at - low).to(image.dtype).view([-1 if n == axis else 1 for n in range(image.ndim)])
        below, above = image.index_select(axis, low), image.index_select(axis, (low + 1).clamp(max=last))
        image = below.lerp_(above, share)
        del below, above
    affine = affine.copy()
    affine[:3, :3] *= np.array(spacing) / old
    return image, affine


def tile_size(size, voxels, steps=(16, 16, 8)):
    """The largest tile that fits: a whole scan at once is twice as fast as several overlapping parts."""
    tile = list(size)
    while np.prod(tile) > voxels:
        axis = int(np.argmax([n / s for n, s in zip(tile, steps)]))
        smaller = -(-int(tile[axis] * 0.6) // steps[axis]) * steps[axis]
        if smaller >= tile[axis]:
            break
        tile[axis] = smaller
    return tuple(tile)


def fuse(views, overlap=0.22):
    """Weighted box fusion: boxes seen in several looks become one box, and its score is the average over all
    looks, so something seen in only one of them counts for less."""
    boxes = np.concatenate([b for b, _ in views]) if views else np.zeros((0, 6))
    scores = np.concatenate([s for _, s in views]) if views else np.zeros(0)
    source = np.concatenate([np.full(len(s), n) for n, (_, s) in enumerate(views)]) if views else np.zeros(0)
    groups = []
    for index in np.argsort(-scores):
        box = boxes[index]
        for group in groups:
            shared = np.prod(np.clip(np.minimum(box[3:], group["box"][3:]) - np.maximum(box[:3], group["box"][:3]), 0, None))
            union = np.prod(box[3:] - box[:3]) + np.prod(group["box"][3:] - group["box"][:3]) - shared
            if shared / max(union, 1e-6) > overlap:
                if source[index] not in group["views"]:
                    group["views"].add(source[index])
                    group["members"].append(index)
                    weights = scores[group["members"]]
                    group["box"] = (boxes[group["members"]] * weights[:, None]).sum(0) / weights.sum()
                break
        else:
            groups.append({"box": box.astype(float), "members": [index], "views": {source[index]}})
    found = sorted(((scores[g["members"]].sum() / len(views), g["box"]) for g in groups), key=lambda pair: -pair[0])
    return np.array([b for _, b in found]).reshape(-1, 6), np.array([s for s, _ in found])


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
            # Windows does not report a full card: it moves data to ordinary memory, which is several times
            # slower. Allow only what is free now, so that running out is an error with a proper answer.
            free, total = torch.cuda.mem_get_info()
            torch.cuda.set_per_process_memory_fraction(min(0.95, max(0.1, (free - 200e6) / total)))

    def load_volume(self):
        self.volume = np.load(self.directory / "volume.npy")
        self.affine = lps_to_ras_affine(self.job["geometry"])
        self.engines, self.engine_code = {}, load_engine()
        # The slowest imports are not needed until later, so do them while the GPU maps the organs.
        if any(spec["runner"] == "nodule-boxes" for spec in self.job["detectors"]):
            import threading
            threading.Thread(target=__import__, args=("monai.apps.detection.networks.retinanet_detector",), daemon=True).start()

    def engine(self, device):
        """The scan, ready on the chosen device."""
        if device not in self.engines:
            results = self.models / "totalseg" / "nnunet" / "results"
            self.engines[device] = self.engine_code.Engine(self.volume, self.affine, "cuda" if device == "gpu" else "cpu", results)
        return self.engines[device]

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
                last = error.with_traceback(None)  # The traceback would keep the failed attempt's memory in use.
                emit(event="note", message=f"Not enough memory for {mode}; trying a lighter setting.")
        raise last or RuntimeError("No device is available.")

    # --- Volume detectors ----------------------------------------------------------------
    def map_anatomy(self):
        magnetic = self.job["modality"] == "MR"
        choices = [("gpu", "gpu", lambda d: self.organs(d, 852 if magnetic else 297, 3.0)),
                   ("gpu, in parts", "gpu", lambda d: self.organs(d, 852 if magnetic else 297, 3.0, low_memory=True))]
        if magnetic:
            choices.append(("cpu", "cpu", lambda d: self.organs(d, 852, 3.0)))
        else:
            choices.append(("cpu, reduced resolution", "cpu", lambda d: self.organs(d, 298, 6.0)))
        (self.anatomy, self.anatomy_names), mode, peak = self.attempt(choices)
        np.savez(self.directory / "anatomy.npz", mask=self.anatomy)
        return mode, peak

    def organs(self, device, dataset, spacing, low_memory=False):
        engine = self.engine(device)
        labels, _, _, names = engine.predict(dataset, between=(spacing,) * 3, low_memory=low_memory)
        return engine.to_original(labels).cpu().numpy(), names

    def organ_mask(self, prefixes):
        wanted = [k for k, name in self.anatomy_names.items() if name.startswith(tuple(prefixes))]
        return np.isin(self.anatomy, wanted)

    def outline(self, spec, device, **options):
        """Candidate regions, and how sure the model is of every voxel in them (0 to 255)."""
        engine, network, torch = self.engine(device), spec["network"], self.torch
        organs = engine.to_canonical(torch.as_tensor(self.organ_mask(network["organs"])).to(engine.device))
        crop = engine.box(organs, network["margin_mm"])
        names = spec["labels"]
        numbers = {k: name for k, name in engine.shelf.peek(network["dataset"]).labels.items() if name in names}
        if len(numbers) != len(names):
            raise RuntimeError("The model does not have the expected labels.")
        between = tuple(network["between"]) if network["between"] else None
        _, chances, crop, _ = engine.predict(network["dataset"], crop, between, wanted=list(numbers), **options)
        best, which = chances.max(dim=0)
        mask = torch.zeros(engine.volume.shape, dtype=torch.uint8, device=engine.device)
        sure = torch.zeros_like(mask)
        likely = best >= CANDIDATE
        mask[crop] = torch.where(likely, torch.tensor(list(numbers), dtype=torch.uint8, device=engine.device)[which], 0).to(torch.uint8)
        sure[crop] = torch.where(likely, (best.float() * 255).round(), 0).to(torch.uint8)
        mask, sure = engine.to_original(mask), engine.to_original(sure)
        where = [mask.movedim(axis, 0).flatten(1).any(1).nonzero() for axis in range(3)]
        low = [int(w[0]) if len(w) else 0 for w in where]
        part = tuple(slice(a, int(w[-1]) + 1 if len(w) else 1) for a, w in zip(low, where))
        return mask[part].cpu().numpy(), sure[part].cpu().numpy(), low, {k: names[name] for k, name in numbers.items()}

    def run_segmentation(self, spec):
        (mask, sure, low, names), mode, peak = self.attempt([
            ("gpu", "gpu", lambda d: self.outline(spec, d)),
            ("gpu, in parts", "gpu", lambda d: self.outline(spec, d, low_memory=True)),
            # Mirrored copies would take a processor many minutes.
            ("cpu", "cpu", lambda d: self.outline(spec, d, mirror=False)),
        ])
        filename = f"{spec['id']}.npz"
        np.savez(self.directory / filename, mask=mask, sure=sure, low=low)
        return {"kind": "mask", "file": filename, "names": {str(k): v for k, v in names.items()}}, mode, peak

    def run_nodule_boxes(self, spec):
        """MONAI model-zoo RetinaNet (LUNA16), configured as in the bundle's inference.json."""
        lungs = self.organ_mask(["lung_"])
        (boxes, scores, grid), mode, peak = self.attempt([
            ("gpu", "gpu", lambda d: self.boxes(d, lungs)),
            ("gpu, in small parts", "gpu", lambda d: self.boxes(d, lungs, 4e6)),
            ("cpu", "cpu", lambda d: self.boxes(d, lungs, 4e6, {1.0: [()]})),
        ])
        # Voxels of the detector's grid -> RAS millimetres -> voxels of the original volume.
        to_original = np.linalg.inv(self.affine) @ grid
        found, outside = [], 0
        for box, score in zip(boxes, scores):
            corners = np.array([[x, y, z, 1] for x in box[[0, 3]] for y in box[[1, 4]] for z in box[[2, 5]]])
            voxels = (to_original @ corners.T).T[:, :3]
            lower, upper = voxels.min(axis=0), voxels.max(axis=0)
            # The organ map leaves out the inside of a large nodule, so look at the whole box and its rim.
            around = tuple(slice(max(0, int(a) - 2), max(0, int(np.ceil(b)) + 3)) for a, b in zip(lower[::-1], upper[::-1]))
            if not lungs[around].any():
                outside += 1
                continue
            found.append({"low": lower.tolist(), "high": upper.tolist(), "score": float(score), "label": spec["labels"]["nodule"]})
        return {"kind": "boxes", "boxes": found, "ignored_outside_lungs": outside}, mode, peak

    def boxes(self, device_name, lungs, capacity=None, looks=LOOKS):
        """Boxes and scores on one grid, and that grid. `capacity`: the largest tile in voxels, by default what fits."""
        from monai.apps.detection.networks.retinanet_detector import RetinaNetDetector
        from monai.apps.detection.networks.retinanet_network import RetinaNet, resnet_fpn_feature_extractor
        from monai.data import MetaTensor
        from monai.networks.nets.resnet import resnet50
        from monai.transforms import Orientation
        torch = self.torch
        device = torch.device("cuda" if device_name == "gpu" else "cpu")
        where = [np.flatnonzero(lungs.any(axis=tuple(a for a in range(3) if a != axis))) for axis in range(3)]
        margin = [int(np.ceil(10 / s)) for s in self.job["geometry"]["spacing"][::-1]]
        low = [max(0, int(w[0]) - m) for w, m in zip(where, margin)]
        crop = tuple(slice(a, int(w[-1]) + m + 1) for a, w, m in zip(low, where, margin))
        affine = self.affine.copy()
        affine[:3, 3] = (self.affine @ np.array([low[2], low[1], low[0], 1.0]))[:3]
        pixels = torch.as_tensor(self.volume[crop].transpose(2, 1, 0).copy(), device=device).float()[None]
        scan = Orientation(axcodes="RAS")(MetaTensor(pixels, affine=torch.as_tensor(affine)))
        scan, upright = scan.as_tensor(), np.asarray(scan.affine.cpu(), dtype=float)

        backbone = resnet50(spatial_dims=3, n_input_channels=1, conv1_t_stride=[2, 2, 1], conv1_t_size=[7, 7, 7])
        network = RetinaNet(spatial_dims=3, num_classes=1, num_anchors=3, size_divisible=[16, 16, 8],
                            feature_extractor=resnet_fpn_feature_extractor(backbone, 3, False, [1, 2], None))
        network.load_state_dict(torch.load(self.models / "monai" / "lung_nodule_ct_detection.pt", map_location="cpu", weights_only=True))
        detector = RetinaNetDetector(network=network.to(device), spatial_dims=3, num_classes=1, size_divisible=[16, 16, 8], debug=False,
                                     anchor_generator=centred_anchors())
        detector.set_target_keys(box_key="box", label_key="label")
        detector.set_box_selector_parameters(score_thresh=0.02, topk_candidates_per_level=1000, nms_thresh=0.22, detections_per_img=300)
        detector.eval()
        grid, views = None, []
        for scale, mirrored in looks.items():
            image, affine = stretch(scan, upright, [step * scale for step in (0.703125, 0.703125, 1.25)])
            grid = affine if grid is None else grid
            to_grid = np.linalg.inv(grid) @ affine  # Both follow the same axes, so this only scales and shifts.
            image = image.add_(1024).div_(1324).clamp_(0, 1)  # -1024 to 300 HU
            # Fill up with air to whole steps of the network. Left to the library, padding moves boxes by several voxels.
            size = [max(64, -(-n // step) * step) for n, step in zip(image.shape[1:], (16, 16, 8))]
            image = torch.nn.functional.pad(image, [v for n, m in zip(reversed(image.shape[1:]), reversed(size)) for v in (0, m - n)])
            if capacity is None:  # Measured for every look: other programs come and go. The joined answers need room as well.
                torch.cuda.empty_cache()
                patch = tile_size(size, (torch.cuda.mem_get_info()[0] - 300e6 - 12 * np.prod(size)) / BYTES_PER_VOXEL)
            else:
                patch = tile_size(size, capacity)
            detector.set_sliding_window_inferer(roi_size=patch, overlap=0.25, sw_batch_size=1, mode="constant", device=device)
            large = any(n > p for n, p in zip(size, patch))
            for flip in mirrored:
                view = image.flip([axis + 1 for axis in flip]) if flip else image
                with torch.no_grad(), torch.autocast(device.type, enabled=device.type == "cuda"):
                    output = detector([view], use_inferer=large)[0]
                box = output["box"].float().cpu().numpy()
                for axis in flip:  # Voxel n of the mirrored copy is voxel size - 1 - n of the scan.
                    box[:, [axis, axis + 3]] = size[axis] - 1 - box[:, [axis + 3, axis]]
                box = box * np.tile(np.diag(to_grid)[:3], 2) + np.tile(to_grid[:3, 3], 2)
                views.append((box, output["label_scores"].float().cpu().numpy()))
        return (*fuse(views), grid)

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
            mode, peak = self.map_anatomy()
            result["anatomy"] = {"file": "anatomy.npz", "names": {str(k): v for k, v in self.anatomy_names.items()},
                                 "mode": mode, "peak_mb": peak, "seconds": round(time.monotonic() - started, 1)}
        for position, spec in enumerate(specs):
            emit(event="progress", done=position + (1 if volumetric else 0), total=total, label=spec["name"])
            following = next((s for s in specs[position + 1:] if s.get("network")), None)
            started = time.monotonic()
            outcome = {"id": spec["id"], "status": "completed", "reason": None, "mode": None, "peak_mb": None, "output": None}
            try:
                reason = self.missing_organs(spec) if volumetric else None
                if reason:
                    outcome.update(status="skipped", reason=reason)
                else:
                    if following and self.cuda and not self.missing_organs(following):
                        self.engine("gpu").shelf.order(following["network"]["dataset"])  # Read it from disk meanwhile.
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
