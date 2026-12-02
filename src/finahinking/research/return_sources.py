"""Local inputs for the return evidence lab; month joins retain every return observation."""

import calendar
import csv
import io
import math
import random
import re
from decimal import localcontext
from hashlib import sha256

from . import benchmark_lab, portfolio_daily
from .lab_notebook import digest, get_experiment, require_ref
from .lab_snapshot_picker import read_snapshot
from .practice_inputs import PracticeInputError, instant
from .practice_market import momentum_leg
from .practice_store import read_practice
from .practice_uploads import decode_table
from .return_panel import COLUMNS, MAX_CSV, csv_rows, normalize, options, period, return_value

FRENCH_BASE = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/"
FRENCH5_URL = FRENCH_BASE + "ftp/F-F_Research_Data_5_Factors_2x3_CSV.zip"
FRENCH3_URL = FRENCH_BASE + "ftp/F-F_Research_Data_Factors_CSV.zip"
SOURCE_FIELDS = {"sample": set(), "table": {"rows", "csv", "source_name", "currency"},
                 "practice": {"practice_ref"}, "benchmark": {"benchmark_ref"}, "selection": {"selection_ref"},
                 "rolling": {"replay_ref"}}
OPTION_KEYS = {"model", "lags", "block_length", "window", "confidence"}
COMMON = {"source", "frequency", "start", "end", "as_of", "options",
          "factor_file", "factor_csv", "factor_available_at", *OPTION_KEYS}


def sample_rows():
    """A reproducible teaching panel with exposures, serial dependence and occasional losses."""
    rng = random.Random(73451)
    rows = []
    last = 0.0
    for i in range(300):
        year, month = 2000 + i // 12, 1 + i % 12
        day = calendar.monthrange(year, month)[1]
        market, smb, hml, rmw, cma, mom = [rng.gauss(m, s) for m, s in
                                            ((.46, 4.1), (.12, 2.7), (.17, 2.2), (.11, 1.65),
                                             (.09, 1.8), (.22, 3.0))]
        rf = .12 + .06 * math.sin(i / 15)
        last = .28 * last + rng.gauss(.08, 1.5)
        portfolio = rf + .92 * market + .38 * smb + .23 * hml - .1 * cma + last - (5.5 if i % 43 == 17 else 0)
        vals = (portfolio, rf + market, rf, market, smb, hml, rmw, cma, mom)
        rows.append({"date": f"{year}-{month:02}", "available_at": f"{year}-{month:02}-{day:02}T22:00:00Z",
                     **{key: round(value, 6) for key, value in zip(COLUMNS, vals, strict=True)}})
    return rows


def example_csv():
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, ("date", *COLUMNS, "available_at"), lineterminator="\n")
    writer.writeheader()
    writer.writerows(sample_rows())
    return out.getvalue()


