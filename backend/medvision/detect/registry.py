"""What each detector looks for, where it applies, and how far to trust it."""
from dataclasses import asdict, dataclass, field

TOTALSEGMENTATOR = "https://github.com/wasserth/TotalSegmentator"
UNMEASURED = "Its accuracy on patients has not been measured here."
SMALL_DATASET = "Its authors trained it on a small dataset and expect it to be less robust. " + UNMEASURED
# docs/VALIDATION.md has the full table, the limits and how to repeat it.
MEASURED = ("Measured together with the second model on 14 real chest CTs: at the balanced setting they marked 21 of the 25 nodules "
            "that two radiologists agreed on, and usually about 2 other spots per scan, far more in a few.")
LUNGS = {"prefix": "lung_", "label": "lungs", "minimum_ml": 300}
LIVER = {"prefix": "liver", "label": "liver", "minimum_ml": 100}
SENSITIVITY = ("high", "balanced", "strict")  # From most findings to fewest.
# For models that outline regions: the highest probability inside the region.
OUTLINE_LEVELS = {"high": 0.2, "balanced": 0.5, "strict": 0.9}


def network(dataset, organs, margin_mm, between=None):
    """`between`: spacing (z, y, x) the model's authors resample to before its own, if any."""
    return {"dataset": dataset, "organs": organs, "margin_mm": margin_mm, "between": between}


@dataclass(frozen=True)
class Detector:
    id: str
    name: str
    finds: str
    modalities: tuple
    kind: str  # volume | image
    runner: str
    labels: dict
    weights: tuple
    source: str
    network: dict | None = None  # Which nnU-Net model to run, and on what part of the scan.
    requires: tuple = ()  # Organs that must be visible, established from the anatomy map.
    locate: tuple = ()  # Anatomy used to describe a finding's position.
    confined: bool = False  # Results that are not in or beside that anatomy are dropped.
    minimum_ml: float = 0.0  # Smaller fragments are treated as noise.
    # Score cut-offs per sensitivity level, for models that report a score.
    thresholds: dict | None = None
    # Two models that look for the same thing are judged together, see `Pair`. This is what each one passes on.
    candidate: float | None = None
    note: str = ""
    licence: str = "Apache-2.0"

    def public(self):
        keys = ("id", "name", "finds", "source", "licence", "note", "thresholds")
        return {k: v for k, v in asdict(self).items() if k in keys}

    @property
    def cutoff(self):
        """The lowest score worth passing on."""
        return self.candidate or self.thresholds["high"]

    def job(self):
        return {k: v for k, v in asdict(self).items() if k in ("id", "name", "runner", "labels", "network", "requires")}


@dataclass(frozen=True)
class Pair:
    """Two models that look for the same thing. If both ran, a finding's score is their weighted average, with
    0 for the one that saw nothing. Weights and cut-offs were chosen on real scans, see docs/VALIDATION.md:
    this ranked nodules better than either model alone, and much better than taking the higher score."""
    label: str
    weights: dict
    thresholds: dict
    largest_mm: float  # Above this, one of the models was never trained, so its silence says nothing.


