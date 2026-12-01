"""Frozen long-only holdings and their common, point-in-time quote intervals."""

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, Context, Decimal
from itertools import pairwise

from finahinking.data.local_price_file import MAX_PANEL_ROWS
from finahinking.data.panel_contracts import panel_time, reference
from finahinking.data.units import snapshot_units
from finahinking.p8_2.contracts import DatasetSnapshot

MAX_HOLDINGS = 20
HUNDRED = Decimal(100)
ZERO = Decimal(0)
CALCULATION_CONTEXT = Context(prec=40, rounding=ROUND_HALF_EVEN, Emax=9_999_999, Emin=-9_999_999)
BASE_FIELDS = {"snapshot_ref", "as_of", "holdings", "cash_pct"}
ASSUMPTIONS = (
    "持仓为同币种股票、ETF 多头与现金。每段开始时恢复给定权重，现金收益为零。",
    "按 UTC 日期取观察时点及公开时点均在截止前的最后一条行情。日历取快照内有可见报价的日期。任一所需证券缺报、停牌或停牌状态未知时，排除该日期两侧的区间。",
    "未使用交易所日历。若相邻报价之间有整份快照均无可见报价的周一至周五，该跨日区间保守排除，真实交易所假日也可能在内。仅跨周末的相邻报价可形成区间。",
    "收益按原始收盘价计算，未计分红、拆股调整、交易成本、滑点和汇兑。收益与波动均以每段报价区间为单位，未年化。",
)


class PortfolioInputError(ValueError):
    """An actionable repair for either the HTML or JSON inputs."""


def percent_number(value, label, lower, upper=None):
    if type(value) not in (int, float):
        raise PortfolioInputError(f"{label}需要填写有限数值，单位为百分数。")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite or value < lower or (upper is not None and value > upper):
        raise PortfolioInputError(f"{label}超出范围。请核对百分数、符号与价格下限。")
    return float(value) if value else 0.0


def research_time(clock):
    if (not isinstance(clock, str) or len(clock) > 48 or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d{1,9})?)?(Z|[+-]\d{2}:\d{2})", clock)):
        raise PortfolioInputError("截止时点需要带时区的 ISO 日期时间，例如 2026-05-08T16:15:00Z。")
    try:
        return panel_time(clock)
    except (ValueError, TypeError, OverflowError):
        raise PortfolioInputError("截止时点需要有效的带时区日期时间。请核对年月日和时区。") from None


def price_currency(snapshot):
    try:
        units = snapshot_units(snapshot.provenance.get("units"))
    except (TypeError, ValueError):
        units = {}
    currency = units.get("price_currency")
    if not currency or currency == "UNKNOWN":
        raise PortfolioInputError("组合需要统一且已声明的价格币种。请先在数据准备页核对行情单位。")
    if snapshot.provenance.get("adjustment") != "RAW":
        raise PortfolioInputError("请使用已声明 RAW 原始价格口径的快照，以核对共同区间的收盘价。")
    return currency


def canonical_holdings(snapshot, values, *, shocks=False):
    if reference(values["snapshot_ref"]) != snapshot.fingerprint:
        raise PortfolioInputError("快照指纹不匹配，请重新选择行情。")
    cutoff = research_time(values["as_of"])
    cash = percent_number(values["cash_pct"], "现金权重", 0, 100)
    positions = values["holdings"]
    if not isinstance(positions, list) or len(positions) > MAX_HOLDINGS:
        raise PortfolioInputError(f"持仓应为至多 {MAX_HOLDINGS} 项的数组，全现金组合使用空数组。")
    instruments = set(snapshot.instruments)
    classes = snapshot.provenance.get("asset_classes")
    fields = {"instrument", "weight_pct", "shock_pct"} if shocks else {"instrument", "weight_pct"}
    holdings, seen = [], set()
    for position in positions:
        if not isinstance(position, dict) or set(position) != fields:
            prompt = "标的代码、权重百分数和假设涨跌百分数" if shocks else "标的代码和权重百分数"
            raise PortfolioInputError(f"每项持仓需要{prompt}。")
        asset = position["instrument"]
        if not isinstance(asset, str) or asset not in instruments or asset in seen:
            raise PortfolioInputError("持仓代码必须来自所选快照，每个代码只能填写一次。")
        seen.add(asset)
        weight = percent_number(position["weight_pct"], "持仓权重", 0, 100)
        row = {"instrument": asset, "weight_pct": weight}
        if shocks:
            row["shock_pct"] = percent_number(position["shock_pct"], "假设涨跌", -100)
        if weight:
            if not isinstance(classes, dict) or classes.get(asset) not in ("EQUITY", "ETF"):
                raise PortfolioInputError("持仓需要在快照中声明为股票或 ETF。请在数据准备页补齐资产类别。")
            holdings.append(row)
    total = sum((Decimal(str(row["weight_pct"])) for row in holdings), Decimal(str(cash)))
    if abs(total - HUNDRED) > Decimal("1e-12"):
        raise PortfolioInputError("证券权重与现金权重合计必须为 100%。请同时调整现金栏。")
    return {"snapshot_ref": values["snapshot_ref"], "as_of": cutoff.isoformat(),
            "holdings": sorted(holdings, key=lambda row: row["instrument"]), "cash_pct": cash}


