"""Check the GPU engine against the libraries it replaces. Needs the detection pack; takes about a minute.

    .detection/venv/Scripts/python.exe scripts/check-engine.py

Run it after changing engine.py, worker.py or the versions in requirements-detect.txt. It fails if
  - resampling differs from SciPy, scikit-image or MONAI,
  - a model receives or returns something else than it would from nnU-Net itself,
  - a scan taken at another angle comes back turned or mirrored,
  - the box detector places a sphere more than 1.5 mm from its true position.
It uses made-up images. It shows that the programs agree, not how good the models are.
"""
import argparse
import importlib.util
import json
import sys
import time
import warnings
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
warnings.simplefilter("ignore")


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "backend" / "medvision" / "detect" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def phantom(spheres, spacing=(2.0, 0.9, 0.9), shape=(130, 300, 340)):
    """Air, a body, two lungs, and solid spheres in the lungs given as (centre in mm z, y, x; diameter in mm)."""
    z, y, x = np.ogrid[tuple(slice(0, n) for n in shape)]
    middle_y, middle_x = shape[1] / 2 * spacing[1], shape[2] / 2 * spacing[2]
    def ellipse(cy, cx, ry, rx):
        return ((y * spacing[1] - cy) / ry) ** 2 + ((x * spacing[2] - cx) / rx) ** 2 <= 1
    volume = np.full(shape, -1000, np.float32)
    volume[np.broadcast_to(ellipse(middle_y, middle_x, 115, 145), shape)] = 40
    lungs = np.broadcast_to(ellipse(middle_y, middle_x - 65, 85, 50) | ellipse(middle_y, middle_x + 65, 85, 50), shape).copy()
    volume[lungs] = -860
    for (cz, cy, cx), diameter in spheres:
        volume[(z * spacing[0] - cz) ** 2 + (y * spacing[1] - cy) ** 2 + (x * spacing[2] - cx) ** 2 <= (diameter / 2) ** 2] = 40
    return volume + np.random.default_rng(1).normal(0, 12, shape).astype(np.float32).round(), lungs


def affine_for(spacing):
    """The usual orientation of DICOM slices: columns to the left, rows to the back, slices to the head."""
    return np.diag([-spacing[2], -spacing[1], spacing[0], 1.0])


def check(name, passed, detail):
    print(f"{'ok  ' if passed else 'FAIL'} {name}: {detail}", flush=True)
    return passed


def check_resampling(engine_code, worker, torch):
    from scipy.ndimage import zoom
    from skimage.transform import resize
    small = np.random.default_rng(2).normal(size=(17, 23, 31)).astype(np.float32)
    engine = engine_code.Engine(small, np.eye(4), "cuda", ".")
    results, new = [], (26, 19, 44)
    for kind, expected in (("cubic", resize(small, new, 3, mode="edge", anti_aliasing=False, clip=False)),
                           ("linear", resize(small, new, 1, mode="edge", anti_aliasing=False, clip=False)),
                           ("corner", zoom(small, [n / o for n, o in zip(new, small.shape)], order=1, mode="nearest"))):
        mine = engine.resample(torch.as_tensor(small).cuda(), [engine.matrix(kind, o, n) for o, n in zip(small.shape, new)]).cpu().numpy()
        worst = float(np.abs(mine - expected).max())
        results.append(check(f"resampling, {kind}", worst < 1e-4, f"largest difference {worst:.1e}"))
    from monai.data import MetaTensor
    from monai.transforms import Spacing
    affine, steps = np.diag([0.6, 0.6, 2.0, 1.0]), [0.5, 0.75, 1.3]
    image = torch.as_tensor(small)[None].cuda()
    theirs = Spacing(pixdim=steps)(MetaTensor(image, affine=torch.as_tensor(affine)))
    mine, placed = worker.stretch(image, affine, steps)
    same = mine.shape == theirs.shape and np.allclose(placed, theirs.affine.cpu())
    worst = float((mine - theirs.as_tensor()).abs().max()) if same else np.inf
    results.append(check("resampling for the box detector", worst < 1e-4, f"largest difference {worst:.1e}"))
    return all(results)


def check_orientation(engine_code, torch):
    volume, results = np.random.default_rng(3).normal(size=(9, 11, 13)).astype(np.float32), []
    for name, axes in (("axial", [[-1, 0, 0], [0, -1, 0], [0, 0, 1]]), ("sagittal", [[0, 0, 1], [-1, 0, 0], [0, -1, 0]]), ("coronal", [[-1, 0, 0], [0, 0, 1], [0, -1, 0]])):
        affine = np.eye(4)
        affine[:3, :3] = np.array(axes, float) * [0.8, 1.1, 3.0]
        engine = engine_code.Engine(volume, affine, "cuda", ".")
        import nibabel as nib
        expected = np.asarray(nib.as_closest_canonical(nib.Nifti1Image(volume.transpose(2, 1, 0), affine)).dataobj).transpose(2, 1, 0)
        same = np.array_equal(engine.volume.cpu().numpy(), expected) and np.array_equal(engine.to_original(engine.volume).cpu().numpy(), volume)
        results.append(check(f"orientation, {name}", same, "turned upright and back"))
    return all(results)


