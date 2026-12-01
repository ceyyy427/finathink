"""Freeze the exact common inputs, then recompute each research answer independently of its receipt."""

import math

from . import return_attribution, return_inference, return_tail_risk
from .casebook_format import parse_json
from .lab_notebook import canonical, digest, require_ref
from .practice_inputs import PracticeInputError, instant
from .return_panel import COLUMNS, FREQUENCIES, MAX_ROWS, normalize, options
from .return_sources import OPTION_KEYS, SOURCE_FIELDS, prepare

SCHEMA = "finathink.return-evidence.v1"
VERSION = "1.0.0"
MAX_BYTES = 4_000_000
SECTIONS = ("uncertainty", "attribution", "tail")
REL_TOL, ABS_TOL = 1e-9, 1e-10


def evaluate(inputs):
    rows, freq, settings = inputs["rows"], inputs["frequency"], inputs["options"]
    attribution_rows = rows
    vintage = inputs["factor_vintage"]
    if vintage is not None:
        # An externally joined factor file has its own disclosure clock. The
        # portfolio and benchmark retain their original clocks for the other tests.
        attribution_rows = [{**r, "factor_available_at": vintage["available_at"]} for r in rows]
    return {"uncertainty": return_inference.analyze(rows, frequency=freq, lags=settings["lags"],
                                                    block_length=settings["block_length"]),
            "attribution": return_attribution.analyze(attribution_rows, frequency=freq, model=settings["model"]),
            "tail": return_tail_risk.analyze(rows, frequency=freq, window=settings["window"],
                                             confidence=settings["confidence"])}


def create(app, values):
    inputs, provenance = prepare(app, values)
    item = {"schema": SCHEMA, "method_version": VERSION, "inputs": inputs, "provenance": provenance,
            "results": evaluate(inputs)}
    return {**item, "study_ref": digest(item)}


def rerun(item, changes):
    if not isinstance(changes, dict) or set(changes) - OPTION_KEYS:
        raise PracticeInputError("调整方法时只能更改模型、窗口、区块长度、置信水平或滞后阶数。")
    before = item["inputs"]["options"]
    after = options({**before, **changes})
    if before == after:
        return item
    inputs = {**item["inputs"], "options": after}
    provenance = {**item["provenance"], "parent_study_ref": item["study_ref"], "input_ref": digest(inputs)}
    study = {**item, "inputs": inputs, "provenance": provenance, "results": evaluate(inputs)}
    study.pop("study_ref")
    return {**study, "study_ref": digest(study)}


def validate_envelope(item):
    if not isinstance(item, dict) or set(item) != {"schema", "method_version", "inputs", "provenance", "results", "study_ref"}:
        raise PracticeInputError("请选择完整的收益证据 JSON，需包含冻结输入、来源和三项结果。")
    if item["schema"] != SCHEMA or item["method_version"] != VERSION:
        raise PracticeInputError("收益证据的方法版本与当前复算器不兼容，请使用生成报告的版本。")
    ref = require_ref(item["study_ref"])
    if len(canonical(item).encode()) > MAX_BYTES:
        raise PracticeInputError("这份收益档案超过 4 MB，请缩短研究区间后再导出。")
    if digest({k: v for k, v in item.items() if k != "study_ref"}) != ref:
        raise PracticeInputError("这份档案的内容指纹有变化，请核对原始导出。")
    if not isinstance(item["results"], dict) or set(item["results"]) != set(SECTIONS):
        raise PracticeInputError("档案需要完整的三项研究结果。")
    return item


