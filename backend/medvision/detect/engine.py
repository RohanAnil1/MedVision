"""Runs nnU-Net models with the whole path on the GPU: crop, resample, predict, combine, resample back.

TotalSegmentator's own pipeline keeps the GPU idle most of the time: it resamples on the processor, passes
images between processes through files and maps the organs again for every model. This engine loads the scan
once, shares one organ map and spends the time saved on accuracy: overlapping tiles, and mirrored copies for
the models that were trained with mirroring.

Resampling is not approximated. Interpolation along one axis is a linear operation, so it can be written as a
matrix. The matrices are made by asking the libraries' own functions to resample the identity matrix, and
applying them on the GPU gives the same values. `scripts/check-engine.py` compares the result with
TotalSegmentator's.

Arrays are ordered z, y, x and point towards the head, front and right (RAS), as nnU-Net expects.
"""
import itertools
import json
import threading
import warnings
from pathlib import Path

import numpy as np

OUTSIDE = 20.0  # Logit that stands for "certainly background" where a model saw nothing.


class Model:
    """A network with what is needed to feed it, loaded into ordinary memory."""

    def __init__(self, folder):
        import torch
        from nnunetv2.utilities.get_network_from_plans import get_network_from_plans
        from nnunetv2.utilities.plans_handling.plans_handler import PlansManager

        folder = Path(folder)
        plans = PlansManager(json.loads((folder / "plans.json").read_text()))
        dataset = json.loads((folder / "dataset.json").read_text())
        file = folder / "fold_0" / "checkpoint_final.pth"
        # The files are the official releases, checked against pinned hashes when they were installed.
        checkpoint = torch.load(file, map_location="cpu", weights_only=False)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # Older plans files are converted on the fly.
            self.settings = settings = plans.get_configuration(checkpoint["init_args"]["configuration"])
            classes = plans.get_label_manager(dataset).num_segmentation_heads
            self.network = get_network_from_plans(settings.network_arch_class_name, settings.network_arch_init_kwargs,
                                                  settings.network_arch_init_kwargs_req_import, 1, classes, allow_init=False, deep_supervision=False)
        self.network.load_state_dict(checkpoint["network_weights"])
        self.network.eval()
        self.mirror = tuple(checkpoint.get("inference_allowed_mirroring_axes") or ())
        self.labels = {int(value): name for name, value in dataset["labels"].items() if int(value)}
        self.intensity = plans.foreground_intensity_properties_per_channel["0"]
        self.patch, self.spacing = tuple(settings.patch_size), tuple(float(s) for s in settings.spacing)
        # A tile must halve evenly at every level of the network. The small one needs about a third of the memory.
        steps = np.prod(settings.network_arch_init_kwargs["strides"], axis=0)
        self.small_patch = tuple(int(max(step, p * 0.75 // step * step)) for p, step in zip(self.patch, steps))
        if plans.transpose_forward != [0, 1, 2]:
            raise ValueError("This model uses an axis order that is not supported.")


class Shelf:
    """Reads the next models from disk while the GPU is busy with the current one."""

    def __init__(self, results):
        self.results, self.waiting = Path(results), {}

    def folder(self, number):
        return next(iter(sorted(self.results.glob(f"Dataset{number:03d}_*/*/plans.json")))).parent

    def order(self, number):
        if number not in self.waiting:
            entry = {}

            def load():
                try:
                    entry["model"] = Model(self.folder(number))
                except Exception as error:
                    entry["error"] = error
            entry["thread"] = threading.Thread(target=load, daemon=True)
            self.waiting[number] = entry
            entry["thread"].start()

    def peek(self, number):
        self.order(number)
        entry = self.waiting[number]
        entry["thread"].join()
        if "error" in entry:
            del self.waiting[number]
            raise entry["error"]
        return entry["model"]

    def take(self, number):
        model = self.peek(number)
        del self.waiting[number]
        return model


def interpolation(kind, old, new):
    """The matrix that resamples `old` values along one axis to `new`, taken from the library that defines it."""
    identity = np.eye(old)
    if kind == "nearest":  # nnU-Net between thick slices
        at = (old / new) * (np.arange(new) + 0.5) - 0.5
        return identity[np.clip(np.floor(at + 0.5).astype(int), 0, old - 1)]
    if kind == "corner":  # TotalSegmentator: the first and last voxel centres stay in place
        from scipy.ndimage import zoom
        return zoom(identity, (new / old, 1), order=1, mode="nearest")
    from skimage.transform import resize
    return resize(identity, (new, old), {"cubic": 3, "linear": 1}[kind], mode="edge", anti_aliasing=False, clip=False)


class Engine:
    def __init__(self, volume, affine, device, results):
        import nibabel as nib
        import torch
        self.torch, self.device, self.shelf = torch, torch.device(device), Shelf(results)
        self.matrices = {}
        turn = nib.io_orientation(affine)
        self.flips = tuple(axis for axis in range(3) if turn[axis, 1] < 0)
        self.axes = tuple(int(a) for a in np.argsort(turn[:, 0]))
        zooms = np.sqrt((np.asarray(affine)[:3, :3] ** 2).sum(axis=0))
        self.spacing = tuple(float(zooms[a]) for a in self.axes)[::-1]
        self.volume = self.to_canonical(torch.as_tensor(np.ascontiguousarray(volume)).to(self.device).float())
        self.cuda = self.device.type == "cuda"

    # --- Orientation -----------------------------------------------------------------------
    def to_canonical(self, array):
        array = array.permute(2, 1, 0)
        return (array.flip(self.flips) if self.flips else array).permute(self.axes).permute(2, 1, 0).contiguous()

    def to_original(self, array):
        back = tuple(int(a) for a in np.argsort(self.axes))
        array = array.permute(2, 1, 0).permute(back)
        return (array.flip(self.flips) if self.flips else array).permute(2, 1, 0).contiguous()

    def box(self, mask, margin_mm=0):
        """Bounding box of a mask with a margin, as slices. None if the mask is empty."""
        slices = []
        for axis in range(3):
            where = mask.movedim(axis, 0).flatten(1).any(1).nonzero()
            if not len(where):
                return None
            margin = int(margin_mm / self.spacing[axis])
            slices.append(slice(max(0, int(where[0]) - margin), min(mask.shape[axis], int(where[-1]) + 1 + margin)))
        return tuple(slices)

    # --- Resampling ------------------------------------------------------------------------
    def matrix(self, kind, old, new):
        key = (kind, old, new)
        if key not in self.matrices:
            self.matrices[key] = self.torch.as_tensor(interpolation(kind, old, new), dtype=self.torch.float32, device=self.device)
        return self.matrices[key]

    def resample(self, array, matrices):
        """Applies one matrix per axis (None leaves an axis alone) to the last three axes."""
        torch = self.torch
        with torch.autocast(self.device.type, enabled=False):
            array = array.float()
            for axis, matrix in zip((-3, -2, -1), matrices):
                if matrix is not None:
                    array = torch.matmul(array.movedim(axis, -1), matrix.T).movedim(-1, axis)
        return array

    def steps(self, model, shape, spacing, between):
        """Shapes and interpolation from the scan to the model: an optional grid in between, then the model's own."""
        from nnunetv2.preprocessing.resampling.default_resampling import compute_new_shape, determine_do_sep_z_and_axis
        middle, middle_spacing = shape, spacing
        if between:
            middle, middle_spacing = tuple(round(n * s / t) for n, s, t in zip(shape, spacing, between)), between
        return middle, middle_spacing, compute_new_shape, determine_do_sep_z_and_axis(None, middle_spacing, model.spacing)

    def prepare(self, model, crop, between):
        torch = self.torch
        image = self.volume[crop]
        shape = tuple(image.shape)
        middle, spacing, new_shape, (separate, thick) = self.steps(model, shape, self.spacing, between)
        if middle != shape:
            image = self.resample(image, [self.matrix("corner", o, n) if o != n else None for o, n in zip(shape, middle)]).trunc()
        filled = self.box(image != 0) or tuple(slice(0, n) for n in middle)
        image = image[filled].clone()
        inner = tuple(image.shape)
        if model.settings.normalization_schemes[0] == "CTNormalization":
            known = model.intensity
            image = (image.clamp(known["percentile_00_5"], known["percentile_99_5"]) - known["mean"]) / max(known["std"], 1e-8)
        elif model.settings.normalization_schemes[0] == "ZScoreNormalization" and not model.settings.use_mask_for_norm[0]:
            image = (image - image.mean()) / image.std(correction=0).clamp(min=1e-8)
        else:
            raise ValueError("This model uses an intensity scaling that is not supported.")
        target = tuple(int(n) for n in new_shape(inner, spacing, model.spacing))
        forward = ["nearest" if separate and axis == thick else "cubic" for axis in range(3)]
        if target != inner:
            others = [axis for axis in range(3) if axis != thick] if separate else [0, 1, 2]
            low, high = image.amin(dim=others, keepdim=True), image.amax(dim=others, keepdim=True)
            first = [None if separate and axis == thick else self.matrix("cubic", inner[axis], target[axis]) for axis in range(3)]
            image = torch.minimum(torch.maximum(self.resample(image, first), low), high)
            if separate and inner[thick] != target[thick]:
                image = self.resample(image, [self.matrix("nearest", inner[a], target[a]) if a == thick else None for a in range(3)])
        back = [kind if kind == "nearest" else "linear" for kind in forward]
        return image, {"shape": shape, "middle": middle, "filled": filled, "inner": inner, "target": target, "back": back}

    def rows(self, plan):
        """One matrix per axis that takes the model's grid straight back to the scan's."""
        torch, result = self.torch, []
        for axis in range(3):
            inner, target = plan["inner"][axis], plan["target"][axis]
            matrix = self.matrix(plan["back"][axis], target, inner) if inner != target else torch.eye(inner, device=self.device)
            filled, middle = plan["filled"][axis], plan["middle"][axis]
            if filled.stop - filled.start != middle:  # Rows of zeros where the model saw nothing.
                whole = torch.zeros((middle, target), device=self.device)
                whole[filled] = matrix
                matrix = whole
            if middle != plan["shape"][axis]:
                matrix = self.matrix("corner", middle, plan["shape"][axis]) @ matrix
            result.append(matrix)
        return result

    # --- Prediction ------------------------------------------------------------------------
    def predict_logits(self, model, image, step, mirror, low_memory):
        """Sliding window with overlapping tiles and mirrored copies, two tiles at a time if they fit.

        `low_memory` takes smaller tiles and collects the answers in ordinary memory.
        """
        from nnunetv2.inference.sliding_window_prediction import compute_gaussian, compute_steps_for_sliding_window
        torch, patch = self.torch, model.small_patch if low_memory else model.patch
        missing = [max(0, p - n) for p, n in zip(patch, image.shape)]
        before = [m // 2 for m in missing]
        padding = [v for m, b in zip(reversed(missing), reversed(before)) for v in (b, m - b)]
        padded = torch.nn.functional.pad(image, padding)
        starts = list(itertools.product(*compute_steps_for_sliding_window(padded.shape, patch, step)))
        flips = [()]
        if mirror:
            flips = [c for n in range(len(model.mirror) + 1) for c in itertools.combinations(model.mirror, n)]
        store = torch.device("cpu") if low_memory else self.device
        many = len(model.labels) > 10
        network = model.network.to(self.device)
        total = torch.zeros((len(model.labels) + 1, *padded.shape), dtype=torch.half if many else torch.float32, device=store)
        weight = torch.zeros(padded.shape, dtype=torch.float32, device=store)
        gaussian = compute_gaussian(patch, sigma_scale=1 / 8, value_scaling_factor=10, device=self.device).float()
        jobs = [(start, flip) for start in starts for flip in flips]
        size, position = 1, 0
        with torch.inference_mode(), torch.autocast(self.device.type, dtype=torch.half, enabled=self.cuda):
            while position < len(jobs):
                batch = jobs[position:position + size]
                if position == 0 and self.cuda:
                    torch.cuda.reset_peak_memory_stats()
                    base = torch.cuda.memory_allocated()
                tiles = torch.stack([padded[tuple(slice(s, s + p) for s, p in zip(start, patch))].flip(flip) for start, flip in batch])[:, None]
                for (start, flip), logits in zip(batch, network(tiles)):
                    where = tuple(slice(s, s + p) for s, p in zip(start, patch))
                    logits = logits.flip([axis + 1 for axis in flip]) if flip else logits
                    total[(slice(None), *where)] += (logits * gaussian).to(store, total.dtype)
                    if not flip:
                        weight[where] += (gaussian * len(flips)).to(store)
                if position == 0 and self.cuda:
                    size = 1 if low_memory else self.batch(torch.cuda.max_memory_allocated() - base)
                position += len(batch)
        total /= weight.to(total.dtype) if not many else weight.half()
        return total[(slice(None), *(slice(b, b + n) for b, n in zip(before, image.shape)))]

    def batch(self, one):
        """Two tiles at a time if they fit in the card's own memory; more brings nothing.

        Windows does not report a full card. It moves data to ordinary memory, which is five times slower.
        """
        self.torch.cuda.empty_cache()
        return 2 if 2.2 * one < self.torch.cuda.mem_get_info()[0] - 200e6 else 1

    def predict(self, number, crop=None, between=None, step=0.5, mirror=True, low_memory=False, wanted=None):
        """Labels for the cropped scan, and the probability of each wanted label, on the scan's own grid."""
        torch = self.torch
        model = self.shelf.take(number)
        crop = crop or tuple(slice(0, n) for n in self.volume.shape)
        image, plan = self.prepare(model, crop, between)
        logits = self.predict_logits(model, image, step, mirror, low_memory)
        del model.network  # Its memory is needed for the full-size result.
        depth, height, width = self.rows(plan)
        # Where a row of the matrices sums to less than one, the model saw nothing: lean towards background.
        shape, wanted = plan["shape"], list(wanted or ())
        labels = torch.zeros(shape, dtype=torch.uint8, device=self.device)
        chances = torch.zeros((len(wanted), *shape), dtype=torch.half, device=self.device)
        slab = max(1, int(2.5e8 // (4 * logits.shape[0] * shape[1] * shape[2])))
        with torch.inference_mode():
            for low in range(0, shape[0], slab):
                part = slice(low, min(shape[0], low + slab))
                used = depth[part].abs().sum(0).nonzero().flatten()
                if len(used):
                    near = slice(int(used[0]), int(used[-1]) + 1)
                    piece = self.resample(logits[:, near].to(self.device), (depth[part, near], height, width))
                else:
                    piece = torch.zeros((logits.shape[0], part.stop - low, *shape[1:]), device=self.device)
                seen = depth[part].sum(1)[:, None, None] * height.sum(1)[None, :, None] * width.sum(1)[None, None, :]
                piece[0] += OUTSIDE * (1 - seen).clamp(min=0)
                labels[part] = piece.argmax(0).to(torch.uint8)
                if wanted:
                    chances[:, part] = piece.softmax(0)[wanted].half()
        return labels, chances, crop, model.labels
