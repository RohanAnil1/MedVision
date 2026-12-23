"""Ties the optional Groq features together and holds the on/off switch."""
import json

from ..jobs import Jobs
from .client import AIError, Groq
from .copilot import Copilot
from .keys import Keys
from .privacy import Privacy
from .review import Review, estimate

DEFAULTS = {"enabled": False, "chat_model": "openai/gpt-oss-120b", "vision_model": "qwen/qwen3.8-27b"}
OFF = "Groq features are turned off. You can turn them on in Settings."
UNAPPROVED = "Check the outgoing pictures in the preview and approve them first."


class Assistant:
    def __init__(self, archive, detection, keys=None, url=None):
        self.archive, self.keys = archive, keys or Keys()
        self.privacy = Privacy(archive)
        self.client = Groq(archive, self.authorise, self.privacy.clean, url)
        self.review = Review(archive, detection, self.privacy, self.client)
        self.copilot = Copilot(archive, detection, self.privacy, self.client, self.settings)
        self.jobs = Jobs()

    # --- Switch and key ----------------------------------------------------------------------
    def settings(self):
        with self.archive.connect() as db:
            row = db.execute("SELECT value FROM settings WHERE key='ai'").fetchone()
        return {**DEFAULTS, **(json.loads(row[0]) if row else {})}

    def change(self, **values):
        settings = {**self.settings(), **values}
        with self.archive.lock, self.archive.connect() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES('ai', ?)", (json.dumps(settings),))
        if not settings["enabled"]:
            self.stop()
        return self.status()

    def status(self):
        settings, source = self.settings(), self.keys.source()
        return {**settings, "key": source, "active": settings["enabled"] and source is not None}

    def active(self):
        return self.settings()["enabled"] and self.keys.source() is not None

    def authorise(self):
        """Called for every single request, so turning Groq off takes effect at once."""
        if not self.settings()["enabled"]:
            raise AIError(OFF)
        key = self.keys.get()
        if not key:
            raise AIError("Add your Groq API key in Settings first.")
        return key

    def test(self):
        available, settings = self.client.models(), self.settings()
        return {"models": available, "chat_available": settings["chat_model"] in available, "vision_available": settings["vision_model"] in available}

    def log(self):
        with self.archive.connect() as db:
            return [dict(r) for r in db.execute("SELECT id,sent_at,purpose,model,images,characters,tokens,status FROM ai_log ORDER BY id DESC LIMIT 200")]

    # --- Review ------------------------------------------------------------------------------
    def preview(self, series_uid, kind, findings=None):
        requests = self.review.requests(series_uid, kind, findings)
        return {"requests": requests, "estimate": estimate(requests), "permission": self.privacy.permission(series_uid)}

    def start_review(self, series_uid, kind, findings=None):
        self.authorise()
        if not self.privacy.permission(series_uid)["approved"]:
            raise AIError(UNAPPROVED)
        requests, model = self.review.requests(series_uid, kind, findings), self.settings()["vision_model"]
        with self.jobs.lock:
            if any(j["status"] in ("queued", "running") for j in self.jobs.items.values()):
                raise AIError("Groq is already working on a review.")
            return self.jobs.submit(kind, lambda cancel, progress: self.review.run(series_uid, kind, requests, model, cancel, progress))

    def stop(self):
        with self.jobs.lock:
            for job in self.jobs.items.values():
                job["cancel"].set()
        self.copilot.close()

    def close(self):
        self.stop()
        self.jobs.close()
        self.client.close()
