"""Workspace-local, content-addressed exercise receipts. Reads never create a store."""

import json
import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime

from .lab_notebook import canonical, digest, require_ref
from .practice_inputs import PracticeInputError

SCHEMA = "finathink.practice.v1"


def _location(app):
    db = app.artifact_root / "research-practice.sqlite3"
    if db.is_symlink():
        raise PracticeInputError("练习档案的存储位置无法校验，请检查工作区。")
    return db, digest([app.config.principal_id, app.config.session_id])


def write_practice(app, item):
    ref = digest(item)
    payload = canonical(item)
    if len(payload.encode("utf-8")) > 2_000_000:
        raise PracticeInputError("本次练习的明细超过可保存大小，请缩小表格区间。")
    db, scope = _location(app)
    os.close(os.open(db, os.O_CREAT | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600))
    with closing(sqlite3.connect(db, timeout=8)) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS practices (scope TEXT NOT NULL, ref TEXT NOT NULL,
                     stored_at TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(scope,ref))""")
        conn.execute("INSERT OR IGNORE INTO practices VALUES(?,?,?,?)",
                     (scope, ref, datetime.now(UTC).isoformat(), payload))
        saved = conn.execute("SELECT payload FROM practices WHERE scope=? AND ref=?", (scope, ref)).fetchone()
        if saved != (payload,):
            raise PracticeInputError("已有练习内容和指纹不符，请检查工作区备份。")
    return {**item, "practice_ref": ref}


def read_practice(app, ref):
    ref = require_ref(ref)
    db, scope = _location(app)
    if not db.exists():
        raise KeyError(ref)
    with closing(sqlite3.connect(db.absolute().as_uri() + "?mode=ro", uri=True)) as conn:
        row = conn.execute("SELECT payload FROM practices WHERE scope=? AND ref=?", (scope, ref)).fetchone()
    if not row:
        raise KeyError(ref)
    if not isinstance(row[0], str) or len(row[0]) > 2_000_000:
        raise PracticeInputError("练习档案超出格式范围，请检查本地备份。")
    item = json.loads(row[0])
    if not isinstance(item, dict) or digest(item) != ref or item.get("schema") != SCHEMA:
        raise PracticeInputError("练习档案内容未通过指纹校验，请核对本地备份。")
    return {**item, "practice_ref": ref}


def momentum_choices(app):
    path, scope = _location(app)
    if not path.exists():
        return []
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("""SELECT ref, json_extract(payload,'$.source'),
            json_extract(payload,'$.result.rows[0].month'), json_extract(payload,'$.result.rows[#-1].month')
            FROM practices WHERE scope=? AND json_extract(payload,'$.lesson')='momentum'
            ORDER BY stored_at DESC,ref LIMIT 6""", (scope,)).fetchall()
    labels = {"sample": "合成练习", "library": "French 原表", "custom": "自带收益"}
    return [{"ref": require_ref(ref), "label": f"{labels.get(source, '动量实作')} · {first} 至 {last} · {ref[:8]}"}
            for ref, source, first, last in rows]


def recent_practice(app):
    db, scope = _location(app)
    if not db.exists():
        return []
    with closing(sqlite3.connect(db.absolute().as_uri() + "?mode=ro", uri=True)) as conn:
        return conn.execute("""SELECT ref, json_extract(payload,'$.lesson'), json_extract(payload,'$.source')
            FROM practices WHERE scope=? ORDER BY stored_at DESC, ref LIMIT 5""", (scope,)).fetchall()
