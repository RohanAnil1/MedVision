"""Second look at detector findings, and a general review of a whole series, by a Groq vision model.

The second look is deliberately not told what the detector reported. It is asked to choose between
plausible explanations, and the comparison is made here. Its answer adds a flag and never removes
or hides a finding.
"""
import base64
import math
from dataclasses import dataclass, field

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ..archive import ImagingError
from ..detect.service import GROQ, groq_only
from ..imaging import volume_layout
from .client import Cancelled, Unreadable
from .privacy import jpeg

PANEL, GAP = 500, 8
MARK = (255, 214, 0)
IMAGE_TOKENS, TEXT_TOKENS, FREE_TOKENS_PER_MINUTE = 2048, 900, 8000
QUICK_SLICES = 27
LUNG, SOFT, BONE, BRAIN, SUBDURAL, LIVER = (-600, 1500), (40, 400), (400, 1800), (40, 80), (80, 200), (70, 160)
AUTOMATIC = (None, None)

RULES = ("You help with research and teaching on de-identified medical images. You are not making a diagnosis. "
         "Report only what is visible in the pictures. Black rectangles are areas covered for privacy; ignore them.")
# label: (windows, question, answer that matches, other plausible answers)
QUESTIONS = {
    "Lung nodule": ((LUNG, SOFT), "lung nodule or mass", ["blood vessel", "airway", "scar, collapse or consolidation", "pleura, rib or chest wall", "normal lung"]),
    "Pleural effusion": ((SOFT, LUNG), "fluid beside the lung", ["collapsed or consolidated lung", "fat", "normal soft tissue", "normal lung"]),
    "Pericardial effusion": ((SOFT, LUNG), "fluid around the heart", ["heart muscle", "fat", "blood vessel", "normal soft tissue"]),
    "Intracerebral haemorrhage": ((BRAIN, SUBDURAL), "bleeding", ["calcification", "bone or skull", "scanner artefact", "normal brain"]),
    "Liver lesion": ((LIVER, SOFT), "focal liver lesion", ["blood vessel", "bile duct or gallbladder", "normal liver", "tissue outside the liver"]),
    "Kidney cyst": ((SOFT, LIVER), "cyst or mass in the kidney", ["renal pelvis or urine collecting system", "blood vessel", "normal kidney", "tissue outside the kidney"]),
}
XRAY_DISTRACTORS = ["Pneumothorax", "Effusion", "Cardiomegaly", "Fracture", "Mass", "Consolidation"]
CATEGORIES = ["nodule or mass", "lung opacity", "fluid collection", "bleeding", "bone abnormality", "enlarged structure", "calcification",
              "vessel abnormality", "air where it is not expected", "device or foreign object", "other"]


def answer(properties):
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


