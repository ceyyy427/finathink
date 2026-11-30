"""Create an attributed paper pitch from one frozen snapshot and verified local computations."""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime

import pandas as pd

from .asset_catalog import ResearchAssetCatalog
from .asset_contracts import AssetLoadError, MethodRouteRequest
from .contracts import stable_digest
from .lab_inputs import lab_sample
from .lab_notebook import _scope, canonical, digest, require_ref
from .lab_snapshot_picker import read_snapshot
from .method_context import MethodContextError, load_methods
from .method_router import select_methods
from .pitch_factors import (
    DEFAULT_QUESTION,
    SKILLS,
    VERSION,
    DailyPanel,
    PitchError,
    candidate_specs,
    cost_bps,
    day_end,
    local_candidates,
    mine,
    question_text,
    top,
)
from .pitch_model import propose
from .pool_jobs import published_signal
from .research_pools import ORIGINS, ResearchPoolStore
from .screening_lab import _instant

POOL_NAMES = dict(zip(ORIGINS, ("自动 Pitch", "机器强因子", "人工选择", "AI 方法精选", "牛散公开方法"), strict=True))
EMPTY = dict(zip(ORIGINS, ("没有通过留出检验且可排名的候选。", "最新截面少于三个有效标的，或得分完全相同。",
                           "这次没有登记个人选择。", "这次没有实际模型提出的可排名公式。",
                           "这次没有绑定已验证的公开方法来源。"), strict=True))
VERDICTS = {"supported": "留出期支持这个假设", "contradicted": "入选公式在留出期出现反证", "insufficient": "有效窗口还不够",
            "proxy_only": "目前只能比较价格代理", "alternative": "对照机制胜出，原问题仍待检验"}
DEFAULT_COST = 8


def _method_receipt():
    try:
        catalog = ResearchAssetCatalog.packaged()
        selection = select_methods(MethodRouteRequest(purposes=("factor-mining", "research", "backtest"),
                                                     available_fields=("open", "close", "volume")), catalog)
        loaded = load_methods(selection, catalog)
        if loaded.status != "READY" or set(selection.skill_ids) != set(SKILLS):
            raise MethodContextError
    except (AssetLoadError, MethodContextError):
        raise PitchError("随包方法未能通过校验。请修复安装后按原问题重跑。", 503) from None
    manifest = loaded.to_dict()["manifest"]
    return {"context_ref": loaded.fingerprint, "manifest_ref": loaded.manifest_fingerprint,
            "methods": manifest["methods"], "resources": [{k: r[k] for k in ("resource_id", "version", "sha256")}
                                                         for r in manifest["loaded"]]}


def source_jobs(app, snapshot_ref):
    """Offer only an existing completed candidate with evidence, when one exists."""
    if not snapshot_ref or not (app.artifact_root / "research-jobs.sqlite3").is_file():
        return []
    choices = []
    service = app.research_service
    with service.queue._connect() as db:
        jobs = db.execute("""SELECT j.job_id FROM jobs j JOIN request_snapshots r ON j.task_ref=r.task_ref
            WHERE j.status='completed' AND json_extract(r.payload,'$.snapshot_ref')=?
            AND json_extract(r.payload,'$.research_plan.validation_spec.scope_id')=?
            AND json_extract(r.payload,'$.research_plan.validation_spec.factor_study.phase')='test'
            ORDER BY j.created_at DESC,j.job_id LIMIT 12""", (snapshot_ref, service.scope_id)).fetchall()
    for job_id, in jobs:
        try:
            symbol, _ = _method_source(app, job_id, snapshot_ref, None, True)
        except (PitchError, LookupError, ValueError):
            continue
        choices.append((job_id, symbol))
    return choices


def _method_source(app, job_id, snapshot_ref, decision_at, sample):
    service = app.research_service
    job = service.get_job(job_id)
    if job["status"] != "completed" or job["report_status"] != "AVAILABLE" or job["snapshot_ref"] != snapshot_ref:
        raise PitchError("方法报告需要已经完成，并与本次冻结行情相同。")
    run = service.runs.get_run(job["run_id"])
    if run["report_status"] != "AVAILABLE":
        raise PitchError("方法报告尚未通过完整性检查。")
    manifest = run["manifest"]
    if decision_at is not None:
        snapshot_end = read_snapshot(app, snapshot_ref).as_of
        evidence_end = min(_instant(job["as_of"]), snapshot_end)
        if evidence_end > decision_at or (not sample and pd.Timestamp(manifest["created_at"]) > decision_at):
            raise PitchError("这份方法报告或其测试行情晚于研究截止时点，请选择当时已知的依据。")
    signal, _ = published_signal(job, manifest["source_snapshot"], job["instrument"], "PUBLIC_METHOD")
    method = manifest["source_snapshot"].get("method_factor_snapshot", {})
    # Match the actual loaded skill, not an arbitrary factor report or investor's name.
    charter = manifest["source_snapshot"]["factor_study"].get("charter", {})
    method_manifest = charter.get("method_binding", {}).get("method_manifest_snapshot", {})
    skill_ids = {row["skill_id"] for row in method_manifest.get("methods", ())}
    if "niu-san-distillation" not in skill_ids or stable_digest(method_manifest) != method.get("method_manifest_digest"):
        raise PitchError("请选择实际使用了公开行为蒸馏方法，并完成候选冻结测试的报告。")
    return job["instrument"], {"job_id": job_id, "run_id": job["run_id"], "signal": signal, "report_ref": digest(manifest)}


