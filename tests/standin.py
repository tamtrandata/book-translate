"""A local server shaped like the OpenAI-style chat API and OpenRouter's model list.

It stands in for the paid services in tests and journeys. It does not translate: it turns
each English word into a Vietnamese syllable chosen by hash, keeping punctuation, numbers and
placeholders, so layout, cache, checks and cost handling run through the real code with
output that is clearly not English. It proves host behaviour, not a real model's quality.
"""

from __future__ import annotations

import hashlib
import json
import time
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SYLLABLES = ("của là và những được trong một cho không với người này đã các có để khi nên rất "
             "mình họ bởi nhưng thì mà cũng như về sau ông bà cô cậu nhà trời đất nước lúc đây "
             "ấy nào hơn đến ra lại vào trên dưới nữa còn chỉ sẽ phải đều bao giờ nói thấy").split()
TOKEN = re.compile(r"\{\s*(?:v|cut)\s*\d+\s*\}|<\s*style\s+id\s*=\s*'\s*\d+\s*'\s*>|<\s*/\s*style\s*>|[^\W\d_]+|\d[\d.,]*|\s+|.", re.S)
KEEP_CAPITALISED = re.compile(r"^[A-Z][a-z]+$")


CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uff66-\uff9f]+")


def _cjk_to_syllables(run: str) -> str:
    """One syllable per two characters: Vietnamese comes out about 2.5x as long as Chinese or Japanese."""
    return " ".join(SYLLABLES[int(hashlib.sha256(run[i:i + 2].encode()).hexdigest(), 16) % len(SYLLABLES)]
                    for i in range(0, len(run), 2)) + " "


def pseudo_vi(text: str, keep: set[str] = frozenset(), formulas: tuple[str, ...] = ()) -> str:
    """Formulas the prompt asks to copy are copied, as a model told to do so would."""
    text = CJK.sub(lambda m: _cjk_to_syllables(m.group(0)), text)
    out = []
    token = re.compile("|".join([re.escape(f) for f in sorted(formulas, key=len, reverse=True)] + [TOKEN.pattern]), re.S) \
        if formulas else TOKEN
    for m in token.finditer(text):
        t = m.group(0)
        if t in formulas:
            out.append(t)
        elif t.isalpha() and t.isascii():
            if t in keep:
                out.append(t)
            else:
                s = SYLLABLES[int(hashlib.sha256(t.lower().encode()).hexdigest(), 16) % len(SYLLABLES)]
                out.append(s.capitalize() if t[0].isupper() else s)
        else:
            out.append(t)
    return "".join(out)


class StandIn:
    def __init__(self, models: dict | None = None):
        self.requests: list[dict] = []
        self.valid_key: str | None = None  # when set, the account endpoints refuse any other key
        self.fail_next: list[int] = []  # HTTP status codes to return for the next calls, in order
        self.delay = 0.0
        self.models = models or {"data": []}
        self.models_fail = 0  # how many next /models reads answer HTTP 503
        self.keep_words: set[str] = set()
        self.drop_digits_until_retry = False
        self.rewrite_formulas = 0  # how many next answers translate the words inside formulas instead of copying them
        self.never_fix = False
        self._lock = threading.Lock()
        standin = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # keep test output quiet
                pass

            def _send(self, code, payload):
                body = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path.endswith(("/user/balance", "/key")):
                    # DeepSeek's balance and OpenRouter's key endpoints, which the Test button asks.
                    if standin.valid_key and self.headers.get("Authorization") != f"Bearer {standin.valid_key}":
                        self._send(401, {"error": "invalid key"})
                    else:
                        self._send(200, {"data": {}})
                elif self.path.endswith("/models"):
                    if standin.models_fail:
                        standin.models_fail -= 1
                        self._send(503, {"error": "injected"})
                    else:
                        self._send(200, standin.models)
                else:
                    self._send(404, {})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                with standin._lock:
                    standin.requests.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
                    status = standin.fail_next.pop(0) if standin.fail_next else 200
                time.sleep(standin.delay)
                if status != 200:
                    return self._send(status, {"error": "injected"})
                user = body["messages"][-1]["content"]
                labels = re.search(r"<labels>\n(.*?)\n</labels>", user, re.S)
                m = re.search(r"<translate>\n(.*?)\n</translate>", user, re.S)
                if labels:
                    lines = [line.split(". ", 1) for line in labels.group(1).splitlines()]
                    answer = "\n".join(f"{n}. {pseudo_vi(text, standin.keep_words)}" for n, text in lines)
                elif m:
                    asked = re.search(r"<formulas>\n.*?: (.*?)\n</formulas>", user, re.S)
                    formulas = tuple(asked.group(1).split(", ")) if asked else ()
                    with standin._lock:
                        rewrite = standin.rewrite_formulas > 0 and bool(formulas)
                        standin.rewrite_formulas -= rewrite
                    answer = pseudo_vi(m.group(1), standin.keep_words, () if rewrite else formulas)
                    retry = "previous answer had problems" in user
                    if standin.drop_digits_until_retry and (not retry or standin.never_fix):
                        answer = re.sub(r"\d+", "", answer)
                elif "glossary" in body["messages"][0]["content"].lower():
                    answer = json.dumps({"entries": [
                        {"source": "Alice", "target": "Alice", "kind": "name"},
                        {"source": "White Rabbit", "target": "Thỏ Trắng", "kind": "name"},
                        {"source": "Alice to the Rabbit", "target": "cô / bác", "kind": "address"}]})
                else:
                    answer = "ok"
                n_in = sum(len(x["content"]) for x in body["messages"]) // 4
                self._send(200, {"choices": [{"message": {"content": answer}}],
                                 "usage": {"prompt_tokens": n_in, "completion_tokens": len(answer) // 4}})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    def chat_requests(self):
        return [r for r in self.requests if r["path"].endswith("/chat/completions")]
