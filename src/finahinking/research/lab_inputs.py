"""A fixed daily market panel and coverage metadata for the two research labs."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta

from finahinking.p8_2.contracts import DatasetSnapshot, MarketObservation

from .snapshot_summary import snapshot_summary

ASSETS = {"EQ-A": "EQUITY", "EQ-B": "EQUITY", "EQ-C": "EQUITY", "EQ-D": "EQUITY",
          "ETF-A": "ETF", "ETF-B": "ETF"}


def lab_sample():
    dates = []
    stamp = datetime(2026, 1, 5, 16, tzinfo=UTC)
    while len(dates) < 90:
        if stamp.weekday() < 5:
            dates.append(stamp)
        stamp += timedelta(days=1)
    observations = []
    for i, instrument in enumerate(sorted(ASSETS)):
        cents = 7000 + 1300 * i
        for day, stamp in enumerate(dates):
            # Integer cents keep the public example identical across architectures.
            movement = ((day * (7 + i) + i * 11) % 23 - 11) * (i + 1)
            movement += (2 + i) * (1 if (day // 18 + i) % 3 else -2)
            if day in (29, 61, 84):
                movement -= 14 * (i + 1)
            close = cents + movement
            volume = 100_000 + 59_000 * i + 1750 * ((day * 17 + i) % 29)
            observations.append(MarketObservation(
                instrument, stamp, cents / 100, (max(close, cents) + 3) / 100,
                (min(close, cents) - 3) / 100, close / 100, volume,
                amount=close * volume / 100, available_at=stamp + timedelta(minutes=15),
                source="finathink-lab-sample", suspended=False,
            ))
            cents = close
    return DatasetSnapshot("research-labs-sample-v1", tuple(observations), mode="SAMPLE",
                           provenance={"provider": "finathink.fixture", "adjustment": "RAW",
                                       "asset_classes": ASSETS.copy(), "timezone": "UTC",
                                       "units": {"price_currency": "CNY", "volume_unit": "shares"}},
                           limitations=("公开合成行情，含四只模拟股票和两只模拟 ETF；日期为合成工作日。",))


def prepare_sample(app):
    snapshot = lab_sample()
    app.research_service.snapshots.save(snapshot)
    return snapshot_summary(snapshot, include_source=True)


def coverage(snapshot):
    days = defaultdict(list)
    unknown_status = 0
    for row in snapshot.observations:
        days[row.instrument].append(row.timestamp.tz_convert("UTC").date().isoformat())
        unknown_status += int(row.suspended is None)
    asset_classes = snapshot.provenance.get("asset_classes", {})
    warnings = []
    if not asset_classes:
        warnings.append("未声明股票或 ETF 分类。按类别筛选及证券压力计算需要 asset_classes。")
    if unknown_status:
        warnings.append(f"{unknown_status} 条行情未声明停牌状态。筛选和历史风险只使用明确可交易的观察。")
    if snapshot.provenance.get("units", {}).get("price_currency", "UNKNOWN") == "UNKNOWN":
        warnings.append("尚未声明价格币种。组合压力计算需要统一币种。")
    return {**snapshot_summary(snapshot, include_source=True), "warnings": warnings,
            "coverage": [{"instrument": key, "asset_class": asset_classes.get(key, "UNKNOWN"),
                          "rows": len(values), "first_date": min(values), "last_date": max(values)}
                         for key, values in sorted(days.items())]}


def format_example():
    return {"source_declaration": "公开合成文件格式示例", "retrieved_at": "2026-04-09T18:00:00Z",
            "price_currency": "CNY", "volume_unit": "shares", "adjustment": "RAW",
            "asset_classes": {"EQ-A": "EQUITY", "ETF-A": "ETF"}, "records": [
                {"instrument": symbol, "timestamp": f"2026-04-{day:02d}T16:00:00Z",
                 "available_at": f"2026-04-{day:02d}T16:15:00Z", "open": 100 + index,
                 "high": 101 + index, "low": 99 + index, "close": 100.5 + index,
                 "volume": 6000 + index * 100, "suspended": False}
                for symbol in ("EQ-A", "ETF-A") for index, day in enumerate((6, 7, 8, 9))]}
