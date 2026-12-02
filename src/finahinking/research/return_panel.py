"""Normalize supplied percentage returns without filling missing periods or prices."""
import calendar
import csv
import io
import re
from datetime import date

from .practice_inputs import PracticeInputError, instant, number

COLUMNS = ("portfolio", "benchmark", "rf", "mkt_rf", "smb", "hml", "rmw", "cma", "mom")
MAX_ROWS = 2000
MAX_INPUT_ROWS = 5000
MAX_CSV = 650_000
MODELS = {"auto": "按已有因子选择", "capm": "市场单因子", "ff3": "Fama–French 三因子",
          "ff5": "Fama–French 五因子", "carhart4": "Carhart 四因子"}
FREQUENCIES = {"monthly": "每月", "observation": "每个观测区间"}
ALIASES = {"日期": "date", "月份": "date", "组合收益": "portfolio", "基准收益": "benchmark",
           "无风险收益": "rf", "mkt-rf": "mkt_rf", "可用时间": "available_at", "新连续段": "break_before"}
FIELDS = {"date", "available_at", "break_before", *COLUMNS}


def _month_day(year, month):
    return date(year, month, calendar.monthrange(year, month)[1])


def period(value, freq):
    if not isinstance(value, str):
        raise PracticeInputError("收益表的日期应为 YYYY-MM-DD，月度表也可用 YYYY-MM。")
    try:
        if freq == "monthly" and re.fullmatch(r"[0-9]{4}-[0-9]{2}", value):
            return _month_day(int(value[:4]), int(value[5:]))
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError
        result = date.fromisoformat(value)
        if freq == "monthly" and result != _month_day(result.year, result.month):
            raise PracticeInputError("月度资料请用 YYYY-MM 或月末日期。逐次观测可选择观测区间。")
        return result
    except PracticeInputError:
        raise
    except ValueError:
        raise PracticeInputError("请核对收益表中的日期、月份及频率。") from None


def csv_rows(text):
    if not isinstance(text, str) or not 0 < len(text.encode()) <= MAX_CSV:
        raise PracticeInputError("请提供不超过 650 KB 的 UTF-8 收益表。")
    try:
        reader = csv.reader(io.StringIO(text.lstrip("\ufeff")), strict=True)
        headers = [s.strip().lower() for s in next(reader, [])]
        keys = [ALIASES.get(k, k) for k in headers]
        if len(keys) != len(set(keys)) or set(keys) - FIELDS or not {"date", "portfolio"} <= set(keys):
            raise PracticeInputError("表头需要 date、portfolio。请按示例核对可选列和重复列。")
        rows = []
        for row in reader:
            if not row or all(not s.strip() for s in row):
                continue
            if len(row) != len(keys) or len(rows) >= MAX_INPUT_ROWS:
                raise PracticeInputError("收益表的列数与表头不符，或超过 5,000 行。")
            rows.append(dict(zip(keys, (s.strip() for s in row), strict=True)))
        return rows
    except csv.Error:
        raise PracticeInputError("CSV 引号或列分隔无效，请检查表头和数据行。") from None


def _is_break(value):
    if value is True or type(value) is str and value.lower() in {"1", "true", "是"}:
        return True
    if value is None or value is False or type(value) is str and value.lower() in {"", "0", "false", "否"}:
        return False
    raise PracticeInputError("新连续段 break_before 只能填写 true 或 false。")


def return_value(key, value, *, french=False):
    if value is None or value == "":
        return None
    clean = number(value, key, minimum=-1_000_000, maximum=1_000_000)
    if french and clean in (-99.99, -999.0):
        return None
    if key in ("portfolio", "benchmark", "rf") and clean < -100:
        raise PracticeInputError(f"{key} 的简单收益低于 −100%，请核对单位或缺数代码。")
    return clean


