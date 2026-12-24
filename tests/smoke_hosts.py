"""Opt-in native client check. Uses throwaway homes and a loopback model stub."""

import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

root = Path(__file__).resolve().parents[1]
received = []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        received.append(self.path)
        if "count_tokens" in self.path:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"input_tokens": 5}')
            return
        message = {
            "id": "msg_offline",
            "type": "message",
            "role": "assistant",
            "model": data.get("model", "dummy"),
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 0},
        }
        events = [
            {"type": "message_start", "message": message},
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "local-ok"},
            },
            {"type": "content_block_stop", "index": 0},
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                "usage": {"output_tokens": 1},
            },
            {"type": "message_stop"},
        ]
        if data.get("stream"):
            mime = "text/event-stream"
            body = "".join(
                "event: " + event["type"] + "\ndata: " + json.dumps(event) + "\n\n"
                for event in events
            )
        else:
            mime = "application/json"
            body = json.dumps(
                {
                    **message,
                    "content": [{"type": "text", "text": "local-ok"}],
                    "stop_reason": "end_turn",
                }
            )
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.end_headers()
        self.wfile.write(body.encode())


with (
    TemporaryDirectory() as temp,
    ThreadingHTTPServer(("127.0.0.1", 0), Handler) as srv,
):
    scratch = Path(temp)
    for d in ["pi", "codex", "claude", "work"]:
        (scratch / d).mkdir()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    env = {
        "PATH": os.environ["PATH"],
        "HOME": temp,
        "SM_HOME": str(scratch / "demo"),
        "CODEX_HOME": str(scratch / "codex"),
        "PI_CODING_AGENT_DIR": str(scratch / "pi"),
        "PI_OFFLINE": "1",
        "CLAUDE_CONFIG_DIR": str(scratch / "claude"),
        "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{srv.server_port}",
        "ANTHROPIC_API_KEY": "offline-dummy",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_AUTOUPDATER": "1",
    }

    def call(*args, text="", check=True):
        return subprocess.run(
            args,
            input=text,
            cwd=scratch / "work",
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=check,
        )

    sm = str(root / "sm")
    prefix = [sm, "--space", "trial"]

    def history():
        return json.loads(call(*prefix, "recall", "--history").stdout)

    cfg = json.loads(
        call(
            *prefix, "run", "codex", "--", "mcp", "get", "structured_memory", "--json"
        ).stdout
    )
    assert cfg["transport"]["command"] == sm
    print("Codex: per-launch MCP configuration recognized")
    call(
        "pi", "mcp", "add", "structured_memory", "--", *prefix, "mcp", "--source", "pi"
    )
    server = json.loads(call("pi", "mcp", "list", "--json").stdout)["servers"][0]
    assert server["state"] == "connected" and "memory_recall" in server["tools"]
    call(
        *prefix,
        "run",
        "pi",
        "--",
        "--offline",
        "--no-session",
        "--no-extensions",
        "--no-mcp",
        "--no-skills",
        "--no-context-files",
        "--no-approve",
        "-p",
        "记：@星河 下周五演示证据追溯，取消知识图谱展示。",
    )
    assert len(history()) == 1 and history()[0]["source"] == "pi"
    print("Pi: native explicit capture and MCP discovery")
    claude = (
        *prefix,
        "run",
        "claude",
        "--auto",
        "--",
        "-p",
        "--strict-mcp-config",
        "--no-session-persistence",
        "--tools",
        "",
    )
    result = call(*claude, text="记：@星河 明天验证本地部署", check=False)
    assert "已记录" in result.stdout + result.stderr and len(history()) == 2
    assert not received
    for text in [
        "@星河 下周三提交方案，合同好像需要额外验收。",
        "私：客户项目不能公开",
    ]:
        assert "local-ok" in call(*claude, text=text).stdout
    for _ in range(30):
        rows = history()
        if rows[0]["status"] == "ready" and len(rows) == 3:
            break
        time.sleep(0.1)
    assert len(rows) == 3 and len(received) == 2
    assert all(
        "不能公开" not in r["text"] and "local-ok" not in r["text"] for r in rows
    )
    assert [i["kind"] for i in rows[0]["items"]] == ["task", "question"]
    print(
        "Claude: explicit / normal / private. Three records shared across two clients."
    )
    srv.shutdown()