def _clocks(panel, values, sample):
    snapshot_end = panel.snapshot.as_of.tz_convert("UTC")
    if values.get("as_of"):
        formation = min(_instant(values["as_of"]), snapshot_end)
        return formation, formation, "HISTORICAL_REPLAY"
    if sample:
        days = panel.grid(snapshot_end)
        if not days:
            raise PitchError("样例当前没有可见的日线。")
        # A calendar position, fixed independently of prices and future returns.
        formation = (snapshot_end if values.get("method_job") else
                     min(day_end(days[min(64, len(days) - 1)]), snapshot_end))
        return formation, formation, "SYNTHETIC_REPLAY"
    now = pd.Timestamp(datetime.now(UTC))
    return min(now, snapshot_end), now, "PROSPECTIVE"


def _baseline(specs):
    standard = candidate_specs([{"mechanism": "momentum", "window": 5}])[0]
    return next((s for s in specs if s["formula_ref"] == standard["formula_ref"]), standard)


def _members(app, values, panel, formation, decision, snapshot_ref, validation, specs, ai, matches, alternative):
    days = panel.grid(formation)
    baseline = _baseline(specs)
    all_specs = specs if baseline in specs else [*specs, baseline]
    scores = panel.rank(days, len(days) - 1, formation, all_specs)
    selected = next((s for s in specs if s["formula_ref"] == validation["selected_ref"]), None)
    pools = {o: {"origin": o, "title": POOL_NAMES[o], "members": [], "empty_reason": EMPTY[o]} for o in ORIGINS}

    def add(origin, symbols, reason, evidence):
        for symbol in symbols:
            row = panel.bars[days[-1]].get(symbol)
            if not panel.tradable(row, formation):
                continue
            pools[origin]["members"].append({"instrument": symbol, "reason": reason, "source_ref": digest(evidence),
                                             "source": evidence, "baseline_at": row.timestamp.isoformat()})
        if pools[origin]["members"]:
            pools[origin]["empty_reason"] = ""

    weight = baseline["formula_ref"]
    add("QUANT_BASELINE", top(scores[weight]), "预先固定的五期动量得分并列最高。",
        {"formula_ref": weight, "rule": "fixed-momentum-5"})
    if validation["status"] == "supported" and selected and matches and not alternative:
        ref = selected["formula_ref"]
        add("AUTO_SCAN", top(scores[ref]), "训练段入选，并通过预先登记的留出期门槛。",
            {"formula_ref": ref, "holdout_ref": digest(validation["holdout"])})
    if values.get("user_instrument"):
        symbol = values["user_instrument"]
        if not isinstance(symbol, str) or not panel.tradable(panel.bars[days[-1]].get(symbol), formation):
            raise PitchError("个人选择的标的在研究截面没有已公布、可交易的日线。")
        add("USER", [symbol], "由本次提交明确登记的个人纸面选择。", {"origin": "USER", "instrument": symbol,
                                                               "formation": formation.isoformat()})
    if not matches or alternative:
        pools["AUTO_SCAN"]["empty_reason"] = "所问机制或其入选公式尚未通过独立检验。"
    if ai and not matches:
        pools["MODEL"]["empty_reason"] = "模型的价格公式仅作对照，原问题仍缺所需证据。"
    if ai and matches:
        first = specs[0]["formula_ref"]
        add("MODEL", top(scores[first]), "实际模型提出第一条公式，本地引擎按该公式取截面最高分。",
            {"formula_ref": first, **ai})
    if values.get("method_job"):
        name, evidence = _method_source(app, values["method_job"], snapshot_ref, decision,
                                        panel.snapshot.mode in {"SAMPLE", "SYNTHETIC"})
        if not panel.tradable(panel.bars[days[-1]].get(name), formation):
            raise PitchError("方法报告的标的在研究截面没有可交易的日线。")
        add("PUBLIC_METHOD", [name], "已发布的公开方法候选完成冻结检验，报告与行情指纹一致。", evidence)
    ranks = [{"title": spec["title"], "formula_ref": spec["formula_ref"],
              "ranked": [{"instrument": k, "score": v} for k, v in scores[spec["formula_ref"]].items()]}
             for spec in all_specs]
    return list(pools.values()), ranks


