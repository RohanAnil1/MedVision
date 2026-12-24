"""Prepare LNDb chest CTs for scripts/detect-eval.py: DICOM files plus labels.csv.

    python scripts/convert-lndb.py SCANS allNods.csv OUTPUT [--radiologists 2] [--every 2 --start 1]

LNDb (Pedrosa et al., arXiv:1911.08434; Ferreira et al., Scientific Data, 2024) is at https://zenodo.org/records/8348419.
SCANS holds its .mhd and .raw files from data0.rar to data5.rar. The testdata archives come without answers.
Its README gives CC BY-NC-ND 4.0: no commercial use, and do not pass the scans on, converted or not.

A nodule counts if at least `--radiologists` of the readers called it one. Everything else a reader
marked is written as uncertain: finding it is neither a hit nor a false alarm.
"""
import argparse
import csv
from pathlib import Path

import numpy as np
import SimpleITK
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid


def answers(path, radiologists):
    scans = {}
    with open(path, newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            if "RadAnnotation" not in row["Where"] or not row["Nodule"]:
                continue  # Known only from the written report, without a reader's mark on the image.
            votes = [int(float(vote)) for vote in row["Nodule"].split(",")]
            scans.setdefault(int(row["LNDbID"]), []).append((*(float(row[a]) for a in "xyz"), float(row["DiamEq_Rad"] or 3), int(sum(votes) < radiologists)))
    return scans


def write(folder, number, image):
    folder.mkdir(parents=True)
    pixels = np.clip(SimpleITK.GetArrayFromImage(image), -32768, 32767).astype("<i2")
    spacing, direction = image.GetSpacing(), np.array(image.GetDirection()).reshape(3, 3)
    study, series, frame = generate_uid(), generate_uid(), generate_uid()
    for index, plane in enumerate(pixels):
        meta = FileMetaDataset()
        meta.TransferSyntaxUID, meta.MediaStorageSOPClassUID, meta.MediaStorageSOPInstanceUID = ExplicitVRLittleEndian, CTImageStorage, generate_uid()
        ds = FileDataset(None, {}, file_meta=meta, preamble=b"\0" * 128)
        ds.SOPClassUID, ds.SOPInstanceUID = CTImageStorage, meta.MediaStorageSOPInstanceUID
        ds.StudyInstanceUID, ds.SeriesInstanceUID, ds.FrameOfReferenceUID = study, series, frame
        ds.PatientName = ds.PatientID = f"LNDb-{number:04d}"
        ds.Modality, ds.SeriesDescription, ds.InstanceNumber = "CT", "Chest CT", index + 1
        ds.Rows, ds.Columns, ds.SamplesPerPixel, ds.PhotometricInterpretation = *plane.shape, 1, "MONOCHROME2"
        ds.BitsAllocated = ds.BitsStored = 16
        ds.HighBit, ds.PixelRepresentation, ds.RescaleSlope, ds.RescaleIntercept = 15, 1, 1, 0
        ds.PixelSpacing, ds.SliceThickness = [f"{spacing[1]:.8g}", f"{spacing[0]:.8g}"], f"{spacing[2]:.8g}"
        ds.ImageOrientationPatient = [f"{v:.8g}" for v in (*direction[:, 0], *direction[:, 1])]
        ds.ImagePositionPatient = [f"{v:.8g}" for v in image.TransformIndexToPhysicalPoint((0, 0, index))]
        ds.PixelData = plane.tobytes()
        ds.save_as(folder / f"{index:04d}.dcm", enforce_file_format=True)
    return series


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scans", type=Path)
    parser.add_argument("answers", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--radiologists", type=int, default=2, help="how many readers must agree that it is a nodule")
    parser.add_argument("--every", type=int, default=1, help="convert every Nth scan")
    parser.add_argument("--start", type=int, default=0, help="position of the first scan to convert, counted from 0")
    options = parser.parse_args()
    known = answers(options.answers, options.radiologists)
    options.output.mkdir(parents=True)
    with open(options.output / "labels.csv", "w", newline="", encoding="utf-8") as file:
        table = csv.writer(file)
        table.writerow(["series_uid", "label", "x", "y", "z", "diameter_mm", "uncertain"])
        for header in sorted(options.scans.glob("*.mhd"))[options.start::options.every]:
            number = int(header.stem.split("-")[1])
            series = write(options.output / header.stem, number, SimpleITK.ReadImage(str(header)))
            rows = known.get(number, [])
            for x, y, z, diameter, uncertain in rows:
                table.writerow([series, "Lung nodule", x, y, z, round(diameter, 2), uncertain])
            if not rows:
                table.writerow([series])
            print(f"{header.stem}: {sum(not r[4] for r in rows)} nodules, {sum(r[4] for r in rows)} uncertain marks", flush=True)


if __name__ == "__main__":
    main()
