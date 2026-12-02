"""Scoped, immutable research documents inside the ordinary workspace backup."""

import json
import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime

from .lab_notebook import canonical, digest, require_ref
from .practice_inputs import PracticeInputError


@dataclass(frozen=True)
class StudyArchive:
    filename: str
    max_bytes: int
    validate: Callable

    def _location(self, app):
        path = app.artifact_root / self.filename
        if path.is_symlink():
            raise PracticeInputError("研究档案存储位置无法核验，请检查工作区。")
        return path, digest([app.config.principal_id, app.config.session_id])

    def save(self, app, item):
        self.validate(item)
        path, scope = self._location(app)
        payload, ref = canonical(item), item["study_ref"]
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600))
        with closing(sqlite3.connect(path, timeout=10)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS studies(scope TEXT NOT NULL, ref TEXT NOT NULL,
                       created TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(scope,ref))""")
            db.execute("INSERT OR IGNORE INTO studies VALUES(?,?,?,?)", (scope, ref, datetime.now(UTC).isoformat(), payload))
            if db.execute("SELECT payload FROM studies WHERE scope=? AND ref=?", (scope, ref)).fetchone() != (payload,):
                raise PracticeInputError("已有研究档案与内容指纹不符，请核对本地备份。")
        return item

    def read(self, app, ref):
        ref = require_ref(ref)
        path, scope = self._location(app)
        if not path.exists():
            raise KeyError(ref)
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute("SELECT payload FROM studies WHERE scope=? AND ref=?", (scope, ref)).fetchone()
        if row is None:
            raise KeyError(ref)
        if not isinstance(row[0], str) or len(row[0]) > self.max_bytes:
            raise PracticeInputError("档案内容超出格式范围，请检查备份。")
        item = self.validate(json.loads(row[0]))
        if ref != item["study_ref"]:
            raise PracticeInputError("研究档案与请求指纹不符。")
        return item

    def recent(self, app):
        path, scope = self._location(app)
        if not path.exists():
            return []
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("""SELECT ref AS study_ref, json_extract(payload,'$.provenance.title') AS title,
                json_extract(payload,'$.provenance.coverage.start') AS start,
                json_extract(payload,'$.provenance.coverage.end') AS end
                FROM studies WHERE scope=? ORDER BY created DESC, ref LIMIT 6""", (scope,)).fetchall()
        return [dict(row) for row in rows]
