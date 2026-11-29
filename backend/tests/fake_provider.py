"""A tiny local stand-in for an OpenAI-compatible vision API (POST /v1/chat/completions).

Two uses
  1. Tests: script exact responses/failures and inspect every request the app sent.
  2. Demo WITHOUT an AI key (to see the screens working):
         python -m tests.fake_provider            # listens on http://127.0.0.1:8099/v1
     then in backend/.env set
         AI_API_KEY=anything
         AI_API_BASE_URL=http://127.0.0.1:8099/v1
     and restart the app. It returns the same CANNED topics/questions for any image: it does NOT read
     your images. Remove those two settings to go back to a real provider.
"""
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CANNED_TOPICS = [
    {"unit": "Unit 1: Linear Data Structures", "name": "Stacks and Queues",
     "subtopics": ["Push/pop operations", "Circular queue"], "concepts": ["LIFO", "FIFO", "Overflow and underflow"]},
    {"unit": "Unit 1: Linear Data Structures", "name": "Linked Lists",
     "subtopics": ["Singly linked list", "Doubly linked list"], "concepts": ["Node", "Pointer", "Traversal"]},
    {"unit": "Unit 2: Sorting and Searching", "name": "Sorting algorithms",
     "subtopics": ["Bubble sort", "Merge sort", "Quick sort"], "concepts": ["Stability", "Time complexity"]},
    {"unit": "Unit 2: Sorting and Searching", "name": "Binary search",
     "subtopics": [], "concepts": ["Divide and conquer", "O(log n)"]},
]
CANNED_QUESTIONS = [
    {"text": "Which data structure follows the LIFO principle?\n(a) Queue (b) Stack (c) Tree (d) Graph",
     "topic": "Stacks and Queues", "difficulty": "easy", "image": 1},
    {"text": "What is the worst-case time complexity of quick sort?", "topic": "Sorting algorithms",
     "difficulty": "medium", "image": 1},
    {"text": "Explain how a node is deleted from a doubly linked list.", "topic": "Linked Lists",
     "difficulty": "hard", "image": 1},
]


def n_images(body: dict) -> int:
    parts = body["messages"][-1]["content"]
    return sum(1 for p in parts if isinstance(p, dict) and p.get("type") == "image_url")


def canned(body: dict):
    """Default responder for demos: picks syllabus or questions output from the system prompt."""
    n = n_images(body)
    images = [{"index": i, "readable": True, "reason": ""} for i in range(1, n + 1)]
    if "SYLLABUS" in body["messages"][0]["content"]:
        return ("json", {"images": images, "topics": CANNED_TOPICS})
    return ("json", {"images": images, "questions": CANNED_QUESTIONS,
                     "topics": [{"name": t["name"], "concepts": t["concepts"]} for t in CANNED_TOPICS]})


def _reply(content: str) -> dict:
    return {"id": "fake-1", "object": "chat.completion",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}]}


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # keep test output clean
        if self.server.verbose:
            sys.stderr.write("[fake-ai] " + (args[0] % args[1:]) + "\n")

    def _send(self, status: int, payload: dict):
        raw = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/v1/models":  # like Gemini's compatible endpoint: ids carry a "models/" prefix
            return self._send(200, {"object": "list", "data": [{"id": "models/fake-vision-1"}, {"id": "models/fake-text-1"}]})
        self._send(404, {"error": {"message": "no such endpoint"}})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.path != "/v1/chat/completions":
            return self._send(404, {"error": {"message": "no such endpoint"}})
        srv = self.server
        with srv.lock:
            srv.calls.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
            action = srv.script.pop(0) if srv.script else srv.default
        if callable(action):
            action = action(body)
        kind = action[0]
        if kind == "json":
            self._send(200, _reply(json.dumps(action[1])))
        elif kind == "raw":
            self._send(200, _reply(action[1]))
        elif kind == "status":
            self._send(action[1], {"error": {"message": action[2]}})
        elif kind == "sleep":
            time.sleep(action[1])
            try:
                self._send(200, _reply(json.dumps(action[2])))
            except OSError:  # client already gave up
                pass


class FakeProvider:
    def __init__(self, port: int = 0, default=("status", 500, "unexpected extra call"), verbose=False):
        self.server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
        self.server.daemon_threads = True
        self.server.lock = threading.Lock()
        self.server.script, self.server.calls = [], []
        self.server.default, self.server.verbose = default, verbose
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    @property
    def calls(self) -> list:
        return self.server.calls

    def reset(self, script=None):
        with self.server.lock:
            self.server.script = list(script or [])
            self.server.calls = []

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.server.shutdown()


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8099
    provider = FakeProvider(port=port, default=canned, verbose=True).start()
    print(f"Fake AI provider running at {provider.url}")
    print("Set AI_API_KEY=anything and AI_API_BASE_URL=" + provider.url + " in backend/.env. Ctrl+C to stop.")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        provider.stop()
