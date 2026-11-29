"""Scope-local immutable records of the exact inputs and outputs of each research lab."""

import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from math import isfinite

SCHEMA = "finathink.experiment.v1"
KINDS = {"screen": "横截面筛选", "stress": "组合压力实验"}
_REF = re.compile(r"[0-9a-f]{64}")


def require_ref(value):
    if not isinstance(value, str) or not _REF.fullmatch(value):
        raise ValueError("请输入完整的 64 位实验或快照指纹。")
    return value


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def _scope(app):
    return digest([app.config.principal_id, app.config.session_id])


def _database(app):
    path = app.artifact_root / "research-experiments.sqlite3"
    if path.is_symlink():
        raise ValueError("研究档案文件未通过校验。")
    return path


def _open_read(path):
    return closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True))


def record_experiment(app, kind, inputs, result):
    if kind not in KINDS or not isinstance(inputs, dict) or not isinstance(result, dict):
        raise ValueError("实验类型或结果格式无效。")
    require_ref(inputs.get("snapshot_ref"))
    item = {"schema": SCHEMA, "version": 1, "kind": kind, "inputs": inputs, "result": result}
    encoded = canonical(item)
    if len(encoded.encode("utf-8")) > 2_000_000:
        raise ValueError("研究结果超过本地档案的大小上限。")
    ref = digest(item)
    path = _database(app)
    os.close(os.open(path, os.O_CREAT | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600))
    with closing(sqlite3.connect(path, timeout=10)) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS experiments (
            scope TEXT NOT NULL, ref TEXT NOT NULL, kind TEXT NOT NULL, created TEXT NOT NULL,
            payload TEXT NOT NULL, PRIMARY KEY (scope, ref))""")
        conn.execute("CREATE INDEX IF NOT EXISTS experiments_history ON experiments(scope, created DESC, ref)")
        conn.execute("INSERT OR IGNORE INTO experiments VALUES (?,?,?,?,?)",
                     (_scope(app), ref, kind, datetime.now(UTC).isoformat(), encoded))
        row = conn.execute("SELECT payload FROM experiments WHERE scope=? AND ref=?",
                           (_scope(app), ref)).fetchone()
        if row != (encoded,):
            raise ValueError("研究档案内容与已有指纹不符，请核对备份。")
    return {**item, "experiment_ref": ref}


def get_experiment(app, ref):
    require_ref(ref)
    path = _database(app)
    if not path.exists():
        raise KeyError(ref)
    with _open_read(path) as conn:
        row = conn.execute("SELECT payload FROM experiments WHERE scope=? AND ref=?",
                           (_scope(app), ref)).fetchone()
    if row is None:
        raise KeyError(ref)
    item = json.loads(row[0])
    if (not isinstance(item, dict) or item.get("schema") != SCHEMA or item.get("version") != 1
            or item.get("kind") not in KINDS or digest(item) != ref):
        raise ValueError("研究档案指纹或版本不符，无法用于复算。")
    return {**item, "experiment_ref": ref}


def recent_experiments(app, page=1, size=20):
    if type(page) is not int or not 1 <= page <= 1_000_000:
        raise ValueError("页码需要是正整数。")
    path = _database(app)
    if not path.exists():
        return [], False
    with _open_read(path) as conn:
        rows = conn.execute("SELECT ref,kind,created FROM experiments WHERE scope=? "
                            "ORDER BY created DESC,ref LIMIT ? OFFSET ?",
                            (_scope(app), size + 1, (page - 1) * size)).fetchall()
    return [{"experiment_ref": ref, "kind": kind, "created": created}
            for ref, kind, created in rows[:size]], len(rows) > size


def latest_by_kind(app):
    path = _database(app)
    if not path.exists():
        return {}
    with _open_read(path) as conn:
        rows = conn.execute("""SELECT kind, ref FROM (
            SELECT kind, ref, row_number() OVER (PARTITION BY kind ORDER BY created DESC, ref) AS position
            FROM experiments WHERE scope=?) WHERE position=1""", (_scope(app),)).fetchall()
    return {kind: require_ref(ref) for kind, ref in rows if kind in KINDS}


def _number(value):
    return type(value) in (int, float) and isfinite(value)


def _keyed(value):
    if isinstance(value, list) and value and all(isinstance(row, dict) for row in value):
        for k in ("instrument", "date", "timestamp"):
            keys = [row.get(k) for row in value]
            if all(isinstance(v, str) for v in keys) and len(set(keys)) == len(keys):
                return dict(zip(keys, value))
    return value


def differences(before, after, *, numeric=True, limit=250):
    """Match assets by identity even when ranks change. Preserve absent versus null."""
    missing = object()
    changes = []
    count = 0

    def walk(left, right, path):
        nonlocal count
        if type(left) is type(right) and left == right:
            return
        if isinstance(left, list) and isinstance(right, list):
            left, right = _keyed(left), _keyed(right)
            if left == [] and isinstance(right, dict):
                left = {}
            if right == [] and isinstance(left, dict):
                right = {}
        if isinstance(left, dict) and isinstance(right, dict):
            for key in sorted(left.keys() | right.keys()):
                walk(left.get(key, missing), right.get(key, missing), [*path, key])
            return
        if isinstance(left, list) and isinstance(right, list):
            for index in range(max(len(left), len(right))):
                walk(left[index] if index < len(left) else missing,
                     right[index] if index < len(right) else missing, [*path, str(index)])
            return
        count += 1
        if len(changes) < limit:
            change = {"field": path, "change": "added" if left is missing else
                      "removed" if right is missing else "changed",
                      "before": None if left is missing else left,
                      "after": None if right is missing else right}
            if numeric and _number(left) and _number(right):
                change["delta"] = round(right - left, 12)
            changes.append(change)

    walk(before, after, [])
    return {"count": count, "items": changes, "truncated": count > len(changes)}


def compare(first, second):
    dimensions = ("snapshot_ref", "as_of")
    different = [k for k in dimensions if first["inputs"].get(k) != second["inputs"].get(k)]
    if first["result"].get("method_version") != second["result"].get("method_version"):
        different.append("method_version")
    comparable = first["kind"] == second["kind"] and not different and first["version"] == second["version"]
    return {"left": first["experiment_ref"], "right": second["experiment_ref"],
            "comparable": comparable, "different_context": different,
            "inputs": differences(first["inputs"], second["inputs"], numeric=comparable),
            "results": differences(first["result"], second["result"], numeric=comparable)
            if first["kind"] == second["kind"] else None}


def replay(app, ref):
    item = get_experiment(app, ref)
    if item["kind"] == "screen":
        from .screening_lab import calculate
    else:
        from .stress_lab import calculate
    snapshot = app.research_service.snapshots.load(require_ref(item["inputs"]["snapshot_ref"]))
    actual = calculate(snapshot, item["inputs"])
    expected = item["result"]
    return {"experiment_ref": ref, "snapshot_ref": snapshot.fingerprint,
            "status": "MATCH" if canonical(expected) == canonical(actual) else "DIFFERENT",
            "archived_sha256": digest(expected), "recomputed_sha256": digest(actual),
            "differences": differences(expected, actual)}
