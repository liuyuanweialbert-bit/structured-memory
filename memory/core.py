"""Only this module knows the journal schema. All adapters use the same API."""

import json
import os
import re
import sqlite3
import tempfile
import tomllib
from contextlib import contextmanager
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from .extract import EXPLICIT, PRIVATE, redact, structure

BASE = Path(__file__).resolve().parents[1]


def clock():
    return datetime.now().astimezone().isoformat(timespec="microseconds")


def identity(s):
    return sha256(s.encode()).hexdigest()


def clean_name(value):
    if not re.fullmatch(r"[\w-]{1,64}", value) or redact(value) != value:
        raise ValueError("名称只能含中英文、数字、下划线和连字符")
    return value


def paths():
    local = BASE / "memory.local.toml"
    cfg = (
        tomllib.loads(local.read_text())
        if local.exists() and not os.getenv("SM_HOME")
        else {}
    )
    home = (
        Path(os.environ.get("SM_HOME", Path.home() / ".local/share/structured-memory"))
        .expanduser()
        .resolve()
    )
    vault = Path(os.getenv("SM_VAULT") or cfg.get("vault", home / "vault")).expanduser()
    if not vault.is_absolute():
        vault = BASE / vault
    vault = vault.resolve()
    return home, vault


SCHEMA = """
CREATE TABLE IF NOT EXISTS events(
 id TEXT PRIMARY KEY, source TEXT NOT NULL, origin TEXT UNIQUE,
 session TEXT, project TEXT, mode TEXT, stamp TEXT, text TEXT,
 status TEXT NOT NULL DEFAULT 'queued', items TEXT NOT NULL DEFAULT '[]',
 rating TEXT, replaces TEXT, superseded TEXT
);
CREATE INDEX IF NOT EXISTS pending ON events(status,stamp);
CREATE INDEX IF NOT EXISTS timeline ON events(project,stamp);
CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY,value TEXT);
"""


