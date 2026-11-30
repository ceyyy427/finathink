"""Freeze bounded price hypotheses and test the training winner on later, untouched windows."""
from __future__ import annotations

from collections import defaultdict
from math import isfinite
from statistics import mean

import pandas as pd

from finahinking.data.panel_contracts import CURRENCIES, MAX_PANEL_ROWS
from finahinking.factors.dsl import evaluate_expression, parse_factor_expression

from .contracts import _unsafe_public_text
from .lab_notebook import digest
from .research_pools import _basis

VERSION = "pitch-factor-forward.v1"
DEFAULT_QUESTION = "近期回落的标的，在随后五个观测日会相对反弹吗？"
MECHANISMS = {"reversal": "短期反转", "momentum": "价格动量", "low_vol": "低波动"}
WINDOWS = (3, 5, 10, 20)
HOLD = 5
MIN_ASSETS = 3
SKILLS = ("factor-mining-workflow", "alpha-gpt-factor-mining", "alpha-gpt-researcher", "backtest-acceptance")


class PitchError(ValueError):
    def __init__(self, message, status=422):
        super().__init__(message)
        self.status = status


def question_text(value):
    if (not isinstance(value, str) or not 1 <= len(value.strip()) <= 300
            or any(ord(c) < 32 for c in value) or _unsafe_public_text(value)):
        raise PitchError("请用 1 至 300 字描述研究问题，并移除路径或凭据。")
    return value.strip()


def candidate_specs(entries):
    if not isinstance(entries, list) or not 1 <= len(entries) <= 3:
        raise PitchError("候选集需要一至三个价格机制和窗口。")
    specs = []
    for item in entries:
        if not isinstance(item, dict) or set(item) != {"mechanism", "window"}:
            raise PitchError("候选只能指定价格机制与观察窗口。")
        family, n = item["mechanism"], item["window"]
        if not isinstance(family, str) or family not in MECHANISMS or type(n) is not int or n not in WINDOWS:
            raise PitchError("候选机制或窗口超出本地因子引擎的范围。")
        expr = {"reversal": f"negate(return(close,{n}))", "momentum": f"return(close,{n})",
                "low_vol": f"negate(rolling_std(return(close,1),{n}))"}[family]
        spec = parse_factor_expression(expr, ["close"], ["negate", "return", "rolling_std"])
        if spec.fingerprint in {s["formula_ref"] for s in specs}:
            raise PitchError("候选公式重复，请重新提出不同的机制或窗口。")
        specs.append({**item, "title": f"{n} 期{MECHANISMS[family]}", "formula": spec.expression,
                      "formula_ref": spec.fingerprint})
    return specs


def local_candidates(question):
    text = question.casefold()
    matches = (("reversal", ("反弹", "回归", "反转", "回落", "超卖", "revers", "revert")),
               ("low_vol", ("低波", "波动率", "波动", "volatil")),
               ("momentum", ("趋势", "动量", "价格走强", "momentum", "trend")))
    family = next((kind for kind, terms in matches if any(word in text for word in terms)), None)
    missing_inputs = ("公告", "披露", "新闻", "事件", "现金流", "财报", "盈利", "机构", "关注度", "市场广度",
                      "成交", "席位", "换手", "持仓", "归属", "署名", "股东", "质量", "基本面", "估值", "股票池成分",
                      "发布时间", "市值", "四腿", "学术", "开源", "均线交叉", "双均线", "封板", "涨停", "因果",
                      "filing", "event", "disclos", "holding", "fundamental", "earnings", "announcement", "volume")
    # Retain the user's original question when only a price contrast is feasible.
    primary = family or "reversal"
    contrast = "momentum" if primary != "momentum" else "reversal"
    pairs = [(primary, 5), (primary, 10), (contrast, 5)]
    return candidate_specs([{"mechanism": key, "window": n} for key, n in pairs]), bool(family and not any(term in text for term in missing_inputs))


def cost_bps(value):
    if isinstance(value, bool):
        raise PitchError("单边费用应在 0 至 200 个基点之间。")
    try:
        fee = float(value)
    except (TypeError, ValueError, OverflowError):
        raise PitchError("单边费用应在 0 至 200 个基点之间。") from None
    if not isfinite(fee) or not 0 <= fee <= 200:
        raise PitchError("单边费用应在 0 至 200 个基点之间。")
    return fee


