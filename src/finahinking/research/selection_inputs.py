"""A complete candidate family on one calendar, with one simple return per column."""

import calendar
import csv
import io
import random
import re
from hashlib import sha256
from unicodedata import normalize

from .practice_inputs import PracticeInputError, instant
from .practice_uploads import decode_table
from .return_panel import FREQUENCIES, MAX_CSV, MAX_ROWS, _is_break, period, return_value
from .return_sources import french_months

MAX_CANDIDATES = 20
INDUSTRIES = ("NoDur", "Durbl", "Manuf", "Enrgy", "HiTec", "Telcm", "Shops", "Hlth", "Utils", "Other")
_INDUSTRY_NAMES = {"NoDur": "非耐用消费品", "Durbl": "耐用消费品", "Manuf": "制造", "Enrgy": "能源",
                   "HiTec": "高科技", "Telcm": "电信", "Shops": "商贸及部分服务", "Hlth": "医疗",
                   "Utils": "公用事业", "Other": "其他行业"}
BASE_COLUMNS = {"date", "benchmark", "available_at", "break_before"}
ALIASES = {"日期": "date", "月份": "date", "基准": "benchmark", "基准收益": "benchmark",
           "可用时间": "available_at", "新连续段": "break_before"}
BASIS = {"unknown": "费用口径未声明", "net": "候选收益已计费用", "gross": "候选收益未扣策略执行费用"}


def candidate_label(name, source):
    return f"{_INDUSTRY_NAMES[name]}（{name}）" if source == "french" and name in _INDUSTRY_NAMES else name


def read_csv(document):
    if not isinstance(document, str) or not 0 < len(document.encode()) <= MAX_CSV:
        raise PracticeInputError("请提供不超过 650 KB 的 UTF-8 候选收益表。")
    try:
        reader = csv.reader(io.StringIO(document.lstrip("\ufeff")), strict=True)
        headers = []
        for cell in next(reader, []):
            name = normalize("NFKC", cell).strip()
            headers.append(ALIASES.get(name, name.lower() if name.lower() in BASE_COLUMNS else name))
        names = [key for key in headers if key not in BASE_COLUMNS]
        check_names(names)
        if len(set(headers)) != len(headers) or not {"date", "benchmark"} <= set(headers):
            raise PracticeInputError("表头需要日期、基准和各候选名称。请检查重复或缺少的列。")
        names.sort()
        rows = []
        for cells in reader:
            if not any(s.strip() for s in cells):
                continue
            if len(cells) != len(headers) or len(rows) >= MAX_ROWS:
                raise PracticeInputError("数据列数须与表头相同，每次最多接收 2,000 期。")
            row = dict(zip(headers, (s.strip() for s in cells), strict=True))
            rows.append({"date": row["date"], "benchmark": row["benchmark"], "values": [row[k] for k in names],
                         "break_before": row.get("break_before"), "available_at": row.get("available_at")})
    except csv.Error:
        raise PracticeInputError("请检查 CSV 的引号和逗号分隔。") from None
    return names, rows


def check_names(names):
    if not isinstance(names, list) or not 2 <= len(names) <= MAX_CANDIDATES:
        raise PracticeInputError("请把试过的 2 至 20 个候选都列入收益表，每列一个。")
    for name in names:
        if (not isinstance(name, str) or not 1 <= len(name) <= 48 or not name.isprintable()
                or name != normalize("NFKC", name).strip() or name.lower() in BASE_COLUMNS or name in ALIASES):
            raise PracticeInputError("每个候选需有独立名称，最多 48 字，且与日期、基准等字段名不同。")
    if len({name.casefold() for name in names}) != len(names):
        raise PracticeInputError("候选名称有重复，请区分各个候选。")


