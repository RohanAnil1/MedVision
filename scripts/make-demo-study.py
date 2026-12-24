"""Create a synthetic chest CT with known nodules, as DICOM files.

  python scripts/make-demo-study.py <output folder>

The study is entirely computed: no patient data. It is meant for trying the application and for
checking that detectors run. It says nothing about how well a detector performs on real scans.
"""
import json
import sys
from pathlib import Path

import numpy as np
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid
from scipy.ndimage import gaussian_filter

SIZE, SLICES = 320, 130
SPACING = (1.15, 1.15, 2.5)  # x, y, z in millimetres
# Position in mm from the centre (x to patient left, y to back, z to head) and diameter.
NODULES = [((-78, 5, 40), 14), ((72, 25, -20), 10), ((-60, 40, -30), 8), ((85, -20, 45), 20)]


def build():
    rng = np.random.default_rng(7)
    axes = [(np.arange(n) - (n - 1) / 2) * s for n, s in zip((SIZE, SIZE, SLICES), SPACING)]
    x, y, z = axes[0][None, None, :], axes[1][None, :, None], axes[2][:, None, None]
    shape = (SLICES, SIZE, SIZE)

    def ellipsoid(cx, cy, cz, rx, ry, rz, power=2):
        return (np.abs((x - cx) / rx) ** power + np.abs((y - cy) / ry) ** power + np.abs((z - cz) / rz) ** power) <= 1

    body = np.broadcast_to((np.abs(x / 172) ** 2.4 + np.abs(y / 118) ** 2.4) <= 1, shape)
    muscle = np.broadcast_to((np.abs(x / 156) ** 2.4 + np.abs(y / 102) ** 2.4) <= 1, shape)
    volume = np.full(shape, -1000, np.float32)
    volume[body] = -100
    volume[muscle] = 45
    # Lungs taper to the apex and rest on domed diaphragms.
    lungs = np.zeros(shape, bool)
    for side in (-1, 1):
        lobe = ellipsoid(side * 74, 4, -15, 58, 82, 165, 2.3) & (z > -95 + 55 * (1 - ((x - side * 74) / 62) ** 2 - ((y - 4) / 90) ** 2))
        lungs |= lobe
    heart = ellipsoid(18, -28, -45, 56, 48, 62)
    lungs &= ~heart
    texture = gaussian_filter(rng.standard_normal(shape).astype(np.float32), 2.2)
    volume[lungs] = -855 + 90 * texture[lungs] / texture.std() * 0.35
    # Branching vessels: random walks outward from each hilum.
    vessels = np.zeros(shape, np.float32)
    for side in (-1, 1):
        for _ in range(130):
            point, direction = np.array([side * 28.0, 8.0, 0.0]), rng.standard_normal(3) + [side * 1.2, 0, 0]
            radius = rng.uniform(1.4, 3.4)
            for step in range(70):
                direction = direction / np.linalg.norm(direction) + rng.standard_normal(3) * 0.18
                point = point + direction / np.linalg.norm(direction) * 1.6
                k, j, i = [int(round(p / s + (n - 1) / 2)) for p, s, n in zip(point[::-1], SPACING[::-1], shape)]
                r = max(0.6, radius * (1 - step / 80))
                if not (3 < k < SLICES - 3 and 5 < j < SIZE - 5 and 5 < i < SIZE - 5):
                    break
                vessels[k - 1:k + 2, j - 3:j + 4, i - 3:i + 4] = np.maximum(vessels[k - 1:k + 2, j - 3:j + 4, i - 3:i + 4], np.exp(
                    -((axes[2][k - 1:k + 2, None, None] - point[2]) ** 2 / 2 + (axes[1][None, j - 3:j + 4, None] - point[1]) ** 2 + (axes[0][None, None, i - 3:i + 4] - point[0]) ** 2) / (r ** 2)))
    volume = np.where(lungs, volume + vessels * 860, volume)
    volume[heart] = 48
    volume[np.broadcast_to((x / 9) ** 2 + ((y - 2) / 8) ** 2 <= 1, shape) & (z > 25)] = -990  # trachea
    volume[np.broadcast_to(((x - 18) / 12) ** 2 + ((y - 48) / 12) ** 2 <= 1, shape)] = 50  # descending aorta
    # Spine with discs, ribs and sternum.
    vertebra = np.broadcast_to((x / 19) ** 2 + ((y - 72) / 16) ** 2 <= 1, shape)
    disc = np.broadcast_to(np.mod(z + 200, 27) < 5, shape)
    volume[vertebra & ~disc] = 230
    volume[vertebra & disc] = 85
    volume[np.broadcast_to((np.abs(x) < 5) & (y > 86) & (y < 100), shape) & ~disc] = 330
    ring = np.abs(np.sqrt((x / 140) ** 2 + (y / 94) ** 2) - 1)
    for level in range(-190, 190, 27):
        centre = level + 0.32 * (y - 60) + 6
        volume[(ring < 0.036) & (np.abs(z - centre) < 5.5) & (y > -78)] = 420
    volume[np.broadcast_to((np.abs(x) < 15) & (y > -96) & (y < -85), shape) & (z > -60)] = 260
    below = muscle & ~lungs & (z < -40)
    volume[below & ellipsoid(-70, 0, -120, 80, 85, 92)] = 62  # liver under the right diaphragm
    truth = []
    for (cx, cy, cz), diameter in NODULES:
        distance = np.sqrt((x - cx) ** 2 + (y - cy) ** 2 + (z - cz) ** 2)
        blend = 1 / (1 + np.exp((distance - diameter / 2) / 0.6))
        inside = distance < diameter / 2
        truth.append({"centre_mm": [cx, cy, cz], "diameter_mm": diameter, "inside_lung": bool(lungs[inside].mean() > 0.95)})
        volume = volume * (1 - blend) + 40 * blend
    volume = gaussian_filter(volume, (0.35, 0.6, 0.6)) + rng.normal(0, 14, shape)
    return np.clip(volume, -1024, 3000).astype(np.int16), axes, truth


