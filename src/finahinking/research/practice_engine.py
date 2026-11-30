"""Map the selected exercise and supplied evidence onto its deterministic computation."""

from hashlib import sha256

from .lab_snapshot_picker import read_snapshot
from .practice_catalog import LESSONS, PEOPLE
from .practice_evidence import holdings, investor
from .practice_french import aligned_months
from .practice_inputs import MAX_ROWS, PracticeInputError, records, sample
from .practice_market import event, momentum, sma
from .practice_public import PUBLIC_CLOCK, feng_interview, holdings_facts
from .practice_store import SCHEMA
from .practice_uploads import decode_table, identify_tables

OPTIONS = {
    "momentum": (), "sma": ("fast", "slow", "fee_bps"),
    "event": ("published_at", "received_at", "horizon", "as_of"),
    "holdings": ("as_of",), "investor": ("person", "as_of"),
}
SOURCES = {
    "sample": (), "public": (), "snapshot": ("snapshot_ref", "instrument"), "custom": ("csv", "rows"),
    "library": ("portfolios", "reference", "file_a", "file_b", "first_month", "last_month"),
}


def _snapshot_data(app, values):
    snapshot = read_snapshot(app, values.get("snapshot_ref"))
    symbol = values.get("instrument")
    if not symbol and len(snapshot.instruments) == 1:
        symbol = snapshot.instruments[0]
    if not isinstance(symbol, str) or symbol not in snapshot.instruments:
        raise PracticeInputError("这份快照含有多个标的，请选择要研究的一只。")
    data = []
    for row in snapshot.available_observations(snapshot.as_of):
        if row.instrument != symbol:
            continue
        data.append({"close_at": row.timestamp.isoformat(), "open": row.open, "close": row.close,
                     "available_at": row.available_at.isoformat(), "tradable": row.suspended is False and row.volume > 0})
        if len(data) > MAX_ROWS:
            raise PracticeInputError(f"所选标的超过 {MAX_ROWS} 根记录，请先截取这次要核对的区间。")
    if not data:
        raise PracticeInputError("快照截止时还没有这只标的已公布的行情。请选择较晚的冻结快照，或补齐可用时间。")
    return data, {"snapshot_ref": snapshot.fingerprint, "snapshot_mode": snapshot.mode, "instrument": symbol,
                  "snapshot_as_of": snapshot.as_of.isoformat()}


def prepare(app, values):
    lesson = values.get("lesson")
    if not isinstance(lesson, str) or lesson not in LESSONS:
        raise PracticeInputError("请选择一项研究实作。")
    implied = ("snapshot" if "snapshot_ref" in values else "custom" if "csv" in values or "rows" in values
               else "library" if set(values) & {"portfolios", "reference", "file_a", "file_b"} else "sample")
    source = values.get("source", implied)
    if not isinstance(source, str) or source not in SOURCES:
        raise PracticeInputError("材料来源无效，请选择示例、自带材料或本课支持的冻结行情。")
    allowed = {"source", "lesson", *OPTIONS[lesson], *SOURCES[source]}
    if set(values) - allowed or any(type(values[k]) not in (str, int, float) for k in values if k != "rows"):
        raise PracticeInputError("表单包含这项练习用不到的参数，请检查选定的材料来源和题目。")
    opts = {key: values[key] for key in OPTIONS[lesson] if values.get(key) not in (None, "")}
    provenance = {}
    if source == "sample":
        data = records(lesson, sample(lesson))
        if lesson == "event":
            opts.setdefault("published_at", "2025-03-03T16:00:00+08:00")
    elif source == "public" and (lesson == "holdings" or (lesson == "investor" and opts.get("person") == "fengliu")):
        data = records(lesson, holdings_facts() if lesson == "holdings" else feng_interview())
        provenance = {"time_convention": PUBLIC_CLOCK, "subject": "公开披露的基金持仓" if lesson == "holdings" else "具名访谈"}
    elif source == "snapshot" and lesson == "sma":
        data, provenance = _snapshot_data(app, values)
    elif source == "library" and lesson == "momentum":
        if set(values) & {"file_a", "file_b"}:
            if set(values) & {"portfolios", "reference"}:
                raise PracticeInputError("选择上传文件或粘贴两份原表即可。")
            documents = [decode_table(values.get(k)) for k in ("file_a", "file_b")]
        else:
            documents = [values.get(k) for k in ("portfolios", "reference")]
        tables = identify_tables(documents)
        rows, coverage = aligned_months(tables["portfolios"], tables["reference"],
                                        values.get("first_month", ""), values.get("last_month", ""))
        data = records(lesson, rows)
        provenance = {field + "_sha256": sha256(table.encode()).hexdigest() for field, table in tables.items()}
        provenance["alignment"] = coverage
    elif source == "custom":
        if ("rows" in values) == ("csv" in values):
            raise PracticeInputError("请选择粘贴一份 CSV 或提供一份行数据。")
        data = records(lesson, values.get("rows", values.get("csv")))
    else:
        raise PracticeInputError("这类材料与本课的计算口径不匹配，请使用当前页面的输入方式。")
    if lesson == "investor":
        opts.setdefault("person", "linyuan")
        if opts["person"] not in PEOPLE:
            raise PracticeInputError("请选择列表中的一个人物主题。")
    result = (sma(data, opts, snapshot=source == "snapshot") if lesson == "sma"
              else {"momentum": momentum, "event": event, "holdings": holdings, "investor": investor}[lesson](data, opts))
    return {"schema": SCHEMA, "lesson": lesson, "source": source, "inputs": data, "options": opts,
            "provenance": provenance, "result": result}
