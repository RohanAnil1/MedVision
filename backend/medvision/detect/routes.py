"""HTTP routes for local detection."""
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..archive import ImagingError


class DetectorResponse(BaseModel):
    id: str
    name: str
    finds: str
    source: str
    licence: str
    note: str
    thresholds: dict[str, float] | None
    ready: bool


class DetectionOptions(BaseModel):
    available: bool
    reason: str | None
    kind: Literal["volume", "image"]
    detectors: list[DetectorResponse]


class DetectorOutcome(BaseModel):
    id: str
    name: str
    status: Literal["completed", "skipped", "failed"]
    reason: str | None
    mode: str | None
    peak_mb: int | None
    seconds: float
    count: int
    ignored: int
    note: str


class Organ(BaseModel):
    name: str
    volume_ml: float
    cut_off: bool


class DetectionRun(BaseModel):
    id: str
    device: str
    detectors: list[DetectorOutcome]
    organs: list[Organ]
    notes: list[str]
    found: int
    already_reviewed: int
    created_at: str | None = None


class DetectionJob(BaseModel):
    id: str
    status: Literal["queued", "running", "completed", "failed", "cancelled"]
    progress: float
    label: str | None
    result: DetectionRun | None
    error: str | None


class Source(BaseModel):
    detector: str
    name: str
    score: float | None


class FindingMeasurements(BaseModel):
    longest_mm: float | None = None
    volume_ml: float | None = None
    mean: float | None = None
    std: float | None = None
    min: float | None = None
    max: float | None = None
    estimated: bool = False


class SecondLook(BaseModel):
    verdict: Literal["agrees", "unsure", "disagrees"]
    description: str
    model: str


class Finding(BaseModel):
    id: str
    series_uid: str
    label: str
    location: str | None
    status: Literal["proposed", "accepted", "rejected"]
    shape: Literal["outline", "box", "area"]
    score: float | None
    level: Literal["high", "balanced", "strict"] | None = None  # The strictest sensitivity setting that shows it.
    sources: list[Source]
    instance_id: str
    frame: int
    slices: int
    units: str
    measurements: FindingMeasurements
    warnings: list[str]
    description: str = ""
    note: str
    second_look: SecondLook | None


class FindingsResponse(BaseModel):
    run: DetectionRun | None
    findings: list[Finding]


class DetectionRequest(BaseModel):
    detectors: list[str] | None = Field(default=None, max_length=32)
    device: Literal["auto", "cpu"] = "auto"


class FindingUpdate(BaseModel):
    status: Literal["proposed", "accepted", "rejected"] | None = None
    label: str | None = Field(default=None, min_length=1, max_length=120)
    note: str | None = Field(default=None, max_length=2000)


def detection_routes(detection, save_annotation, delete_annotation):
    router = APIRouter(prefix="/api/v1")

    @router.get("/series/{series_uid}/detectors", response_model=DetectionOptions)
    def options(series_uid: str):
        return detection.options(series_uid)

    @router.post("/series/{series_uid}/detections", status_code=202, response_model=DetectionJob)
    def start(series_uid: str, body: DetectionRequest):
        try:
            return detection.start(series_uid, body.detectors, body.device)
        except ImagingError:
            raise
        except ValueError as exc:  # The queue is full.
            raise HTTPException(429, str(exc)) from exc

    @router.get("/detections/{job_id}", response_model=DetectionJob)
    def job(job_id: str):
        return detection.jobs.get(job_id)

    @router.post("/detections/{job_id}/cancel", response_model=DetectionJob)
    def cancel(job_id: str):
        return detection.jobs.cancel(job_id)

    @router.get("/series/{series_uid}/findings", response_model=FindingsResponse)
    def findings(series_uid: str):
        return detection.findings(series_uid)

    @router.get("/series/{series_uid}/findings/outlines", response_model=dict[str, dict[str, list[list[tuple[float, float]]]]])
    def outlines(series_uid: str):
        return detection.outlines(series_uid)

    @router.put("/findings/{finding_id}", response_model=Finding)
    def update(finding_id: str, body: FindingUpdate):
        finding, shapes = detection.finding(finding_id)
        changes = body.model_dump(exclude_none=True)
        updated = {**finding, **changes}
        # Save the measurement first: a finding must not read "accepted" if saving it failed.
        if updated["status"] == "accepted":
            save_annotation(detection.annotation(updated, shapes))
        elif finding["status"] == "accepted":
            delete_annotation(f"ai-{finding_id}")
        return detection.update(finding_id, **changes)

    return router
