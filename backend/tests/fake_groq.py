"""Stand-in for Groq on this computer. Records every request exactly as received.

Also runs on its own for the browser tests: python fake_groq.py PORT
"""
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODELS = ["openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b"]
POSITIVE = {"lung nodule or mass", "fluid beside the lung", "bleeding", "focal liver lesion", "cyst or mass in the kidney"}


class FakeGroq:
    def __init__(self, port=0):
        self.bodies, self.headers = [], []
        self.overrides = []  # (status, headers, body bytes) answered before anything else.
        self.answers = []  # Structured answers used before the default ones.
        self.script = None  # Function of the messages that returns text or a (tool, arguments) pair.
        self.delay = 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def reply(self, status, body, headers=None):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                for name, value in {"Content-Type": "application/json", "Content-Length": str(len(data)), **(headers or {})}.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                fake.headers.append(dict(self.headers))
                self.reply(200, {"data": [{"id": m, "active": True} for m in MODELS]})

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                fake.bodies.append(raw)
                fake.headers.append(dict(self.headers))
                time.sleep(fake.delay)
                if fake.overrides:
                    status, headers, body = fake.overrides.pop(0)
                    return self.reply(status, body, headers)
                request = json.loads(raw)
                if "response_format" in request:
                    content = fake.answers.pop(0) if fake.answers else structured(request["response_format"]["json_schema"]["schema"])
                    return self.reply(200, {"choices": [{"message": {"content": content if isinstance(content, str) else json.dumps(content)}}], "usage": {"total_tokens": 2500}})
                answer = (fake.script or conversation)(request["messages"])
                if not request.get("stream"):
                    return self.reply(200, {"choices": [{"message": {"content": answer}}], "usage": {"total_tokens": 900}})
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "close")
                self.end_headers()
                if isinstance(answer, tuple):
                    name, arguments = answer
                    text = json.dumps(arguments)
                    parts = [{"tool_calls": [{"index": 0, "id": f"call_{len(fake.bodies)}", "function": {"name": name, "arguments": text[:4]}}]},
                             {"tool_calls": [{"index": 0, "function": {"arguments": text[4:]}}]}]
                else:
                    parts = [{"content": word + " "} for word in answer.split()]
                for part in parts:
                    self.event({"choices": [{"delta": part}]})
                self.event({"choices": [{"delta": {}}], "x_groq": {"usage": {"total_tokens": 1200}}})
                self.wfile.write(b"data: [DONE]\n\n")
                self.close_connection = True

            def event(self, value):
                self.wfile.write(f"data: {json.dumps(value)}\n\n".encode())
                self.wfile.flush()

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/openai/v1"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def structured(schema):
    properties = schema["properties"]
    if "closest" in properties:
        choices = properties["closest"]["enum"]
        return {"description": "A round, dense spot with a smooth edge.", "closest": next(c for c in choices if c in POSITIVE), "certainty": "high"}
    if "observations" in properties:
        # The middle panel of a three by three sheet.
        return {"observations": [{"category": "calcification", "description": "A small bright dot.", "box": [450, 450, 520, 520]}]}
    return {"description": "A synthetic picture.", **{name: "present" for name in properties if name != "description"}}


def conversation(messages):
    """Just enough behaviour to drive the interface: act, then repeat what the viewer reported."""
    last = messages[-1]
    if last["role"] == "tool":
        result = json.loads(last["content"])
        if result.get("findings"):
            return ("show_finding", {"finding": result["findings"][0]["id"]})
        return ("Done: " if result["ok"] else "That did not work: ") + result.get("message", result.get("vision_model_says", ""))
    text = str(last["content"]).split("[Viewer:")[0].lower()
    if "coronal" in text:
        return ("set_view", {"view": "coronal"})
    if "lung" in text:
        return ("set_window", {"preset": "lung"})
    if "finding" in text:
        return ("get_findings", {})
    if "slice" in text:
        return ("go_to_slice", {"number": int("".join(c for c in text if c.isdigit()) or 1)})
    return "Hello from the test server."


if __name__ == "__main__":
    fake = FakeGroq(int(sys.argv[1]))
    print("Fake Groq ready", flush=True)
    threading.Event().wait()