def balanced_weights(clean):
    cash = Decimal(str(clean["cash_pct"]))
    weights = {row["instrument"]: Decimal(str(row["weight_pct"])) for row in clean["holdings"]}
    # JSON decimals such as 100/3 are already checked to one trillionth of a
    # percentage point. Give that residual to the largest position.
    rounding = HUNDRED - sum(weights.values(), cash)
    largest = max(weights, key=weights.get, default=None)
    if largest is None or cash >= weights[largest]:
        cash += rounding
    else:
        weights[largest] += rounding
    return weights, cash


def _quote_calendar(snapshot, instruments, cutoff, *, snapshot_calendar):
    """Build the visible UTC calendar before intersecting tradable prices."""
    marks = defaultdict(dict)
    for row in snapshot.observations:
        if row.available_at is None or not row.timestamp <= row.available_at <= cutoff:
            continue
        if row.instrument in instruments:
            # DatasetSnapshot orders observations for each instrument by time.
            marks[row.timestamp.tz_convert("UTC").date()][row.instrument] = row
        elif snapshot_calendar:
            marks.setdefault(row.timestamp.tz_convert("UTC").date(), {})
    dates = sorted(marks)
    usable = {day: {asset: row.close for asset, row in rows.items() if row.suspended is False}
              for day, rows in marks.items()}
    common = {day for day in dates if len(usable[day]) == len(instruments)}
    by_asset = []
    for asset in instruments:
        visible_days = [day for day in dates if asset in marks[day]]
        usable_days = [day for day in visible_days if asset in usable[day]]
        by_asset.append({
            "instrument": asset, "visible_dates": len(visible_days), "usable_dates": len(usable_days),
            "suspended_dates": sum(marks[day][asset].suspended is True for day in visible_days),
            "unknown_suspension_dates": sum(marks[day][asset].suspended is None for day in visible_days),
            "first_usable_date": usable_days[0].isoformat() if usable_days else None,
            "last_usable_date": usable_days[-1].isoformat() if usable_days else None,
        })
    published = {day: max((row.available_at for row in marks[day].values()), default=None) for day in common}
    return dates, usable, common, by_asset, published


def quote_calendar(snapshot, instruments, cutoff, *, snapshot_calendar):
    return _quote_calendar(snapshot, instruments, cutoff, snapshot_calendar=snapshot_calendar)[:4]


def as_number(value):
    if value is None:
        return None
    number = float(value)
    if not math.isfinite(number):
        raise PortfolioInputError("价格涨跌或波动超过可保存的数值范围。请核对原始行情及价格单位。")
    return number if number else 0.0


def average(values):
    # Center on the first observation so a constant repeating decimal has
    # exactly zero centered observations as well.
    if not values:
        return None
    return values[0] + sum((v - values[0] for v in values), ZERO) / len(values)


