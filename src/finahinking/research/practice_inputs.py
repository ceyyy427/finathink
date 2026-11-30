"""Small user-owned tables, repeatable teaching fixtures and bounded CSV intake."""

import csv
import io
import math
import re
from datetime import UTC, date, datetime, timedelta

from .practice_catalog import FIELD_LABELS, LESSONS

MAX_ROWS = 1200
MAX_BYTES = 240_000
ALIASES = {label: field for field, label in FIELD_LABELS.items()}


class PracticeInputError(ValueError):
    pass


def instant(value, label):
    try:
        raw = str(value).strip()
        if len(raw) > 45 or "T" not in raw and " " not in raw:
            raise ValueError
        result = datetime.fromisoformat(raw)
        if result.utcoffset() is None:
            raise ValueError
        return result.astimezone(UTC)
    except (TypeError, ValueError, OverflowError):
        raise PracticeInputError(f"{label}请填写带时区的完整时间，例如 2025-03-03T15:00:00+08:00。") from None


def day(value, label):
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", str(value)):
            raise ValueError
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        raise PracticeInputError(f"{label}请填写有效日期，例如 2025-03-31。") from None


def number(value, label, *, minimum=-1e15, maximum=1e15, positive=False):
    try:
        if isinstance(value, bool):
            raise TypeError
        result = float(value)
        if not math.isfinite(result) or not minimum <= result <= maximum or positive and result <= 0:
            raise ValueError
        return result
    except (ValueError, TypeError, OverflowError):
        raise PracticeInputError(f"{label}需要是范围内的有限数值，请核对单位和数值。") from None


def count(value, label, minimum, maximum):
    if isinstance(value, bool) or not re.fullmatch(r"[0-9]{1,4}", str(value)):
        raise PracticeInputError(f"{label}需要填写 {minimum} 至 {maximum} 之间的整数。")
    return int(number(value, label, minimum=minimum, maximum=maximum))


def _headers(lesson, fields):
    keys = [ALIASES.get(str(key).strip(), str(key).strip().lower()) for key in fields]
    if len(set(keys)) != len(keys) or set(keys) - set(lesson.fields + lesson.optional):
        raise PracticeInputError("表头含重复或未识别的列。请沿用本课示例的中文或英文列名。")
    missing = set(lesson.fields) - set(keys)
    if missing:
        raise PracticeInputError("表中还需要这些列：" + "、".join(FIELD_LABELS[k] for k in lesson.fields if k in missing))
    return keys


def records(lesson_key, data):
    lesson = LESSONS[lesson_key]
    if isinstance(data, str):
        if len(data.encode("utf-8")) > MAX_BYTES:
            raise PracticeInputError("材料表超过 240 KB。请截取本次研究区间后再试。")
        reader = csv.reader(io.StringIO(data.lstrip("\ufeff"), newline=""), strict=True)
        try:
            keys = _headers(lesson, next(reader, []))
            rows = []
            for row in reader:
                if not row or not any(cell.strip() for cell in row):
                    continue
                if len(row) != len(keys):
                    raise PracticeInputError(f"材料第 {reader.line_num} 行的列数与表头不同。")
                rows.append(dict(zip(keys, row, strict=True)))
                if len(rows) > MAX_ROWS:
                    raise PracticeInputError(f"每次可读取 {MAX_ROWS} 行，请缩小研究区间。")
        except csv.Error:
            raise PracticeInputError("CSV 的引号或换行无法读取。请按示例格式修正后再试。") from None
    elif isinstance(data, list) and 0 < len(data) <= MAX_ROWS:
        rows = []
        for row in data:
            if not isinstance(row, dict):
                raise PracticeInputError("每行材料需要包括列名和对应的值。")
            keys = _headers(lesson, row.keys())
            rows.append(dict(zip(keys, row.values(), strict=True)))
    else:
        raise PracticeInputError(f"请提供 1 至 {MAX_ROWS} 行材料，或选择使用合成样例。")
    if not rows:
        raise PracticeInputError("表中只有列名，请至少补一行材料。")
    normalized = []
    for index, row in enumerate(rows, 1):
        if any(value is not None and type(value) not in (str, int, float, bool) for value in row.values()):
            raise PracticeInputError(f"第 {index} 行含复杂对象，请填写单一数值或文字。")
        clean = {key: str(value).strip() if value is not None else "" for key, value in row.items()}
        if any(not clean.get(key, "") for key in lesson.fields):
            raise PracticeInputError(f"第 {index} 行有空白的必填项，请核对材料。")
        if any(len(v) > 500 for v in clean.values()):
            raise PracticeInputError(f"第 {index} 行的单元格超过 500 字，请缩短观察或原件位置。")
        normalized.append(clean)
    return normalized