def normalize(rows, frequency, *, start="", end="", as_of="", keep_empty_months=False):
    if not isinstance(rows, list) or not 0 < len(rows) <= MAX_INPUT_ROWS:
        raise PracticeInputError("收益表应含 1 至 5,000 行。较长资料请先选择研究区间。")
    if frequency == "auto":
        stamps = [r.get("date") if isinstance(r, dict) else None for r in rows]
        try:
            for stamp in stamps:
                period(stamp, "monthly")
            frequency = "monthly" if len(stamps) > 1 or len(stamps[0]) == 7 else "observation"
        except PracticeInputError:
            frequency = "observation"
    if not isinstance(frequency, str) or frequency not in FREQUENCIES:
        raise PracticeInputError("请选择月度或逐观测收益。")
    first = period(start, frequency) if start else None
    last = period(end, frequency) if end else None
    if first and last and first > last:
        raise PracticeInputError("研究起点晚于终点，请调换日期。")
    cutoff = instant(as_of, "资料可用截止") if as_of else None
    by_date = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) - FIELDS or not {"date", "portfolio"} <= row.keys():
            raise PracticeInputError("每行应包含日期和组合收益，请核对示例字段。")
        d = period(row["date"], frequency)
        if d in by_date:
            raise PracticeInputError("同一观测期重复。请先选定要研究的修订版本。")
        known = instant(row["available_at"], "可用时间") if row.get("available_at") else None
        if known and known.date() < d:
            raise PracticeInputError("收益的可用日期早于对应观测期末，请核对时区和日期。")
        fields = {key: return_value(key, row.get(key)) for key in COLUMNS}
        by_date[d] = (known, _is_break(row.get("break_before")), fields)
    selected = []
    previous = None
    split = False
    filtered = late = known_count = 0
    segment = 0
    for d, (known, new, fields) in sorted(by_date.items()):
        if first and d < first or last and d > last:
            filtered += 1
            continue
        if cutoff and d > cutoff.date():
            late += 1
            split = True
            continue
        empty_month = keep_empty_months and fields["portfolio"] is None and fields["benchmark"] is None
        if cutoff and known is None and not empty_month:
            raise PracticeInputError("按历史可用时点筛选需要区间内收益都有 available_at。回顾月表可只指定研究起止月份。")
        if cutoff and known is not None and known > cutoff:
            late += 1
            split = True
            continue
        month_gap = bool(previous and frequency == "monthly" and
                         (d.year - previous.year) * 12 + d.month - previous.month != 1)
        if previous and (new or split or month_gap):
            segment += 1
        selected.append({"date": d.isoformat(), "segment": segment, "available_at": known.isoformat() if known else None,
                         **fields})
        previous, split = d, False
        known_count += known is not None
    if not 1 <= len(selected) <= MAX_ROWS:
        raise PracticeInputError("当前条件需要保留 1 至 2,000 个观测期，请调整范围。")
    coverage = {"submitted": len(rows), "used": len(selected), "outside_range": filtered,
                "after_as_of": late, "known_dates": known_count, "segments": segment + 1,
                "start": selected[0]["date"], "end": selected[-1]["date"],
                "as_of": cutoff.isoformat() if cutoff else None}
    return frequency, selected, coverage


def options(values):
    defaults = {"model": "auto", "lags": None, "block_length": None, "window": None, "confidence": .95}
    if not isinstance(values, dict) or set(values) - defaults.keys():
        raise PracticeInputError("研究参数含有未知字段，请使用方法设置中的选项。")
    settings = {**defaults, **{k: v for k, v in values.items() if v is not None and v != ""}}
    if not isinstance(settings["model"], str) or settings["model"] not in MODELS:
        raise PracticeInputError("因子模型需要选用列表中的已登记方法。")
    for key, low, high in (("lags", 0, 120), ("block_length", 1, 120), ("window", 20, 1000)):
        value = settings[key]
        if value is None:
            continue
        if type(value) is str and re.fullmatch(r"[0-9]{1,4}", value):
            value = int(value)
        if type(value) is not int or not low <= value <= high:
            raise PracticeInputError(f"请把 {key} 设为 {low} 至 {high} 的整数，或留空自动选择。")
        settings[key] = value
    settings["confidence"] = number(settings["confidence"], "风险预测置信水平")
    if settings["confidence"] not in {.90, .95, .99}:
        raise PracticeInputError("尾部风险预测可选择 90%、95% 或 99% 的置信水平。")
    return settings
