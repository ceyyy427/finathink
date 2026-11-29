"""Single-currency, long-only price stress on a frozen point-in-time snapshot."""

import math
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal
from itertools import pairwise

from finahinking.data.panel_contracts import panel_time, reference
from finahinking.data.units import snapshot_units

from .risk_runtime import empirical_cvar

VERSION = "portfolio-stress.v1"
MAX_HOLDINGS = 20
MIN_INTERVALS = 20
_FIELDS = {"snapshot_ref", "as_of", "holdings", "cash_pct", "loss_budget_pct"}
_HUNDRED = Decimal(100)
_ZERO = Decimal(0)


class StressInputError(ValueError):
    """A repair instruction suitable for both the native form and the API."""


def _number(value, label, lower, upper=None):
    if type(value) not in (int, float):
        raise StressInputError(f"{label}需要填写有限数值，单位为百分数。")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite or value < lower or (upper is not None and value > upper):
        raise StressInputError(f"{label}超出范围。请核对百分数、符号与价格下限。")
    return float(value) if value else 0.0


def _output(value):
    number = float(value)
    if not math.isfinite(number):
        raise StressInputError("输入的数量级超出可复算范围。请核对价格与情景百分数。")
    return number if number else 0.0


def _inputs(snapshot, values):
    if not isinstance(values, dict) or set(values) != _FIELDS:
        raise StressInputError("请提交快照、截止时点、证券持仓、现金权重和损失预算。")
    if reference(values["snapshot_ref"]) != snapshot.fingerprint:
        raise StressInputError("快照指纹不匹配，请重新选择行情。")
    clock = values["as_of"]
    if (not isinstance(clock, str) or len(clock) > 48 or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d{1,9})?)?(Z|[+-]\d{2}:\d{2})", clock)):
        raise StressInputError("截止时点需要带时区的 ISO 日期时间，例如 2026-05-08T16:15:00Z。")
    cutoff = panel_time(clock)
    cash = _number(values["cash_pct"], "现金权重", 0, 100)
    budget = _number(values["loss_budget_pct"], "损失预算", 0, 100)
    positions = values["holdings"]
    if not isinstance(positions, list) or len(positions) > MAX_HOLDINGS:
        raise StressInputError(f"持仓应为至多 {MAX_HOLDINGS} 项的数组，全现金组合使用空数组。")
    instruments = set(snapshot.instruments)
    classes = snapshot.provenance.get("asset_classes")
    holdings, seen = [], set()
    for position in positions:
        if not isinstance(position, dict) or set(position) != {"instrument", "weight_pct", "shock_pct"}:
            raise StressInputError("每项持仓需要标的代码、权重百分数和假设涨跌百分数。")
        asset = position["instrument"]
        if not isinstance(asset, str) or asset not in instruments or asset in seen:
            raise StressInputError("持仓代码必须来自所选快照，每个代码只能填写一次。")
        seen.add(asset)
        weight = _number(position["weight_pct"], "持仓权重", 0, 100)
        shock = _number(position["shock_pct"], "假设涨跌", -100)
        if weight:
            if not isinstance(classes, dict) or classes.get(asset) not in ("EQUITY", "ETF"):
                raise StressInputError("持仓需要在快照中声明为股票或 ETF。请在数据准备页补齐资产类别。")
            holdings.append({"instrument": asset, "weight_pct": weight, "shock_pct": shock})
    total = sum((Decimal(str(row["weight_pct"])) for row in holdings), Decimal(str(cash)))
    if abs(total - _HUNDRED) > Decimal("1e-12"):
        raise StressInputError("证券权重与现金权重合计必须为 100%。请同时调整现金栏。")
    return {"snapshot_ref": values["snapshot_ref"], "as_of": cutoff.isoformat(),
            "holdings": sorted(holdings, key=lambda row: row["instrument"]),
            "cash_pct": cash, "loss_budget_pct": budget}


def _price_basis(snapshot):
    try:
        units = snapshot_units(snapshot.provenance.get("units"))
    except (TypeError, ValueError):
        units = {}
    currency = units.get("price_currency")
    if not currency or currency == "UNKNOWN":
        raise StressInputError("组合需要统一且已声明的价格币种。请先在数据准备页核对行情单位。")
    if snapshot.provenance.get("adjustment") != "RAW":
        raise StressInputError("请使用已声明 RAW 原始价格口径的快照，以核对共同区间的收盘价。")
    return currency