@dataclass
class DailyPortfolio:
    currency: str
    cutoff: str
    weights: dict
    classes: dict
    returns_pct: dict
    portfolio_pct: list
    coverage: dict
    interval_availability: list = field(default_factory=list)

    def result_header(self, snapshot, version):
        return {"method_version": version, "data_mode": snapshot.mode, "price_currency": self.currency,
                "price_basis": "RAW", "visibility_cutoff": self.cutoff, "coverage": self.coverage}


def _crosses_unobserved_weekday(start, end):
    span = (end - start).days
    # Four or more calendar days always contain a weekday strictly between
    # the endpoints. Short spans can cross a regular two-day weekend.
    return span > 3 or any((start.weekday() + delta) % 7 < 5 for delta in range(1, span))


def prepare(snapshot, inputs, *, benchmark=False):
    if not isinstance(snapshot, DatasetSnapshot):
        raise PortfolioInputError("请选择一份冻结行情快照。")
    fields = BASE_FIELDS | ({"benchmark"} if benchmark else set())
    if not isinstance(inputs, dict) or set(inputs) != fields:
        raise PortfolioInputError("请按表单提交快照、研究截止、证券持仓、现金权重及本实验的参数。")
    clean = canonical_holdings(snapshot, inputs)
    currency = price_currency(snapshot)
    classes = snapshot.provenance.get("asset_classes") or {}
    weights, cash = balanced_weights(clean)
    if benchmark:
        asset = inputs["benchmark"]
        if (not isinstance(asset, str) or asset not in snapshot.instruments
                or not isinstance(classes, dict) or classes.get(asset) not in ("EQUITY", "ETF")):
            raise PortfolioInputError("请选择同一快照内已声明为股票或 ETF 的一个基准标的。")
        clean["benchmark"] = asset
        weights.setdefault(asset, ZERO)
    assets = sorted(weights)
    cash_id = f"CASH/{currency}"
    fractions = {asset: weights[asset] / HUNDRED for asset in assets}
    fractions[cash_id] = cash / HUNDRED
    cutoff = min(panel_time(clean["as_of"]), snapshot.as_of.tz_convert("UTC"))
    dates, usable, common, by_asset, published = _quote_calendar(snapshot, assets, cutoff, snapshot_calendar=bool(assets))
    if len(dates) > MAX_PANEL_ROWS:
        raise PortfolioInputError(f"可见报价日超过 {MAX_PANEL_ROWS} 个。请缩短研究截止时点或导入较短的行情。")
    returns = {asset: [] for asset in fractions}
    portfolio = []
    intervals, segments, availability = [], [], []
    max_gap = 0
    unconfirmed_calendar = 0
    for start, end in pairwise(dates):
        if start not in common or end not in common:
            continue
        if _crosses_unobserved_weekday(start, end):
            unconfirmed_calendar += 1
            continue
        a, b = start.isoformat(), end.isoformat()
        intervals.append([a, b])
        availability.append(max(published[start], published[end]).isoformat() if assets else None)
        if not segments or segments[-1]["end"] != a:
            segments.append({"start": a, "end": b, "return_intervals": 0})
        segments[-1]["end"] = b
        segments[-1]["return_intervals"] += 1
        max_gap = max(max_gap, (end - start).days)
        total = ZERO
        for asset in assets:
            before = Decimal(str(usable[start][asset]))
            after = Decimal(str(usable[end][asset]))
            change = (after - before) * HUNDRED / before
            returns[asset].append(change)
            total += fractions[asset] * change
        returns[cash_id].append(ZERO)
        portfolio.append(total)
    coverage = {"visible_dates": len(dates), "common_dates": len(common), "return_intervals": len(intervals),
                "skipped_intervals": max(0, len(dates) - 1) - len(intervals),
                "unconfirmed_calendar_intervals": unconfirmed_calendar, "by_instrument": by_asset,
                "first_return_start": intervals[0][0] if intervals else None,
                "last_return_end": intervals[-1][1] if intervals else None,
                "max_interval_calendar_days": max_gap or None, "segments": segments, "intervals": intervals}
    asset_classes = {asset: classes[asset] for asset in assets}
    asset_classes[cash_id] = "CASH"
    return clean, DailyPortfolio(currency, cutoff.isoformat(), fractions, asset_classes, returns, portfolio, coverage, availability)
