"""Decides what may leave the computer.

Images are drawn again from pixel values, so no DICOM tags travel with them. Text is limited to
technical facts from an allowlist, and anything a person types is searched for identifiers first.
Text drawn into the pixels themselves cannot be found reliably, which is why every series needs a
person to look at the outgoing pictures, and mask them if necessary, before the first one is sent.
"""
import io
import json
import re
import unicodedata
from pathlib import Path

import numpy as np
import pydicom
from PIL import Image

from ..imaging import pixels, window

REMOVED = "[removed]"
PEOPLE = ("PatientName", "OtherPatientNames", "PatientBirthName", "PatientMotherBirthName", "ResponsiblePerson", "ReferringPhysicianName",
          "PerformingPhysicianName", "RequestingPhysician", "NameOfPhysiciansReadingStudy", "PhysiciansOfRecord", "OperatorsName")
CODES = ("PatientID", "OtherPatientIDs", "AccessionNumber", "StudyID", "IssuerOfPatientID", "DeviceSerialNumber", "StationName",
         "PatientTelephoneNumbers", "PatientAddress", "InstitutionName", "InstitutionAddress", "InstitutionalDepartmentName")
DATES = ("PatientBirthDate", "StudyDate", "SeriesDate", "AcquisitionDate", "ContentDate")
MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
DAY = r"\d{1,2}(?:st|nd|rd|th)?"
PATTERNS = [re.compile(p) for p in (
    r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+",  # e-mail
    r"(?<![\d.])\d+(?:\.\d+){3,}(?![\d.])",  # UID or IP address
    r"(?<!\d)\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?!\d)", r"(?<![\d.])\d{1,2}[-/.]\d{1,2}[-/.](?:\d{4}|\d{2})(?![\d.])",
    rf"(?<!\w){DAY}(?:\s+of)?\s+{MONTH},?\s+\d{{2,4}}(?!\w)", rf"(?<!\w){MONTH}\s+{DAY},?\s+\d{{4}}(?!\w)",
    rf"(?<!\w){DAY}(?:\s+of)?\s+(?!may){MONTH}(?!\w)", rf"(?<!\w)(?!may){MONTH}\s+{DAY}(?!\w)",
    r"(?<![\d.])\+?\(?\d{1,4}\)?[\s-]+\(?\d{2,4}\)?[\s-]+\d{3,4}(?:[\s-]+\d{2,4})?(?![\d.])",  # telephone
    r"(?<![\d.])\d{6,}(?![\d.])",  # record numbers, compact dates
)]
# A series description is free text, so only words from this list are ever passed on.
VOCABULARY = set("""abdomen abd ankle aorta arterial axial ax body bone brain breast cardiac cervical chest contrast coronal cor delayed dwi adc ct elbow
femur flair foot hand head heart helical hip kidney knee legs liver lumbar lung lungs mediastinum mr mri nativ native neck non orbits pancreas pelvis
phase plain portal prostate pulmonary recon routine sagittal sag scout sharp shoulder sinus skull soft spine spiral standard stir swi t1 t2 t1w t2w thin
thick thoracic thorax tissue tof trachea uterus venous with without wrist xray""".split())
OFTEN_ANNOTATED = {"US", "SC", "XC", "OT", "ES", "GM", "SM", "XA", "RF", "IVUS", "OP", "DOC"}
PROJECTION = {"CR", "DX", "MG", "RG", "PX", "IO"}


def fold(text):
    """Lower-case, accent-free copy of the text, plus the original position of every character."""
    characters, positions = [], []
    for index, character in enumerate(text):
        for part in unicodedata.normalize("NFKD", character).casefold():
            if not unicodedata.combining(part):
                characters.append(part)
                positions.append(index)
    return "".join(characters), positions


def name_parts(value):
    """Words of a DICOM person name, leaving out titles and suffixes such as Dr or Jr."""
    for group in str(value or "").split("="):
        for component in group.split("^")[:3]:
            yield from (word for word in re.split(r"[\s,.\-_]+", component) if len(word) >= 2)


