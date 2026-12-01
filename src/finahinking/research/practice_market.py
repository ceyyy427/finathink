"""Published factor arithmetic, independent crossover ledger, and market-adjusted event windows."""

from collections import deque
from itertools import pairwise
from math import fsum, isclose

from .practice_inputs import PracticeInputError, count, day, instant, number


def pct(value):
    return f"{value:+.2f}%"


def momentum_leg(row, first, second):
    values = [number(row[k], "月组合收益") for k in (first, second)]
    if any(v < -100 and v != -999 for v in values):
        raise PracticeInputError("组合月收益低于 −100%，请核对数值或将缺数标为 −99.99。")
    return None if any(v in (-99.99, -999.0) for v in values) else fsum(values) / 2


def momentum(rows, options):
    seen, results = set(), []
    for row in rows:
        month = row["month"]
        day(month + "-01", "月份")
        if month in seen:
            raise PracticeInputError("一个月份出现了两次。请选取同一版本、同一频率的组合收益。")
        seen.add(month)
        winners = momentum_leg(row, "small_high", "big_high")
        losers = momentum_leg(row, "small_low", "big_low")
        ref = number(row["reference"], "参考因子") if row.get("reference") not in (None, "") else None
        if ref in {-99.99, -999.0}:
            ref = None
        if winners is None or losers is None:
            results.append({"month": month, "winners_pct": winners, "losers_pct": losers, "mom_pct": None,
                            "reference_pct": ref, "difference_pp": None, "check": "组合含缺数代码"})
            continue
        factor = round(winners - losers, 10)
        difference = round(factor - ref, 10) if ref is not None else None
        decision = ("未给参考值" if difference is None else "取整范围内" if abs(difference) <= .015
                    else "差异待核对")
        results.append({"month": month, "winners_pct": winners, "losers_pct": losers, "mom_pct": factor,
                        "reference_pct": ref, "difference_pp": difference, "check": decision})
    results.sort(key=lambda item: item["month"])
    comparable = [abs(r["difference_pp"]) for r in results if r["difference_pp"] is not None]
    matches = sum(d <= .015 for d in comparable)
    complete = sum(r["mom_pct"] is not None for r in results)
    headline = (f"{len(comparable)} 个月可核对，{matches} 个月在取整范围内。"
                if comparable else f"算出 {complete} 个月的动量因子。补上参考值即可逐月核对。")
    return {"status": "ready" if complete == len(results) else "partial" if complete else "pending",
            "headline": headline, "metrics": {"calculated": complete, "compared": len(comparable),
            "within_rounding": matches, "largest_gap_pp": max(comparable, default=None)}, "rows": results}


def _bars(rows, *, event=False, snapshot=False):
    bars = []
    for index, row in enumerate(rows, 1):
        end = instant(row["close_at"], f"第 {index} 行收盘时间")
        start = None if snapshot else instant(row["open_at"], f"第 {index} 行开盘时间")
        known = instant(row.get("available_at") or row["close_at"], f"第 {index} 行行情可用时间")
        if start is not None and start >= end or known < end:
            raise PracticeInputError(f"第 {index} 行的开盘、收盘和行情可用时间顺序不正确。")
        state = str(row.get("tradable", "true")).strip().lower()
        true_values, false_values = {"true", "是", "1"}, {"false", "否", "0", "未知"}
        if state not in true_values | false_values:
            raise PracticeInputError("可交易列请填写 是、否 或 未知。")
        bar = {"start": start, "end": end, "known": known, "traded": state in true_values}
        for key in (("open", "close", "market_open", "market_close") if event else ("open", "close")):
            bar[key] = number(row[key], "价格", minimum=1e-9, maximum=1e12)
        bars.append(bar)
    bars.sort(key=lambda x: x["end"])
    if any(a["end"] >= (b["start"] or b["end"]) for a, b in pairwise(bars)):
        raise PracticeInputError("交易区间有重叠或重复。请使用同一标的、同一时区口径的连续行情。")
    return bars