PAIRS = [Pair("Lung nodule", {"nodule-seg": 0.25, "nodule-box": 0.75}, {"high": 0.15, "balanced": 0.3, "strict": 0.65}, 30)]
DETECTORS = [
    Detector("nodule-seg", "Lung nodules (segmentation)", "Lung nodules", ("CT",), "volume", "segmentation",
             {"lung_nodule": "Lung nodule"}, ("ts-298", "ts-297", "ts-913"), TOTALSEGMENTATOR, network(913, ("lung_",), 10), (LUNGS,), ("lung_",),
             minimum_ml=0.01, thresholds=OUTLINE_LEVELS, candidate=0.1, note=MEASURED),
    Detector("nodule-box", "Lung nodules (second model)", "Lung nodules", ("CT",), "volume", "nodule-boxes",
             {"nodule": "Lung nodule"}, ("ts-297", "monai-nodule"),
             "https://huggingface.co/MONAI/lung_nodule_ct_detection", None, (LUNGS,), ("lung_",),
             thresholds={"high": 0.2, "balanced": 0.4, "strict": 0.7}, candidate=0.05, note="Reports a box and a score, not an exact outline."),
    Detector("effusion", "Pleural and pericardial effusion", "Fluid around the lungs or heart", ("CT",), "volume", "segmentation",
             {"pleural effusion": "Pleural effusion", "pericardial effusion": "Pericardial effusion"},
             ("ts-298", "ts-297", "ts-315"), TOTALSEGMENTATOR, network(315, ("lung_",), 50), (LUNGS,), ("lung_", "heart"),
             minimum_ml=1.0, thresholds=OUTLINE_LEVELS, note=SMALL_DATASET),
    Detector("bleed", "Bleeding in the brain", "Intracerebral haemorrhage", ("CT",), "volume", "segmentation",
             {"blood": "Intracerebral haemorrhage"}, ("ts-298", "ts-297", "ts-150"), TOTALSEGMENTATOR,
             network(150, ("brain",), 20), ({"prefix": "brain", "label": "brain", "minimum_ml": 300},), ("brain",), True, 0.1,
             thresholds=OUTLINE_LEVELS, note=SMALL_DATASET),
    Detector("liver-lesion", "Liver lesions", "Liver lesions", ("CT",), "volume", "segmentation",
             {"liver_lesion": "Liver lesion"}, ("ts-298", "ts-297", "ts-591"), TOTALSEGMENTATOR, network(591, ("liver",), 20, (1.0, 0.75, 0.75)),
             (LIVER,), ("liver",), True, 0.05, thresholds=OUTLINE_LEVELS, note=SMALL_DATASET),
    Detector("kidney-cyst", "Kidney cysts", "Kidney cysts", ("CT",), "volume", "segmentation",
             {"kidney_cyst_left": "Kidney cyst", "kidney_cyst_right": "Kidney cyst"}, ("ts-298", "ts-297", "ts-789"), TOTALSEGMENTATOR,
             network(789, ("kidney_", "liver", "spleen", "colon"), 10, (1.5, 1.5, 1.5)),
             ({"prefix": "kidney_", "label": "kidneys", "minimum_ml": 30},), ("kidney_",), True, 0.05,
             thresholds=OUTLINE_LEVELS, note=UNMEASURED),
    Detector("liver-lesion-mr", "Liver lesions (MR)", "Liver lesions", ("MR",), "volume", "segmentation",
             {"liver_lesion": "Liver lesion"}, ("ts-852", "ts-589"), TOTALSEGMENTATOR, network(589, ("liver",), 20, (1.0, 0.857421875, 0.8603515625)),
             (LIVER,), ("liver",), True, 0.05, thresholds=OUTLINE_LEVELS, note=SMALL_DATASET),
    Detector("chest-xray", "Chest X-ray findings", "18 chest X-ray findings", ("CR", "DX", "RG"), "image", "chest-xray",
             {}, ("xrv-densenet",), "https://github.com/mlmed/torchxrayvision",
             thresholds={"high": 0.4, "balanced": 0.5, "strict": 0.65},
             note="Built for frontal chest X-rays only. The highlighted area shows what influenced the score, not a lesion boundary. " + UNMEASURED),
]
BY_ID = {d.id: d for d in DETECTORS}


def grade(finding, completed):
    """Give a finding its score and the strictest sensitivity setting that still shows it, or None if none does."""
    scores = {s["detector"]: s["score"] for s in finding["sources"]}
    pair = next((p for p in PAIRS if p.label == finding["label"] and set(p.weights) <= set(completed)), None)
    if pair and finding["measurements"]["longest_mm"] <= pair.largest_mm:
        finding["score"] = round(sum(weight * scores.get(d, 0) for d, weight in pair.weights.items()), 3)
        passed = [level for level in SENSITIVITY if finding["score"] >= pair.thresholds[level]]
    else:
        finding["score"] = max(scores.values())
        passed = [level for level in SENSITIVITY if any(score >= BY_ID[d].thresholds[level] for d, score in scores.items())]
    finding["level"] = passed[-1] if passed else None
    return finding["level"]


def candidates(modality, kind):
    return [d for d in DETECTORS if modality in d.modalities and d.kind == kind]
