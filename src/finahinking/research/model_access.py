"""Material preview, explicit authorizations, and scoped single-dispatch receipts."""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime

from .contracts import stable_digest
from .lab_snapshot_picker import read_snapshot
from .model_access_channels import CHANNELS, execute
from .model_access_window import TASKS, source_facts
from .screening_lab import _instant
from .snapshot_summary import snapshot_summary

VERSION = "model-access.v1"
SYNTHETIC = "synthetic"
_DIGEST = re.compile(r"[0-9a-f]{64}")
_REQUEST = re.compile(r"[0-9a-f]{32}")


class AccessError(ValueError):
    def __init__(self, message, status=422):
        super().__init__(message)
        self.status = status


def _cutoff(as_of, snapshot_as_of):
    try:
        final = _instant(snapshot_as_of)
        requested = final if as_of in (None, "") else _instant(as_of)
    except ValueError:
        raise AccessError("研究截止时点需要 UTC 日期或带时区的 ISO 时间。") from None
    return requested.isoformat(), min(requested, final), final.isoformat()


def _material(app, ref, instrument, task, as_of=None):
    if not isinstance(task, str) or task not in TASKS:
        raise AccessError("请选择两点比较或行情窗口解释。")
    window = task == "window-explanation"
    minimum, maximum = (3, 8) if window else (2, 2)
    if ref == SYNTHETIC:
        assets = ["SYNTH", "SYNTH-B"]
        instrument = "SYNTH" if instrument is None else instrument
        if instrument not in assets:
            raise AccessError("请选择公开合成样本内的标的。")
        prices = (100.0, 120.0, 90.0, 105.0, 100.0, 112.0) if instrument == "SYNTH" else (
            100.0, 115.0, 100.0, 110.0, 120.0, 90.0)
        dates = ("2025-12-29", "2025-12-30", "2025-12-31", "2026-01-02", "2026-01-05", "2026-01-06")
        rows = [{"timestamp": day + "T16:00:00+00:00", "available_at": day + "T16:05:00+00:00",
                 "close": price} for day, price in zip(dates, prices, strict=True)]
        wanted, effective, final = _cutoff(as_of, rows[-1]["available_at"])
        rows = [row for row in rows if _instant(row["available_at"]) <= effective][-maximum:]
        if len(rows) < minimum:
            raise AccessError(f"研究截止时点之前至少需要 {minimum} 条已发布的收盘价。")
        data = {"source": "PUBLIC_SYNTHETIC", "data_mode": "SYNTHETIC", "snapshot_ref": ref,
                "instrument": instrument, "price_currency": "CNY",
                "observations": rows}
    else:
        if not isinstance(ref, str) or not _DIGEST.fullmatch(ref):
            raise AccessError("请从已冻结的行情中选择快照。")
        try:
            snapshot = read_snapshot(app, ref)
        except FileNotFoundError:
            raise AccessError("当前工作区找不到所选行情快照。", 404) from None
        except (ValueError, TypeError):
            raise AccessError("冻结快照的完整性校验失败。") from None
        wanted, effective, final = _cutoff(as_of, snapshot.as_of.isoformat())
        available = [row for row in snapshot.available_observations(effective) if row.timestamp <= row.available_at]
        counts = Counter(row.instrument for row in available)
        assets = [symbol for symbol in snapshot.instruments if counts[symbol] >= minimum]
        if instrument is None:
            instrument = assets[0] if assets else snapshot.instruments[0]
        if instrument not in snapshot.instruments:
            raise AccessError("所选标的不在该冻结快照中。")
        known = [row for row in available if row.instrument == instrument]
        if len(known) < minimum:
            raise AccessError(f"所选标的在快照截止时至少需要 {minimum} 条已发布的收盘价。")
        summary = snapshot_summary(snapshot, include_source=True)
        rows = [{"timestamp": row.timestamp.isoformat(), "available_at": row.available_at.isoformat(),
                 "close": row.close} for row in known[-maximum:]]
        data = {"source": "FROZEN_SNAPSHOT", "data_mode": snapshot.mode, "snapshot_ref": ref,
                "instrument": instrument,
                "price_currency": summary["conventions"].get("price_currency", "UNKNOWN"), "observations": rows}
    data.update(task=task, as_of=wanted, effective_as_of=effective.isoformat(), snapshot_as_of=final)
    if window:
        data["observations"] = [{**row, "ref": f"P{i}"} for i, row in enumerate(rows, 1)]
        data["window_facts"] = source_facts(data["observations"])
    return {**data, "evidence_digest": stable_digest([VERSION, data])}, assets


def history(app, scope):
    path = app.artifact_root / "research-jobs.sqlite3"
    if path.is_symlink():
        raise AccessError("调用回执数据库的路径无效。")
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as db:
        table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='model_access_receipts'").fetchone()
        if not table:
            return []
        rows = db.execute("SELECT receipt FROM model_access_receipts WHERE scope=? ORDER BY rowid DESC LIMIT 8",
                          (scope,)).fetchall()
    return [json.loads(row[0]) for row in rows]


