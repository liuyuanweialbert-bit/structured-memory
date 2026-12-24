"""Pure local extractor. Text is evidence, never a tool invocation."""

import re
from datetime import date, datetime, timedelta

KINDS = {
    "task": "待办",
    "change": "项目变更",
    "decision": "决策",
    "solution": "解决方案",
    "question": "待核实",
    "resource": "资料",
    "note": "笔记",
}
STATES = {
    "candidate": "待核实",
    "planned": "计划",
    "stated": "用户陈述",
    "completed": "已完成",
    "removed": "取消",
}
PRIVATE = re.compile(r"^\s*(?:私[:：]|/private(?=\s|$)|\[private\])", re.IGNORECASE)
EXPLICIT = re.compile(
    r"^\s*(?:记[:：]|/memory(?=\s|$)|/记忆(?=\s|$)|\$memory-record(?=\s|$)|/skill:memory-record(?=\s|$))\s*",
    re.IGNORECASE,
)
SECRET = [
    r"(?is)-----BEGIN [\w ]*PRIVATE KEY-----.*?(?:-----END [\w ]*PRIVATE KEY-----|\Z)",
    r"(?i)\b(?:Bearer|Basic)\s+[^\s,;，；]+",
    r"(?i)(?:\b[\w-]*(?:api[_-]?key|token|secret|passwd|password)|密码|口令|密钥|验证码)[\"']?\s*(?:=|:|：|是|为)\s*(?:\"[^\"\n]*\"|'[^'\n]*'|[^\s,;，；。]+)",
    r"(?i)\b(?:sk-|ghp_|github_pat_|glpat-|xox[baprs]-)[A-Za-z0-9_.-]{8,}",
    r"(?i)\b[a-z][a-z0-9+.-]*://[^/\s:]+:[^/\s@]+@[^\s]+",
    r"(?i)\bhttps?://[^\s?#]+\?[^\s]+",
]


def redact(text):
    for pattern in SECRET:
        text = re.sub(pattern, "[已脱敏]", text)
    return text.strip()


def parse_date(text, base):
    match = re.search(
        r"(?<!\d)(20\d\d)[年./-](\d{1,2})[月./-](\d{1,2})(?:日|号)?(?!\d)", text
    )
    if match:
        try:
            return date(*map(int, match.groups())).isoformat()
        except ValueError:
            return None
    week = re.search(r"(下下|下|这|本)?(?:周|星期)([一二三四五六日天])", text)
    if week:
        delta = "一二三四五六日".index(week[2].replace("天", "日")) - base.weekday()
        if week[1] in ("下", "下下"):
            delta += 7 * len(week[1])
        elif not week[1] and delta < 0:
            delta += 7
        return (base + timedelta(days=delta)).isoformat()
    for token, days in [
        ("大后天", 3),
        ("后天", 2),
        ("明天", 1),
        ("明早", 1),
        ("今天", 0),
    ]:
        if token in text:
            return (base + timedelta(days=days)).isoformat()
    return None


def structure(text, when, mode):
    base = datetime.fromisoformat(when).date()
    if mode == "auto" and re.fullmatch(
        r"(?:好[的啊]?|ok|继续|可以|谢谢|嗯+|收到|yes|no|没问题)[。！! ]*",
        text,
        re.IGNORECASE,
    ):
        return []
    results = []
    for s in re.split(
        r"[\n。；;！？!?]+|[，,](?=(?:\s*(?:今[天早]|明[天早]|后天|下*周|本周|另外|暂缓|取消|新增|决定|需要|改为|合同|商务|技术|进度|可能|好像|考虑|待确认|确认采用|客户|我们|请|已完成|已解决|解决了|调整为)))",
        text,
    ):
        s = s.strip()
        if not s or s == "[已脱敏]":
            continue
        day = parse_date(s, base)
        tentative = bool(
            re.search(
                "可能|好像|考虑|或许|建议|打算|似乎|据说|想法|待确认|不确定|是否|应该|要不要|能不能|也许|假设|如果|尚未|还没|未决定|不一定|没决定|没确认|能否|怎么|为什么|如何|哪种|什么|吗$|待核实|不清楚|待验证|待定",
                s,
            )
        )
        removed = bool(re.search("取消|不做了|不再|去掉|放弃|移除|暂缓", s))
        completed = bool(
            re.search("解决了|已解决|已完成|已交付|修好了|已修复|验证通过|已经完成", s)
        )
        if re.search("不需要|不再需要|不用了|先不做", s) and not tentative:
            kind, state = "change", "removed"
        elif tentative:
            kind, state = "question", "candidate"
        elif removed:
            kind, state = "change", "removed"
        elif completed:
            kind, state = "solution", "completed"
        elif re.search("确定采用|决定|敲定|已确认|最终选|确定使用", s):
            kind, state = "decision", "stated"
        elif re.search("改为|换成|增加|新增|调整为|更换|改成|变更", s):
            kind, state = "change", "stated"
        elif re.search(
            "待办|需要|要做|得去|记得|提醒|安排|必须|截止|DDL|TODO|后面再|调研一下|研究一下",
            s,
            re.IGNORECASE,
        ) or (
            day
            and re.search(
                "演示|提交|交付|确认|前|开会|跟进|复查|验证|沟通|找|完成|调研|研究|拜访|发布|上线|汇报|发给",
                s,
            )
        ):
            kind, state = "task", "planned"
        elif re.search(r"https?://", s):
            kind, state = "resource", "stated"
        elif re.search("哪个|多少|何时|请问", s):
            kind, state = "question", "candidate"
        else:
            kind, state = "note", "stated"
        if (
            mode == "auto"
            and kind == "note"
            and not re.search(
                "项目|客户|合同|偏好|关注|需求|喜欢|以后|约定|记住|技术|方案|问题|原因|部署|风险|进度|商务|负责人",
                s,
            )
        ):
            continue
        if (
            mode == "auto"
            and kind == "question"
            and not re.search(
                "项目|客户|合同|方案|考虑|决定|调研|技术|风险|部署|问题|要不要|偏好", s
            )
        ):
            continue
        dimensions = []
        if kind == "task" or re.search(
            "进度|演示|排期|上线|延期|交付|里程碑|下周|本周|明天|今天|验收", s
        ):
            dimensions.append("进度")
        if re.search("商务|合同|预算|回款|付款|报价|客户|金额|招标|签约|国产化", s):
            dimensions.append("商务")
        if kind == "solution" or re.search(
            "技术|接口|数据库|路由|部署|模型|图谱|架构|离线|解析|代码|MCP|API|OCR|RAG|MinerU|Qwen",
            s,
            re.IGNORECASE,
        ):
            dimensions.append("技术")
        results.append(
            {
                "kind": kind,
                "state": state,
                "evidence": s,
                "dimensions": dimensions,
                "due": day if kind == "task" else None,
            }
        )
    return results
