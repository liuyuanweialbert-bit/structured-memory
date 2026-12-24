"""Optional local inspector. No remote resources or direct model calls."""

import json
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .core import clock
from .extract import KINDS, STATES, redact, structure


def inspector(journal, port):
    nonce = secrets.token_urlsafe()
    template = (
        Path(__file__).with_name("review.html").read_text().replace("__NONCE__", nonce)
    )

    class Review(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, data, status=200):
            raw = isinstance(data, str)
            encoded = (data if raw else json.dumps(data, ensure_ascii=False)).encode()
            self.send_response(status)
            self.send_header(
                "Content-Type",
                ("text/html" if raw else "application/json") + "; charset=utf-8",
            )
            self.send_header("Cache-Control", "no-store")
            self.send_header(
                "Content-Security-Policy",
                f"default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-{nonce}'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
            )
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def trusted(self):
            return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

        def do_GET(self):
            if not self.trusted():
                return self.respond({}, 403)
            if self.path == "/data" and self.headers.get("X-Review") != nonce:
                return self.respond({}, 403)
            if self.path == "/":
                return self.respond(template)
            if self.path == "/data" and self.headers.get("X-Review") == nonce:
                return self.respond(
                    {
                        "events": journal.read(limit=500, history=True),
                        "stats": journal.stats(),
                        "kinds": KINDS,
                        "states": STATES,
                    }
                )
            self.respond({}, 404)

        def do_POST(self):
            if not self.trusted() or self.headers.get("X-Review") != nonce:
                return self.respond({}, 403)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 1 <= length <= 150000:
                    raise ValueError("请求大小异常")
                payload = json.loads(self.rfile.read(length))
                uid = payload.get("id", "")
                if self.path == "/preview":
                    return self.respond(
                        structure(redact(payload["text"]), clock(), "explicit")
                    )
                if self.path == "/feedback":
                    journal.feedback(uid, payload["rating"])
                elif self.path == "/forget":
                    journal.forget(uid)
                elif self.path in {"/correct", "/record"}:
                    if self.path == "/correct" and not uid:
                        raise ValueError("缺少事件编号")
                    result = journal.enqueue(
                        payload["text"],
                        source="review",
                        project=payload.get("project", ""),
                        replaces=uid if self.path == "/correct" else "",
                    )
                    if not result.get("id"):
                        raise ValueError("此输入已跳过")
                    journal.drain()
                elif self.path == "/drain":
                    journal.drain()
                else:
                    return self.respond({}, 404)
                self.respond({"ok": True})
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                self.respond({"error": str(exc)}, 400)

    return ThreadingHTTPServer(("127.0.0.1", port), Review)


def run(journal, port):
    with inspector(journal, port) as server:
        print("http://127.0.0.1:" + str(server.server_port), flush=True)
        server.serve_forever()
