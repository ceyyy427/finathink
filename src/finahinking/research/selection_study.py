"""Immutable selection trials and append-only observations of their frozen winner."""

import re
from hashlib import sha256

from .casebook_format import parse_json
from .lab_notebook import canonical, digest, require_ref
from .practice_inputs import PracticeInputError
from .return_panel import FREQUENCIES, MAX_ROWS, period
from .selection_inputs import BASIS, INDUSTRIES, check_names, clean_rows, read_csv, source_inputs
from .selection_statistics import METHOD, evaluate
from .study_archive import StudyArchive
from .study_verification import compare_results

SCHEMA = "finathink.strategy-selection.v1"
MAX_BYTES = 4_000_000


def build(inputs, provenance):
    rows = inputs["rows"]
    provenance = {**provenance, "input_ref": digest(inputs), "coverage": {"start": rows[0]["date"], "end": rows[-1]["date"]}}
    study = {"schema": SCHEMA, "method_version": METHOD, "inputs": inputs, "provenance": provenance, "results": evaluate(inputs)}
    return {**study, "study_ref": digest(study)}


def create(values):
    return initial(*source_inputs(values))


def initial(inputs, provenance):
    return build(inputs, {**provenance, "base_periods": len(inputs["rows"]), "extensions": []})


def extend(original, csv):
    inputs = original["inputs"]
    if not original["results"]["training"]["selected"]:
        raise PracticeInputError("这份研究尚未冻结入选方案。请先用完整训练资料新建研究。")
    names, raw = read_csv(csv)
    if names != inputs["candidates"]:
        raise PracticeInputError("后续收益须保留全部原始候选列名。暂缺的候选数值可留空。")
    _, extra = clean_rows(names, raw, inputs["frequency"])
    existing = {r["date"]: r for r in inputs["rows"]}
    last = inputs["rows"][-1]["date"]
    for row in extra:
        day = row["date"]
        if day <= inputs["train_end"] or day <= last and row != existing.get(day):
            raise PracticeInputError("仅可追加最后一期之后的收益。历史日期、收益和冻结截止均需保持原值。")
    appended = [r for r in extra if r["date"] > last]
    if not appended:
        return original
    if len(existing) + len(appended) > MAX_ROWS:
        raise PracticeInputError("追加后将超过 2,000 期，请保留原档案并新建研究。")
    p = original["provenance"]
    record = {"parent": original["study_ref"], "csv_sha256": sha256(csv.encode()).hexdigest(),
              "periods": len(appended), "start": appended[0]["date"], "end": appended[-1]["date"]}
    return build({**inputs, "rows": inputs["rows"] + appended}, {**p, "extensions": [*p["extensions"], record]})


