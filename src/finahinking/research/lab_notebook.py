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
KINDS = {"screen": "横截面筛选", "stress": "组合压力实验", "forward": "排名后验检验",
         "benchmark": "自选基准比较", "diversification": "持仓分散化诊断"}
_SOURCE_KINDS = {"stress": {"screen"}, "forward": {"screen"},
                 "benchmark": {"stress", "benchmark", "diversification"},
                 "diversification": {"stress", "benchmark", "diversification"}}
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


def validate_record(item):
    required = {"schema", "version", "kind", "inputs", "result", "experiment_ref"}
    if (not isinstance(item, dict) or set(item) not in (required, required | {"source_ref"})
            or item["schema"] != SCHEMA or type(item["version"]) is not int or item["version"] != 1
            or not isinstance(item["kind"], str) or item["kind"] not in KINDS
            or not isinstance(item["inputs"], dict) or not isinstance(item["result"], dict)):
        raise ValueError("研究档案版本或结构无效。")
    require_ref(item["inputs"].get("snapshot_ref"))
    if "source_ref" in item:
        require_ref(item["source_ref"])
    payload = {key: value for key, value in item.items() if key != "experiment_ref"}
    if len(canonical(payload).encode()) > 2_000_000 or digest(payload) != require_ref(item["experiment_ref"]):
        raise ValueError("研究档案大小或内容指纹未通过校验。")
    return item


class ExperimentSourceError(ValueError):
    """The supplied starting experiment has a different method, data or cutoff."""


def validate_source(kind, inputs, source_item):
    if (source_item["kind"] not in _SOURCE_KINDS.get(kind, ())
            or any(source_item["inputs"].get(key) != inputs.get(key) for key in ("snapshot_ref", "as_of"))):
        raise ExperimentSourceError("继承实验需要沿用来源类型、冻结行情与研究截止时点。请从来源页重新载入，或从行情快照另建实验。")