@dataclass
class Request:
    purpose: str
    prompt: str
    schema: dict
    images: list  # JPEG bytes, exactly as sent.
    findings: list = field(default_factory=list)
    context: dict = field(default_factory=dict)

    def messages(self):
        pictures = [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{base64.b64encode(i).decode()}"}} for i in self.images]
        return [{"role": "system", "content": RULES}, {"role": "user", "content": [{"type": "text", "text": self.prompt}, *pictures]}]


def estimate(requests):
    images = sum(len(r.images) for r in requests)
    tokens = images * IMAGE_TOKENS + len(requests) * TEXT_TOKENS
    return {"requests": len(requests), "images": images, "tokens": tokens, "free_minutes": math.ceil(tokens / FREE_TOKENS_PER_MINUTE)}


def fit(array, size):
    """Scale to fit a square panel without distorting it. Returns the panel, the scale and the offset."""
    picture = Image.fromarray(array).convert("RGB")
    scale = size / max(picture.size)
    shape = (max(1, round(picture.width * scale)), max(1, round(picture.height * scale)))
    panel = Image.new("RGB", (size, size))
    offset = ((size - shape[0]) // 2, (size - shape[1]) // 2)
    panel.paste(picture.resize(shape, Image.Resampling.LANCZOS), offset)
    return panel, scale, offset


def crop(array, centre, half):
    """A square around a point; parts beyond the edge of the image stay black."""
    row, column = (int(round(c)) for c in centre)
    padded = np.zeros((2 * half, 2 * half, *array.shape[2:]), array.dtype)
    top, left = max(0, row - half), max(0, column - half)
    part = array[top:row + half, left:column + half]
    padded[top - row + half:top - row + half + part.shape[0], left - column + half:left - column + half + part.shape[1]] = part
    return padded


class Review:
    def __init__(self, archive, detection, privacy, client):
        self.archive, self.detection, self.privacy, self.client = archive, detection, privacy, client

    def references(self, series_uid):
        """(image, frame) in slice order, matching the positions that findings use."""
        instances = self.archive.instances(series_uid)
        if not instances:
            raise KeyError(series_uid)
        try:
            return [(image, frame) for image, _, frame in volume_layout(self.archive, series_uid)[0]]
        except ImagingError:
            return [(i["id"], frame) for i in instances for frame in range(i["frames"])]

    def windows(self, series_uid):
        """Display windows worth reading for this series."""
        instances = self.archive.instances(series_uid)
        if instances[0]["modality"] != "CT":
            return [AUTOMATIC]
        run = self.detection.findings(series_uid)["run"]
        organs = {o["name"]: o["volume_ml"] for o in run["organs"]} if run else {}
        body = self.privacy.describe(series_uid).get("body_part", "")
        if organs.get("brain", 0) > 300 or (not organs and body in ("head", "brain", "skull")):
            return [BRAIN, SUBDURAL, BONE]
        lungs = sum(v for k, v in organs.items() if k.endswith(" lobe")) > 300
        return [LUNG, SOFT, BONE] if lungs or (not organs and body in ("chest", "thorax", "lung")) else [SOFT, BONE] if organs else [SOFT, LUNG, BONE]

    # --- What would be sent ------------------------------------------------------------------
    def requests(self, series_uid, kind, chosen=None):
        masks = self.privacy.permission(series_uid)["masks"]
        if kind != "second-look":
            return self.general(series_uid, kind, masks)
        found = [f for f in self.detection.findings(series_uid)["findings"] if not groq_only(f) and f["status"] != "rejected" and (chosen is None or f["id"] in chosen)]
        if chosen is None:
            found = [f for f in found if f["status"] == "proposed" and not f["second_look"]]
        if not found:
            raise ImagingError("There are no findings waiting for a second look.")
        areas = [f for f in found if f["shape"] == "area"]
        rest = [f for f in found if f["shape"] != "area" and f["label"] in QUESTIONS]
        return [self.closeup(series_uid, f, masks) for f in rest] + ([self.radiograph(areas, masks)] if areas else [])

    def closeup(self, series_uid, finding, masks):
        windows, expected, others = QUESTIONS[finding["label"]]
        if self.archive.instance(finding["instance_id"])["modality"] != "CT":
            windows = (AUTOMATIC, AUTOMATIC)
        references = self.references(series_uid)
        (_, top, left), (_, bottom, right) = finding["bounds"]
        middle = ((top + bottom) / 2, (left + right) / 2)
        half = max(24, int(1.6 * max(bottom - top, right - left)))
        key = finding["key_slice"]
        first, second = self.privacy.picture(*references[key], windows, masks)
        step = max(1, finding["slices"] // 3)
        neighbour = references[min(len(references) - 1, key + step)]
        whole, scale, offset = fit(first, PANEL)
        edge = 6  # Leave space so that the frame does not cover the finding itself.
        ImageDraw.Draw(whole).rectangle([offset[0] + left * scale - edge, offset[1] + top * scale - edge, offset[0] + (right + 1) * scale + edge, offset[1] + (bottom + 1) * scale + edge], outline=MARK, width=2)
        panels = [whole, *(fit(crop(a, middle, half), PANEL)[0] for a in (first, second, self.privacy.picture(*neighbour, windows[:1], masks)[0]))]
        sheet = Image.new("RGB", (2 * PANEL + GAP, 2 * PANEL + GAP), (90, 90, 90))
        for n, panel in enumerate(panels):
            sheet.paste(panel, ((n % 2) * (PANEL + GAP), (n // 2) * (PANEL + GAP)))
        choices = sorted([expected, *others]) + ["cannot tell"]
        prompt = ("The top left panel shows a whole slice with a yellow frame. The other three panels are close-ups centred on that frame: "
                  "the same slice, the same slice with different contrast, and a neighbouring slice. What is at the centre of the close-ups? "
                  "Describe it in one or two short sentences, then choose the closest answer and how certain you are.")
        schema = answer({"description": {"type": "string"}, "closest": {"type": "string", "enum": choices}, "certainty": {"type": "string", "enum": ["low", "medium", "high"]}})
        return Request("second look", prompt, schema, [jpeg(sheet)], [finding["id"]], {"expected": expected, "choices": choices})

    def radiograph(self, findings, masks):
        image = self.privacy.picture(findings[0]["instance_id"], findings[0]["frame"], [AUTOMATIC], masks)[0]
        labels = sorted({f["label"] for f in findings} | set(XRAY_DISTRACTORS))
        prompt = "This is a chest X-ray. For each finding, say whether it is present, absent or unsure, and add one short sentence describing the image overall."
        verdicts = {name: {"type": "string", "enum": ["present", "absent", "unsure"]} for name in labels}
        return Request("second look", prompt, answer({"description": {"type": "string"}, **verdicts}), [jpeg(fit(image, 1024)[0])], [f["id"] for f in findings], {"labels": {f["id"]: f["label"] for f in findings}})

    def general(self, series_uid, kind, masks):
        references, windows = self.references(series_uid), self.windows(series_uid)
        count = len(references)
        if kind == "quick":
            slices = sorted({int(round(z)) for z in np.linspace(0.04 * (count - 1), 0.96 * (count - 1), min(count, QUICK_SLICES))})
            windows = windows[:2]
        else:
            slices = list(range(count))
        side = 1 if len(slices) == 1 else 3
        size = 1008 // side
        requests = []
        for start in range(0, len(slices), side * side):
            group, sheets, layout = slices[start:start + side * side], [Image.new("RGB", (1008, 1008)) for _ in windows], []
            for n, z in enumerate(group):
                corner = ((n % side) * size, (n // side) * size)
                pictures = self.privacy.picture(*references[z], windows, masks)
                for sheet, array in zip(sheets, pictures):
                    panel, scale, offset = fit(array, size)
                    sheet.paste(panel, corner)
                    if side > 1:
                        ImageDraw.Draw(sheet).text((corner[0] + 6, corner[1] + 4), str(n + 1), fill=MARK, font=ImageFont.load_default(18))
                layout.append({"slice": z, "corner": corner, "size": size, "scale": scale, "offset": offset, "shape": pictures[0].shape[:2]})
            facts = self.privacy.describe(series_uid)
            what = "one image" if side == 1 else f"a grid of {len(group)} neighbouring slices, numbered in yellow, read left to right and top to bottom"
            for pair in range(0, len(sheets), 2):
                shown = sheets[pair:pair + 2]
                again = " The second picture shows exactly the same slices with different contrast." if len(shown) == 2 else ""
                prompt = (f"{facts['modality']} scan{', ' + facts['body_part'] if 'body_part' in facts else ''}. The first picture shows {what}.{again} "
                          "List clear abnormalities only, at most five. Many scans have none; then return an empty list. "
                          "For each, give a category, one short sentence saying what you see, and a box [left, top, right, bottom] around it "
                          "in the first picture, with coordinates from 0 to 1000 across that whole picture.")
                schema = answer({"observations": {"type": "array", "items": answer({
                    "category": {"type": "string", "enum": CATEGORIES}, "description": {"type": "string"}, "box": {"type": "array", "items": {"type": "number"}}})}})
                requests.append(Request(f"{kind} review", prompt, schema, [jpeg(s) for s in shown], context={"layout": layout}))
        return requests

    # --- Running ---------------------------------------------------------------------------
    def run(self, series_uid, kind, requests, model, cancel, progress):
        total, tally = len(requests), {"agrees": 0, "unsure": 0, "disagrees": 0, "added": 0, "unreadable": 0}
        references, replace = self.references(series_uid), True
        for number, request in enumerate(requests, 1):
            label = f"Groq is looking at {number} of {total}"
            progress(number - 1, total, label)
            try:
                reply = self.client.chat(request.purpose, model, request.messages(), schema=request.schema, series_uid=series_uid, cancel=cancel,
                                         waiting=lambda s: progress(number - 1, total, f"Waiting {s} s for Groq's rate limit"))["data"]
                if kind == "second-look":
                    for finding_id, look in verdicts(request, reply).items():
                        tally[look["verdict"]] += 1
                        self.detection.update(finding_id, second_look={**look, "model": model})
                else:
                    items = observations(request, reply)
                    tally["added"] += self.detection.add_observations(series_uid, items, references, replace)
                    replace = False
            except Cancelled:
                break
            except Unreadable:
                tally["unreadable"] += 1
            except KeyError:
                pass  # The finding was replaced by a new detection run in the meantime.
        return {"requests": total, **tally}


def text(value, limit=400):
    if not isinstance(value, str):
        raise Unreadable
    return " ".join(value.split())[:limit]


def verdicts(request, reply):
    """Compare Groq's independent answer with what the detector reported."""
    if not isinstance(reply, dict):
        raise Unreadable
    description = text(reply.get("description"))
    if labels := request.context.get("labels"):
        words = {"present": "agrees", "absent": "disagrees", "unsure": "unsure"}
        if any(reply.get(name) not in words for name in labels.values()):
            raise Unreadable
        return {i: {"verdict": words[reply[name]], "description": description} for i, name in labels.items()}
    closest = reply.get("closest")
    if closest not in request.context["choices"]:
        raise Unreadable
    if closest == "cannot tell" or reply.get("certainty") not in ("medium", "high"):
        verdict = "unsure"
    else:
        verdict = "agrees" if closest == request.context["expected"] else "disagrees"
    seen = "" if closest == "cannot tell" else f"Looks most like: {closest}. "
    return {request.findings[0]: {"verdict": verdict, "description": seen + description}}


def observations(request, reply):
    """Turn boxes on a sheet of slices back into positions in the series."""
    entries = reply.get("observations") if isinstance(reply, dict) else None
    if not isinstance(entries, list):
        raise Unreadable
    found = []
    for entry in entries[:5]:
        try:
            box = [float(v) for v in entry["box"]]
            category, description = text(entry["category"], 60), text(entry["description"])
        except (KeyError, TypeError, ValueError):
            continue
        if len(box) != 4 or not all(math.isfinite(v) for v in box):
            continue
        left, right = sorted((box[0] * 1.008, box[2] * 1.008))
        top, bottom = sorted((box[1] * 1.008, box[3] * 1.008))
        middle = ((left + right) / 2, (top + bottom) / 2)
        tile = next((t for t in request.context["layout"] if all(c <= m < c + t["size"] for c, m in zip(t["corner"], middle))), None)
        if tile is None:
            continue  # Points outside every slice, so there is nothing to show.
        rows, columns = tile["shape"]
        def place(value, axis, limit):
            return float(np.clip((value - tile["corner"][axis] - tile["offset"][axis]) / tile["scale"], 0, limit - 1))
        x0, x1, y0, y1 = place(left, 0, columns), place(right, 0, columns), place(top, 1, rows), place(bottom, 1, rows)
        if x1 - x0 < 1 or y1 - y0 < 1:
            continue
        z = tile["slice"]
        found.append({
            "label": category.capitalize(), "shape": "box", "score": None, "centre": [float(z), (y0 + y1) / 2, (x0 + x1) / 2], "patient_centre": None,
            "bounds": [[z, int(y0), int(x0)], [z, math.ceil(y1), math.ceil(x1)]], "key_slice": z, "measurements": {}, "location": None, "description": description,
            "outlines": {z: [[[round(x, 1), round(y, 1)] for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]]},
            "sources": [{"detector": GROQ, "name": "Groq review", "score": None}],
            "warnings": ["Seen only by a general vision model. Reliability is low and the position is approximate."]})
    return found