def check_model(engine, number, torch, tolerance):
    from nnunetv2.inference.predict_from_raw_data import nnUNetPredictor
    from nnunetv2.utilities.plans_handling.plans_handler import PlansManager
    folder = engine.shelf.folder(number)
    plans, dataset = PlansManager(json.loads((folder / "plans.json").read_text())), json.loads((folder / "dataset.json").read_text())
    model = engine.shelf.take(number)
    crop = tuple(slice(n // 5, n - n // 5) for n in engine.volume.shape)
    image, _ = engine.prepare(model, crop, None)
    expected, _, _ = model.settings.preprocessor_class(verbose=False).run_case_npy(
        engine.volume[crop].cpu().numpy()[None], None, {"spacing": list(engine.spacing)}, plans, model.settings, dataset)
    given = float(np.abs(image.cpu().numpy() - expected[0]).max()) if image.shape == expected[0].shape else np.inf
    predictor = nnUNetPredictor(tile_step_size=0.5, use_mirroring=bool(model.mirror), device=torch.device("cuda"), allow_tqdm=False)
    predictor.manual_initialization(model.network, plans, model.settings, [model.network.state_dict()], dataset, "", model.mirror or None)
    theirs = predictor.predict_logits_from_preprocessed_data(torch.from_numpy(expected)).float().argmax(0)
    mine = engine.predict_logits(model, image, 0.5, True, False).argmax(0).cpu()
    same = float((mine == theirs).float().mean())
    del model, predictor
    torch.cuda.empty_cache()
    return check(f"model {number}", given < tolerance and same > 0.999, f"input differs by at most {given:.1e}, {same:.3%} of the answers equal")


def check_low_memory(engine, torch):
    """With tiles of the usual size, the setting for little memory must give the usual answer.

    It normally takes smaller tiles. On a patient's chest CT 96% of the organ voxels then stayed the same.
    """
    normal = engine.predict(297, between=(3.0, 3.0, 3.0))[0]
    model = engine.shelf.peek(297)
    model.small_patch = model.patch
    same = float((normal == engine.predict(297, between=(3.0, 3.0, 3.0), low_memory=True)[0]).float().mean())
    return check("low-memory setting", same > 0.999, f"{same:.3%} of the answers equal")


def check_boxes(worker, models, torch):
    spacing = (2.0, 0.9, 0.9)
    spheres = [((60, 120, 90), 6), ((150, 150, 85), 9), ((100, 160, 215), 14), ((190, 110, 220), 24)]
    volume, lungs = phantom(spheres, spacing)
    session = worker.Session.__new__(worker.Session)
    session.torch, session.cuda, session.models, session.volume, session.affine = torch, True, models, volume, affine_for(spacing)
    session.job, results = {"geometry": {"spacing": list(spacing[::-1])}}, []
    session.organ_mask = lambda prefixes: lungs
    found = session.run_nodule_boxes({"labels": {"nodule": "Lung nodule"}})[0]["boxes"]
    for centre, diameter in spheres:
        distances = [np.linalg.norm((np.array(b["low"]) + b["high"]) / 2 * spacing[::-1] - np.array(centre[::-1])) for b in found if b["score"] > 0.3]
        nearest = min(distances, default=np.inf)
        results.append(check(f"box detector, {diameter} mm sphere", nearest < 1.5, f"{nearest:.2f} mm from its true centre"))
    return all(results)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--home", type=Path, default=ROOT / ".detection")
    options = parser.parse_args()
    import torch
    if not torch.cuda.is_available():
        raise SystemExit("This check needs an NVIDIA GPU.")
    started, models = time.monotonic(), options.home / "models"
    engine_code, worker = load("engine"), load("worker")
    passed = [check_resampling(engine_code, worker, torch), check_orientation(engine_code, torch), check_boxes(worker, models, torch)]
    volume, _ = phantom([((100, 160, 215), 14)])
    engine = engine_code.Engine(volume, affine_for((2.0, 0.9, 0.9)), "cuda", models / "totalseg" / "nnunet" / "results")
    # A thick-slice model, the organ map, one trained with mirroring, and one that scales by mean and spread.
    passed += [check_model(engine, number, torch, 2e-2) for number in (150, 297, 315, 852)]
    passed.append(check_low_memory(engine, torch))
    print(f"{'Everything agrees' if all(passed) else 'Something differs'}, {time.monotonic() - started:.0f} s")
    sys.exit(not all(passed))


if __name__ == "__main__":
    main()
