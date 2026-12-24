"""The only part of MedVision that contacts the internet, and it only ever contacts Groq."""
import json
import os
import sys
import time
from functools import cached_property
from urllib.parse import urlsplit

import httpx

from ..archive import ImagingError

URL = "https://api.groq.com/openai/v1"
STRICT_SCHEMA = ("openai/gpt-oss-", "qwen/qwen3.8")
LONGEST_WAIT = 90  # Seconds. Per-minute limits clear within this; a longer wait means a daily limit.
ATTEMPTS = 10


class AIError(ImagingError):
    """A problem worth showing to the person, in words they can act on."""


class Unreadable(AIError):
    """The model answered, but not in the agreed form."""

    def __init__(self):
        super().__init__("Groq's answer could not be read.")


class Cancelled(Exception):
    pass


def endpoint():
    """Tests point this at a fake server on this computer. No other address is accepted."""
    override = os.environ.get("MEDVISION_GROQ_TEST_URL")
    if not override or getattr(sys, "frozen", False):
        return URL
    if urlsplit(override).hostname != "127.0.0.1":
        raise RuntimeError("MEDVISION_GROQ_TEST_URL may only point to 127.0.0.1.")
    return override


def duration(seconds):
    return f"{max(1, round(seconds / 60))} minutes" if seconds < 5400 else f"{round(seconds / 3600)} hours"


