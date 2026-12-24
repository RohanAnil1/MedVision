"""HTTP routes for the optional Groq features."""
import base64
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from ..archive import ImagingError

Kind = Literal["second-look", "quick", "deep"]
Fraction = Annotated[float, Field(ge=0, le=1)]
Model = Annotated[str, Field(pattern=r"^[A-Za-z0-9._/-]{1,100}$")]
Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,128}$")]


class AIStatus(BaseModel):
    enabled: bool
    active: bool
    key: Literal["saved", "environment"] | None
    chat_model: str
    vision_model: str


class AISettings(BaseModel):
    enabled: bool | None = None
    chat_model: Model | None = None
    vision_model: Model | None = None


class AIKey(BaseModel):
    key: str = Field(min_length=1, max_length=512)


class AITest(BaseModel):
    models: list[str]
    chat_available: bool
    vision_available: bool


class AILogEntry(BaseModel):
    id: int
    sent_at: str
    purpose: str
    model: str
    images: int
    characters: int
    tokens: int | None
    status: Literal["sending", "sent", "failed", "cancelled"]


class ImagePermission(BaseModel):
    masks: list[tuple[Fraction, Fraction, Fraction, Fraction]] = Field(max_length=50)
    approved: bool
    warning: str | None = None


class ReviewRequest(BaseModel):
    kind: Kind
    findings: list[Identifier] | None = Field(default=None, max_length=200)


class ReviewEstimate(BaseModel):
    requests: int
    images: int
    tokens: int
    free_minutes: int


class OutgoingRequest(BaseModel):
    text: str
    images: list[str]


class ReviewPreview(BaseModel):
    estimate: ReviewEstimate
    permission: ImagePermission
    requests: list[OutgoingRequest]


class ReviewResult(BaseModel):
    requests: int
    agrees: int
    unsure: int
    disagrees: int
    added: int
    unreadable: int


class ReviewJob(BaseModel):
    id: str
    kind: Kind
    status: Literal["queued", "running", "completed", "failed", "cancelled"]
    progress: float
    label: str | None
    result: ReviewResult | None
    error: str | None


class ViewerState(BaseModel):
    series_uid: str | None = Field(default=None, max_length=64)
    instance_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    frame: int | None = Field(default=None, ge=0)
    mode: Literal["stack", "axial", "coronal", "sagittal", "oblique", "volume"] = "stack"
    projection: Literal["slice", "mip", "minip", "aip"] = "slice"
    slice: int | None = None
    slices: int | None = None
    level: float | None = None
    width: float | None = Field(default=None, ge=1)
    inverted: bool = False
    viewports: Literal[1, 4] = 1


class ChatRequest(BaseModel):
    conversation: Identifier
    message: str = Field(min_length=1, max_length=4000)
    view: ViewerState


class ChatEvent(BaseModel):
    type: Literal["text", "tool", "look", "waiting", "permission", "error", "done"]
    text: str | None = None
    id: str | None = None
    name: str | None = None
    arguments: dict[str, Any] | None = None
    seconds: float | None = None
    message: str | None = None


class ToolReport(BaseModel):
    call_id: str = Field(min_length=1, max_length=200)
    ok: bool
    message: str = Field(max_length=1000)
    view: ViewerState


def assistant_routes(assistant):
    router = APIRouter(prefix="/api/v1")

    @router.get("/ai/status", response_model=AIStatus)
    def status():
        return assistant.status()

    @router.put("/ai/settings", response_model=AIStatus)
    def settings(body: AISettings):
        return assistant.change(**body.model_dump(exclude_none=True))

    @router.put("/ai/key", response_model=AIStatus)
    def save_key(body: AIKey):
        assistant.keys.save(body.key)
        return assistant.status()

    @router.delete("/ai/key", response_model=AIStatus)
    def delete_key():
        assistant.keys.delete()
        return assistant.status()

    @router.post("/ai/test", response_model=AITest)
    def test():
        return assistant.test()

    @router.get("/ai/log", response_model=list[AILogEntry])
    def log():
        return assistant.log()

    @router.get("/series/{series_uid}/ai/images", response_model=ImagePermission)
    def permission(series_uid: str):
        return assistant.privacy.permission(series_uid)

    @router.put("/series/{series_uid}/ai/images", response_model=ImagePermission)
    def permit(series_uid: str, body: ImagePermission):
        if any(left >= right or top >= bottom for left, top, right, bottom in body.masks):
            raise ImagingError("A covered area needs a width and a height.")
        return assistant.privacy.permit(series_uid, body.masks, body.approved)

    @router.post("/series/{series_uid}/ai/preview", response_model=ReviewPreview)
    def preview(series_uid: str, body: ReviewRequest):
        result = assistant.preview(series_uid, body.kind, body.findings)
        requests = [{"text": r.prompt, "images": [f"data:image/jpeg;base64,{base64.b64encode(i).decode()}" for i in r.images]} for r in result["requests"]]
        return {**result, "requests": requests}

    @router.post("/series/{series_uid}/ai/reviews", status_code=202, response_model=ReviewJob)
    def review(series_uid: str, body: ReviewRequest):
        return assistant.start_review(series_uid, body.kind, body.findings)

    @router.get("/ai/reviews/{job_id}", response_model=ReviewJob)
    def job(job_id: str):
        return assistant.jobs.get(job_id)

    @router.post("/ai/reviews/{job_id}/cancel", response_model=ReviewJob)
    def cancel(job_id: str):
        return assistant.jobs.cancel(job_id)

    @router.post("/ai/chat", status_code=204)
    def chat(body: ChatRequest):
        assistant.authorise()
        assistant.copilot.start(body.conversation, body.message, body.view.model_dump())
        return Response(status_code=204)

    @router.get("/ai/chat/{conversation}/events", response_model=list[ChatEvent], response_model_exclude_none=True)
    def events(conversation: Identifier):
        """Events since the last call. Ask again until `done` arrives."""
        return assistant.copilot.collect(conversation)

    @router.post("/ai/chat/{conversation}/results", status_code=204)
    def report(conversation: Identifier, body: ToolReport):
        assistant.copilot.report(conversation, body.call_id, body.model_dump())
        return Response(status_code=204)

    @router.post("/ai/chat/{conversation}/stop", status_code=204)
    def stop(conversation: Identifier):
        assistant.copilot.stop(conversation)
        return Response(status_code=204)

    return router
