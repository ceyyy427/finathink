"""Map an explicitly supplied UTF-8 price table onto the existing frozen-panel contract."""

import csv
import hashlib
import io
import math
import re
from unicodedata import normalize

from finahinking.data.local_price_file import (
    MAX_PANEL_BYTES,
    MAX_PANEL_ROWS,
    LocalPriceFileError,
    price_snapshot,
)

from .lab_inputs import format_example
from .lab_notebook import digest

FIELDS = {
    "instrument": ("标的代码", "证券代码", "股票代码", "代码", "symbol", "ticker"),
    "timestamp": ("观测时间", "行情时间", "时间"),
    "available_at": ("首次可用时间", "可用时间", "发布时间"),
    "open": ("开盘价", "开盘"), "high": ("最高价", "最高"), "low": ("最低价", "最低"),
    "close": ("收盘价", "收盘"), "volume": ("成交量",), "amount": ("成交额",),
    "suspended": ("停牌状态", "是否停牌"), "industry": ("行业",),
    "asset_class": ("资产分类", "资产类型", "证券类型"),
}
REQUIRED = {"instrument", "timestamp", "available_at", "open", "high", "low", "close", "volume"}
META = {"source_declaration", "retrieved_at", "price_currency", "volume_unit", "adjustment"}
_STATUS = {"true": True, "1": True, "是": True, "停牌": True,
           "false": False, "0": False, "否": False, "交易": False, "正常交易": False}
_CLASSES = {"equity": "EQUITY", "股票": "EQUITY", "etf": "ETF"}


_GROUPED_NUMBER = re.compile(r"[+-]?[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?")
_NUMBERS = ("open", "high", "low", "close", "volume", "amount")


def _numeric_cells(row, line):
    for field in _NUMBERS:
        if field not in row:
            continue
        value = row[field]
        if "," in value and _GROUPED_NUMBER.fullmatch(value):
            value = value.replace(",", "")
        try:
            if not math.isfinite(float(value)):
                raise ValueError
        except (ValueError, OverflowError):
            label = FIELDS[field][0]
            raise LocalPriceFileError(f"第 {line} 行的{label}需要有限数值。带千分位的数字请用双引号包住，小数点使用英文句点。") from None
        row[field] = value


def _key(text):
    return normalize("NFKC", text).casefold().strip()


def _reader(text):
    if not isinstance(text, str) or not text.strip() or len(text.encode()) > MAX_PANEL_BYTES:
        raise LocalPriceFileError("请提供不超过 1.5 MB 的 UTF-8 CSV 行情。")
    return csv.reader(io.StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)


def _columns(reader):
    columns = next(reader, None)
    if (not columns or len(columns) > 64 or
            any(not name.strip() or not name.isprintable() or len(name) > 100 for name in columns)):
        raise LocalPriceFileError("首行需要 1 至 64 个可读列名，每个列名最多 100 字。")
    if len({_key(c) for c in columns}) != len(columns):
        raise LocalPriceFileError("文件有重名列，请给每列一个不同的名称。")
    return columns


def columns_and_mapping(text):
    try:
        columns = _columns(_reader(text))
    except csv.Error:
        raise LocalPriceFileError("请检查 CSV 表头的逗号、引号和编码。") from None
    mapping = {}
    for field, aliases in FIELDS.items():
        matches = [column for column in columns if _key(column) in (field, *aliases)]
        if len(matches) == 1:
            mapping[field] = matches[0]
    return {"columns": columns, "mapping": mapping}


def preview(text, mapping, metadata):
    reader = _reader(text)
    try:
        columns = _columns(reader)
        if (not isinstance(mapping, dict) or not REQUIRED <= set(mapping) <= FIELDS.keys()
                or not all(isinstance(col, str) and col in columns for col in mapping.values())
                or len(set(mapping.values())) != len(mapping)):
            raise LocalPriceFileError("请给每个必填字段指定不同的源列。重复或失效的映射需重新选择。")
        if not isinstance(metadata, dict) or set(metadata) != META or not all(isinstance(v, str) for v in metadata.values()):
            raise LocalPriceFileError("请填写来源、取得时间、价格币种、成交量单位和价格口径。")
        indexes = {field: columns.index(col) for field, col in mapping.items()}
        records, classes = [], {}
        for values in reader:
            if not values:
                continue
            if len(records) == MAX_PANEL_ROWS or len(values) != len(columns):
                raise LocalPriceFileError(f"第 {reader.line_num} 行列数与表头不同，或超过 5000 条上限。")
            row = {field: values[i].strip() for field, i in indexes.items() if field in REQUIRED or values[i].strip()}
            if not all(row[field] for field in REQUIRED):
                raise LocalPriceFileError(f"第 {reader.line_num} 行缺少必填值。请核对观测与可用时间、代码和开高低收量。")
            _numeric_cells(row, reader.line_num)
            if "suspended" in row:
                value = row["suspended"].casefold()
                if value not in _STATUS:
                    raise LocalPriceFileError(f"第 {reader.line_num} 行停牌状态无效。请用是、否、true 或 false，未知请留空。")
                row["suspended"] = _STATUS[value]
            if "asset_class" in row:
                asset_class = _CLASSES.get(row.pop("asset_class").casefold())
                if not asset_class or classes.setdefault(row["instrument"], asset_class) != asset_class:
                    raise LocalPriceFileError(f"第 {reader.line_num} 行分类无效或与同一标的之前的声明不一致。")
            records.append(row)
    except csv.Error:
        raise LocalPriceFileError("CSV 解析失败，请检查引号是否成对、单元格长度和列数。") from None
    snapshot = price_snapshot({**metadata, "records": records, "asset_classes": classes}, multi=True)
    preview_ref = digest({"format": "finathink.csv-preview.v1", "csv_sha256": hashlib.sha256(text.encode()).hexdigest(),
                          "mapping": mapping, "metadata": metadata, "snapshot_ref": snapshot.fingerprint})
    return snapshot, preview_ref


def example():
    document = format_example()
    fields = [name for name in FIELDS if name in document["records"][0] or name == "asset_class"]
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow([FIELDS[field][0] for field in fields])
    for row in document["records"]:
        writer.writerow([document["asset_classes"][row["instrument"]] if field == "asset_class" else row[field]
                         for field in fields])
    return output.getvalue(), {key: document[key] for key in META}
