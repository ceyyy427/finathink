"""Admit one explicitly supplied daily-price document into the local snapshot store."""

import json
import re
from datetime import UTC, datetime

from finahinking.p8_2.data_sources import snapshot_from_batch
from finahinking.research.contracts import _unsafe_public_text

from .field_mapping import normalize_records
from .units import snapshot_units

MAX_FILE_BYTES = 256 * 1024
MAX_ROWS = 1000
_REQUIRED = {"instrument", "timestamp", "available_at", "open", "high", "low", "close", "volume"}
_OPTIONAL = {"amount", "industry", "suspended"}
_ENVELOPE = {"source_declaration", "retrieved_at", "price_currency", "volume_unit", "adjustment", "records"}


class LocalPriceFileError(ValueError):
    """Only fixed field names, row numbers and repair instructions may reach the page."""


def _instant(value, field):
    try:
        if not isinstance(value, str) or len(value) > 48:
            raise ValueError()
        instant = datetime.fromisoformat(value)
        if instant.utcoffset() is None:
            raise ValueError()
        return instant.astimezone(UTC)
    except (ValueError, OverflowError):
        raise LocalPriceFileError(f"{field} 需要带时区的 ISO 日期时间，例如 2026-01-02T16:00:00Z。") from None


def import_price_document(document, store):
    if not isinstance(document, dict) or set(document) != _ENVELOPE:
        raise LocalPriceFileError("请按页面的 JSON 格式填写来源说明、取得时间、单位、价格口径和 records 数组。")
    records = document["records"]
    if not isinstance(records, list) or not 1 <= len(records) <= MAX_ROWS:
        raise LocalPriceFileError("records 必须包含 1 至 1000 条日频行情，生成报告至少需要 4 条。")
    try:
        encoded = json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise LocalPriceFileError("文件需要有效的 UTF-8 JSON，价格和成交量必须是有限数值。") from None
    if len(encoded) > MAX_FILE_BYTES:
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
    for index, row in enumerate(records, 1):
        if not isinstance(row, dict) or set(row) != fields:
            raise LocalPriceFileError(f"第 {index} 条记录字段不完整，各行请使用相同字段。")
        if row["instrument"] != instrument:
            raise LocalPriceFileError("首份报告使用单个标的，请按 instrument 拆分文件。")
        observed = _instant(row["timestamp"], f"第 {index} 条的 timestamp")
        available = _instant(row["available_at"], f"第 {index} 条的 available_at")
        if not observed <= available <= retrieved:
            raise LocalPriceFileError(f"第 {index} 条的可用时间应在观测时间与文件声明的取得时间之间。")
    try:
        batch = normalize_records(records, {name: name for name in fields}, "prices",
                                  connection_id="local-price-file", source_declaration=source.strip(),
                                  retrieved_at=retrieved)
        if batch.quality_issues:
            raise ValueError()
        snapshot = snapshot_from_batch(batch, units=units, adjustment=document["adjustment"], provider="local-json")
    except (TypeError, ValueError, OverflowError):
        raise LocalPriceFileError("行情未通过校验。请检查重复的标的和日期、正数价格、高低价范围、非负成交量及可选字段。") from None
    store.save(snapshot)
    return snapshot