def _save_records(app, items, snapshot=None):
    path = _database(app)
    os.close(os.open(path, os.O_CREAT | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600))
    scope = _scope(app)
    with closing(sqlite3.connect(path, timeout=10)) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS experiments (
            scope TEXT NOT NULL, ref TEXT NOT NULL, kind TEXT NOT NULL, created TEXT NOT NULL,
            payload TEXT NOT NULL, PRIMARY KEY (scope, ref))""")
        conn.execute("CREATE INDEX IF NOT EXISTS experiments_history ON experiments(scope, created DESC, ref)")
        # Obtain the commit lock before publishing an imported immutable snapshot.
        conn.execute("BEGIN EXCLUSIVE" if snapshot is not None else "BEGIN IMMEDIATE")
        for item in items:
            ref = item["experiment_ref"]
            payload = canonical({key: value for key, value in item.items() if key != "experiment_ref"})
            conn.execute("INSERT OR IGNORE INTO experiments VALUES (?,?,?,?,?)",
                         (scope, ref, item["kind"], datetime.now(UTC).isoformat(), payload))
            row = conn.execute("SELECT payload FROM experiments WHERE scope=? AND ref=?", (scope, ref)).fetchone()
            if row != (payload,):
                raise ValueError("研究档案内容与已有指纹不符，请核对备份。")
        if snapshot is not None:
            from finahinking.data.snapshot_store import SnapshotStore

            SnapshotStore(app.artifact_root / "snapshots").save(snapshot)


def record_experiment(app, kind, inputs, result, *, source_ref=None):
    item = {"schema": SCHEMA, "version": 1, "kind": kind, "inputs": inputs, "result": result}
    if source_ref is not None:
        parent = get_experiment(app, require_ref(source_ref))
        validate_source(kind, inputs, parent)
        item["source_ref"] = source_ref
    item["experiment_ref"] = digest(item)
    validate_record(item)
    _save_records(app, [item])
    return item


def restore_experiments(app, snapshot, items):
    """Admit a previously verified complete case into this scope in one ledger transaction."""
    records = {item["experiment_ref"]: validate_record(item) for item in items}
    if not records or len(records) != len(items):
        raise ValueError("研究包中缺少实验或包含重复档案。")
    fingerprint = snapshot.fingerprint
    for item in items:
        if item["inputs"]["snapshot_ref"] != fingerprint:
            raise ValueError("研究包中的实验引用了不同的行情。")
        if "source_ref" in item:
            parent = records.get(item["source_ref"])
            if parent is None:
                raise ValueError("研究包缺少来源实验。")
            validate_source(item["kind"], item["inputs"], parent)
    _save_records(app, items, snapshot=snapshot)
    return list(records)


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
    if not isinstance(item, dict) or "experiment_ref" in item:
        raise ValueError("本地档案包含意外的自引用字段或结构，与原始指纹不符。")
    return validate_record({**item, "experiment_ref": ref})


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


def benchmark_choices(app):
    path = _database(app)
    if not path.exists():
        return []
    with _open_read(path) as db:
        rows = db.execute("""SELECT ref, json_extract(payload,'$.inputs.benchmark'),
            json_extract(payload,'$.result.coverage.last_return_end'),
            json_extract(payload,'$.result.coverage.return_intervals') FROM experiments
            WHERE scope=? AND kind='benchmark' ORDER BY created DESC,ref LIMIT 6""", (_scope(app),)).fetchall()
    return [{"ref": require_ref(ref), "label": f"{symbol} · {end or '尚无共同报价'} · {count} 期 · {ref[:8]}"}
            for ref, symbol, end, count in rows]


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
        for k in ("instrument", "signal_as_of", "date", "timestamp", "start"):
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
                delta = right - left
                if isfinite(delta):
                    change["delta"] = round(delta, 12)
            changes.append(change)

    walk(before, after, [])
    return {"count": count, "items": changes, "truncated": count > len(changes)}


def _comparison_result(record):
    result = record["result"]
    if record["kind"] != "diversification":
        return result
    axes = result["correlation"]["instruments"]

    def named_matrix(matrix):
        return {asset: dict(zip(axes, row, strict=True)) for asset, row in zip(axes, matrix, strict=True)}

    return {**result, "correlation": {"matrix": named_matrix(result["correlation"]["matrix"])},
            "covariance_pct2": named_matrix(result["covariance_pct2"])}


def compare(first, second):
    dimensions = ["snapshot_ref", "as_of"]
    if first["kind"] == second["kind"] == "forward":
        dimensions.append("evaluation_as_of")
    different = [k for k in dimensions if first["inputs"].get(k) != second["inputs"].get(k)]
    if first["result"].get("method_version") != second["result"].get("method_version"):
        different.append("method_version")
    comparable = first["kind"] == second["kind"] and not different and first["version"] == second["version"]
    return {"left": first["experiment_ref"], "right": second["experiment_ref"],
            "comparable": comparable, "different_context": different,
            "inputs": differences(first["inputs"], second["inputs"], numeric=comparable),
            "results": differences(_comparison_result(first), _comparison_result(second), numeric=comparable)
            if first["kind"] == second["kind"] else None}


def evaluate_result(kind, snapshot, inputs):
    if kind == "screen":
        from .screening_lab import screen_experiment as evaluate
    elif kind == "stress":
        from .stress_lab import evaluate
    elif kind == "forward":
        from .forward_lab import evaluate
    elif kind == "benchmark":
        from .benchmark_lab import evaluate
    elif kind == "diversification":
        from .diversification_lab import evaluate
    else:
        raise ValueError("未知的实验类型。")
    return evaluate(snapshot, inputs)


def calculate_result(kind, snapshot, inputs):
    return evaluate_result(kind, snapshot, inputs)[1]


def replay(app, ref):
    item = get_experiment(app, ref)
    snapshot = app.research_service.snapshots.load(require_ref(item["inputs"]["snapshot_ref"]))
    actual = calculate_result(item["kind"], snapshot, item["inputs"])
    expected = item["result"]
    return {"experiment_ref": ref, "snapshot_ref": snapshot.fingerprint,
            "status": "MATCH" if canonical(expected) == canonical(actual) else "DIFFERENT",
            "archived_sha256": digest(expected), "recomputed_sha256": digest(actual),
            "differences": differences(expected, actual)}
