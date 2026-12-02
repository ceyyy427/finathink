"""Portable rolling decisions, their complete candidate study, and a deterministic replay."""

import calendar
import math
from datetime import date

from . import rolling_selection, selection_statistics, selection_study
from .casebook_format import parse_json
from .lab_notebook import canonical, digest, require_ref
from .practice_inputs import PracticeInputError
from .selection_inputs import clean_rows, source_inputs
from .study_archive import StudyArchive
from .study_verification import compare_results

SCHEMA = "finathink.selection-replay.v1"
METHOD = "rolling-selection.v1"
MAX_BYTES = 12_000_000
SAMPLE_CUTOFF = "2014-12"


def _provenance(parent):
    p = parent["provenance"]
    return {"selection_ref": parent["study_ref"], "freeze_ref": parent["results"]["training"]["freeze_ref"],
            "title": p["title"], "coverage": p["coverage"]}


def create(app, values):
    rule_keys = {"lookback", "holding", "switch_bps"}
    settings = rolling_selection.normalize_settings({k: v for k, v in values.items() if k in rule_keys})
    source = {k: v for k, v in values.items() if k not in rule_keys}
    if source.keys() == {"selection_ref"}:
        parent = selection_study.archive.read(app, values["selection_ref"])
    elif source.keys() == {"replay_ref"}:
        parent = archive.read(app, values["replay_ref"])["parent"]
    elif not source or source == {"source": "sample"}:
        parent = selection_study.create({"source": "sample", "train_end": SAMPLE_CUTOFF})
    elif (source.get("source", "table") == "table" and "csv" in source and
          source.keys() <= {"source", "csv", "title", "currency", "basis", "train_end"}):
        inputs, provenance = source_inputs({**source, "source": "table", "frequency": "monthly"})
        if not source.get("train_end"):
            first = date.fromisoformat(inputs["rows"][0]["date"])
            y, m = divmod(first.year * 12 + first.month - 1 + settings["lookback"] - 1, 12)
            last = inputs["rows"][-1]["date"]
            inputs["train_end"] = min(last, f"{y:04}-{m+1:02}-{calendar.monthrange(y, m+1)[1]:02}") if y <= 9999 else last
        parent = selection_study.initial(inputs, provenance)
    else:
        raise PracticeInputError("请选择一份候选档案、一份已有重选档案，或使用合成样例。")
    return build(parent, settings)


def extend(original, csv):
    parent = selection_study.extend(original["parent"], csv)
    if parent["study_ref"] == original["parent"]["study_ref"]:
        return original
    return build(parent, original["settings"])


def build(parent, settings):
    results = rolling_selection.evaluate(parent, settings)
    doc = {"schema": SCHEMA, "method_version": METHOD, "parent": parent, "settings": settings,
           "provenance": _provenance(parent), "results": results}
    return {**doc, "study_ref": digest(doc)}


class _FingerprintMismatch(PracticeInputError):
    pass


def envelope(doc):
    keys = {"schema", "method_version", "study_ref", "parent", "settings", "provenance", "results"}
    if not isinstance(doc, dict) or set(doc) != keys or doc["schema"] != SCHEMA or doc["method_version"] != METHOD:
        raise PracticeInputError("请选择工作台导出的滚动重选 JSON。")
    if len(canonical(doc).encode("utf-8")) > MAX_BYTES:
        raise PracticeInputError("滚动重选档案超过 12 MB，请缩短研究期间。")
    if require_ref(doc["study_ref"]) != digest({k: v for k, v in doc.items() if k != "study_ref"}):
        raise _FingerprintMismatch("滚动重选档案的内容指纹已变化。请使用导出时的 JSON 原文。")
    parent = selection_study.envelope(doc["parent"])
    if doc["provenance"] != _provenance(parent):
        raise PracticeInputError("滚动研究的来源指纹、冻结编号或期间与原档案不一致。")
    if canonical(rolling_selection.normalize_settings(doc["settings"])) != canonical(doc["settings"]):
        raise PracticeInputError("档案中的重选规则与冻结格式不一致。")
    if not isinstance(doc["results"], dict) or set(doc["results"]) != {"summary", "folds", "periods"}:
        raise PracticeInputError("档案缺少比较结果、逐次决定或逐月收益。")
    return doc


archive = StudyArchive("selection-replay.sqlite3", MAX_BYTES, envelope)


