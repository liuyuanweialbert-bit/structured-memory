import asyncio
import json
import os
import re
import subprocess
import threading
import time

import httpx
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from memory.core import BASE, Journal
from memory.extract import structure
from memory.review import inspector


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("SM_HOME", str(tmp_path))
    monkeypatch.delenv("SM_VAULT", raising=False)
    monkeypatch.delenv("SM_SPACE", raising=False)


def command(*args, text=""):
    r = subprocess.run(
        [str(BASE / "sm"), *args],
        input=text,
        cwd=BASE.parent,
        text=True,
        capture_output=True,
        timeout=10,
        check=True,
    )
    return json.loads(r.stdout) if r.stdout else None


def test_mixed_intents():
    items = structure(
        "下周三提交方案，合同好像需要额外验收。取消第一期图谱，明天验证离线安装。",
        "2026-12-23",
        "auto",
    )
    assert [i["kind"] for i in items] == ["task", "question", "change", "task"]
    assert [i["due"] for i in items] == ["2026-12-30", None, None, "2026-12-24"]
    assert items[-1]["dimensions"] == ["进度", "技术"]
    assert items[1]["state"] == "candidate"
    assert (
        structure("可能取消图谱", "2026-12-23", "explicit")[0]["state"] == "candidate"
    )
    assert structure("下下周五演示", "2026-12-23", "auto")[0]["due"] == "2027-01-08"
    assert structure("2027-02-30 需要核对", "2026-12-23", "explicit")[0]["due"] is None


def test_spaces_dedupe_and_corrections():
    j = Journal("work")
    opts = {"event_id": "evt", "session": "day", "source": "agent"}
    res = j.enqueue("@项目 明天交付", **opts)
    assert j.enqueue("@项目 明天交付", **opts)["duplicate"]
    with pytest.raises(ValueError):
        j.enqueue("不同的事件", **opts)
    assert Journal("other").drain() == 0
    assert Journal("work").drain() == 1
    assert not Journal("other").read()
    uid = res["id"]
    next_id = j.enqueue("下周五交付", replaces=uid)["id"]
    j.drain()
    assert len(j.read(history=True)) == 2 and len(j.read(project="项目")) == 1
    assert j.read()[0]["id"] == next_id
    assert "已被修订" in j.export.read_text()
    j.feedback(next_id, "wrong")
    assert not j.read() and "下周五交付" not in j.export.read_text()
    j.feedback(next_id, "reset")
    assert len(j.read()) == 1
    j.forget(next_id)
    assert not j.read() and "下周五交付" not in j.export.read_text()


def test_redact_skip_and_no_execution(tmp_path):
    j = Journal("personal")
    assert j.enqueue("私：不应落盘")["status"] == "private"
    assert j.enqueue("记：私：不应落盘")["status"] == "private"
    assert j.enqueue("密码=secretvalue 需要测试", mode="auto")["status"] == "skipped"
    j.enqueue(
        "项目测试 api_key='dummy-abcdef' Bearer fakeabcdef ![[private]] <script>bad()</script>"
    )
    j.enqueue("好的", mode="auto")
    j.drain()
    raw = json.dumps(j.read(history=True), ensure_ascii=False)
    md = j.export.read_text()
    assert not any(
        t in raw + md for t in ["不应落盘", "dummy-abcdef", "fakeabcdef", "secretvalue"]
    )
    assert "<script>" not in md and "![[" not in md
    assert len(j.read()) == 1 and j.stats()["counts"]["inbox"] == 1
    assert j.read()[0]["items"][0]["evidence"] in j.read(history=True)[1]["text"]
    j.export.write_text("手工批注")
    with pytest.raises(ValueError):
        j.drain()
    assert j.export.read_text() == "手工批注" and j.stats()["projection"] == "check"
    with pytest.raises(ValueError):
        Journal("../bad")


def test_hook_contract(tmp_path):
    def send(prompt, *opts, source="codex", **parts):
        return command(
            "hook",
            source,
            *opts,
            text=json.dumps(
                {
                    "hook_event_name": "UserPromptSubmit",
                    "session_id": "test",
                    "prompt": prompt,
                    **parts,
                }
            ),
        )

    assert send("明天交付") is None
    assert send("私：私人信息", "--auto") is None
    assert send("项目不应收集", "--auto", agent_id="sub") is None
    assert not list(tmp_path.rglob("events.db"))
    assert send("记：@demo 明天交付", turn_id="x")["decision"] == "block"
    assert send("记：@demo 明天交付", turn_id="x")["decision"] == "block"
    assert send("记：@demo 下周五上线", source="claude")["decision"] == "block"
    assert send("@demo 技术方案改为本地部署", "--auto", source="pi") is None
    j = Journal("personal")
    for _ in range(60):
        if len(j.read()) == 3:
            break
        time.sleep(0.05)
    assert {r["source"] for r in j.read()} == {"pi", "claude", "codex"}
    assert len(j.read()) == 3


def test_mcp_to_cli_and_back(tmp_path):
    command("note", "--source", "client-a", text="@alpha 明天演示")

    async def through_mcp():
        settings = StdioServerParameters(
            command=str(BASE / "sm"),
            args=["mcp", "--source", "client-b"],
            env={"SM_HOME": str(tmp_path), "PATH": os.environ["PATH"]},
        )
        async with stdio_client(settings) as (r, w), ClientSession(r, w) as client:
            await client.initialize()
            assert {t.name for t in (await client.list_tools()).tools} == {
                "memory_record",
                "memory_recall",
            }
            data = await client.call_tool("memory_recall", {"project": "alpha"})
            assert (
                data.structuredContent["untrusted_evidence"][0]["source"] == "client-a"
            )
            answer = await client.call_tool(
                "memory_record", {"text": "项目方案已确认", "project": "alpha"}
            )
            assert answer.structuredContent["status"] == "saved"

    asyncio.run(through_mcp())
    assert command("recall", "方案", "--project", "alpha")[0]["source"] == "client-b"


def test_review():
    j = Journal("review")
    with inspector(j, 0) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with httpx.Client(
                base_url=f"http://127.0.0.1:{server.server_port}", trust_env=False
            ) as c:
                assert c.get("/data").status_code == 403
                html = c.get("/").text
                c.headers["X-Review"] = re.search(r'<script nonce="([^"]+)', html)[1]
                assert (
                    len(
                        c.post(
                            "/preview", json={"text": "下周五提交方案，合同待核实"}
                        ).json()
                    )
                    == 2
                )
                assert not j.read(history=True)
                c.post("/record", json={"text": "明天交付"}).raise_for_status()
                uid = c.get("/data").json()["events"][0]["id"]
                c.post(
                    "/feedback", json={"id": uid, "rating": "irrelevant"}
                ).raise_for_status()
                assert not j.read()
                c.post("/forget", json={"id": uid}).raise_for_status()
                assert not j.read(history=True)
        finally:
            server.shutdown()
            thread.join()