def _history(snapshot, weights_pct, cutoff):
    weights = {asset: float(weight / _HUNDRED) for asset, weight in weights_pct.items()}
    # Only visible observations can create an evaluation date or break an interval.
    # The snapshot contract sorts each asset by instant. The last visible mark wins.
    marks = defaultdict(dict)
    for row in snapshot.observations:
        if (row.instrument in weights and row.available_at is not None
                and row.timestamp <= row.available_at <= cutoff):
            day = row.timestamp.tz_convert("UTC").date()
            marks[day][row.instrument] = row
    dates = sorted(marks)
    usable = {day: {asset: row.close for asset, row in rows.items() if row.suspended is False}
              for day, rows in marks.items()}
    common = {day for day in dates if len(usable[day]) == len(weights)}
    by_asset = []
    for asset in weights:
        visible_days = [day for day in dates if asset in marks[day]]
        usable_days = [day for day in visible_days if asset in usable[day]]
        by_asset.append({
            "instrument": asset, "visible_dates": len(visible_days), "usable_dates": len(usable_days),
            "suspended_dates": sum(marks[day][asset].suspended is True for day in visible_days),
            "unknown_suspension_dates": sum(marks[day][asset].suspended is None for day in visible_days),
            "first_usable_date": usable_days[0].isoformat() if usable_days else None,
            "last_usable_date": usable_days[-1].isoformat() if usable_days else None,
        })
    if any(row["visible_dates"] == 0 for row in by_asset):
        raise StressInputError("至少一项持仓在截止时点没有已公开的行情。请核对标的、可用时间和截止时点。")
    returns = []
    first_start = last_end = None
    worst = None
    max_gap = 0
    for start, end in pairwise(dates):
        if start not in common or end not in common:
            continue
        change = _output(math.fsum(
            weight * (usable[end][asset] / usable[start][asset] - 1)
            for asset, weight in weights.items()
        ))
        returns.append(change)
        first_start = first_start or start.isoformat()
        last_end = end.isoformat()
        max_gap = max(max_gap, (end - start).days)
        if worst is None or change < worst[0]:
            worst = change, start.isoformat(), end.isoformat()
    size = len(returns)
    coverage = {
        "visible_dates": len(dates), "common_dates": len(common), "return_intervals": size,
        "skipped_intervals": max(0, len(dates) - 1) - size,
        "first_common_date": min(common).isoformat() if common else None,
        "last_common_date": max(common).isoformat() if common else None,
        "first_return_start": first_start, "last_return_end": last_end,
        "max_interval_calendar_days": max_gap or None, "by_instrument": by_asset,
    }
    history = {"status": "INSUFFICIENT_HISTORY" if weights else "CASH_ONLY", "confidence_pct": 95,
               "minimum_intervals": MIN_INTERVALS, "var_pct": None if weights else 0.0,
               "es_pct": None if weights else 0.0, "worst_interval": None}
    if worst is not None:
        history["worst_interval"] = {"start": worst[1], "end": worst[2],
                                     "return_pct": _output(worst[0] * 100)}
    if size >= MIN_INTERVALS:
        losses = sorted(-value for value in returns)
        rank = (95 * size + 99) // 100
        history.update(status="AVAILABLE", var_pct=_output(max(0.0, losses[rank - 1]) * 100),
                       es_pct=_output(empirical_cvar(returns, .95) * 100))
    return coverage, history


def _reverse(holdings, portfolio_return, budget):
    shocks = {row["instrument"]: Decimal(str(row["shock_pct"])) for row in holdings}
    lowest = min(shocks.values(), default=_ZERO)
    max_scale = -_HUNDRED / lowest if lowest < 0 else None
    binding = [asset for asset, shock in shocks.items() if max_scale is not None and shock == lowest]
    max_loss = max(_ZERO, -portfolio_return * max_scale) if max_scale is not None else _ZERO
    required = None
    if budget == 0:
        status, required = "ZERO_BUDGET", _ZERO
    elif portfolio_return == 0:
        status = "ZERO_SENSITIVITY"
    elif portfolio_return > 0:
        status = "NON_LOSS_DIRECTION"
    elif budget * (-lowest) > (-portfolio_return) * _HUNDRED:
        status = "BEYOND_ASSET_FLOOR"
    else:
        status, required = "REACHABLE", budget / (-portfolio_return)
    return {
        "status": status, "attainable": required is not None, "loss_budget_pct": _output(budget),
        "required_scale": _output(required) if required is not None else None,
        "max_scale": _output(max_scale) if max_scale is not None else None,
        "max_loss_pct": _output(max_loss), "binding_instruments": binding,
        "required_shocks": [{"instrument": asset, "shock_pct": _output(shock * required)}
                            for asset, shock in shocks.items()] if required is not None else [],
    }


