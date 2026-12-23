"""What each detector looks for, where it applies, and how far to trust it."""
from dataclasses import asdict, dataclass, field

TOTALSEGMENTATOR = "https://github.com/wasserth/TotalSegmentator"
SMALL_DATASET = "Its authors trained it on a small dataset and expect it to be less robust."
LUNGS = {"prefix": "lung_", "label": "lungs", "minimum_ml": 300}
LIVER = {"prefix": "liver", "label": "liver", "minimum_ml": 100}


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
    task: str | None = None
    requires: tuple = ()  # Organs that must be visible, established from the anatomy map.
    locate: tuple = ()  # Anatomy used to describe a finding's position.
    confined: bool = False  # Results that are not in or beside that anatomy are dropped.
    minimum_ml: float = 0.0  # Smaller fragments are treated as noise.
    # Score cut-offs per sensitivity level, for models that report a score.
    thresholds: dict | None = None
    note: str = ""
    licence: str = "Apache-2.0"

    def public(self):
        keys = ("id", "name", "finds", "source", "licence", "note", "thresholds")
        return {k: v for k, v in asdict(self).items() if k in keys}

    def job(self):
        return {k: v for k, v in asdict(self).items() if k in ("id", "name", "runner", "labels", "task", "requires")}


DETECTORS = [
    Detector("nodule-seg", "Lung nodules (segmentation)", "Lung nodules", ("CT",), "volume", "segmentation",
             {"lung_nodules": "Lung nodule"}, ("ts-298", "ts-297", "ts-913"), TOTALSEGMENTATOR, "lung_nodules", (LUNGS,), ("lung_",), minimum_ml=0.01),
    Detector("nodule-box", "Lung nodules (second model)", "Lung nodules", ("CT",), "volume", "nodule-boxes",
             {"nodule": "Lung nodule"}, ("ts-297", "monai-nodule"),
             "https://huggingface.co/MONAI/lung_nodule_ct_detection", None, (LUNGS,), ("lung_",),
             thresholds={"high": 0.15, "balanced": 0.35, "strict": 0.6}, note="Reports a box and a score, not an exact outline."),
    Detector("effusion", "Pleural and pericardial effusion", "Fluid around the lungs or heart", ("CT",), "volume", "segmentation",
             {"pleural_effusion": "Pleural effusion", "pericardial_effusion": "Pericardial effusion"},
             ("ts-298", "ts-297", "ts-315"), TOTALSEGMENTATOR, "pleural_pericard_effusion", (LUNGS,), ("lung_", "heart"), minimum_ml=1.0, note=SMALL_DATASET),
    Detector("bleed", "Bleeding in the brain", "Intracerebral haemorrhage", ("CT",), "volume", "segmentation",
             {"intracerebral_hemorrhage": "Intracerebral haemorrhage"}, ("ts-298", "ts-297", "ts-150"), TOTALSEGMENTATOR,
             "cerebral_bleed", ({"prefix": "brain", "label": "brain", "minimum_ml": 300},), ("brain",), True, 0.1, note=SMALL_DATASET),
    Detector("liver-lesion", "Liver lesions", "Liver lesions", ("CT",), "volume", "segmentation",
             {"liver_lesions": "Liver lesion"}, ("ts-297", "ts-591"), TOTALSEGMENTATOR, "liver_lesions", (LIVER,), ("liver",), True, 0.05, note=SMALL_DATASET),
    Detector("kidney-cyst", "Kidney cysts", "Kidney cysts", ("CT",), "volume", "segmentation",
             {"kidney_cyst_left": "Kidney cyst", "kidney_cyst_right": "Kidney cyst"}, ("ts-298", "ts-297", "ts-789"), TOTALSEGMENTATOR,
             "kidney_cysts", ({"prefix": "kidney_", "label": "kidneys", "minimum_ml": 30},), ("kidney_",), True, 0.05),
    Detector("liver-lesion-mr", "Liver lesions (MR)", "Liver lesions", ("MR",), "volume", "segmentation",
             {"liver_lesions": "Liver lesion"}, ("ts-852", "ts-589"), TOTALSEGMENTATOR, "liver_lesions_mr", (LIVER,), ("liver",), True, 0.05, note=SMALL_DATASET),
    Detector("chest-xray", "Chest X-ray findings", "18 chest X-ray findings", ("CR", "DX", "RG"), "image", "chest-xray",
             {}, ("xrv-densenet",), "https://github.com/mlmed/torchxrayvision",
             thresholds={"high": 0.4, "balanced": 0.5, "strict": 0.65},
             note="Built for frontal chest X-rays only. The highlighted area shows what influenced the score, not a lesion boundary."),
]
BY_ID = {d.id: d for d in DETECTORS}


def candidates(modality, kind):
    return [d for d in DETECTORS if modality in d.modalities and d.kind == kind]