class Journal:
    def __init__(self, space):
        self.space = clean_name(space).casefold()
        home, vault = paths()
        self.home = home / self.space
        if self.home.is_symlink():
            raise ValueError("记忆目录不可为符号链接")
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.dbfile = self.home / "events.db"
        self.export = vault / "结构化记忆" / (self.space + ".md")
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.dbfile, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA secure_delete=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def enqueue(
        self,
        text,
        *,
        source="cli",
        session="",
        event_id="",
        project="",
        mode="explicit",
        replaces="",
    ):
        if not isinstance(text, str) or not text.strip():
            raise ValueError("请提供要记录的文字")
        if PRIVATE.match(text):
            return {"status": "private"}
        if mode not in ("explicit", "auto"):
            raise ValueError("未知记录模式")
        if len(text) > 32000:
            raise ValueError("单次最多 32000 字符")
        clean_name(source)
        raw = EXPLICIT.sub("", text)
        if PRIVATE.match(raw):
            return {"status": "private"}
        text = redact(raw)
        if mode == "auto" and text != raw.strip():
            return {"status": "skipped"}
        if not text or text == "[已脱敏]":
            return {"status": "skipped"}
        match = re.match(r"^@([\w-]{1,64})(?:\s+|[：:])", text)
        if match and not project:
            project = match[1]
        project = clean_name(project) if project else ""
        session = identity(source + "\n" + session)[:20] if session else ""
        origin = identity(json.dumps([source, session, event_id])) if event_id else None
        uid = uuid4().hex[:16]
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if origin:
                seen = db.execute(
                    "SELECT * FROM events WHERE origin=?", (origin,)
                ).fetchone()
                if seen:
                    if (seen["text"], seen["project"], seen["mode"]) != (
                        text,
                        project,
                        mode,
                    ):
                        raise ValueError("事件号重复且内容不同")
                    return {
                        "id": seen["id"],
                        "status": seen["status"],
                        "duplicate": True,
                    }
            if replaces:
                old = db.execute(
                    "SELECT * FROM events WHERE id=?", (replaces,)
                ).fetchone()
                if not old or old["superseded"]:
                    raise ValueError("原记录不存在或已修订")
                project = project or old["project"]
                db.execute("UPDATE events SET superseded=? WHERE id=?", (uid, replaces))
            db.execute(
                "INSERT INTO events(id,source,session,origin,project,mode,stamp,text,replaces) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    uid,
                    source,
                    session,
                    origin,
                    project,
                    mode,
                    clock(),
                    text,
                    replaces or None,
                ),
            )
        return {"id": uid, "status": "queued"}

    def drain(self):
        count = 0
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute(
                "SELECT * FROM events WHERE status='queued' ORDER BY stamp"
            ).fetchall()
            for row in rows:
                items = structure(row["text"], row["stamp"], row["mode"])
                status = "ready" if items else "inbox"
                db.execute(
                    "UPDATE events SET status=?,items=? WHERE id=?",
                    (status, json.dumps(items, ensure_ascii=False), row["id"]),
                )
                count += 1
        self.write_vault()
        return count

    def read(self, query="", project="", limit=30, history=False):
        clauses = []
        args = []
        if not history:
            clauses.append(
                "status='ready' AND superseded IS NULL AND coalesce(rating,'') NOT IN ('wrong','irrelevant')"
            )
        if project:
            clauses.append("project=?")
            args.append(project)
        for word in query.lower().split()[:12]:
            clauses.append("instr(lower(project||' '||items),?)>0")
            args.append(word)
        where = " AND ".join(clauses) or "1=1"
        with self.db() as db:
            rows = db.execute(
                "SELECT * FROM events WHERE " + where + " ORDER BY stamp DESC LIMIT ?",
                (*args, max(1, min(limit, 500))),
            ).fetchall()
        return [self.public(r, history) for r in rows]

    @staticmethod
    def public(row, raw=False):
        d = {
            k: row[k]
            for k in (
                "id",
                "source",
                "mode",
                "project",
                "stamp",
                "rating",
                "status",
                "replaces",
                "superseded",
            )
        }
        d["items"] = json.loads(row["items"])
        if raw:
            d["text"] = row["text"]
        return d

    def feedback(self, uid, rating):
        if rating not in ("useful", "wrong", "irrelevant", "reset"):
            raise ValueError("无效反馈")
        with self.db() as db:
            if not db.execute(
                "UPDATE events SET rating=? WHERE id=?",
                (None if rating == "reset" else rating, uid),
            ).rowcount:
                raise ValueError("记录不存在")
        self.write_vault()

    def forget(self, uid):
        with self.db() as db:
            if not db.execute("DELETE FROM events WHERE id=?", (uid,)).rowcount:
                raise ValueError("记录不存在")
            db.execute("UPDATE events SET replaces=NULL WHERE replaces=?", (uid,))
        self.write_vault()

    def stats(self):
        with self.db() as db:
            previous = db.execute(
                "SELECT value FROM metadata WHERE key='export'"
            ).fetchone()
            projection = "empty"
            if previous:
                projection = (
                    "ok"
                    if self.export.exists()
                    and not self.export.is_symlink()
                    and identity(self.export.read_text()) == previous[0]
                    else "check"
                )
            elif self.export.exists():
                projection = "check"
            return {
                "space": self.space,
                "projection": projection,
                "vault": str(self.export),
                "counts": dict(
                    db.execute("SELECT status,count(*) FROM events GROUP BY status")
                ),
                "feedback": dict(
                    db.execute(
                        "SELECT rating,count(*) FROM events WHERE rating IS NOT NULL GROUP BY rating"
                    )
                ),
            }

    def write_vault(self):
        from .markdown import render

        # Serialize projections across parallel CLI / hook / MCP processes.
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute(
                "SELECT * FROM events WHERE status='ready' ORDER BY stamp DESC"
            ).fetchall()
            out = self.export
            if not rows and not out.exists():
                return
            data = render(self.space, [self.public(x, True) for x in rows])
            prev = db.execute(
                "SELECT value FROM metadata WHERE key='export'"
            ).fetchone()
            if out.is_symlink() or out.parent.is_symlink():
                raise ValueError("拒绝写入符号链接")
            if out.exists():
                current = out.read_text()
                if current == data:
                    db.execute(
                        "INSERT OR REPLACE INTO metadata VALUES ('export',?)",
                        (identity(data),),
                    )
                    return
                if not prev or identity(current) != prev[0]:
                    raise ValueError(
                        "记忆页有人工修改，已保留；请先移走该文件，再执行 drain"
                    )
            out.parent.mkdir(exist_ok=True, parents=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                dir=out.parent,
                delete=False,
                prefix=".memory-",
                encoding="utf8",
            ) as f:
                tmp = Path(f.name)
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            try:
                os.replace(tmp, out)
            finally:
                tmp.unlink(missing_ok=True)
            db.execute(
                "INSERT OR REPLACE INTO metadata VALUES ('export',?)", (identity(data),)
            )
