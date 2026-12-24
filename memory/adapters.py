"""Translate prompt hooks to events; never scan transcripts or inspect tool calls."""

import json
import os
import shlex
import sqlite3
import subprocess
import sys

from .core import BASE, Journal
from .extract import EXPLICIT, PRIVATE


def output(value):
    print(json.dumps(value, ensure_ascii=False), flush=True)


def worker(space):
    subprocess.Popen(
        [sys.executable, "-I", str(BASE / "run.py"), "--space", space, "drain"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
    )


def hook(space, source, auto, payload):
    if payload.get("hook_event_name") != "UserPromptSubmit" or payload.get("agent_id"):
        return
    raw = payload.get("prompt")
    if not isinstance(raw, str) or not raw.strip() or PRIVATE.match(raw):
        return
    active = bool(EXPLICIT.match(raw))
    if not active and (not auto or raw.lstrip().startswith(("/", "!"))):
        return
    try:
        event_id = payload.get("turn_id") or payload.get("prompt_id") or ""
        session = payload.get("session_id") or ""
        if not isinstance(session, str) or not isinstance(event_id, str):
            raise TypeError("invalid event")
        journal = Journal(space)
        res = journal.enqueue(
            raw,
            source=source,
            session=session,
            event_id=event_id,
            mode="explicit" if active else "auto",
        )
        if active:
            if "id" in res:
                journal.drain()
                reason = "✓ 已记录 · " + res["id"]
            else:
                reason = "该条已跳过，未写入"
        elif res["status"] == "queued":
            worker(space)
    except (TypeError, ValueError, OSError, sqlite3.Error):
        if not active:
            print("记忆入队失败或整理暂缓，请运行 sm status / drain", file=sys.stderr)
            return
        reason = "记录或导出异常，未执行正文。请检查 sm status / drain"
    if active:
        result = {"decision": "block", "reason": reason}
        if source == "claude":
            result["hookSpecificOutput"] = {
                "hookEventName": "UserPromptSubmit",
                "suppressOriginalPrompt": True,
            }
        output(result)


def config(space, agent, auto):
    cmd = [str(BASE / "sm"), "--space", space]
    mcp = {"command": cmd[0], "args": [*cmd[1:], "mcp", "--source", agent]}
    hookcmd = shlex.join(cmd + ["hook", agent] + (["--auto"] if auto else []))
    hooks = {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": hookcmd}]}]}
    return {"mcpServers": {"structured_memory": mcp}, "hooks": hooks}


def launch(space, agent, auto, args):
    cfg = config(space, agent, auto)
    server = cfg["mcpServers"]["structured_memory"]
    env = os.environ.copy()
    if agent == "pi":
        env.update(
            SM_SPACE=space, SM_AUTO="1" if auto else "0", SM_BIN=str(BASE / "sm")
        )
        opts = ["-e", str(BASE / "adapters/pi.ts")]
    elif agent == "claude":
        opts = [
            "--settings",
            json.dumps({"hooks": cfg["hooks"]}),
            "--mcp-config",
            json.dumps({"mcpServers": cfg["mcpServers"]}),
        ]
    elif agent == "codex":
        command = cfg["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
        opts = [
            "-c",
            "mcp_servers.structured_memory.command="
            + json.dumps(server["command"], ensure_ascii=False),
            "-c",
            "mcp_servers.structured_memory.args="
            + json.dumps(server["args"], ensure_ascii=False),
            "-c",
            "hooks.UserPromptSubmit=[{hooks=[{type='command', command="
            + json.dumps(command, ensure_ascii=False)
            + "}]}]",
        ]
    if auto:
        print(
            f"本次启动启用用户输入记录 · {space} · 以「私：」开头跳过 · 不采集回答与工具结果",
            file=sys.stderr,
        )
    if agent == "codex":
        print(
            "请在 /hooks 确认已信任本次 UserPromptSubmit，未启用前不要用「记：」发送操作性内容。",
            file=sys.stderr,
        )
    os.execvpe(agent, [agent, *opts, *args], env)