def _source(app, source, values):
    if source == "rolling":
        from .selection_replay_study import archive, return_series

        return return_series(archive.read(app, require_ref(values.get("replay_ref"))))
    if source == "sample":
        return ("monthly", sample_rows(), {"title": "合成组合与市场基准", "data_mode": "synthetic",
                "description": "300 个月的教学数据，包含共同市场暴露、持续性扰动和间歇性回撤。"})
    if source == "table":
        if ("rows" in values) == ("csv" in values):
            raise PracticeInputError("请提交一份收益 CSV 或一组收益行。")
        name = values.get("source_name") or "我的收益表"
        if not isinstance(name, str) or len(name) > 100 or not name.isprintable():
            raise PracticeInputError("请为收益表填写 100 字以内的名称。")
        rows = values["rows"] if "rows" in values else csv_rows(values["csv"])
        provenance = {"title": name, "data_mode": "user", "description": "自带的逐期简单收益，以百分数记录。"}
        if values.get("currency"):
            currency = values["currency"]
            if not isinstance(currency, str) or not re.fullmatch("[A-Za-z]{3}", currency):
                raise PracticeInputError("计价币种请用三个英文字母，例如 USD 或 CNY。")
            provenance["price_currency"] = currency.upper()
        if "csv" in values:
            provenance.update(submitted_format="csv", submitted_sha256=sha256(values["csv"].encode()).hexdigest())
        return "auto", rows, provenance
    if source == "practice":
        item = read_practice(app, require_ref(values.get("practice_ref")))
        if item["lesson"] != "momentum":
            raise PracticeInputError("请选择学术动量复算的记录。它包含赢家和输家两组月度收益。")
        # Older exercise receipts masked both legs when only one was missing.
        # Reconstruct each basket from that receipt's immutable source observations.
        rows = [{"date": r["month"], "portfolio": momentum_leg(r, "small_high", "big_high"),
                 "benchmark": momentum_leg(r, "small_low", "big_low")} for r in item["inputs"]]
        return "monthly", rows, {
            "title": "动量实作 · 赢家组合相对输家组合", "practice_ref": item["practice_ref"],
            **({"price_currency": "USD"} if item["source"] == "library" else {}),
            "origin": item["source"], "data_mode": "synthetic" if item["source"] == "sample" else item["source"],
            "description": "组合取大、小盘赢家收益的均值，基准取两组输家均值。因子回归与风险检验研究赢家组合。",
            "original_sha256": {k: v for k, v in item["provenance"].items() if k.endswith("_sha256")}}
    if source == "selection":
        from .selection_statistics import selected_rows
        from .selection_study import archive

        item = archive.read(app, require_ref(values.get("selection_ref")))
        trained = item["results"]["training"]
        winner = trained["selected"]
        rows = selected_rows(item["inputs"], winner, include_boundary=True)
        if not rows:
            raise PracticeInputError("请先在候选比较中冻结方案并追加留出期收益。")
        p = item["provenance"]
        mode = "mixed" if p["extensions"] else {"sample": "synthetic", "french": "library", "table": "user"}[p["source"]]
        return item["inputs"]["frequency"], rows, {
            "title": f"入选方案 · {winner}的留出期", "selection_ref": item["study_ref"], "data_mode": mode,
            "selection_freeze_ref": trained["freeze_ref"], "price_currency": item["inputs"]["currency"],
            "description": f"仅使用训练截止 {trained['cutoff']} 之后入选方案与原基准的逐期收益。"
        }
    item = get_experiment(app, require_ref(values.get("benchmark_ref")))
    if item["kind"] != "benchmark":
        raise PracticeInputError("只有自选基准比较的实验同时保存了组合和参照标的。")
    snap = read_snapshot(app, item["inputs"]["snapshot_ref"])
    with localcontext(portfolio_daily.CALCULATION_CONTEXT):
        clean, daily = portfolio_daily.prepare(snap, item["inputs"], benchmark=True)
    intervals = daily.coverage["intervals"]
    if digest(benchmark_lab.calculate(snap, clean)) != digest(item["result"]):
        raise PracticeInputError("快照复算得到的区间与基准实验不同，请先在实验档案复核原始记录。")
    rows = []
    for (start, end), strategy, reference, published in zip(
        intervals, daily.portfolio_pct, daily.returns_pct[clean["benchmark"]], daily.interval_availability, strict=True
    ):
        rows.append({"date": end, "portfolio": float(strategy), "benchmark": float(reference),
                     "break_before": bool(rows and rows[-1]["date"] != start), "available_at": published})
    return "observation", rows, {
        "title": f"冻结组合相对 {clean['benchmark']}", "benchmark_ref": item["experiment_ref"],
        "snapshot_ref": snap.fingerprint, "data_mode": snap.mode, "price_currency": daily.currency,
        "research_as_of": daily.cutoff, "benchmark": clean["benchmark"],
        "description": "沿用所选基准实验的原始收盘价、固定权重与零收益现金。收益未计分红、交易费用及公司行动调整，每期取区间两端所用报价中最晚的披露时间。"}


_FRENCH_HEADERS = {
    ("", "Mkt-RF", "SMB", "HML", "RF"): ("mkt_rf", "smb", "hml", "rf"),
    ("", "Mkt-RF", "SMB", "HML", "RMW", "CMA", "RF"): ("mkt_rf", "smb", "hml", "rmw", "cma", "rf"),
}


def french_months(document):
    if not isinstance(document, str) or not 0 < len(document.encode()) <= MAX_CSV:
        raise PracticeInputError("请提供一份不超过 650 KB 的 French 月度因子 CSV 或 ZIP。")
    fields = None
    months = {}
    try:
        for line in csv.reader(io.StringIO(document.lstrip("\ufeff")), strict=True):
            row = tuple(s.strip() for s in line)
            if fields is None:
                fields = _FRENCH_HEADERS.get(row)
                continue
            if not row or not any(row):
                break
            if len(row) != len(fields) + 1 or not re.fullmatch(r"[0-9]{6}", row[0]) or len(months) >= 2000:
                raise PracticeInputError("因子原表的月份、列数或长度无效，请选择完整的美国月度三因子或五因子原表。")
            key = period(row[0][:4] + "-" + row[0][4:], "monthly").isoformat()
            if key in months:
                raise PracticeInputError("因子原表含有重复月份，请选定一个数据版本。")
            months[key] = {k: return_value(k, v, french=True) for k, v in zip(fields, row[1:], strict=True)}
    except csv.Error:
        raise PracticeInputError("因子原表的 CSV 引号或换行不完整。") from None
    if not months:
        raise PracticeInputError("请选用含 Mkt-RF、SMB、HML、RF 的美国月度三因子或五因子原表。")
    return fields, months


