import argparse
import json
import os
import sys

from .adapters import config, hook, launch, output, worker
from .core import Journal, clean_name


def main():
    p = argparse.ArgumentParser(description="本地结构化记忆 · 不执行输入中的请求")
    p.add_argument("--space", default=os.getenv("SM_SPACE", "personal"))
    sub = p.add_subparsers(dest="cmd", required=True)
    for cmd in (
        "note",
        "capture",
        "mcp",
        "hook",
        "config",
        "run",
        "recall",
        "feedback",
        "correct",
        "forget",
        "status",
        "drain",
        "review",
    ):
        a = sub.add_parser(cmd)
        if cmd in ("config", "run", "hook"):
            a.add_argument("agent", choices=["pi", "codex", "claude"])
            a.add_argument("--auto", action="store_true")
        if cmd in ("note", "mcp"):
            a.add_argument("--source", default="mcp" if cmd == "mcp" else "cli")
        if cmd in ("note", "recall"):
            a.add_argument("--project", default="")
        if cmd in ("correct", "feedback", "forget"):
            a.add_argument("id")
        if cmd == "feedback":
            a.add_argument("rating", choices=["useful", "wrong", "irrelevant", "reset"])
        if cmd == "recall":
            a.add_argument("query", nargs="?", default="")
            a.add_argument("--history", action="store_true")
            a.add_argument("--limit", type=int, default=20)
        if cmd == "note":
            a.add_argument("--event-id", default="")
        if cmd == "review":
            a.add_argument("--port", type=int, default=8769)
    argv = sys.argv[1:]
    passthrough = []
    if "--" in argv:
        i = argv.index("--")
        argv, passthrough = argv[:i], argv[i + 1 :]
    a = p.parse_args(argv)
    if passthrough and a.cmd != "run":
        p.error("-- 仅用于 run")
    try:
        space = clean_name(a.space)
        if a.cmd == "hook":
            hook(space, a.agent, a.auto, json.load(sys.stdin))
            return
        if a.cmd == "config":
            output(config(space, a.agent, a.auto))
            return
        if a.cmd == "run":
            launch(space, a.agent, a.auto, passthrough)
            return
        j = Journal(space)
        if a.cmd == "mcp":
            from .mcp_server import serve

            serve(j, clean_name(a.source))
        elif a.cmd == "capture":
            event = json.load(sys.stdin)
            if (
                not isinstance(event, dict)
                or set(event)
                - {"text", "source", "project", "session", "event_id", "mode"}
                or not all(isinstance(v, str) for v in event.values())
                or not event.get("text")
            ):
                raise ValueError("输入需为用户文本事件 JSON")
            result = j.enqueue(**{"source": "adapter", "mode": "auto", **event})
            if result["status"] == "queued":
                worker(space)
            output(result)
        elif a.cmd in ("note", "correct"):
            fields = (
                {"project": a.project, "source": a.source, "event_id": a.event_id}
                if a.cmd == "note"
                else {"replaces": a.id, "source": "correction"}
            )
            result = j.enqueue(sys.stdin.read().strip(), **fields)
            if result["status"] == "queued":
                j.drain()
                result["status"] = "saved"
            output(result)
        elif a.cmd == "recall":
            output(j.read(a.query, a.project, a.limit, a.history))
        elif a.cmd == "status":
            output(j.stats())
        elif a.cmd == "drain":
            output({"processed": j.drain()})
        elif a.cmd == "forget":
            j.forget(a.id)
            output({"forgotten": a.id})
        elif a.cmd == "feedback":
            j.feedback(a.id, a.rating)
            output({"id": a.id, "rating": a.rating})
        elif a.cmd == "review":
            from .review import run

            run(j, a.port)
    except (ValueError, KeyError, OSError) as exc:
        print(f"操作未完成 · {exc}", file=sys.stderr)
        return 1
