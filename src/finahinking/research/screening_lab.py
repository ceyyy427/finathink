"""Point-in-time cross-sectional ranks over a frozen daily price snapshot."""

import re
from collections import defaultdict
from itertools import groupby, pairwise
from math import fsum, isfinite
from statistics import mean, stdev

import pandas as pd

from finahinking.data.panel_contracts import CURRENCIES
from finahinking.p8_2.contracts import DatasetSnapshot

FACTORS = {"momentum": "动量", "volatility": "低波动", "liquidity": "流动性"}
DEFAULT_WEIGHTS = {"momentum": 50, "volatility": 30, "liquidity": 20}
DEFAULT_LOOKBACK = 5
DEFAULT_MAX_AGE = 5
METHOD = "cross-sectional-daily-rank.v1"
_AS_OF = re.compile(r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,9})?)?(?:Z|[+-]\d{2}:\d{2}))?")
_SYMBOL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")


class ScreeningInputError(ValueError):
    """An actionable user-facing error that contains no private source data."""


def _instant(value):
    try:
        if not isinstance(value, str) or not _AS_OF.fullmatch(value):
            raise ValueError
        if len(value) == 10:
            return pd.Timestamp(value, tz="UTC") + pd.Timedelta(days=1) - pd.Timedelta(nanoseconds=1)
        return pd.Timestamp(value).tz_convert("UTC")
    except (ValueError, TypeError, OverflowError):
        raise ScreeningInputError("截止时点请填写 UTC 日期或带时区的 ISO 时间。") from None


def _integer(value, label, minimum, maximum):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,3}", value):
        value = int(value)
    if type(value) is not int or not minimum <= value <= maximum:
        raise ScreeningInputError(f"{label}需要是 {minimum} 至 {maximum} 之间的整数。")
    return value


def _weights(value):
    if not isinstance(value, dict) or set(value) != set(FACTORS):
        raise ScreeningInputError("请同时填写动量、低波动和流动性的相对权重。")
    result = {}
    for factor, label in FACTORS.items():
        try:
            if isinstance(value[factor], bool):
                raise TypeError
            weight = float(value[factor])
            if not isfinite(weight) or weight < 0:
                raise ValueError
        except (ValueError, TypeError, OverflowError):
            raise ScreeningInputError(f"{label}权重需要是非负有限数。") from None
        result[factor] = weight
    if max(result.values()) == 0:
        raise ScreeningInputError("至少一个因子的权重需要大于零。")
    return result


def _symbols(value):
    if value is None or value == "":
        return []
    if isinstance(value, str):
        value = re.split(r"[\s,，]+", value.strip())
    if (not isinstance(value, list) or len(value) > 100 or
            any(not isinstance(symbol, str) or not _SYMBOL.fullmatch(symbol) for symbol in value)):
        raise ScreeningInputError("请填写最多 100 个标的代码，用逗号或空格分开。")
    if len(value) != len(set(value)):
        raise ScreeningInputError("自选标的中有重复代码，请每个代码只保留一次。")
    return sorted(value)


def normalize_inputs(snapshot, inputs):
    if not isinstance(snapshot, DatasetSnapshot):
        raise ScreeningInputError("请选择已有的冻结行情快照。")
    if not isinstance(inputs, dict) or set(inputs) - {
        "snapshot_ref", "as_of", "lookback", "max_age_days", "weights", "asset_class", "instruments"
    }:
        raise ScreeningInputError("请核对筛选的快照、截止时点、回看期数、标的与权重。")
    ref = snapshot.fingerprint
    if inputs.get("snapshot_ref", ref) != ref:
        raise ScreeningInputError("输入指纹与冻结行情不一致，请重新选择快照。")
    asset_class = inputs.get("asset_class", "ALL")
    if asset_class not in ("ALL", "EQUITY", "ETF"):
        raise ScreeningInputError("标的类型请选择全部、股票或 ETF。")
    requested = inputs.get("as_of", "")
    cutoff = snapshot.as_of.tz_convert("UTC") if requested == "" else _instant(requested)
    return {"snapshot_ref": ref, "as_of": cutoff.isoformat(), "asset_class": asset_class,
            "instruments": _symbols(inputs.get("instruments")),
            "lookback": _integer(inputs.get("lookback", DEFAULT_LOOKBACK), "回看期数", 2, 252),
            "max_age_days": _integer(inputs.get("max_age_days", DEFAULT_MAX_AGE), "行情有效天数", 0, 365),
            "weights": _weights(inputs.get("weights", DEFAULT_WEIGHTS))}


def _turnover(row, currency, volume_unit, adjustment):
    if currency not in CURRENCIES:
        return None, None
    if row.amount is not None:
        return row.amount, "reported"
    if volume_unit in ("shares", "units") and adjustment == "RAW":
        value = row.close * row.volume
        if isfinite(value):
            return value, "close_times_volume"
    return None, None