class Privacy:
    def __init__(self, archive):
        self.archive = archive
        self.known, self.stamp, self.headers = None, None, {}

    # --- Text ------------------------------------------------------------------------------
    def archive_identifiers(self):
        with self.archive.connect() as db:
            stamp = tuple(db.execute("SELECT count(*), max(rowid) FROM instances").fetchone())
        if stamp != self.stamp:
            people, codes = set(), set()
            for item in self.archive.instances():
                people.update(name_parts(item["patient_name"]))
                codes.update((item["patient_id"], item["study_date"]))
            self.known, self.stamp, self.headers = (people, codes), stamp, {}
        return self.known

    def series_identifiers(self, series_uid):
        if series_uid and series_uid not in self.headers:
            people, codes = set(), set()
            instances = self.archive.instances(series_uid)
            if instances:
                ds = pydicom.dcmread(self.archive.instance(instances[0]["id"])["path"], stop_before_pixels=True)
                for keyword in PEOPLE:
                    value = ds.get(keyword)
                    for entry in value if isinstance(value, (list, pydicom.multival.MultiValue)) else [value]:
                        people.update(name_parts(entry))
                for keyword in (*CODES, *DATES):
                    value = ds.get(keyword)
                    codes.update(str(v) for v in (value if isinstance(value, (list, pydicom.multival.MultiValue)) else [value]) if v)
            self.headers[series_uid] = (people, codes)
        return self.headers.get(series_uid, (set(), set()))

    def scrub(self, text, series_uid=None):
        if not text:
            return text
        folded, positions = fold(text)
        spans = []
        for people, codes in (self.archive_identifiers(), self.series_identifiers(series_uid)):
            for name in people:
                for match in re.finditer(rf"(?<!\w){re.escape(fold(name)[0])}(?!\w)", folded):
                    start, end = positions[match.start()], positions[match.end() - 1] + 1
                    # Two-letter names such as Li collide with ordinary words, so those must be capitalised.
                    if len(name) > 2 or text[start:end][0].isupper():
                        spans.append((start, end))
            for code in codes:
                code = str(code or "").strip()
                if len(code) < 3 or (code.isdigit() and len(code) < 5):
                    continue  # Too short to identify anyone, and would blank out ordinary numbers.
                spans.extend((positions[m.start()], positions[m.end() - 1] + 1) for m in re.finditer(rf"(?<!\w){re.escape(fold(code)[0])}(?!\w)", folded))
        for pattern in PATTERNS:
            spans.extend((positions[m.start()], positions[m.end() - 1] + 1) for m in pattern.finditer(folded))
        result, last = [], 0
        for start, end in sorted(spans):
            if start >= last:
                result.extend((text[last:start], REMOVED))
            last = max(last, end)
        return "".join(result) + text[last:]

    def clean(self, messages, series_uid=None):
        """Every message passes through here on its way out, whoever wrote it."""
        def content(value):
            if isinstance(value, str):
                return self.scrub(value, series_uid)
            if isinstance(value, list):
                return [{**part, "text": self.scrub(part["text"], series_uid)} if part.get("type") == "text" else part for part in value]
            return value
        return [{**message, "content": content(message.get("content"))} for message in messages]

    def describe(self, series_uid):
        """Technical facts about a series that are allowed to leave the computer."""
        instances = self.archive.instances(series_uid)
        if not instances:
            raise KeyError(series_uid)
        ds = pydicom.dcmread(self.archive.instance(instances[0]["id"])["path"], stop_before_pixels=True)
        words = re.findall(r"[a-z0-9]+", str(instances[0]["series_description"]).lower())
        body = str(ds.get("BodyPartExamined", "") or "").lower()
        facts = {"modality": instances[0]["modality"], "images": sum(i["frames"] for i in instances),
                 "description": " ".join(w for w in words if w in VOCABULARY) or None, "body_part": body if body in VOCABULARY else None}
        for key, keyword in (("slice_thickness_mm", "SliceThickness"),):
            try:
                facts[key] = round(float(ds.get(keyword)), 2)
            except (TypeError, ValueError):
                pass
        if instances[0]["spacing"]:
            facts["pixel_spacing_mm"] = round(instances[0]["spacing"][0], 3)
        return {k: v for k, v in facts.items() if v is not None}

    # --- Pictures --------------------------------------------------------------------------
    def warning(self, series_uid):
        instances = self.archive.instances(series_uid)
        if not instances:
            raise KeyError(series_uid)
        ds = pydicom.dcmread(self.archive.instance(instances[0]["id"])["path"], stop_before_pixels=True)
        burned, modality = str(ds.get("BurnedInAnnotation", "") or "").upper(), instances[0]["modality"]
        if burned == "YES":
            return "The scanner marked these images as containing written text. Look for a name, number or date and cover it."
        if burned != "NO" and (modality in OFTEN_ANNOTATED or instances[0]["samples"] == 3):
            return "Images of this type often have a name, number or date written into the picture. Look for one and cover it."
        if burned != "NO" and modality in PROJECTION:
            return "X-ray images sometimes have a name or date written near the edge. Look for one and cover it."
        return None

    def permission(self, series_uid):
        with self.archive.connect() as db:
            row = db.execute("SELECT masks, approved FROM ai_series WHERE series_uid=?", (series_uid,)).fetchone()
        return {"masks": json.loads(row["masks"]) if row else [], "approved": bool(row and row["approved"]), "warning": self.warning(series_uid)}

    def permit(self, series_uid, masks, approved):
        self.warning(series_uid)  # Raises for an unknown series.
        with self.archive.lock, self.archive.connect() as db:
            db.execute("INSERT OR REPLACE INTO ai_series(series_uid, masks, approved) VALUES(?,?,?)", (series_uid, json.dumps(masks), int(approved)))
        return self.permission(series_uid)

    def picture(self, image_id, frame, windows, masks):
        """One image as grey or colour values, once per window, with the masked areas blacked out."""
        ds, array, _ = pixels(Path(self.archive.instance(image_id)["path"]), frame)
        rows, columns = array.shape[:2]
        inverted = str(ds.PhotometricInterpretation) == "MONOCHROME1"
        results = []
        for center, width in windows:
            shown = window(array, center, width, inverted).copy()
            for left, top, right, bottom in masks:
                shown[int(np.floor(top * rows)):int(np.ceil(bottom * rows)), int(np.floor(left * columns)):int(np.ceil(right * columns))] = 0
            results.append(shown)
        return results


def jpeg(image):
    """Encoded from bare pixels: there is no metadata to strip because none is ever added."""
    out = io.BytesIO()
    (image if isinstance(image, Image.Image) else Image.fromarray(image)).convert("RGB").save(out, format="JPEG", quality=90)
    return out.getvalue()
