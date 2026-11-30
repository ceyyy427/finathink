"""Hands-on exercises for as-of holdings revisions and source attribution."""

import re
from collections import Counter
from datetime import datetime

from .practice_catalog import PEOPLE
from .practice_inputs import PracticeInputError, day, instant, number


def _public_rows(rows, options):
    timeline = []
    for row in rows:
        published = instant(row["published_at"], "材料公开时间")
        received = instant(row.get("received_at") or row["published_at"], "材料取得时间")
        if received < published:
            raise PracticeInputError("材料取得时间早于公开时间，请核对两者的时区或日期。")
        timeline.append((published, received, row))
    cutoff = (instant(options["as_of"], "研究截止时间") if options.get("as_of")
              else max(received for _, received, _ in timeline))
    visible = sorted((item for item in timeline if item[1] <= cutoff),
                     key=lambda item: (item[0], item[2]["source_ref"]))
    return cutoff, visible, len(timeline) - len(visible)


def holdings(rows, options):
    cutoff, visible, later = _public_rows(rows, options)
    filings, seen = {}, set()
    for time, received, row in visible:
        period = day(row["period_end"], "报告期末")
        if period > datetime.fromisoformat(row["published_at"]).date():
            raise PracticeInputError("报告期末晚于报告公开日，请核对公开时间。")
        key = (row["manager"], row["instrument"], period.isoformat())
        if (*key, time) in seen:
            raise PracticeInputError("同一份持仓同时有两种记录。请核对材料位置，保留确切的修订版本。")
        seen.add((*key, time))
        shares = number(row["quantity"], "股数", minimum=0)
        flow, currency = row.get("reported_flow"), row.get("currency", "").upper()
        if bool(flow) != bool(currency) or currency and not re.fullmatch(r"[A-Z]{3}", currency):
            raise PracticeInputError("披露净流金额与三位币种需同时填写，例如 850、CNY。")
        filings[key] = {"manager": key[0], "instrument": key[1], "period_end": key[2],
                        "published_at": time.isoformat(), "available_at": received.isoformat(), "quantity": shares, "basis": row["basis"],
                        "source_ref": row["source_ref"], "reported_flow": number(flow, "明示净流") if flow else None,
                        "currency": currency or None}
    previous, result = {}, []
    for (manager, instrument, _), filing in sorted(filings.items()):
        key = (manager, instrument)
        prior = previous.get(key)
        comparable = prior is not None and prior["basis"] == filing["basis"]
        difference = filing["quantity"] - prior["quantity"] if comparable else None
        note = "同口径期末股数差" if comparable else "首个可见报告期" if prior is None else "股数口径发生变化"
        result.append({**filing, "previous_source": prior["source_ref"] if prior is not None else None,
                       "delta_shares": difference,
                       "delta_known_at": max(prior["available_at"], filing["available_at"]) if comparable else None,
                       "check": note})
        previous[key] = filing
    pairs = sum(r["delta_shares"] is not None for r in result)
    flows = sum(r["reported_flow"] is not None for r in result)
    metrics = {"as_of": cutoff.isoformat(), "visible_periods": len(result), "comparable_pairs": pairs,
               "reported_flows": flows, "superseded": len(visible) - len(result), "after_cutoff": later}
    headline = (f"截止时看得到 {len(result)} 份期末持仓，其中 {pairs} 对可比较，"
                f"{flows} 份材料明示了现金净流。" if result else "截止时还没有已公开的持仓材料。")
    if len(result) == 2 and pairs == 1:
        change = result[1]["delta_shares"]
        movement = "减少" if change < 0 else "增加" if change > 0 else "变动"
        amount = f"{abs(change):,.6f}".rstrip("0").rstrip(".")
        cash = f"{flows} 份材料明示了同期现金净流。" if flows else "同期现金净流需另查资金明细。"
        headline = f"两期期末持股{movement} {amount} 股。{cash}"
    return {"status": "ready" if pairs or flows else "partial" if result else "pending", "headline": headline,
            "metrics": metrics, "rows": result}


KINDS = {"filing": "原始报告", "exchange": "交易所", "interview": "一手访谈", "commentary": "转载"}
IDENTITIES = {"named": "本人署名", "on_record": "具名受访", "institution": "机构", "seat": "席位", "unknown": "未确认"}


def _category(mapping, raw, label):
    if raw in mapping:
        return mapping[raw]
    if raw in mapping.values():
        return raw
    raise PracticeInputError(f"{label}请填写" + "、".join(mapping.values()) + "中的一项。")


def investor(rows, options):
    person = options["person"]
    name, topic, hypothesis, check, counterexample = PEOPLE[person]
    cutoff, visible, later = _public_rows(rows, options)
    classified, seen = [], set()
    for time, received, row in visible:
        kind = _category(KINDS, row["source_kind"], "材料类型")
        identity = _category(IDENTITIES, row["identity"], "归因方式")
        key = (time, row["source_ref"], row["observation"])
        if key in seen:
            raise PracticeInputError("同一时点、材料和观察被重复列入，请保留一份。")
        seen.add(key)
        if kind == "转载":
            grade, reason = "线索", "回到首次公开材料，核对转载者的归因。"
        elif kind == "一手访谈" and identity == "具名受访" and row["subject"] == name:
            grade, reason = "具名访谈原件", "核对受访者原话、记者署名和问题上下文。"
        elif identity == "本人署名" and row["subject"] == name and kind in {"原始报告", "一手访谈"}:
            grade, reason = "待核署名原件", "核对所填原件的署名、上下文及授权范围。"
        else:
            grade, reason = "公开观察", "观察可进入匿名事件样本；个人归属尚无充分材料。"
        classified.append({"published_at": time.isoformat(), "available_at": received.isoformat(), "source_ref": row["source_ref"],
                           "source_kind": kind, "subject": row["subject"], "identity": identity,
                           "instrument": row.get("instrument") or None,
                           "observation": row["observation"], "grade": grade, "review": reason})
    counts = Counter(item["grade"] for item in classified)
    primary = counts["待核署名原件"] + counts["具名访谈原件"]
    metrics = {"as_of": cutoff.isoformat(), "after_cutoff": later, "named_primary": primary,
               "public_observation": counts["公开观察"], "leads": counts["线索"], "person": person}
    headline = (f"{name}主题下有 {len(classified)} 条当时可见的材料，"
                f"其中 {primary} 条有可继续核对的具名原件。" if classified else
                "截止时尚无可读材料，保留假设，等待原文公开。")
    return {"status": "ready" if classified else "pending", "headline": headline, "metrics": metrics,
            "hypothesis": hypothesis, "attribution_check": check, "counterexample": counterexample,
            "topic": topic, "rows": classified}