def _recover_number_types(value, model):
    # JSON clients can re-encode 10.0 as 10. Preserve the submitted values and shape.
    if type(value) is int and type(model) is float:
        return math.copysign(0.0, model) if value == 0 and model == 0 else float(value)
    if isinstance(value, list) and isinstance(model, list) and len(value) == len(model):
        return [_recover_number_types(v, m) for v, m in zip(value, model, strict=True)]
    if isinstance(value, dict) and isinstance(model, dict):
        return {k: _recover_number_types(v, model.get(k)) for k, v in value.items()}
    return value


def _recover_json_numbers(doc):
    # Type recovery succeeds only if the *original* nested and outer fingerprints match.
    parent = doc["parent"]
    if require_ref(parent["study_ref"]) != digest({k: v for k, v in parent.items() if k != "study_ref"}):
        inputs = parent["inputs"]
        _, cleaned = clean_rows(inputs["candidates"], inputs["rows"], inputs["frequency"])
        inputs = {**inputs, "rows": _recover_number_types(inputs["rows"], cleaned)}
        parent = {**parent, "inputs": inputs}
        model = selection_statistics.evaluate(selection_study.validated_inputs(parent))
        parent = {**parent, "results": _recover_number_types(parent["results"], model)}
    else:
        selection_study.validated_inputs(parent)
    parent = selection_study.envelope(parent)
    settings = _recover_number_types(doc["settings"], rolling_selection.normalize_settings(doc["settings"]))
    model = rolling_selection.evaluate(parent, settings)
    return envelope({**doc, "parent": parent, "settings": settings,
                     "results": _recover_number_types(doc["results"], model)})


def verify(document):
    if isinstance(document, str):
        if len(document.encode("utf-8")) > MAX_BYTES:
            raise PracticeInputError("请选择不超过 12 MB 的滚动重选 JSON。")
        document = parse_json(document)
    try:
        item = envelope(document)
    except _FingerprintMismatch:
        item = _recover_json_numbers(document)
    parent, original = selection_study.verify(item["parent"])
    if not original["matches"]:
        # The fixed comparator was chosen by this parent. A changed winner
        # must never become the basis of an independently verified comparison.
        changes = [{**row, "path": "parent." + row["path"]} for row in original["differences"]]
        return item, {**original, "study_ref": item["study_ref"], "method_version": METHOD,
                      "parent_checked": original["checked"], "replay_checked": 0, "differences": changes}
    fresh = rolling_selection.evaluate(parent, item["settings"])
    receipt = compare_results(item["study_ref"], METHOD, item["results"], fresh)
    return item, {**receipt, "parent_checked": original["checked"], "replay_checked": receipt["checked"],
                  "checked": original["checked"] + receipt["checked"]}


def return_series(item):
    """Preserve coverage, disclosure times and breaks when handing off the common return path."""
    parent = item["parent"]
    results = item["results"]
    if not results["summary"]["paired"]:
        raise PracticeInputError("这份滚动研究还没有能与固定方案同时比较的月份。")
    source_rows = {row["date"]: row for row in parent["inputs"]["rows"]}
    clocks = {fold["fold"]: fold["clock"] for fold in results["folds"]}
    fixed_clock = parent["results"]["training"]["clock"]
    rows = []
    for p in results["periods"]:
        source = source_rows.get(p["date"], {})
        clocked = fixed_clock == clocks[p["fold"]] == "available_at_cutoff"
        rows.append({"date": p["date"], "portfolio": p["net_pct"] if p["paired"] else None,
                     "benchmark": p["fixed_pct"] if p["paired"] else None,
                     "available_at": source.get("available_at") if clocked else None,
                     "break_before": source.get("break_before", False)})
    provenance = parent["provenance"]
    mode = "mixed" if provenance["extensions"] else {"sample": "synthetic", "french": "library", "table": "user"}[provenance["source"]]
    return "monthly", rows, {
        "title": "定期重选相对固定持有", "description": "重选路径已计入假设的换选成本，基准为最初冻结方案。逐月沿用可配对的留出记录。",
        "data_mode": mode, "replay_ref": item["study_ref"], "selection_ref": parent["study_ref"],
        "selection_freeze_ref": item["provenance"]["freeze_ref"], "price_currency": parent["inputs"]["currency"],
    }