def validated_inputs(item):
    inputs, p = item["inputs"], item["provenance"]
    if not isinstance(inputs, dict) or set(inputs) != {"frequency", "candidates", "train_end", "currency", "rows", "basis"}:
        raise PracticeInputError("档案的冻结输入结构有误。")
    names, freq = inputs["candidates"], inputs["frequency"]
    check_names(names)
    if (names != sorted(names) or freq not in FREQUENCIES or inputs["basis"] not in BASIS
            or (inputs["currency"] is not None and not re.fullmatch("[A-Z]{3}", inputs["currency"]))):
        raise PracticeInputError("档案的候选顺序、频率、费用或币种有误。")
    _, rows = clean_rows(names, inputs["rows"], freq)
    split = period(inputs["train_end"], freq).isoformat()
    if (canonical(rows) != canonical(inputs["rows"]) or inputs["train_end"] != split
            or not rows[0]["date"] <= split <= rows[-1]["date"]
            or freq == "observation" and split not in {r["date"] for r in rows}):
        raise PracticeInputError("档案的日期顺序、训练截止或数值与冻结格式不一致。")
    if (not isinstance(p, dict) or set(p) != {"source", "title", "files", "vintages", "input_ref", "coverage", "base_periods", "extensions"}
            or p["source"] not in {"french", "sample", "table"} or p["input_ref"] != digest(inputs)
            or p["coverage"] != {"start": rows[0]["date"], "end": rows[-1]["date"]}
            or not isinstance(p["title"], str) or not 1 <= len(p["title"]) <= 100 or not p["title"].isprintable()):
        raise PracticeInputError("来源说明、范围或冻结输入指纹不一致。")
    french = p["source"] == "french"
    if not isinstance(p["files"], dict) or set(p["files"]) != ({"industry", "market"} if french else {"csv"}):
        raise PracticeInputError("原表指纹不完整。")
    versions = p["vintages"]
    if (not isinstance(versions, dict) or set(versions) != ({"industry", "market"} if french else set())
            or any(not isinstance(v, str) or not re.fullmatch(r"[0-9]{4}(0[1-9]|1[0-2])", v) for v in versions.values())):
        raise PracticeInputError("请核对两份公开原表的版本号。")
    for value in p["files"].values():
        require_ref(value)
    if french and (names != sorted(INDUSTRIES) or inputs["currency"] != "USD" or freq != "monthly" or inputs["basis"] != "gross"):
        raise PracticeInputError("French 十行业原表的币种、频率与候选清单不一致。")
    i = p["base_periods"]
    extensions = p["extensions"]
    if type(i) is not int or not 1 <= i <= len(rows) or split > rows[i-1]["date"] or not isinstance(extensions, list):
        raise PracticeInputError("初次冻结的样本范围有误。")
    if p["source"] == "sample":
        sample, source = source_inputs({"source": "sample"})
        if (p["files"] != source["files"] or any(inputs[k] != sample[k] for k in ("currency", "basis", "frequency", "candidates"))
                or rows[:i] != sample["rows"]):
            raise PracticeInputError("合成样例的原始数据与内置版本不同。")
    if french and any(r["available_at"] is not None for r in rows[:i]):
        raise PracticeInputError("French 回顾原表缺少逐月披露时间，请核对来源。")
    for e in extensions:
        if not isinstance(e, dict) or set(e) != {"parent", "csv_sha256", "periods", "start", "end"}:
            raise PracticeInputError("追加记录缺少原版指纹或日期。")
        require_ref(e["parent"])
        require_ref(e["csv_sha256"])
        k = e["periods"]
        if (type(k) is not int or not 1 <= k <= len(rows) - i or
                (rows[i]["date"], rows[i+k-1]["date"]) != (e["start"], e["end"])):
            raise PracticeInputError("追加记录的期间和冻结行不一致。")
        i += k
    if i != len(rows):
        raise PracticeInputError("追加记录未覆盖全部后续收益。")
    return inputs


def envelope(item):
    if (not isinstance(item, dict) or set(item) != {"schema", "method_version", "inputs", "provenance", "results", "study_ref"}
            or item["schema"] != SCHEMA or item["method_version"] != METHOD):
        raise PracticeInputError("请选择本版本导出的候选策略比较 JSON。")
    if len(canonical(item).encode()) > MAX_BYTES:
        raise PracticeInputError("研究档案超过 4 MB。")
    if require_ref(item["study_ref"]) != digest({k: v for k, v in item.items() if k != "study_ref"}):
        raise PracticeInputError("研究档案的内容指纹已变化。")
    if not isinstance(item["results"], dict) or set(item["results"]) != {"training", "holdout"}:
        raise PracticeInputError("档案缺少训练或留出结果。")
    return item


archive = StudyArchive("strategy-selection.sqlite3", MAX_BYTES, envelope)


def verify(data):
    if isinstance(data, str):
        if len(data.encode()) > MAX_BYTES:
            raise PracticeInputError("请选用不超过 4 MB 的研究档案。")
        data = parse_json(data)
    item = envelope(data)
    results = evaluate(validated_inputs(item))
    return item, compare_results(item["study_ref"], METHOD, item["results"], results)
