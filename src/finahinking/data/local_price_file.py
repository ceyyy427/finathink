"""Validate explicitly supplied daily prices before admitting a verified snapshot."""

import json
import re
from datetime import UTC, datetime

from finahinking.p8_2.data_sources import snapshot_from_batch
from finahinking.research.contracts import _unsafe_public_text

from .field_mapping import normalize_records
from .units import snapshot_asset_classes, snapshot_units

MAX_FILE_BYTES = 256 * 1024
MAX_ROWS = 1000
MAX_PANEL_ROWS = 5000
MAX_PANEL_BYTES = 1_500_000
_REQUIRED = {"instrument", "timestamp", "available_at", "open", "high", "low", "close", "volume"}
_OPTIONAL = {"amount", "industry", "suspended"}
_ENVELOPE = {"source_declaration", "retrieved_at", "price_currency", "volume_unit", "adjustment", "records"}


class LocalPriceFileError(ValueError):
    """Only fixed field names, row numbers and repair instructions may reach the page."""


def _instant(value, field):
    try:
        if not isinstance(value, str) or len(value) > 48:
            raise ValueError()
        if re.search(r"[.,][0-9]{7}", value):
            raise LocalPriceFileError(f"{field} 最多支持 6 位小数秒，请保留实际可用时间精度后重新导入。")
        instant = datetime.fromisoformat(value)
        if instant.utcoffset() is None:
            raise ValueError()
        return instant.astimezone(UTC)
    except LocalPriceFileError:
        raise
    except (ValueError, OverflowError):
        raise LocalPriceFileError(f"{field} 需要带时区的 ISO 日期时间，例如 2026-01-02T16:00:00Z。") from None


def price_snapshot(document, *, multi=False):
    """Preview normalized data in memory. Only the caller can persist the result."""
    allowed = _ENVELOPE | ({"asset_classes"} if multi else set())
    if not isinstance(document, dict) or not _ENVELOPE <= set(document) <= allowed:
        raise LocalPriceFileError("请按页面的 JSON 格式填写来源说明、取得时间、单位、价格口径和 records 数组。")
    records = document["records"]
    limit = MAX_PANEL_ROWS if multi else MAX_ROWS
    if not isinstance(records, list) or not 1 <= len(records) <= limit:
        if multi:
            raise LocalPriceFileError(f"records 需要 1 至 {limit} 条日频行情。")
        raise LocalPriceFileError("records 必须包含 1 至 1000 条日频行情，生成报告至少需要 4 条。")
    try:
        encoded = json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise LocalPriceFileError("文件需要有效的 UTF-8 JSON，价格和成交量必须是有限数值。") from None
    if len(encoded) > (MAX_PANEL_BYTES if multi else MAX_FILE_BYTES):
        if multi:
            raise LocalPriceFileError("文件超过 1.5 MB，请缩短日期区间后再预览。")
        raise LocalPriceFileError("文件超过 256 KiB，请截取单个标的的一段日频行情后重试。")
    source = document["source_declaration"]
    if (not isinstance(source, str) or not 1 <= len(source.strip()) <= 200 or
            _unsafe_public_text(source) or not source.isprintable()):
        raise LocalPriceFileError("请用 1 至 200 字说明行情来源，移除文件路径、接口地址及认证信息。")
    retrieved = _instant(document["retrieved_at"], "retrieved_at")
    try:
        units = snapshot_units({key: document[key] for key in ("price_currency", "volume_unit")})
    except (TypeError, ValueError):
        raise LocalPriceFileError("请使用格式说明中的价格币种和成交量单位；未确定时填写 UNKNOWN。") from None
    if document["adjustment"] not in ("RAW", "UNKNOWN"):
        raise LocalPriceFileError("adjustment 支持 RAW 原始价格或 UNKNOWN 未知口径。")

    fields = set(records[0]) if isinstance(records[0], dict) else set()
    if not _REQUIRED <= fields <= _REQUIRED | _OPTIONAL:
        raise LocalPriceFileError("请核对 records 的标的、观测时间、可用时间及开高低收量字段。")
    instrument = records[0]["instrument"]
    if not isinstance(instrument, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}", instrument):
        raise LocalPriceFileError("instrument 需要 1 至 64 个字符的标的代码，例如 ABC。")
    symbols = set()
    days = set()
    ordered = []
    for index, row in enumerate(records, 1):
        if multi and isinstance(row, dict) and _REQUIRED <= set(row) <= _REQUIRED | _OPTIONAL:
            fields.update(row)
        elif not isinstance(row, dict) or set(row) != fields:
            raise LocalPriceFileError(f"第 {index} 条记录字段不完整，各行请使用相同字段。")
        symbol = row["instrument"]
        if multi:
            if not isinstance(symbol, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}", symbol):
                raise LocalPriceFileError(f"第 {index} 条的 instrument 需要有效标的代码。")
            symbols.add(symbol)
            if len(symbols) > 20:
                raise LocalPriceFileError("每个日频快照最多接收 20 个标的。")
        if not multi and symbol != instrument:
            raise LocalPriceFileError("首份报告使用单个标的，请按 instrument 拆分文件。")
        observed = _instant(row["timestamp"], f"第 {index} 条的 timestamp")
        if multi:
            key = (symbol, observed.date())
            if key in days:
                raise LocalPriceFileError(f"第 {index} 条与同一标的已有 UTC 行情日期重复。")
            days.add(key)
            ordered.append((symbol, observed, row))
        available = _instant(row["available_at"], f"第 {index} 条的 available_at")
        if not observed <= available <= retrieved:
            raise LocalPriceFileError(f"第 {index} 条的可用时间应在观测时间与文件声明的取得时间之间。")
    try:
        classes = snapshot_asset_classes(document.get("asset_classes")) if multi else {}
        if classes and set(classes) != symbols:
            raise LocalPriceFileError("asset_classes 应覆盖每个标的，股票填写 EQUITY，基金填写 ETF。")
        ordered_rows = [row for _, _, row in sorted(ordered)] if multi else records
        batch = normalize_records(ordered_rows, {name: name for name in sorted(fields)}, "prices",
                                  optional_fields=frozenset(_OPTIONAL) if multi else frozenset(),
                                  connection_id="local-price-panel" if multi else "local-price-file", source_declaration=source.strip(),
                                  retrieved_at=retrieved)
        if batch.quality_issues:
            raise ValueError()
        snapshot = snapshot_from_batch(batch, units=units, adjustment=document["adjustment"], asset_classes=classes, provider="local-json")
    except LocalPriceFileError:
        raise
    except (TypeError, ValueError, OverflowError):
        raise LocalPriceFileError("行情未通过校验。请检查重复的标的和日期、正数价格、高低价范围、非负成交量及可选字段。") from None
    return snapshot


def import_price_document(document, store):
    snapshot = price_snapshot(document)
    store.save(snapshot)
    return snapshot