def clean_rows(names, raw, frequency):
    check_names(names)
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_ROWS:
        raise PracticeInputError("收益表需要 1 至 2,000 个观测期。")
    if frequency == "auto":
        try:
            for row in raw:
                period(row["date"], "monthly")
            frequency = "monthly"
        except PracticeInputError:
            frequency = "observation"
    if not isinstance(frequency, str) or frequency not in FREQUENCIES:
        raise PracticeInputError("请选择月频或逐观测区间。")
    cleaned = {}
    for row in raw:
        if not isinstance(row, dict) or set(row) != {"date", "benchmark", "available_at", "break_before", "values"}:
            raise PracticeInputError("冻结行的日期、基准、候选或可用时间不完整。")
        day = period(row["date"], frequency)
        if day in cleaned:
            raise PracticeInputError("同一日期出现两次，请选定一份数据版本后重试。")
        stamp = instant(row["available_at"], "整行最晚可用时间") if row["available_at"] else None
        if stamp and stamp.date() < day:
            raise PracticeInputError("可用日期早于本期收益结束日期，请核对时区。")
        if not isinstance(row["values"], list) or len(row["values"]) != len(names):
            raise PracticeInputError("每行都需与冻结的候选清单一一对应，缺数可留空。")
        cleaned[day] = {"date": day.isoformat(), "benchmark": return_value("benchmark", row["benchmark"]),
                        "values": [return_value("portfolio", value) for value in row["values"]],
                        "available_at": stamp.isoformat() if stamp else None, "break_before": _is_break(row["break_before"])}
    return frequency, [cleaned[day] for day in sorted(cleaned)]


def sample_csv():
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["日期", "基准", "均衡", "趋势", "防守", "可用时间"])
    rng = random.Random(2000)
    carry = 0.0
    for t in range(120):
        y, m = 2010 + t // 12, t % 12 + 1
        market = rng.gauss(.5, 3.4)
        carry = .35 * carry + rng.gauss(0, 1.2)
        vals = [market, market + .10 + .6 * carry + rng.gauss(0, .7),
                market + (.40 if t < 96 else -.60) + carry, .75 * market + rng.gauss(.12, 1.1)]
        stamp = f"{y}-{m:02}-{calendar.monthrange(y, m)[1]:02}T22:00:00Z"
        writer.writerow([stamp[:7], *(round(v, 5) for v in vals), stamp])
    return out.getvalue()


def _industry_months(document):
    if not isinstance(document, str) or not 0 < len(document.encode()) <= MAX_CSV:
        raise PracticeInputError("请选择 French 十行业月度原表，最大 650 KB。")
    lines = document.splitlines()
    index = next((i for i, line in enumerate(lines) if line.strip() == "Average Value Weighted Returns -- Monthly"), None)
    if index is None:
        raise PracticeInputError("找不到十行业的月度市值加权分表，请核对原始文件。")
    reader = csv.reader(lines[index + 1:], strict=True)
    if tuple(s.strip() for s in next(reader, [])) != ("", *INDUSTRIES):
        raise PracticeInputError("行业列与 French 美国十行业月表不一致。")
    months = {}
    for cells in reader:
        if not cells or not any(c.strip() for c in cells):
            break
        key = cells[0].strip()
        if (not re.fullmatch(r"[0-9]{6}", key) or len(cells) != 11 or len(months) >= MAX_ROWS):
            raise PracticeInputError("行业原表的月份或列数有误。")
        month = period(key[:4] + "-" + key[4:], "monthly").isoformat()
        if month in months:
            raise PracticeInputError("行业原表含重复月份。")
        mapping = {name: return_value("portfolio", cell.strip(), french=True)
                   for name, cell in zip(INDUSTRIES, cells[1:], strict=True)}
        months[month] = [mapping[name] for name in sorted(INDUSTRIES)]
    if not months:
        raise PracticeInputError("行业原表没有可读取的月份。")
    return months


def _document(values, key):
    encoded, pasted = values.get(key + "_file"), values.get(key + "_csv")
    if bool(encoded) == bool(pasted):
        raise PracticeInputError("请分别放入一份行业原表和一份市场因子原表，每种只需一个文件或一份正文。")
    return decode_table(encoded) if encoded else pasted