def write(folder, volume, axes, description="Synthetic chest CT"):
    study, series, reference = generate_uid(), generate_uid(), generate_uid()
    for index, image in enumerate(volume):
        meta = FileMetaDataset()
        meta.TransferSyntaxUID, meta.MediaStorageSOPClassUID, meta.MediaStorageSOPInstanceUID = ExplicitVRLittleEndian, CTImageStorage, generate_uid()
        ds = FileDataset(None, {}, file_meta=meta, preamble=b"\0" * 128)
        ds.SOPClassUID, ds.SOPInstanceUID = CTImageStorage, meta.MediaStorageSOPInstanceUID
        ds.StudyInstanceUID, ds.SeriesInstanceUID, ds.FrameOfReferenceUID = study, series, reference
        ds.PatientName, ds.PatientID, ds.StudyDate, ds.Modality = "Demo^Synthetic", "DEMO-CHEST", "20261224", "CT"
        ds.StudyDescription, ds.SeriesDescription, ds.BodyPartExamined = "Synthetic demonstration study", description, "CHEST"
        ds.Rows, ds.Columns, ds.SamplesPerPixel, ds.PhotometricInterpretation = *image.shape, 1, "MONOCHROME2"
        ds.BitsAllocated = ds.BitsStored = 16
        ds.HighBit, ds.PixelRepresentation, ds.RescaleSlope, ds.RescaleIntercept = 15, 1, 1, 0
        ds.PixelSpacing, ds.SliceThickness = [SPACING[1], SPACING[0]], SPACING[2]
        ds.ImageOrientationPatient, ds.ImagePositionPatient = [1, 0, 0, 0, 1, 0], [float(axes[0][0]), float(axes[1][0]), float(axes[2][index])]
        ds.InstanceNumber, ds.WindowCenter, ds.WindowWidth = SLICES - index, -600, 1500
        ds.PixelData = image.tobytes()
        ds.save_as(folder / f"CT{index:04d}.dcm", enforce_file_format=True)
    return str(series)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    target = Path(sys.argv[1])
    target.mkdir(parents=True, exist_ok=True)
    pixels, grid, nodules = build()
    write(target, pixels, grid)
    (target / "truth.json").write_text(json.dumps(nodules, indent=2))
    print(f"{SLICES} images and truth.json written to {target}")
