"""Local service for the browser tests: scripted detection worker, fake Groq, key kept in memory only."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "backend/tests")]

import uvicorn  # noqa: E402

from fake_groq import FakeGroq  # noqa: E402
from medvision.ai.keys import Keys  # noqa: E402
from medvision.ai.service import Assistant  # noqa: E402
from medvision.app import create_app  # noqa: E402
from medvision.detect.service import Detection  # noqa: E402


class MemoryKeys(Keys):
    key = None

    def saved(self):
        return self.key

    def save(self, key):
        self.key = key

    def delete(self):
        self.key = None


if __name__ == "__main__":
    os.environ.pop("GROQ_API_KEY", None)
    groq = FakeGroq()
    worker = [sys.executable, str(ROOT / "backend/tests/fake_detection_worker.py")]
    app = create_app(detection=lambda archive, volumes: Detection(archive, volumes, command=worker),
                     assistant=lambda archive, detection: Assistant(archive, detection, MemoryKeys(), groq.url))
    uvicorn.run(app, host="127.0.0.1", port=8000, access_log=False, log_level="warning")