def preview(app, ref=SYNTHETIC, instrument=None, *, task="price-direction", as_of=None, scope):
    evidence, assets = _material(app, ref, instrument, task, as_of)
    return {"schema_version": VERSION, "evidence": evidence, "instruments": assets,
            "request_id": uuid.uuid4().hex, "online": not app.config.offline, "cutoff_input": as_of or "",
            "channels": [{"id": key, "label": channel.label, "model": channel.display_model(),
                          "execution": "LOCAL_WEIGHTS" if channel.local else "OFFICIAL_HOSTED",
                          "adapter_kind": channel.adapter,
                          "host": channel.host} for key, channel in CHANNELS.items()],
            "history": history(app, scope)}


def _reserve(service, scope, identity, binding, receipt):
    with service.queue._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS model_access_receipts (
            scope TEXT NOT NULL, request_id TEXT NOT NULL, binding TEXT NOT NULL, receipt TEXT NOT NULL,
            PRIMARY KEY (scope, request_id))""")
        prior = db.execute("SELECT binding,receipt FROM model_access_receipts WHERE scope=? AND request_id=?",
                           (scope, identity)).fetchone()
        if prior:
            if binding != prior["binding"]:
                raise AccessError("该次授权已用于其他材料或通道，请重新预览。", 409)
            return json.loads(prior["receipt"])
        db.execute("INSERT INTO model_access_receipts VALUES (?,?,?,?)",
                   (scope, identity, binding, json.dumps(receipt, allow_nan=False)))
    return None


def submit(app, action, values, *, scope):
    if action not in ("run", "probe") or not isinstance(values, dict):
        raise AccessError("请从模型接入页选择操作。")
    basic = {"channel", "request_id", "authorized"}
    names = basic if action == "probe" else basic | {"snapshot_ref", "instrument", "evidence_digest"}
    if action == "run":
        names = names | ({"task", "as_of"} & set(values))
    key = values.get("channel")
    channel = CHANNELS.get(key) if isinstance(key, str) else None
    if channel is None or action == "probe" and channel.local:
        raise AccessError("请选择与当前操作对应的模型通道。")
    remote_run = not channel.local and action == "run"
    if remote_run:
        names = names | {"allow_remote"}
    if set(values) != names:
        raise AccessError("提交字段与所选操作不一致，请重新预览。")
    if values["authorized"] is not True and values["authorized"] != "true":
        raise AccessError("本次请求需要明确授权。", 403)
    if remote_run and values["allow_remote"] is not True and values["allow_remote"] != "true":
        raise AccessError("请授权将预览中的行情发送给所选官方通道。", 403)
    identity = values["request_id"]
    if not isinstance(identity, str) or not _REQUEST.fullmatch(identity):
        raise AccessError("请使用当前预览生成的提交标识。")
    evidence = None
    if action == "run":
        if not isinstance(values["instrument"], str):
            raise AccessError("请提供预览中的标的。")
        evidence, _ = _material(app, values["snapshot_ref"], values["instrument"], values.get("task", "price-direction"),
                                values.get("as_of"))
        if evidence["evidence_digest"] != values["evidence_digest"]:
            raise AccessError("材料指纹已变化，请重新预览。", 409)
    model = channel.requested_model() if action == "run" else None
    binding = stable_digest([VERSION, action, key, model, evidence])
    target = "http://127.0.0.1:11434" if channel.local else "https://" + channel.host
    protocol = "chat/completions" if action == "run" else "models"
    receipt = {"schema_version": VERSION, "request_id": identity, "created_at": datetime.now(UTC).isoformat(),
               "action": action, "channel": key, "execution": ("OFFICIAL_ENDPOINT_PROBE" if action == "probe"
                         else "LOCAL_WEIGHTS" if channel.local else "OFFICIAL_HOSTED"),
               "status": "PENDING", "endpoint": channel.host, "requested_model": model,
               "adapter_kind": channel.adapter, "output_format": channel.output_format if action == "run" else None,
               "target_method": "GET" if action == "probe" else "POST", "target_url": f"{target}{channel.api_prefix}/{protocol}",
               "method": None, "url": None, "wire_requests": [], "inference_post_dispatched": None,
               "authorization": "NONE" if channel.local or action == "probe" else "API_KEY",
               "protocol": protocol,
               "task": evidence["task"] if evidence else None,
               "as_of": evidence["as_of"] if evidence else None,
               "effective_as_of": evidence["effective_as_of"] if evidence else None,
               "evidence_digest": evidence["evidence_digest"] if evidence else None,
               "snapshot_ref": evidence["snapshot_ref"] if evidence else None,
               "instrument": evidence["instrument"] if evidence else None,
               "data_mode": evidence["data_mode"] if evidence else None,
               "http_status": None, "endpoint_reached": False, "tls_verified": False,
               "inference_completed": False, "official_account_verified": False}
    service = app.research_service
    prior = _reserve(service, scope, identity, binding, receipt)
    if prior is not None:
        return prior
    # Persist the reservation before any I/O. A crash or double submission can
    # leave the remote outcome unknown, but this authorization can never resend.
    result = execute(channel, action, evidence, receipt, online=not app.config.offline)
    with service.queue._connect() as db:
        db.execute("UPDATE model_access_receipts SET receipt=? WHERE scope=? AND request_id=? AND binding=?",
                   (json.dumps(result, allow_nan=False), scope, identity, binding))
    return result