def _factors(records, active, currency, volume_unit, adjustment, periods):
    prices = [row.close for row in records]
    metrics = dict.fromkeys(FACTORS)
    sources = {"reported": 0, "close_times_volume": 0}
    if {"momentum", "volatility"} & active:
        if adjustment != "RAW":
            return None, "unknown_price_basis", "价格口径缺少 RAW 原始收盘价声明。"
        if "momentum" in active:
            metrics["momentum"] = prices[-1] / prices[0] - 1
        if "volatility" in active:
            returns = [b / a - 1 for a, b in pairwise(prices)]
            if not all(isfinite(value) for value in returns):
                return None, "numeric_range", "窗口内的价格比率超出可计算范围。"
            metrics["volatility"] = stdev(returns)
    if "liquidity" in active:
        if currency not in CURRENCIES:
            return None, "unknown_currency", "流动性比较需要快照声明统一的价格币种。"
        amounts = []
        for row in records[-periods:]:
            amount, source = _turnover(row, currency, volume_unit, adjustment)
            if amount is None:
                return None, "missing_turnover", "窗口内缺少成交额，估算需要原始收盘价和以股或份计的成交量。"
            amounts.append(amount)
            sources[source] += 1
        metrics["liquidity"] = mean(amounts)
    if any(not isfinite(metrics[name]) for name in active):
        return None, "numeric_range", "窗口内的价格或成交额超出可计算范围。"
    return {"metrics": metrics, "liquidity_sources": sources}, None, None


def _rank(rows, weights):
    # Scaling by the largest weight also supports finite weights whose sum overflows.
    largest = max(weights.values())
    scaled = {key: weight / largest for key, weight in weights.items()}
    total = fsum(scaled.values())
    shares = {key: value / total for key, value in scaled.items()}
    for row in rows:
        row["percentiles"] = dict.fromkeys(FACTORS)
        row["contributions"] = dict.fromkeys(FACTORS, 0.0)
    for key, weight in shares.items():
        if not weights[key]:
            continue

        def comparable(row, factor=key):
            value = row["metrics"][factor]
            return float(format(value, ".12g")) if factor == "liquidity" else round(value, 12)

        ordered = sorted(rows, key=comparable, reverse=key == "volatility")
        begin = 0
        for _, tied in groupby(ordered, key=comparable):
            group = list(tied)
            mid = begin + (len(group) - 1) / 2
            pct = 50.0 if len(rows) == 1 else 100 * mid / (len(rows) - 1)
            for row in group:
                row["percentiles"][key] = pct
                row["contributions"][key] = weight * pct
            begin += len(group)
    for row in rows:
        row["score"] = round(fsum(row["contributions"].values()), 10)
    rows.sort(key=lambda row: (-row["score"], row["instrument"]))
    previous, rank = None, 0
    for index, row in enumerate(rows, 1):
        if row["score"] != previous:
            rank = index
        row["rank"], previous = rank, row["score"]
    return shares


def _example(records, active, units, adjustment, periods):
    evidence = []
    for index, row in enumerate(records):
        amount, source = None, None
        if "liquidity" in active and index >= len(records) - periods:
            amount, source = _turnover(row, units.get("price_currency"), units.get("volume_unit"), adjustment)
        evidence.append({"date": row.timestamp.tz_convert("UTC").date().isoformat(),
                         "observed_at": row.timestamp.tz_convert("UTC").isoformat(),
                         "available_at": row.available_at.tz_convert("UTC").isoformat(),
                         "close": row.close, "volume": row.volume, "turnover": amount, "turnover_source": source,
                         "return": (row.close / records[index - 1].close - 1
                                    if index and "volatility" in active else None)})
    return evidence