def csv_text(lesson_key, rows):
    lesson = LESSONS[lesson_key]
    fields = [*lesson.fields, *(key for key in lesson.optional if any(key in row for row in rows))]
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow([FIELD_LABELS[key] for key in fields])
    for row in rows:
        writer.writerow([row.get(key, "") for key in fields])
    return stream.getvalue()


def _session_samples(size):
    session = date(2025, 3, 3)
    previous = 120.0
    for i in range(size):
        while session.weekday() > 4:
            session += timedelta(days=1)
        opened = round(previous + (.4 if i % 2 == 0 else -.25), 2)
        closed = round(opened + (-1 if i < 29 or i >= 51 else 1.6), 2)
        yield {"open_at": f"{session}T09:30:00+08:00", "close_at": f"{session}T15:00:00+08:00",
               "open": opened, "close": closed}
        previous, session = closed, session + timedelta(days=1)


def sample(lesson):
    if lesson == "momentum":
        return [
            {"month": month, "small_high": hi1, "big_high": hi2, "small_low": lo1,
             "big_low": lo2, "reference": reference}
            for month, hi1, hi2, lo1, lo2, reference in (
                ("2025-01", 4, 2, -1, 1, 3), ("2025-02", -1, 1, 2, 0, -1),
                ("2025-03", 0, 2, 0, 0, 1.3))]
    if lesson == "sma":
        return list(_session_samples(75))
    if lesson == "event":
        return [{**row, "open": opened, "close": closed, "market_open": mopen, "market_close": mclose}
                for row, (opened, closed, mopen, mclose) in zip(_session_samples(5), (
                    (100, 100, 100, 100), (110, 112.2, 101, 102.01),
                    (112, 111.078, 102, 102.01), (111, 112, 102, 101), (112, 113, 101, 102)), strict=True)]
    if lesson == "holdings":
        return [{"manager": "教学机构甲", "instrument": "示例证券甲", "period_end": period,
                 "published_at": published + "T18:00:00+08:00", "quantity": quantity, "basis": "普通股原股数",
                 "source_ref": "合成报告 " + key, "reported_flow": flow, "currency": "CNY" if flow else ""}
                for period, published, quantity, key, flow in (
                    ("2024-12-31", "2025-02-03", 1000, "A", ""),
                    ("2025-03-31", "2025-05-05", 1250, "B", ""),
                    ("2025-03-31", "2025-06-06", 1100, "B 修订", ""),
                    ("2025-06-30", "2025-08-04", 1200, "C 及独立现金明细", "850"))]
    return [{"published_at": published + "T16:00:00+08:00", "source_kind": kind, "identity": attribution,
             "subject": name, "observation": statement, "source_ref": "合成材料 " + ref}
            for published, kind, attribution, name, statement, ref in (
                ("2025-03-03", "交易所", "席位", "示例营业部", "公告列出该席位的成交总额。", "A"),
                ("2025-03-04", "转载", "未确认", "匿名", "转述把同一席位与某人联系起来。", "B"),
                ("2025-03-07", "原始报告", "机构", "教学机构甲", "季度报告列出期末持股数量。", "C"))]
