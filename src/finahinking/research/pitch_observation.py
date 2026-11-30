"""Observe immutable pitch members on a common calendar, preserving the first completed marks."""
from __future__ import annotations

import json

import pandas as pd

from .lab_notebook import _scope, canonical, digest, require_ref
from .lab_snapshot_picker import read_snapshot
from .pitch_factors import DailyPanel, PitchError
from .pitch_study import get_pitch
from .research_pools import HORIZONS, ResearchPoolStore


def _initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS pitch_forward_calendar (
        scope TEXT NOT NULL, pitch TEXT NOT NULL, ordinal INTEGER NOT NULL, day TEXT NOT NULL,
        PRIMARY KEY(scope,pitch,ordinal))""")
    db.execute("""CREATE TABLE IF NOT EXISTS pitch_forward_marks (
        scope TEXT NOT NULL, pitch TEXT NOT NULL, symbol TEXT NOT NULL, horizon INTEGER NOT NULL,
        mark_ref TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(scope,pitch,symbol,horizon))""")
    db.execute("""CREATE TABLE IF NOT EXISTS pitch_forward_receipts (
        scope TEXT NOT NULL, pitch TEXT NOT NULL, ref TEXT NOT NULL, payload TEXT NOT NULL,
        PRIMARY KEY(scope,pitch,ref))""")


def _calendar(db, key, days):
    existing = [r[0] for r in db.execute("SELECT day FROM pitch_forward_calendar WHERE scope=? AND pitch=? ORDER BY ordinal", key)]
    dates = [str(day.date()) for day in days]
    prefix = min(len(existing), len(dates))
    if existing[:prefix] != dates[:prefix]:
        raise PitchError("新行情改变了已经登记的观测日期。请补回原有日期后再核对。", 409)
    db.executemany("INSERT INTO pitch_forward_calendar VALUES (?,?,?,?)",
                   [(*key, i, date) for i, date in enumerate(dates[len(existing):], len(existing) + 1)])


def _mark(db, key, symbol, horizon, days, panel, fee):
    known = len(days)
    result = {"instrument": symbol, "horizon": horizon, "days_seen": min(known, horizon),
              "target_date": str(days[horizon - 1].date()) if known >= horizon else None,
              "entry_date": str(days[0].date()) if days else None}
    if known < horizon:
        return {**result, "status": "not_matured"}
    stored = db.execute("SELECT mark_ref,payload FROM pitch_forward_marks WHERE scope=? AND pitch=? AND symbol=? AND horizon=?",
                        (*key, symbol, horizon)).fetchone()
    mark = panel.holding(symbol, days[:horizon], panel.snapshot.as_of, fee)
    if stored:
        original = json.loads(stored["payload"])
        if digest(original) != stored["mark_ref"]:
            raise PitchError("已登记的远期记录指纹不符，请检查工作区备份。", 409)
        if original != mark:
            return {**result, "status": "revision", "original_mark_ref": stored["mark_ref"]}
    if mark["status"] != "observed":
        return {**result, **mark}
    mark_ref = digest(mark)
    if not stored:
        db.execute("INSERT INTO pitch_forward_marks VALUES (?,?,?,?,?,?)", (*key, symbol, horizon, mark_ref, canonical(mark)))
    return {**result, **mark, "mark_ref": mark_ref}


def _attribution(pitch, marks):
    pools = []
    for origin in pitch["pools"]:
        symbols = {row["instrument"] for row in origin["members"]}
        horizons = []
        for horizon in HORIZONS:
            rows = [r for r in marks if r["horizon"] == horizon and r["instrument"] in symbols]
            observed = [r["net"] for r in rows if r["status"] == "observed"]
            complete = bool(rows) and len(rows) == len(observed)
            horizons.append({"horizon": horizon, "observed": len(observed), "members": len(rows),
                             "mean_net": sum(observed) / len(observed) if complete else None,
                             "hit_rate": sum(v > 0 for v in observed) / len(observed) if complete else None})
        pools.append({"origin": origin["origin"], "title": origin["title"], "horizons": horizons})
    return pools


def observe(app, values):
    if set(values) - {"pitch_ref", "observation_ref"}:
        raise PitchError("远期核对只需要冻结的 Pitch 与观察行情。")
    pitch = get_pitch(app, values.get("pitch_ref"))
    requested_ref = values.get("observation_ref") or pitch["snapshot_ref"]
    snapshot = read_snapshot(app, require_ref(requested_ref))
    panel = DailyPanel(snapshot)
    formation, decision = pd.Timestamp(pitch["formation"]), pd.Timestamp(pitch["decision_at"])
    if snapshot.as_of < formation or panel.prefix(formation) != pitch["prefix_ref"] or panel.basis != pitch["basis"]:
        raise PitchError("观察行情需要保留形成时的日线、来源、价格口径及数据模式。请使用原快照或相同来源的延长版。", 409)
    scope = _scope(app)
    key = (scope, pitch["pitch_ref"])
    queue = app.research_service.queue
    store = ResearchPoolStore(queue, scope_id=scope)
    origins = {}
    for cohort_ref in pitch["cohort_refs"]:
        for sample in store.get_cohort(cohort_ref)["samples"]:
            origins[sample["instrument"]] = sorted(sample["origins"])
    expected = {m["instrument"]: sorted(q["origin"] for q in pitch["pools"]
                if any(m["instrument"] == x["instrument"] for x in q["members"]))
                for p in pitch["pools"] for m in p["members"]}
    if expected != origins:
        raise PitchError("远期池的形成记录与 Pitch 不符，请核对工作区备份。", 409)
    days = [d for d in panel.grid(snapshot.as_of) if d > decision.tz_convert("UTC").normalize()][:max(HORIZONS)]
    fee = pitch["validation"]["cost_per_side_bps"]
    with queue._connect() as db:
        _initialize(db)
        db.execute("BEGIN IMMEDIATE")
        prior = db.execute("SELECT json_extract(payload,'$.as_of') FROM pitch_forward_receipts WHERE scope=? AND pitch=? ORDER BY rowid DESC LIMIT 1", key).fetchone()
        if prior and snapshot.as_of < pd.Timestamp(prior[0]):
            raise PitchError("这份观察行情早于已核对的进度。请选择相同或更晚的行情，原有回执仍可打开。", 409)
        _calendar(db, key, days)
        marks = [{**_mark(db, key, symbol, h, days, panel, fee), "origins": origins[symbol]}
                 for symbol in sorted(origins) for h in HORIZONS]
        result = {"pitch_ref": pitch["pitch_ref"], "snapshot_ref": requested_ref, "as_of": snapshot.as_of.isoformat(),
                  "basis": "next_observed_open_to_horizon_close", "execution_basis": "daily_quote_estimate_without_open_clock", "cost_per_side_bps": fee, "horizons": list(HORIZONS),
                  "unique_instruments": len(origins), "origin_memberships": sum(map(len, origins.values())),
                  "pools": _attribution(pitch, marks), "rows": marks}
        receipt = digest(result)
        db.execute("INSERT OR IGNORE INTO pitch_forward_receipts VALUES (?,?,?,?)", (*key, receipt, canonical(result)))
    return {**result, "receipt_ref": receipt}


def latest_observation(app, ref):
    from .pitch_study import _read

    # A never-observed pitch is a normal first-open state.
    rows = _read(app, "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pitch_forward_receipts'", ())
    if not rows:
        return None
    rows = _read(app, "SELECT ref,payload FROM pitch_forward_receipts WHERE scope=? AND pitch=? ORDER BY rowid DESC LIMIT 1",
                 (_scope(app), require_ref(ref)))
    if not rows:
        return None
    receipt, text = rows[0]
    value = json.loads(text)
    if digest(value) != receipt:
        raise PitchError("远期核对回执的指纹不符，请检查本地备份。", 409)
    return {**value, "receipt_ref": receipt}