def _day(time):
    return time.tz_convert("UTC").normalize()


def day_end(day):
    return day + pd.Timedelta(days=1) - pd.Timedelta(nanoseconds=1)


def market_basis(snapshot):
    core = _basis(snapshot)
    return {"adjustment": core["price_basis"], "currency": core["currency"], "provider": snapshot.data_source,
            "mode": snapshot.mode, "connection_id": core["connection_id"],
            "source_declaration": snapshot.provenance.get("source_declaration")}


class DailyPanel:
    """A mark is usable only when the entire frozen daily observation is available."""

    def __init__(self, snapshot):
        if len(snapshot.observations) > MAX_PANEL_ROWS or len(snapshot.instruments) > 100:
            raise PitchError(f"请把本次日线研究缩小到 100 个标的、{MAX_PANEL_ROWS} 条行情以内。")
        self.snapshot = snapshot
        self.basis = market_basis(snapshot)
        self.raw = self.basis["adjustment"] == "RAW" and self.basis["currency"] in CURRENCIES
        self.bars = defaultdict(dict)
        for row in snapshot.observations:
            day = _day(row.timestamp)
            if row.instrument in self.bars[day]:
                raise PitchError("同一标的一天有多条行情。请先按日线整理，再冻结这一份行情。")
            self.bars[day][row.instrument] = row
        self.days = sorted(self.bars)

    @staticmethod
    def available(row, as_of):
        return row is not None and row.available_at is not None and row.timestamp <= row.available_at <= as_of

    def grid(self, as_of):
        # A date enters the common observed calendar only when the first bar
        # for that date has actually been published. No exchange calendar is inferred.
        return [day for day in self.days if day <= as_of
                and any(self.available(row, as_of) for row in self.bars[day].values())]

    def tradable(self, row, as_of):
        return self.available(row, as_of) and row.suspended is False and row.volume > 0

    def prefix(self, as_of):
        return digest([row.fingerprint for row in self.snapshot.observations if self.available(row, as_of)])

    def rank(self, days, index, as_of, specs):
        segment = days[max(0, index - max(s["window"] for s in specs)):index + 1]
        stamp = segment[-1]
        matrix = pd.DataFrame([
            {symbol: row.close for symbol, row in self.bars[day].items() if self.tradable(row, as_of)}
            for day in segment
        ], index=segment, dtype=float)
        scores = {}
        for spec in specs:
            n = spec["window"] + 1
            values = {}
            if self.raw and len(matrix) >= n:
                for symbol in matrix.columns[matrix.tail(n).notna().all(axis=0)]:
                    series = evaluate_expression(spec["formula"], matrix[[symbol]].rename(columns={symbol: "close"}))
                    value = float(series.loc[stamp])
                    if isfinite(value):
                        values[symbol] = value
            scores[spec["formula_ref"]] = dict(sorted(values.items(), key=lambda pair: (-pair[1], pair[0])))
        return scores

    def holding(self, symbol, days, as_of, fee):
        rows = [self.bars[day].get(symbol) for day in days]
        if not self.raw:
            return {"status": "price_basis"}
        for day, row in zip(days, rows, strict=True):
            if not self.tradable(row, as_of):
                issue = ("missing_bar" if row is None else "unpublished" if not self.available(row, as_of)
                         else "suspended" if row.suspended is True else "unknown_session" if row.suspended is None
                         else "zero_volume")
                return {"status": "coverage_gap", "issue": issue, "issue_date": str(day.date())}
        entry, exit_ = rows[0], rows[-1]
        gross_ratio = exit_.close / entry.open
        net = gross_ratio * (1 - fee / 10000) / (1 + fee / 10000) - 1
        if not isfinite(net):
            return {"status": "numeric_range"}
        return {"status": "observed", "entry_open": entry.open, "exit_close": exit_.close,
                "gross": round(gross_ratio - 1, 12), "net": round(net, 12),
                "known_at": max(row.available_at for row in rows).isoformat()}


def top(scores):
    if len(scores) < MIN_ASSETS or len(set(scores.values())) < 2:
        return []
    highest = max(scores.values())
    return [symbol for symbol, value in scores.items() if value == highest]