def _save(app, pitch, db):
    scope = _scope(app)
    ref = digest(pitch)
    encoded = canonical(pitch)
    db.execute("""CREATE TABLE IF NOT EXISTS pitch_studies (
                scope TEXT NOT NULL, ref TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(scope,ref))""")
    db.execute("INSERT OR IGNORE INTO pitch_studies VALUES (?,?,?)", (scope, ref, encoded))
    if db.execute("SELECT payload FROM pitch_studies WHERE scope=? AND ref=?", (scope, ref)).fetchone()[0] != encoded:
        raise PitchError("已有 Pitch 的内容和指纹不符，请检查工作区备份。", 409)
    return {**pitch, "pitch_ref": ref}


def _read(app, sql, params):
    path = app.artifact_root / "research-jobs.sqlite3"
    if not path.is_file() or path.is_symlink():
        return []
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pitch_studies'").fetchone():
            return []
        return db.execute(sql, params).fetchall()


def get_pitch(app, reference):
    ref = require_ref(reference)
    rows = _read(app, "SELECT payload FROM pitch_studies WHERE scope=? AND ref=?", (_scope(app), ref))
    if not rows:
        raise PitchError("此工作区找不到这份 Pitch，请从最近的研究重新打开。", 404)
    value = json.loads(rows[0][0])
    if not isinstance(value, dict) or digest(value) != ref:
        raise PitchError("这份 Pitch 的内容指纹不匹配，请检查工作区备份。", 409)
    return {**value, "pitch_ref": ref}


def recent(app):
    rows = _read(app, "SELECT ref,json_extract(payload,'$.question') FROM pitch_studies WHERE scope=? ORDER BY rowid DESC LIMIT 6",
                 (_scope(app),))
    return [(require_ref(ref), question_text(question)) for ref, question in rows]