def evaluate(snapshot, inputs):
    """Return the canonical recording inputs and their deterministic result."""
    clean = _inputs(snapshot, inputs)
    currency = _price_basis(snapshot)
    holdings = clean["holdings"]
    cash = Decimal(str(clean["cash_pct"]))
    weights = {row["instrument"]: Decimal(str(row["weight_pct"])) for row in holdings}
    # Recover the exact budget from decimal JSON representations of recurring
    # fractions such as 100/3. _inputs rejects any material discrepancy.
    rounding = _HUNDRED - sum(weights.values(), cash)
    largest = max(weights, key=weights.get, default=None)
    if largest is None or cash >= weights[largest]:
        cash += rounding
    else:
        weights[largest] += rounding
    budget = Decimal(str(clean["loss_budget_pct"]))
    classes = snapshot.provenance.get("asset_classes", {})
    class_weights = {"EQUITY": _ZERO, "ETF": _ZERO, "CASH": cash}
    attribution = []
    hhi = (cash / _HUNDRED) ** 2
    total_return = _ZERO
    for row in holdings:
        asset = row["instrument"]
        weight = weights[asset]
        contribution = weight / _HUNDRED * Decimal(str(row["shock_pct"]))
        total_return += contribution
        hhi += (weight / _HUNDRED) ** 2
        class_weights[classes[asset]] += weight
        attribution.append({**row, "weight_pct": _output(weight), "asset_class": classes[asset],
                            "contribution_pct": _output(contribution)})
    # A snapshot security identifier cannot contain a slash. The cash leg can
    # therefore be matched by identity when positions change between receipts.
    attribution.append({"instrument": f"CASH/{currency}", "asset_class": "CASH", "weight_pct": _output(cash),
                        "shock_pct": 0.0, "contribution_pct": 0.0})
    loss = max(_ZERO, -total_return)
    requested = panel_time(clean["as_of"])
    # A later research clock is valid for a screening handoff. The frozen
    # snapshot can never supply prices beyond its own declared boundary.
    cutoff = min(requested, snapshot.as_of.tz_convert("UTC"))
    coverage, history = _history(snapshot, weights, cutoff)
    last_common = coverage["last_common_date"]
    coverage["last_common_age_days"] = (requested.date() - date.fromisoformat(last_common)).days if last_common else None
    result = {
        "method_version": VERSION, "data_mode": snapshot.mode, "price_currency": currency,
        "price_basis": "RAW", "visibility_cutoff": cutoff.isoformat(), "coverage": coverage, "historical": history,
        "scenario": {"return_pct": _output(total_return), "loss_pct": _output(loss),
                     "loss_budget_pct": _output(budget), "budget_headroom_pct": _output(budget - loss),
                     "budget_status": "OVER" if loss > budget else "AT" if loss == budget else "WITHIN",
                     "attribution": attribution},
        "concentration": {"hhi": _output(hhi),
                          "class_weights_pct": {key: _output(value) for key, value in class_weights.items()},
                          "largest_security": max(weights, key=weights.get, default=None),
                          "largest_security_weight_pct": _output(max(weights.values(), default=_ZERO))},
        "reverse_stress": _reverse(holdings, total_return, budget),
        "assumptions": [
            "证券为股票或 ETF 多头，权重与现金合计 100%。现金与证券使用同一币种，现金收益与情景冲击均为零。",
            "每个 UTC 日期采用研究时点和快照截止前均已公开的最后一条价格记录。只使用停牌状态明确为正常的价格，停牌、状态未知或缺数日期两侧的区间均排除。",
            "各区间用给定期初权重乘以原始收盘价涨跌。相邻报价的日历跨度可变，结果未年化。拆股、分红、成本、滑点及汇兑均未调整。",
            "历史 VaR 取升序损失的第 ceil(0.95 × 区间数) 项。ES 取最差 5% 的平均损失，边界按样本比例计入。两项以零为下限，至少需要 20 段收益。",
            "HHI 为所有权重比例的平方和，含现金。ETF 整只计量，其底层成分重合度未计入。",
            "逆向压力将所有持仓的给定冲击同时乘以非负倍数，截止于首个持仓下跌 100%。涨跌符号、相对大小和现金假设固定。",
        ],
    }
    return clean, result


def calculate(snapshot, inputs):
    """Recompute the result using only the supplied snapshot and frozen inputs."""
    return evaluate(snapshot, inputs)[1]
