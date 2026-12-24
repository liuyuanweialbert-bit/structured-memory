"""Read-only Obsidian projection. Captured text must not turn into embeds or tasks."""

import html
import re
from collections import defaultdict

from .extract import KINDS, STATES


def plain(text):
    text = html.escape(" ".join(text.splitlines()), quote=False)
    return re.sub(r"([\\\[\]*_`#|!])", r"\\\1", text)


def render(space, events):
    out = [
        f"# 结构化记忆 · {space}",
        "",
        "此页由本地记忆服务生成。请在记忆服务中纠正内容，个人批注另建笔记。",
        "",
    ]
    by_project = defaultdict(list)
    for e in events:
        if e["rating"] not in ("irrelevant", "wrong"):
            by_project[e["project"] or "未分项目"].append(e)
    for project, history in by_project.items():
        out.extend([f"## {project}", ""])
        tasks = []
        for e in history:
            if not e["superseded"]:
                for item in e["items"]:
                    if item["kind"] == "task":
                        tasks.append(
                            (item["due"] or "", plain(item["evidence"]), e["id"])
                        )
        if tasks:
            out += ["### 待办线索", ""]
            for due, text, uid in sorted(tasks, key=lambda t: t[0] or "9999"):
                out.append(f"- {due or '日期待定'} · {text} [[#^m-{uid}|来源]]")
            out.append("")
        out += ["### 项目时间线", ""]
        for e in history:
            status = " · 已被修订" if e["superseded"] else ""
            out.extend(
                [
                    f"**{e['stamp'][:16].replace('T', ' ')}** · {e['source']} · {'主动' if e['mode'] == 'explicit' else '自动'}{status} ^m-{e['id']}",
                    "",
                ]
            )
            if e["replaces"]:
                out.extend([f"修订自 [[#^m-{e['replaces']}|上一条记录]]", ""])
            for item in e["items"]:
                labels = " / ".join(
                    dict.fromkeys([KINDS[item["kind"]], STATES[item["state"]]])
                )
                dims = "、".join(item.get("dimensions", []))
                label = (dims + " · " if dims else "") + labels
                out.append(f"- {label} · {plain(item['evidence'])}")
            out.append("")
    return "\n".join(out) + "\n"