def _trial(panel, first, last, as_of, scores, fee):
    picks = top(scores)
    period = {"signal": str(first.date()), "through": str(last[-1].date()), "ranked": len(scores), "picks": picks}
    if not picks:
        return {**period, "status": "no_cross_section"}
    labels = {k: panel.holding(k, last, as_of, fee) for k in scores}
    if any(r["status"] != "observed" for r in labels.values()):
        return {**period, "status": "incomplete_labels"}
    gross_benchmark = mean(v["gross"] for v in labels.values())
    candidate_net = mean(labels[k]["net"] for k in picks)
    ranks = pd.Series(scores, dtype=float).rank()
    forward = pd.Series({k: r["gross"] for k, r in labels.items()}).rank()
    ic = ranks.corr(forward) if forward.nunique() >= 2 else None
    return {**period, "status": "observed", "net": candidate_net, "benchmark": gross_benchmark,
            "excess": candidate_net - gross_benchmark, "rank_ic": float(ic) if ic is not None else None}


def _summary(periods):
    observed = [row for row in periods if row["status"] == "observed"]
    excesses = [row["excess"] for row in observed]
    ics = [row["rank_ic"] for row in observed if row["rank_ic"] is not None]
    return {"windows": len(periods), "observed": len(observed),
            "mean_excess": mean(excesses) if excesses else None, "worst_excess": min(excesses, default=None),
            "mean_rank_ic": mean(ics) if ics else None, "ic_windows": len(ics), "periods": periods}


def mine(panel, formation, specs, fee):
    days = panel.grid(formation)
    if not days:
        raise PitchError("研究截止前还没有已公布的日线，请检查可用时间。")
    last = len(days) - 1
    # Five-observation trades do not overlap. Freeze the time grid and split by
    # date before reading outcomes; neither partition depends on the model window.
    starts = sorted(range(last - HOLD, max(19, last - 9 * HOLD), -HOLD))
    cut = len(starts) * 2 // 3
    split_at = min(day_end(days[starts[cut]]), formation) if cut < len(starts) else formation
    trials = {s["formula_ref"]: [] for s in specs}
    def periods(indices, candidates, label_cutoff):
        for idx in indices:
            cutoff = min(day_end(days[idx]), formation)
            known = panel.grid(cutoff)
            if not known or known[-1] != days[idx]:
                continue
            scores = panel.rank(known, len(known) - 1, cutoff, candidates)
            for spec in candidates:
                ref = spec["formula_ref"]
                trials[ref].append(_trial(panel, days[idx], days[idx + 1:idx + HOLD + 1], label_cutoff, scores[ref], fee))

    periods(starts[:cut], specs, split_at)
    training = [{**spec, "train": _summary(trials[spec["formula_ref"]])} for spec in specs]
    contenders = [s for s in training if s["train"]["observed"] >= 3
                  and s["train"]["observed"] * 2 >= max(1, cut) and s["train"]["ic_windows"] >= 2]
    # Use the first predeclared candidate for a training-score tie.
    winner = max(contenders, key=lambda s: s["train"]["mean_excess"], default=None)
    holdout = _summary([])
    status = "insufficient"
    if winner:
        selection = winner["formula_ref"]
        trials[selection] = []
        periods(starts[cut:], [winner], formation)
        holdout = _summary(trials[selection])
        if (holdout["observed"] >= 2 and holdout["observed"] * 2 >= len(starts) - cut and holdout["ic_windows"] >= 2):
            status = "supported" if holdout["mean_excess"] > 0 and holdout["mean_rank_ic"] > 0 else "contradicted"
    return {"training": training, "selected_ref": winner["formula_ref"] if winner else None,
            "holdout": holdout, "status": status, "formation_date": str(days[-1].date()),
            "split_at": split_at.isoformat(), "training_scheduled": cut, "holdout_scheduled": len(starts) - cut,
            "holding_days": HOLD, "cost_per_side_bps": fee, "min_assets": MIN_ASSETS,
            "policy": "训练段按最高平均净超额选定一个公式。留出段至少两期可比，平均净超额与平均秩相关均须大于零。"}