def _vintage(document):
    if not isinstance(document, str):
        raise PracticeInputError("请使用完整的 French 美国 CRSP 月度原表。")
    match = re.search(r"^This file was created using the ([0-9]{4})(0[1-9]|1[0-2]) CRSP database\.", document.lstrip("\ufeff"), flags=re.MULTILINE)
    if not match:
        raise PracticeInputError("原表缺少美国 CRSP 数据版本说明，请选择完整 ZIP；自定义表可用自己的收益表入口。")
    return match[1] + match[2]


def _french(values):
    industry_doc, market_doc = _document(values, "industry"), _document(values, "market")
    vintages = {"industry": _vintage(industry_doc), "market": _vintage(market_doc)}
    try:
        industry = _industry_months(industry_doc)
    except csv.Error:
        raise PracticeInputError("行业原表的 CSV 引号或列结构有误。") from None
    _, market = french_months(market_doc)
    start = period(values.get("start") or "2000-01", "monthly").isoformat()
    end = period(values.get("end") or "2024-12", "monthly").isoformat()
    rows = []
    for day in sorted(industry.keys() | market.keys()):
        if start <= day <= end:
            f = market.get(day, {})
            bench = None if f.get("mkt_rf") is None or f.get("rf") is None else round(f["mkt_rf"] + f["rf"], 10)
            rows.append({"date": day, "values": industry.get(day, [None] * 10), "benchmark": bench,
                         "available_at": None, "break_before": False})
    hashes = {label: sha256(doc.encode()).hexdigest() for label, doc in (("industry", industry_doc), ("market", market_doc))}
    return sorted(INDUSTRIES), rows, hashes, vintages


def source_inputs(values):
    source = values.get("source", "table" if "csv" in values else "sample")
    fields = {"table": {"csv", "title", "currency", "basis", "frequency"}, "sample": set(),
              "french": {"industry_file", "industry_csv", "market_file", "market_csv", "start", "end"}}
    if not isinstance(source, str) or source not in fields or set(values) - (fields[source] | {"source", "train_end"}):
        raise PracticeInputError("请使用所选来源的字段提交。")
    freq, currency, basis = "monthly", None, "unknown"
    vintages = {}
    if source == "french":
        names, raw, hashes, vintages = _french(values)
        title, currency, basis = "美国十行业组合与市场基准", "USD", "gross"
    else:
        doc = sample_csv() if source == "sample" else values.get("csv")
        names, raw = read_csv(doc)
        hashes = {"csv": sha256(doc.encode()).hexdigest()}
        title = "三个合成策略与同一基准" if source == "sample" else values.get("title") or "我的候选收益表"
        if source == "table":
            freq, currency, basis = values.get("frequency") or "auto", values.get("currency") or None, values.get("basis") or "unknown"
            if currency and (not isinstance(currency, str) or not re.fullmatch("[A-Za-z]{3}", currency)):
                raise PracticeInputError("计价币种请用三个英文字母，如 CNY 或 USD。")
            currency = currency.upper() if currency else None
    if not isinstance(title, str) or not 1 <= len(title) <= 100 or not title.isprintable() or basis not in BASIS:
        raise PracticeInputError("请核对名称与费用口径。名称最多 100 字。")
    freq, rows = clean_rows(names, raw, freq)
    split = (period(values["train_end"], freq).isoformat() if values.get("train_end")
             else rows[max(1, len(rows) * 4 // 5) - 1]["date"])
    if not rows[0]["date"] <= split <= rows[-1]["date"]:
        raise PracticeInputError("训练截止须位于提交的数据区间内。只有训练数据时可选最后一期。")
    if freq == "observation" and split not in {row["date"] for row in rows}:
        raise PracticeInputError("逐观测收益的训练截止须对应一个已提交的区间终点。")
    return ({"candidates": names, "frequency": freq, "rows": rows, "train_end": split, "currency": currency, "basis": basis},
            {"source": source, "title": title, "files": hashes, "vintages": vintages})