class Groq:
    def __init__(self, archive, authorise, clean, url=None):
        self.archive, self.authorise, self.clean = archive, authorise, clean
        self.url = url or endpoint()

    @cached_property
    def http(self):
        """Made on first use, so nothing network related is even set up while Groq is off."""
        # Proxy settings apply to the real service only; a loopback test server must be reached directly.
        return httpx.Client(timeout=httpx.Timeout(90, connect=15), follow_redirects=False, trust_env=self.url == URL)

    def close(self):
        if "http" in self.__dict__:
            self.http.close()

    # --- Record of what was sent -------------------------------------------------------------
    def note(self, purpose, model, series_uid, messages):
        images = characters = 0
        for message in messages:
            content = message.get("content") or ""
            for part in content if isinstance(content, list) else [{"type": "text", "text": content}]:
                if part["type"] == "text":
                    characters += len(part["text"])
                else:
                    images += 1
        with self.archive.lock, self.archive.connect() as db:
            return db.execute("INSERT INTO ai_log(purpose,model,series_uid,images,characters,status) VALUES(?,?,?,?,?,'sending')",
                              (purpose, model, series_uid, images, characters)).lastrowid

    def outcome(self, entry, status, tokens=None):
        with self.archive.lock, self.archive.connect() as db:
            db.execute("UPDATE ai_log SET status=?, tokens=? WHERE id=?", (status, tokens, entry))

    # --- Requests --------------------------------------------------------------------------
    def models(self):
        try:
            response = self.http.get(f"{self.url}/models", headers={"Authorization": f"Bearer {self.authorise()}"})
        except httpx.HTTPError as exc:
            raise AIError("Groq could not be reached. Check the internet connection.") from exc
        if response.status_code != 200:
            raise self.problem(response.status_code, response.content, None)
        return sorted(item["id"] for item in response.json()["data"] if item.get("active", True))

    def chat(self, purpose, model, messages, *, schema=None, tools=None, series_uid=None, cancel=None, waiting=None, on_text=None, tokens=1500):
        """One completion. Returns {"text", "tool_calls"}; parsed JSON as "data" when a schema is given."""
        messages = self.clean(messages, series_uid)
        payload = {"model": model, "messages": messages, "max_completion_tokens": tokens, "temperature": 0.2}
        if model.startswith("qwen/"):
            payload["reasoning_effort"] = "none"
        elif model.startswith("openai/gpt-oss"):
            payload["reasoning_effort"] = "low"
        if tools:
            payload["tools"] = tools
        if schema and model.startswith(STRICT_SCHEMA):
            payload["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}}
        elif schema:
            payload["response_format"] = {"type": "json_object"}
            messages.insert(0, {"role": "system", "content": f"Answer with JSON that follows this schema: {json.dumps(schema)}"})
        if on_text:
            payload["stream"] = True
        entry = self.note(purpose, model, series_uid, messages)
        try:
            answer, used = self.deliver(payload, cancel, waiting, on_text)
            if schema:
                try:
                    answer["data"] = json.loads(answer["text"])
                except ValueError as exc:
                    raise Unreadable from exc
        except BaseException as exc:
            self.outcome(entry, "cancelled" if isinstance(exc, (Cancelled, GeneratorExit)) else "failed")
            raise
        self.outcome(entry, "sent", used)
        return answer

    def deliver(self, payload, cancel, waiting, on_text):
        waited, troubles = 0.0, 0
        for _ in range(ATTEMPTS):
            if cancel and cancel.is_set():
                raise Cancelled
            try:
                headers = {"Authorization": f"Bearer {self.authorise()}"}
                with self.http.stream("POST", f"{self.url}/chat/completions", json=payload, headers=headers) as response:
                    if response.status_code == 200:
                        return self.read(response, cancel, on_text)
                    body, status, pause = response.read(), response.status_code, response.headers.get("retry-after")
            except httpx.HTTPError as exc:
                troubles += 1
                if troubles >= 3:
                    raise AIError("Groq could not be reached. Check the internet connection.") from exc
                self.wait(2 ** troubles, cancel, None)
                continue
            if status == 429:
                seconds = float(pause) if pause and pause.replace(".", "", 1).isdigit() else 10.0
                if seconds > LONGEST_WAIT or waited > 5 * LONGEST_WAIT:
                    raise AIError(f"Groq's usage limit for this key is reached. It should clear in about {duration(seconds)}.")
                waited += seconds
                self.wait(seconds + 0.5, cancel, waiting)
                continue
            troubles += 1
            retry = status >= 498 or (status == 400 and b"_failed" in body)  # Overloaded, or the model broke its own output format.
            if not retry or troubles >= 3:
                raise self.problem(status, body, payload["model"])
            self.wait(2 ** troubles, cancel, None)
        raise AIError("Groq is too busy at the moment. Try again later.")

    @staticmethod
    def wait(seconds, cancel, waiting):
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            if waiting:
                waiting(int(left) + 1)
            if cancel.wait(min(left, 1)) if cancel else time.sleep(min(left, 1)):
                raise Cancelled

    @staticmethod
    def problem(status, body, model):
        try:
            detail = str(json.loads(body)["error"]["message"])[:300]
        except (ValueError, KeyError, TypeError):
            detail = f"Error {status}."
        if status == 401:
            return AIError("Groq did not accept the API key. Check it in Settings.")
        if status in (403, 404) and model:
            return AIError(f"The model {model} is not available to this key. Choose another in Settings.")
        if status == 413:
            return AIError("This request is larger than your Groq plan allows in one minute.")
        return AIError(f"Groq refused the request. {detail}")

    @staticmethod
    def read(response, cancel, on_text):
        if not on_text:
            try:
                body = json.loads(response.read())
                message = body["choices"][0]["message"]
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                raise Unreadable from exc
            return {"text": message.get("content") or "", "tool_calls": message.get("tool_calls") or []}, (body.get("usage") or {}).get("total_tokens")
        text, calls, used = [], {}, None
        for line in response.iter_lines():
            if cancel and cancel.is_set():
                raise Cancelled
            if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                continue
            try:
                event = json.loads(line[5:])
            except ValueError as exc:
                raise Unreadable from exc
            if event.get("error"):
                raise AIError(f"Groq stopped answering. {str(event['error'].get('message', ''))[:300]}")
            usage = event.get("usage") or (event.get("x_groq") or {}).get("usage")
            used = usage["total_tokens"] if usage else used
            for choice in event.get("choices", [])[:1]:
                delta = choice.get("delta") or {}
                if delta.get("content"):
                    text.append(delta["content"])
                    on_text(delta["content"])
                for part in delta.get("tool_calls") or []:
                    call = calls.setdefault(part.get("index", 0), {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                    call["id"] = part.get("id") or call["id"]
                    for key in ("name", "arguments"):
                        call["function"][key] += (part.get("function") or {}).get(key) or ""
        return {"text": "".join(text), "tool_calls": [calls[k] for k in sorted(calls)]}, used
