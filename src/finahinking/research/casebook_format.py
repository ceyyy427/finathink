"""Limits and data-only contracts for a local, portable experiment casebook."""

import hashlib
import json
import math
import re

from finahinking.data.local_price_file import MAX_PANEL_ROWS
from finahinking.data.units import snapshot_asset_classes, snapshot_units
from finahinking.experiments.models import canonical_json
from finahinking.p8_2.contracts import DatasetSnapshot

from .contracts import _unsafe_public_text
from .lab_notebook import canonical, require_ref
from .reports import _ABSOLUTE_PATH

SCHEMA = "finathink.casebook.v1"
MAX_PACKAGE_BYTES = 8 * 1024 * 1024
MAX_SNAPSHOT_BYTES = 4 * 1024 * 1024
MAX_RECORD_BYTES = 2_000_000
MAX_EXPERIMENTS = 12
SNAPSHOT_FIELDS = {"schema_version", "dataset_id", "observations", "mode", "as_of", "provenance", "limitations", "fingerprint"}
PROVENANCE_FIELDS = {"provider", "source", "source_declaration", "connection_id", "license", "data_fingerprint", "retrieved_at",
                     "quality_issues", "pit_status", "timezone", "adjustment", "calendar", "units", "asset_classes"}
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:+-]{0,127}")
_CASH = re.compile(r"CASH/(?:CNY|USD|HKD|EUR|GBP|JPY)")
_PRIVATE = re.compile(r"(?:api[_-]?key|password|credential|secret|auth(?:orization)?[_-]?token|access[_-]?token|"
                      r"private[_-]?key|endpoint|file[_-]?path|principal[_-]?id|session[_-]?id|account[_-]?id|"
                      r"source[_-]?code|__|^(?:script|command|cmd|eval|exec|executable|expression|shell|token|callable|code|prompt|url|path)$)", re.IGNORECASE)
_UNSAFE_TEXT = re.compile(r"<[/!?a-z]|(?:javascript|vbscript|data|file):|\b(?:bearer|basic)\s+[\w.+/=-]+|"
                          r"-----BEGIN|(?:^|\W)(?:sk-[a-z0-9_-]{12,}|gh[pousr]_[a-z0-9]{12,}|AKIA[A-Z0-9]{16})|"
                          r"#!|__\w+__|\b(?:eval|exec|compile|require|system|popen|print)\s*\(|(?:^|[;\s])(?:import\s+\w+|from\s+\w+\s+import\b)", re.IGNORECASE)


class CasebookError(ValueError):
    """A bounded, user-facing repair instruction without untrusted file content."""


class ReviewChanged(CasebookError):
    """The file after the visible native review is a different package."""


def parse_file(raw):
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > MAX_PACKAGE_BYTES:
        raise CasebookError("请选择不超过 8 MiB 的 UTF-8 研究包。")
    return parse_json(raw)


def parse_json(raw):
    def unique(pairs):
        values = dict(pairs)
        if len(values) != len(pairs):
            raise CasebookError("JSON 存在重复字段，请使用导出的完整研究包。")
        return values

    def invalid_number(_):
        raise CasebookError("研究包的数值必须是有限数。")

    try:
        return json.loads(raw.removeprefix("\ufeff"), object_pairs_hook=unique, parse_constant=invalid_number)
    except CasebookError:
        raise
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise CasebookError("文件需要完整的 UTF-8 JSON 对象，请检查编码、括号和嵌套层数。") from exc


def check_size(value, limit, message):
    if len(canonical(value).encode("utf-8")) > limit:
        raise CasebookError(message)


def safe_text(value):
    if (not isinstance(value, str) or not 1 <= len(value) <= 2048 or not value.isprintable()
            or _UNSAFE_TEXT.search(value) or _ABSOLUTE_PATH.search(value) or _unsafe_public_text(value) or "\\" in value):
        raise CasebookError("数据包含不支持的文本、路径、接口地址、认证信息或脚本。请核对原始来源。")


def check_record_data(value, depth=0):
    if depth > 16:
        raise CasebookError("实验档案的内容嵌套层数过多。")
    if isinstance(value, dict):
        if len(value) > 256:
            raise CasebookError("单个实验对象最多接受 256 个字段。")
        for key, item in value.items():
            if not isinstance(key, str) or not _ID.fullmatch(key) or _PRIVATE.search(key):
                raise CasebookError("实验档案含未支持的字段或私有配置。")
            check_record_data(item, depth + 1)
    elif isinstance(value, list):
        if len(value) > MAX_PANEL_ROWS:
            raise CasebookError("单个实验数组最多接受 5000 项。")
        for entry in value:
            check_record_data(entry, depth + 1)
    elif isinstance(value, str):
        if not _CASH.fullmatch(value):
            safe_text(value)
    elif (value is not None and not isinstance(value, bool) and
          (type(value) not in (float, int) or (isinstance(value, int) and value.bit_length() > 64) or not math.isfinite(value))):
        raise CasebookError("实验数值超出可复核的范围。")


def _bounded_strings(values, limit):
    if not isinstance(values, list) or len(values) > limit:
        raise CasebookError("行情来源说明或质量记录的数量超出范围。")
    for value in values:
        safe_text(value)


def check_snapshot(value):
    if not isinstance(value, dict) or set(value) != SNAPSHOT_FIELDS or type(value["schema_version"]) is not int:
        raise CasebookError("快照的版本或字段不完整，请使用原始冻结行情。")
    require_ref(value["fingerprint"])
    safe_text(value["dataset_id"])
    rows, provenance = value["observations"], value["provenance"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_PANEL_ROWS:
        raise CasebookError("研究包需包含 1 至 5000 条冻结行情。")
    check_size(value, MAX_SNAPSHOT_BYTES, "包内的单份冻结行情上限为 4 MiB。")
    if not isinstance(provenance, dict) or set(provenance) - PROVENANCE_FIELDS:
        raise CasebookError("快照来源含未支持的元数据。研究包只能携带行情来源、时间、市场口径和分类。")
    _bounded_strings(value["limitations"], 32)
    snapshot_units(provenance.get("units"))
    classes = snapshot_asset_classes(provenance.get("asset_classes"))
    for symbol in classes:
        safe_text(symbol)
    if "quality_issues" in provenance:
        _bounded_strings(provenance["quality_issues"], 100)
    for key in provenance.keys() - {"units", "asset_classes", "quality_issues"}:
        safe_text(provenance[key])
    if "data_fingerprint" in provenance:
        require_ref(provenance["data_fingerprint"])
    for row in rows:
        if not isinstance(row, dict) or type(row.get("schema_version")) is not int or row["schema_version"] != 1:
            raise CasebookError("每条行情都需保留原始观测记录的版本和字段。")
        for field in ("source", "provider", "adapter_version", "instrument"):
            safe_text(row.get(field))
        if row.get("industry") is not None:
            safe_text(row["industry"])
    # DatasetSnapshot uses its existing ASCII-escaped canonical JSON for its fingerprint.
    # Check canonical input as well as the embedded claim, so a coercion cannot hide an edit.
    content = {k: v for k, v in value.items() if k != "fingerprint"}
    actual_ref = hashlib.sha256(canonical_json(content).encode("utf-8")).hexdigest()
    try:
        snapshot = DatasetSnapshot.from_dict({**value, "fingerprint": actual_ref})
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise CasebookError("快照不是规范的冻结行情。请检查观测字段、时间、数值及记录顺序。") from exc
    return snapshot, actual_ref