def create(app, values):
    unknown = set(values) - {"snapshot_ref", "question", "cost_bps", "as_of", "user_instrument", "method_job",
                             "provider", "allow_model", "request_id", "practice_ref"}
    if unknown:
        raise PitchError("本次研究包含不支持的参数。")
    question = question_text(values.get("question", DEFAULT_QUESTION))
    fee = cost_bps(values.get("cost_bps", DEFAULT_COST))
    request_id = values.get("request_id")
    if request_id is not None and (not isinstance(request_id, str) or not re.fullmatch(r"[0-9a-f]{32}", request_id)):
        raise PitchError("请刷新页面取得本次提交标识。")
    binding = digest(values)
    if request_id and _read(app, "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pitch_submissions'", ()):
        old = _read(app, "SELECT binding,pitch FROM pitch_submissions WHERE scope=? AND id=?", (_scope(app), request_id))
        if old:
            if old[0][0] != binding:
                raise PitchError("该次提交已用于另一组研究参数，请重新打开研究。", 409)
            return get_pitch(app, old[0][1])
    sample_ref = values.get("snapshot_ref", "")
    snapshot = lab_sample() if sample_ref in ("", "sample") else read_snapshot(app, require_ref(sample_ref))
    sample = snapshot.mode in {"SAMPLE", "SYNTHETIC"}
    panel = DailyPanel(snapshot)
    formation, decision, clock = _clocks(panel, values, sample)
    ref = snapshot.fingerprint
    practice = None
    if values.get("practice_ref"):
        from .practice_store import read_practice
        record = read_practice(app, require_ref(values["practice_ref"]))
        practice = {"practice_ref": record["practice_ref"], "source": record["source"], "lesson": record["lesson"]}
    methods = _method_receipt()
    ai = None
    specs, matches = local_candidates(question)
    if practice and practice["lesson"] in {"investor", "holdings", "event", "momentum", "sma"}:
        matches = False
    if values.get("provider"):
        ai = propose(app, values["provider"], question, ref, values.get("request_id"), values.get("allow_model"))
        first = candidate_specs([{k: ai[k] for k in ("mechanism", "window")}])[0]
        specs = [first, *(s for s in specs if s["formula_ref"] != first["formula_ref"])][:3]
    validation = mine(panel, formation, specs, fee)
    winner = next((s for s in specs if s["formula_ref"] == validation["selected_ref"]), None)
    declared, _ = local_candidates(question)
    alternative = bool(winner and winner["mechanism"] != declared[0]["mechanism"])
    pools, ranks = _members(app, values, panel, formation, decision, ref, validation, specs, ai, matches, alternative)
    selected = winner["title"] if winner else None
    status = ("proxy_only" if not matches else "alternative" if alternative and validation["status"] == "supported"
              else validation["status"])
    gaps = []
    if not panel.raw:
        gaps.append("未取得原始日线价格口径或计价币种。请在导入行情时核对这两项，再重新冻结。")
    if all(len(item["ranked"]) < 3 for item in ranks):
        gaps.append("研究截面内没有三个同时具有充足、可交易历史的标的。请补入同日的多标的行情和停牌状态。")
    if validation["training_scheduled"] < 3 or validation["holdout_scheduled"] < 2:
        gaps.append("当前历史不足以排出三个训练窗口及两个留出窗口。请补入更早的日线。")
    inputs = {"question": question, "snapshot_ref": ref, "cost_bps": fee,
              **{k: values[k] for k in ("as_of", "user_instrument", "method_job", "provider", "practice_ref") if values.get(k)}}
    pitch = {"inputs": inputs, "version": VERSION, "question": question, "snapshot_ref": ref, "mode": snapshot.mode,
             "dataset": snapshot.dataset_id, "clock": clock, "formation": formation.isoformat(),
             "decision_at": decision.isoformat(), "prefix_ref": panel.prefix(formation),
             "basis": panel.basis,
             "hypothesis_source": "model_and_controls" if ai else "local_rules", "model": ai, "skills": list(SKILLS), "practice": practice, "method_receipt": methods,
             "paper_only": True, "data_gaps": gaps, "validation": validation, "ranks": ranks, "pools": pools,
             "decision": {"status": status, "verdict": VERDICTS[status], "selected": selected,
                          "thesis": ("训练期更支持对照机制。留出期仅检验该公式，原机制尚未得到独立验证。" if matches and alternative else
                                    "比较问题对应的价格机制，检验高分组在新窗口里的相对表现。" if matches
                                    else "这个问题还需要价格以外的证据。本次仅计算价格对照，原命题保留为待验证。"),
                          "catalyst": "从下个 UTC 观测日的开盘报价起，在第五个观测日收盘核对。日线缺少独立开盘时钟，价格仅供纸面估算。",
                          "risk": "停牌、未公布行情、缺少价格口径或截面没有差异，都会减少可比样本。",
                          "invalidation": "在预留样本中，扣费后平均超额或平均秩相关未超过零，原假设即未通过本轮检验。"}}
    # Publish the evidence before any forward evaluation. One immutable cohort per
    # actual close timestamp preserves the legacy ledger's common-baseline contract.
    identity = digest(pitch)
    store = ResearchPoolStore(app.research_service.queue, scope_id=_scope(app))
    buckets, records, members = set(), [], []
    for pool in pools:
        for member in pool["members"]:
            symbol = member["instrument"]
            key = digest([identity, member["baseline_at"]])
            buckets.add(key)
            members.append(member)
            records.append({"pool_ref": key, "instrument": symbol, "decision_origin": pool["origin"], "stage": "DECISION",
                            "decision_at": decision.isoformat(), "available_at": formation.isoformat(),
                            "policy_ref": VERSION, "snapshot_ref": ref, "signal_fingerprint": digest([identity, symbol]),
                            "source_ref": member["source_ref"]})
    with store.queue._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if request_id:
            db.execute("""CREATE TABLE IF NOT EXISTS pitch_submissions (
                       scope TEXT NOT NULL,id TEXT NOT NULL,binding TEXT NOT NULL,pitch TEXT NOT NULL,
                       PRIMARY KEY(scope,id))""")
            prior = db.execute("SELECT binding,pitch FROM pitch_submissions WHERE scope=? AND id=?",
                               (_scope(app), request_id)).fetchone()
            if prior:
                if prior["binding"] != binding:
                    raise PitchError("该次提交已用于另一组研究参数，请重新打开研究。", 409)
                return get_pitch(app, prior["pitch"])
        try:
            entries = store.record_pool_entries(records, snapshot=snapshot, db=db)
            for member, entry in zip(members, entries, strict=True):
                member["entry_ref"] = entry["entry_ref"]
            pitch["cohort_refs"] = [store.freeze_cohort(key, decision_at=decision.isoformat(), transaction=db)["cohort_ref"]
                                    for key in sorted(buckets)]
        except ValueError:
            raise PitchError("最新日线尚未公布或基准口径发生变化，请复核行情与研究截止时点。") from None
        result = _save(app, pitch, db)
        if request_id:
            db.execute("INSERT INTO pitch_submissions VALUES (?,?,?,?)", (_scope(app), request_id, binding, result["pitch_ref"]))
        if sample_ref in ("", "sample"):
            app.research_service.snapshots.save(snapshot)
        return result