def _validated_inputs(item):
    inputs = item["inputs"]
    p = item["provenance"]
    if (not isinstance(p, dict) or not isinstance(p.get("source"), str) or p["source"] not in SOURCE_FIELDS
            or any(not isinstance(p.get(k), str) or not 0 < len(p[k]) <= 500 for k in ("title", "description", "data_mode"))):
        raise PracticeInputError("档案的来源名称、口径或资料类型无效。")
    for k in ("parent_study_ref", "practice_ref", "benchmark_ref", "snapshot_ref", "submitted_sha256"):
        if k in p:
            require_ref(p[k])
    if (not isinstance(inputs, dict) or set(inputs) != {"rows", "options", "frequency", "factor_vintage"}
            or not isinstance(inputs["frequency"], str) or inputs["frequency"] not in FREQUENCIES
            or not isinstance(p, dict) or p.get("input_ref") != digest(inputs)
            or canonical(options(inputs["options"])) != canonical(inputs["options"])):
        raise PracticeInputError("冻结输入的结构、指纹或方法参数有差异。")
    vintage = inputs["factor_vintage"]
    external = p.get("factor_table")
    if external is not None:
        if not isinstance(external, dict) or not isinstance(vintage, dict) or any(
            external.get(k) != vintage.get(k) for k in ("fields", "available_at")
        ):
            raise PracticeInputError("来源因子表与冻结的字段或版本不一致。")
        require_ref(external.get("csv_sha256"))
        if (any(type(external.get(k)) is not int or not 0 <= external[k] <= 2000
                for k in ("matched", "unmatched", "file_months"))
                or external["matched"] + external["unmatched"] != len(inputs["rows"])
                or external["matched"] > external["file_months"]
                or not all(isinstance(external.get(k), str) for k in ("first_month", "last_month", "series"))):
            raise PracticeInputError("档案的因子覆盖范围无效。")
    elif vintage is not None:
        raise PracticeInputError("冻结的外部因子缺少原表来源。")
    if vintage is not None and (
        not isinstance(vintage, dict) or set(vintage) != {"fields", "available_at"}
        or vintage["fields"] not in (["mkt_rf", "smb", "hml", "rf"], ["mkt_rf", "smb", "hml", "rmw", "cma", "rf"])
        or (vintage["available_at"] is not None and
            instant(vintage["available_at"], "因子表取得时间").isoformat() != vintage["available_at"])
    ):
        raise PracticeInputError("冻结的因子表字段或取得时间无效。")
    if not isinstance(inputs["rows"], list) or not 1 <= len(inputs["rows"]) <= MAX_ROWS:
        raise PracticeInputError("冻结的观测数超出本版复算范围。")
    raw, previous = [], 0
    for row in inputs["rows"]:
        if (not isinstance(row, dict) or set(row) != {"date", "segment", "available_at", *COLUMNS}
                or type(row["segment"]) is not int or row["segment"] not in (previous, previous + 1)):
            raise PracticeInputError("冻结的列、顺序或连续区间有差异。")
        raw.append({k: v for k, v in row.items() if k != "segment"})
        raw[-1]["break_before"] = row["segment"] != previous
        previous = row["segment"]
    _, normalized, coverage = normalize(raw, inputs["frequency"])
    info = p.get("coverage")
    if (digest(normalized) != digest(inputs["rows"]) or not isinstance(info, dict)
            or any(info.get(k) != coverage[k] for k in ("used", "known_dates", "segments", "start", "end"))):
        raise PracticeInputError("冻结收益的日期、连续区间或覆盖记录与输入不一致。")
    counts = ("submitted", "outside_range", "after_as_of")
    if (any(type(info.get(k)) is not int or info[k] < 0 for k in counts)
            or info["submitted"] != info["used"] + info["outside_range"] + info["after_as_of"]):
        raise PracticeInputError("来源行数与筛选后的覆盖范围不一致。")
    requested = p.get("requested")
    if not isinstance(requested, dict) or set(requested) - {"start", "end", "as_of"}:
        raise PracticeInputError("档案缺少选定日期范围和截止条件。")
    _, replayed, subset = normalize(raw, inputs["frequency"], **requested)
    if digest(replayed) != digest(normalized) or subset["as_of"] != info.get("as_of"):
        raise PracticeInputError("档案中的冻结记录超出了声明的日期或可用时点范围。")
    if vintage is not None and info.get("as_of") and (
        not vintage["available_at"] or instant(vintage["available_at"], "因子表取得时间") > instant(info["as_of"], "研究截止")
    ):
        raise PracticeInputError("因子表在声明的可用截止时点尚不可核验。")
    return inputs


def read_document(document):
    if isinstance(document, str):
        if len(document.encode()) > MAX_BYTES:
            raise PracticeInputError("请提供不超过 4 MB 的收益证据 JSON。")
        document = parse_json(document)
    return validate_envelope(document)


def verify(document):
    item = read_document(document)
    actual = evaluate(_validated_inputs(item))
    checked = count = 0
    mismatches = []
    absent = object()

    def compare(expected, recalculated, path):
        nonlocal checked, count
        if isinstance(expected, dict) and isinstance(recalculated, dict):
            for key in sorted(expected.keys() | recalculated.keys()):
                compare(expected.get(key, absent), recalculated.get(key, absent), f"{path}.{key}")
            return
        if isinstance(expected, list) and isinstance(recalculated, list):
            for i in range(max(len(expected), len(recalculated))):
                compare(expected[i] if i < len(expected) else absent, recalculated[i] if i < len(recalculated)
                        else absent, f"{path}[{i}]")
            return
        checked += 1
        if type(expected) in (float, int) and type(recalculated) in (float, int):
            matches = (expected == recalculated if type(expected) is type(recalculated) is int
                       else math.isclose(expected, recalculated, rel_tol=REL_TOL, abs_tol=ABS_TOL))
        else:
            matches = type(expected) is type(recalculated) and expected == recalculated
        if not matches:
            count += 1
            if len(mismatches) < 25:
                mismatches.append({"path": path, "expected": None if expected is absent else expected,
                                   "actual": None if recalculated is absent else recalculated})
    compare(item["results"], actual, "results")
    return {"study_ref": item["study_ref"], "matches": count == 0, "checked": checked,
            "difference_count": count, "differences": mismatches, "relative_tolerance": REL_TOL,
            "absolute_tolerance": ABS_TOL, "method_version": VERSION}