def rank_visible(provenance, mode, params, effective, visible):
    """Apply the screen to UTC daily bars already visible at this decision instant.

    Each day's bars are ordered by observation time, as they are in a snapshot.
    This also lets a historical study supply just its point-in-time view.
    """
    requested = pd.Timestamp(params["as_of"])
    active = {key for key, value in params["weights"].items() if value > 0}
    periods = params["lookback"]
    needed = periods + int(bool({"momentum", "volatility"} & active))
    # Infer membership only from published rows. An explicitly requested symbol can
    # still be reported as missing without revealing whether it appears in the future.
    instruments = params["instruments"] or sorted(visible)
    classes = provenance.get("asset_classes")
    classes = classes if isinstance(classes, dict) else {}
    types = ("EQUITY", "ETF") if params["asset_class"] == "ALL" else (params["asset_class"],)
    dates = sorted({day for symbol in instruments if classes.get(symbol) in types
                    for day, bars in visible.get(symbol, {}).items() if len(bars) == 1 and
                    bars[0].suspended is False and bars[0].available_at >= bars[0].timestamp})[-needed:]
    units = provenance.get("units")
    units = units if isinstance(units, dict) else {}
    declared_currency = units.get("price_currency")
    currency = declared_currency if isinstance(declared_currency, str) and declared_currency in CURRENCIES else "UNKNOWN"
    volume_unit = units.get("volume_unit") if units.get("volume_unit") in ("shares", "units") else "UNKNOWN"
    adjustment = "RAW" if provenance.get("adjustment") == "RAW" else "UNKNOWN"
    rows, excluded = [], []
    for symbol in instruments:
        daily = visible.get(symbol, {})
        kind = classes.get(symbol)
        last_day = max(daily, default=None)
        latest = daily[last_day][-1] if last_day else None
        matched = [day for day in dates if day in daily]
        row = {"instrument": symbol, "asset_class": kind if kind in ("EQUITY", "ETF") and latest else "UNKNOWN",
               "visible_days": len(daily), "window_days": len(matched),
               "last_observed_at": latest.timestamp.tz_convert("UTC").isoformat() if latest else None,
               "last_available_at": latest.available_at.tz_convert("UTC").isoformat() if latest else None}
        if latest is None:
            reason, message = "no_visible_prices", "截止时点没有可用行情，请核对标的和可用时间。"
        elif kind not in ("EQUITY", "ETF"):
            reason, message = "unknown_asset_class", "快照未声明此标的是股票或 ETF。"
        elif kind not in types:
            reason, message = "class_filter", "资产类型在本次选择范围之外。"
        elif (requested.date() - last_day).days > params["max_age_days"]:
            reason, message = "stale_price", "最近可见报价距截止日已超过所设有效天数。"
        elif len(daily[last_day]) != 1:
            reason, message = "multiple_daily_bars", "最近 UTC 日期出现多条行情，请先准备每个标的每日一条的收盘记录。"
        elif latest.available_at < latest.timestamp:
            reason, message = "invalid_availability", "最近报价的可用时间早于行情发生时间，请核对时间字段。"
        elif latest.suspended is True:
            reason, message = "suspended", "最近可见行情标记为停牌。"
        elif latest.suspended is None:
            reason, message = "unknown_suspension", "最近可见行情缺少明确的停牌状态。"
        elif len(matched) != needed:
            reason, message = "incomplete_window", f"比较窗口需要 {needed} 个观测日，此标的覆盖 {len(matched)} 个。"
        elif any(len(daily[day]) != 1 for day in dates):
            reason, message = "multiple_daily_bars", "同一 UTC 日期出现多条行情，请先准备每个标的每日一条的收盘记录。"
        else:
            records = [daily[day][0] for day in dates]
            if any(item.available_at < item.timestamp for item in records):
                reason, message = "invalid_availability", "有记录的可用时间早于行情发生时间，请核对时间字段。"
            elif any(item.suspended is not False for item in records):
                reason, message = "window_suspension", "比较窗口内有停牌记录或缺少明确的停牌状态。"
            else:
                values, reason, message = _factors(records, active, currency, volume_unit, adjustment, periods)
                if reason is None:
                    available = max(item.available_at for item in records).tz_convert("UTC").isoformat()
                    rows.append({**row, **values, "window_available_at": available})
                    continue
        excluded.append({**row, "reason_code": reason, "reason": message})
    shares = _rank(rows, params["weights"])
    example = None
    if rows:
        first = rows[0]["instrument"]
        records = [visible[first][day][0] for day in dates]
        example = {"instrument": first, "observations": _example(records, active,
                   {"price_currency": currency, "volume_unit": volume_unit}, adjustment, periods)}
    return {"method_version": METHOD, "as_of": params["as_of"], "data_mode": mode,
            "visibility_cutoff": effective.isoformat(), "weight_shares": shares,
            "units": {"price_currency": currency, "volume_unit": volume_unit, "adjustment": adjustment,
                      "momentum": "period_return_ratio", "volatility": "sample_std_per_observation",
                      "liquidity": currency, "score": "points_out_of_100"},
            "window": {"dates": [day.isoformat() for day in dates], "required_days": needed},
            "coverage": {"universe": len(instruments), "eligible": len(rows), "excluded": len(excluded)},
            "rows": rows, "excluded": excluded, "worked_example": example}


def screen_experiment(snapshot, inputs):
    """Return the canonical inputs together with the result for the local notebook."""
    params = normalize_inputs(snapshot, inputs)
    effective = min(pd.Timestamp(params["as_of"]), snapshot.as_of.tz_convert("UTC"))
    visible = defaultdict(lambda: defaultdict(list))
    for row in snapshot.available_observations(effective):
        visible[row.instrument][row.timestamp.tz_convert("UTC").date()].append(row)
    return params, rank_visible(snapshot.provenance, snapshot.mode, params, effective, visible)


def calculate(snapshot, inputs):
    """Reproduce the screen from the recorded snapshot and its exact parameters."""
    return screen_experiment(snapshot, inputs)[1]