def _attach(rows, frequency, values, coverage, currency):
    keyed = [k for k in ("factor_file", "factor_csv") if values.get(k)]
    stamp = values.get("factor_available_at")
    if not keyed:
        if stamp:
            raise PracticeInputError("因子表可用时间须与一份外部因子原表一起提供。")
        return {}
    if frequency != "monthly" or len(keyed) != 1:
        raise PracticeInputError("外部原表按月连接。请选择月度收益，并用一种方式提供一份因子表。")
    if currency and currency != "USD":
        raise PracticeInputError("美国 French 原表按美元计价。请使用已统一换算为 USD 的收益，或在收益表内提供同币种因子。")
    vintage = instant(stamp, "因子原表取得时间") if stamp else None
    if coverage["as_of"] and (vintage is None or vintage > instant(coverage["as_of"], "研究截止")):
        raise PracticeInputError("研究截止时须已取得这版因子原表，请核对因子表取得时间。")
    document = decode_table(values[keyed[0]]) if keyed[0] == "factor_file" else values[keyed[0]]
    fields, months = french_months(document)
    if vintage and max(months) > vintage.date().isoformat():
        raise PracticeInputError("这份因子原表含有取得时间之后的月份，请核对原表版本与取得时间。")
    matched = 0
    if any(row[k] is not None for row in rows for k in fields):
        raise PracticeInputError("当前收益表已有与原表重叠的因子或 RF 列。请选定一个版本后再计算。")
    for row in rows:
        match = months.get(row["date"])
        if match is not None:
            row.update(match)
            matched += 1
    return {"fields": list(fields), "matched": matched, "unmatched": len(rows) - matched,
            "file_months": len(months), "available_at": vintage.isoformat() if vintage else None,
            "first_month": min(months), "last_month": max(months),
            "csv_sha256": sha256(document.encode()).hexdigest(), "series": "French US monthly"}


def prepare(app, values):
    if not isinstance(values, dict):
        raise PracticeInputError("请提交研究表单或 JSON 对象。")
    implied = ("table" if {"rows", "csv"} & values.keys() else "benchmark" if "benchmark_ref" in values
               else "practice" if "practice_ref" in values else "sample")
    source = values.get("source", "rolling" if "replay_ref" in values else "selection" if "selection_ref" in values else implied)
    if not isinstance(source, str) or source not in SOURCE_FIELDS or set(values) - (COMMON | SOURCE_FIELDS[source]):
        raise PracticeInputError("输入字段和所选来源不匹配，请选择当前表单或 API 支持的来源。")
    if "options" in values and OPTION_KEYS.intersection(values):
        raise PracticeInputError("请将所有方法参数放在 options 内，或统一放在表单字段中。")
    settings = options(values.get("options", {k: values[k] for k in OPTION_KEYS & values.keys()}))
    native, rows, provenance = _source(app, source, values)
    freq = values.get("frequency", "auto")
    if source != "table" and freq not in ("auto", native):
        raise PracticeInputError("已归档资料具有固定频率，请沿用来源记录里的观测单位。")
    if freq == "auto":
        freq = native
    filters = {k: values[k] for k in ("start", "end", "as_of") if values.get(k) not in (None, "")}
    if any(not isinstance(v, str) for v in filters.values()):
        raise PracticeInputError("请用有效的日期或带时区的截止时间指定研究范围。")
    freq, rows, coverage = normalize(rows, freq, keep_empty_months=source == "rolling", **filters)
    overlay = _attach(rows, freq, values, coverage, provenance.get("price_currency"))
    provenance.update(source=source, coverage=coverage, requested=filters)
    if overlay:
        provenance["factor_table"] = overlay
    inputs = {"frequency": freq, "rows": rows, "options": settings,
              "factor_vintage": {k: overlay[k] for k in ("available_at", "fields")} if overlay else None}
    return inputs, {**provenance, "input_ref": digest(inputs)}