def sma(rows, options, *, snapshot=False):
    fast = count(options.get("fast", 10), "快线窗口", 1, 120)
    slow = count(options.get("slow", 30), "慢线窗口", 2, 250)
    if fast >= slow:
        raise PracticeInputError("快线窗口需要小于慢线窗口。")
    fee_bps = number(options.get("fee_bps", 5), "每边费用（基点）", minimum=0, maximum=1000)
    commission = fee_bps / 10000
    pending, previous_sign, previous_known = None, 0, None
    cash, shares, fills = 1.0, 0.0, 0
    last_traded_price = None
    window, results = deque(maxlen=slow), []
    for bar in _bars(rows, snapshot=snapshot):
        close = bar["close"]
        mark, note, execution_price, signal_time, signal = "", "", None, None, ""
        if pending:
            left, order, signal_time = pending
            execution_time = bar["end"] if snapshot else bar["start"]
            if not bar["traded"] or left >= execution_time:
                note = "下一根无法成交或信号尚未可用"
            else:
                price = close if snapshot else bar["open"]
                if order == "上穿" and cash > 0:
                    shares, cash, mark = cash / (price * (1 + commission)), 0.0, "纸面建仓"
                elif order == "下穿" and shares > 0:
                    cash, shares, mark = shares * price * (1 - commission), 0.0, "纸面退出"
                if mark:
                    fills += 1
                    execution_price = price
            pending = None
        fast_ma, slow_ma = None, None
        if not bar["traded"]:
            window.clear()
            previous_sign, previous_known = 0, None
            note = "行情未确认可交易，均线重新热身"
            if shares:
                note += "，估值沿用最近可交易收盘"
        else:
            last_traded_price = close
            window.append(bar)
            if len(window) == slow:
                items = list(window)
                fast_ma = fsum(p["close"] for p in items[-fast:]) / fast
                slow_ma = fsum(p["close"] for p in items) / slow
                sign = 0 if isclose(fast_ma, slow_ma, rel_tol=1e-12) else (1 if fast_ma > slow_ma else -1)
                available = max(p["known"] for p in items)
                if sign and previous_sign and sign != previous_sign:
                    signal = "上穿" if sign > 0 else "下穿"
                    pending = (max(previous_known, available), signal, bar["end"].isoformat())
                if sign:
                    previous_sign, previous_known = sign, available
                elif previous_known is not None:
                    previous_known = max(previous_known, available)
        results.append({"close_at": bar["end"].isoformat(), "fast_ma": fast_ma, "slow_ma": slow_ma,
                        "signal": signal, "signal_for_fill": signal_time, "fill": mark, "fill_price": execution_price,
                        "equity": round(cash + shares * (last_traded_price or 0), 12), "note": note})
    matured = sum(r["slow_ma"] is not None for r in results)
    net = round((results[-1]["equity"] - 1) * 100, 8)
    headline = (f"观察到 {sum(bool(r['signal']) for r in results)} 次交叉，完成 {fills} 次纸面成交，净变动 {pct(net)}。"
                if matured > 1 else f"当前行情还无法比较两个完整的 {slow} 根均线窗口。")
    if pending:
        results[-1]["note"] = "等待下一根可成交价格"
    return {"status": "ready" if matured > 1 else "pending", "headline": headline,
            "metrics": {"fills": fills, "net_return_pct": net if matured > 1 else None, "fast": fast, "slow": slow,
                        "fee_bps": fee_bps, "fill_model": "next_close" if snapshot else "next_open",
                        "pending_signal": pending[1] if pending else None}, "rows": results}


def event(rows, options):
    bars = _bars(rows, event=True)
    published = instant(options.get("published_at"), "事件公开时间")
    received = instant(options.get("received_at") or published.isoformat(), "材料取得时间")
    if received < published:
        raise PracticeInputError("取得时间早于公开时间，请核对两者的时区或日期。")
    horizon = count(options.get("horizon", 2), "观察期数", 1, 30)
    cutoff = (instant(options["as_of"], "复盘截止时间") if options.get("as_of")
              else max(b["known"] for b in bars))
    start = next((i for i, b in enumerate(bars) if b["start"] > received), len(bars))
    skipped = 0
    while start < len(bars) and bars[start]["known"] <= cutoff and not bars[start]["traded"]:
        start += 1
        skipped += 1
    result, previous = [], None
    metrics = {"skipped_initial_sessions": skipped, "published_at": published.isoformat(), "received_at": received.isoformat(),
               "as_of": cutoff.isoformat(), "horizon": horizon, "car_pp": None, "gap_excess_pp": None}
    for i, bar in enumerate(bars[start:start + horizon]):
        if bar["known"] > cutoff or not bar["traded"]:
            break
        asset_start = previous["close"] if previous else bar["open"]
        market_start = previous["market_close"] if previous else bar["market_open"]
        asset_return = (bar["close"] / asset_start - 1) * 100
        market_return = (bar["market_close"] / market_start - 1) * 100
        excess = asset_return - market_return
        if i == 0 and start and bars[start - 1]["known"] <= cutoff and bars[start - 1]["traded"]:
            prior = bars[start - 1]
            metrics["gap_excess_pp"] = round((bar["open"] / prior["close"]
                                             - bar["market_open"] / prior["market_close"]) * 100, 8)
        result.append({"start_at": (previous["end"] if previous else bar["start"]).isoformat(),
                       "end_at": bar["end"].isoformat(), "asset_return_pct": round(asset_return, 8),
                       "market_return_pct": round(market_return, 8), "ar_pp": round(excess, 8)})
        previous = bar
    if len(result) < horizon:
        return {"status": "pending", "headline": f"观察窗只有 {len(result)} / {horizon} 个完整可用区间。"
                "请检查截止时点、停牌状态和后续行情。", "metrics": metrics, "rows": result}
    metrics["car_pp"] = round(fsum(r["ar_pp"] for r in result), 8)
    return {"status": "ready", "headline": f"{horizon} 个区间累计异常收益为 {metrics['car_pp']:+.2f} 个百分点。",
            "metrics": metrics, "rows": result}
