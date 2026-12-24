"""Measure the detectors on scans with known answers.

    python scripts/detect-eval.py SCANS LABELS.csv [--detectors nodule-seg,nodule-box] [--device cpu]

SCANS is a folder of DICOM files. LABELS.csv has one row per known lesion:

    series_uid,label,x,y,z,diameter_mm

`label` is what the detector reports, for example "Lung nodule". x, y, z is the centre in DICOM
patient coordinates (LPS, millimetres). A scan known to have no lesion still needs one row with
only its series_uid, otherwise its false alarms are not counted. An optional column `uncertain` set
to 1 marks something experts disagree about: finding it is neither a hit nor a false alarm.

A finding counts as a hit when its centre lies inside the known lesion, or within 3 mm of the centre of
a smaller one. A second finding inside the same lesion is neither a hit nor a false alarm. Nothing leaves
the computer, and the scans are read into a temporary archive that is deleted afterwards.

Both lung nodule models were trained on LIDC-IDRI scans, which LUNA16 is made from. Results on
either set look better than they are; use scans from another source.
"""
import argparse
import csv
import json
import math
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

LEVELS = ("high", "balanced", "strict")


def read_labels(path):
    scans = defaultdict(list)
    with open(path, newline="", encoding="utf-8-sig") as file:
        for row in csv.DictReader(file):
            lesions = scans[row["series_uid"].strip()]
            if (row.get("label") or "").strip():
                lesions.append({"label": row["label"].strip(), "centre": [float(row[axis]) for axis in "xyz"], "diameter": float(row["diameter_mm"]),
                                "uncertain": (row.get("uncertain") or "0").strip() == "1"})
    return dict(scans)


def passes(finding, level):
    """The panel's own sensitivity filter: `level` in a finding is the strictest setting that still shows it."""
    return LEVELS.index(finding["level"]) >= LEVELS.index(level)


def compare(findings, lesions):
    """Lesions found, and findings that match no lesion."""
    hits, extra = set(), 0
    for finding in findings:
        inside = [(math.dist(finding["patient_centre"], lesion["centre"]), n) for n, lesion in enumerate(lesions)]
        inside = [(distance, n) for distance, n in inside if distance <= max(3.0, lesions[n]["diameter"] / 2)]
        if inside and not lesions[min(inside)[1]].get("uncertain"):
            hits.add(min(inside)[1])
        extra += not inside
    return len(hits), extra


def interval(hits, total):
    """95% Wilson interval, which stays honest for small counts and for 0% or 100%."""
    if not total:
        return None
    z, share = 1.96, hits / total
    middle, spread = share + z * z / (2 * total), z * math.sqrt(share * (1 - share) / total + z * z / (4 * total * total))
    return tuple(max(0.0, min(1.0, (middle + sign * spread) / (1 + z * z / total))) for sign in (-1, 1))


def summarise(results):
    """`results` is a list of (findings, lesions), one per scan."""
    labels = sorted({l["label"] for _, lesions in results for l in lesions} | {f["label"] for findings, _ in results for f in findings})
    rows = []
    for label in labels:
        for level in LEVELS:
            for agreement in (1, 2):
                hits = extra = total = 0
                for findings, lesions in results:
                    known = [l for l in lesions if l["label"] == label]
                    kept = [f for f in findings if f["label"] == label and len(f["sources"]) >= agreement and passes(f, level)]
                    found, more = compare(kept, known)
                    hits, extra, total = hits + found, extra + more, total + sum(not l.get("uncertain") for l in known)
                rows.append({"label": label, "sensitivity_setting": level, "detectors_agreeing": agreement, "lesions": total, "found": hits,
                             "sensitivity": hits / total if total else None, "interval_95": interval(hits, total), "false_alarms_per_scan": extra / len(results)})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scans", type=Path)
    parser.add_argument("labels", type=Path)
    parser.add_argument("--detectors", help="comma separated; all that suit each scan if left out")
    parser.add_argument("--device", choices=("auto", "cpu"), default="auto")
    parser.add_argument("--output", type=Path, help="also write the results as JSON")
    options = parser.parse_args()

    from medvision.archive import Archive, ImagingError
    from medvision.config import Config
    from medvision.detect.service import Detection
    from medvision.volume_cache import VolumeCache

    labels, results, runs = read_labels(options.labels), [], []
    with tempfile.TemporaryDirectory(prefix="medvision-eval-", ignore_cleanup_errors=True) as temporary:
        archive = Archive(Config(Path(temporary) / "data", "evaluation-" + "x" * 32))
        for file in sorted(p for p in options.scans.rglob("*") if p.is_file()):
            try:
                archive.import_file(file)
            except (ImagingError, OSError):
                pass  # Not an image, for example a licence text next to the scans.
        detection = Detection(archive, VolumeCache(archive))
        present = {i["series_uid"] for i in archive.instances()}
        for missing in sorted(set(labels) - present):
            print(f"Labelled, but not in the folder: {missing}", file=sys.stderr)
        for number, uid in enumerate(sorted(set(labels) & present), 1):
            started = time.monotonic()
            try:
                job = detection.start(uid, options.detectors.split(",") if options.detectors else None, options.device)
            except ImagingError as error:
                print(f"Scan {number}: skipped. {error}", file=sys.stderr)
                continue
            while (state := detection.jobs.get(job["id"]))["status"] in ("queued", "running"):
                time.sleep(0.2)
            if state["status"] != "completed":
                print(f"Scan {number}: {state['status']}. {state['error']}", file=sys.stderr)
                continue
            findings = detection.findings(uid)["findings"]
            results.append((findings, labels[uid]))
            ran = [{k: d[k] for k in ("id", "status", "mode", "seconds", "peak_mb", "reason")} for d in state["result"]["detectors"]]
            runs.append({"scan": number, "seconds": round(time.monotonic() - started, 1), "device": state["result"]["device"], "detectors": ran})
            known = sum(not lesion["uncertain"] for lesion in labels[uid])
            print(f"Scan {number}: {len(findings)} findings, {known} known lesions, {runs[-1]['seconds']} s", flush=True)
            for detector in ran:
                if detector["status"] != "completed":
                    print(f"  {detector['id']} {detector['status']}: {detector['reason']}")
        detection.close()
    if not results:
        raise SystemExit("No labelled scan could be evaluated.")
    rows = summarise(results)
    print(f"\n{len(results)} scans\n{'label':<22}{'setting':<10}{'agreeing':<10}{'found':<9}{'sensitivity (95% interval)':<30}false alarms per scan")
    for row in rows:
        low_high = f"{row['sensitivity']:.0%} ({row['interval_95'][0]:.0%} to {row['interval_95'][1]:.0%})" if row["lesions"] else "no known lesions"
        found, agreeing = f"{row['found']}/{row['lesions']}", "two" if row["detectors_agreeing"] == 2 else "any"
        print(f"{row['label']:<22}{row['sensitivity_setting']:<10}{agreeing:<10}{found:<9}{low_high:<30}{row['false_alarms_per_scan']:.2f}")
    if options.output:
        options.output.write_text(json.dumps({"scans": len(results), "results": rows, "runs": runs}, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
