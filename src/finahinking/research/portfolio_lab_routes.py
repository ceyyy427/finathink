"""Scope-local portfolio handoffs, native forms and explicitly recorded runs."""

import sqlite3

from . import benchmark_lab, diversification_lab
from .lab_inputs import prepare_sample
from .lab_notebook import get_experiment, record_experiment, require_ref
from .lab_snapshot_picker import SnapshotIntegrityError, read_snapshot, snapshot_choices
from .portfolio_daily import MAX_HOLDINGS, PortfolioInputError, canonical_holdings, research_time
from .portfolio_lab_page import TITLES, page
from .stress_lab_routes import _form_number

JSON = "application/json"
HTML = "text/html; charset=utf-8"
CALCULATORS = {"benchmark": benchmark_lab.evaluate, "diversification": diversification_lab.evaluate}
PATHS = {path: kind for kind in CALCULATORS for path in
         (f"/research/{kind}", f"/api/research/{kind}", f"/api/research/{kind}/sample")}


def _source(app, value):
    case = get_experiment(app, require_ref(value))
    if case["kind"] not in ("stress", "benchmark", "diversification"):
        raise PortfolioInputError("请选择组合压力、基准比较或分散化诊断的来源档案。")
    return case


def _inherited_benchmark(app, source):
    # A sequence of weight variants in the diagnosis does not select a new
    # benchmark. Restore the nearest actual selection from this scope.
    seen = set()
    while source["kind"] == "diversification" and source.get("source_ref"):
        parent_ref = source["source_ref"]
        if parent_ref in seen:
            raise PortfolioInputError("来源档案出现循环，请核对来源。")
        seen.add(parent_ref)
        source = _source(app, parent_ref)
    return source["inputs"].get("benchmark", "") if source["kind"] == "benchmark" else ""


def _defaults(app, kind, snapshot, *, source=None, sample=False):
    inputs = {"snapshot_ref": snapshot.fingerprint, "as_of": snapshot.as_of.isoformat(),
              "holdings": [], "cash_pct": 100.0}
    if kind == "benchmark":
        inputs["benchmark"] = ""
    if sample:
        inputs.update(holdings=[{"instrument": "EQ-A", "weight_pct": 50.0},
                                {"instrument": "ETF-A", "weight_pct": 30.0}], cash_pct=20.0)
        if kind == "benchmark":
            inputs["benchmark"] = "ETF-A"
    if source:
        values = source["inputs"]
        positions = values.get("holdings")
        if (not isinstance(positions, list) or len(positions) > MAX_HOLDINGS or "cash_pct" not in values
                or any(not isinstance(row, dict) or not {"instrument", "weight_pct"} <= row.keys() for row in positions)):
            raise PortfolioInputError("来源档案缺少可继承的持仓、权重或现金，请核对来源。")
        inherited = {"snapshot_ref": values["snapshot_ref"], "as_of": values.get("as_of"), "cash_pct": values["cash_pct"],
                     "holdings": [{"instrument": row["instrument"], "weight_pct": row["weight_pct"]} for row in positions]}
        inputs.update(canonical_holdings(snapshot, inherited))
        if kind == "benchmark":
            inputs["benchmark"] = _inherited_benchmark(app, source)
    return inputs


def _native_draft(kind, values, snapshot):
    fields = {"action", "snapshot_ref", "as_of", "cash_pct"}
    if kind == "benchmark":
        fields.add("benchmark")
    symbols = set(snapshot.instruments)
    if not fields <= values.keys() or any(not isinstance(key, str) or not key.startswith("weight.")
                                          or key[7:] not in symbols for key in values.keys() - fields):
        raise PortfolioInputError("请使用本快照中的标的填写权重，并提供研究时点、现金权重和本实验需要的选项。")
    weights = [{"instrument": key[7:], "weight_pct": raw} for key, raw in values.items() if key not in fields]
    return {**{k: values[k] for k in fields - {"action"}}, "holdings": weights}


def _parse_form(draft):
    positions = []
    for row in draft["holdings"]:
        weight = _form_number(row["weight_pct"])
        if weight:
            positions.append({"instrument": row["instrument"], "weight_pct": weight})
    return {**draft, "cash_pct": _form_number(draft["cash_pct"]), "holdings": positions}


def route(app, method, clean, query, body):
    kind = PATHS.get(clean)
    if kind is None:
        return None
    base = "/research/" + kind
    native = clean == base
    source = snapshot = inputs = None

    def document(status=200, *, error="", **view):
        choices, picker_note = ((), "") if error else snapshot_choices(app, snapshot)
        inner = page(kind, app.csrf_token, choices=choices, picker_note=picker_note, snapshot=snapshot,
                     inputs=inputs, source=source, error=error, **view)
        return status, HTML, app.render_shell(base, TITLES[kind], inner, styles=("/assets/research-labs.css",))

    def failure(status, message):
        return document(status, error=message) if native else (status, JSON, {"error": message})

    try:
        if native and method == "GET":
            if not query:
                return document()
            if (set(query) not in ({"from_experiment"}, {"snapshot_ref"}) or
                    any(not isinstance(v, (list, tuple)) or len(v) != 1 for v in query.values())):
                raise PortfolioInputError("请从一份组合实验档案或一个冻结快照进入。")
            if "from_experiment" in query:
                source = _source(app, query["from_experiment"][0])
                ref = source["inputs"]["snapshot_ref"]
            else:
                ref = query["snapshot_ref"][0]
            snapshot = read_snapshot(app, ref)
            inputs = _defaults(app, kind, snapshot, source=source)
            return document(note="已载入持仓，请核对后运行。" if source else "行情已载入。填写证券权重时，请相应调整现金。")
        if method != "POST":
            return failure(405, "请打开工作台载入行情，或提交表单准备样例和运行实验。")
        if app._data_write_guard(body) is not None:
            return failure(403, "本地页面授权已失效，请刷新后重试。")
        if query:
            raise PortfolioInputError("运行实验时请在表单或 JSON 中提供完整输入。")
        values = {key: val for key, val in body.items() if key != "_csrf"}
        if clean.endswith("/sample") or (native and values.get("action") == "sample"):
            if values != ({"action": "sample"} if native else {}):
                raise PortfolioInputError("准备公开样例时只需提交样例操作。")
            summary = prepare_sample(app)
            snapshot = read_snapshot(app, summary["snapshot_ref"])
            inputs = _defaults(app, kind, snapshot, sample=True)
            if native:
                return document(note="已准备公开合成样例，预填股票 50%、ETF 30%、现金 20%。运行前可以调整。")
            return 200, JSON, {**summary, "inputs": inputs}
        if native and values.get("action") != "run":
            raise PortfolioInputError("请选择准备合成样例或运行本次实验。")
        source_ref = values.pop("source_ref", None)
        if source_ref is not None:
            source = _source(app, source_ref)
            origin = source["inputs"]
            if (origin.get("snapshot_ref") != values.get("snapshot_ref")
                    or research_time(origin.get("as_of")) != research_time(values.get("as_of"))):
                raise PortfolioInputError("继承实验需要沿用来源档案的行情与研究截止。请从来源页重新载入。")
        snapshot = read_snapshot(app, values.get("snapshot_ref"))
        if native:
            inputs = _native_draft(kind, values, snapshot)
            values = _parse_form(inputs)
        canonical, result = CALCULATORS[kind](snapshot, values)
        case = record_experiment(app, kind, canonical, result, source_ref=source_ref)
        if native:
            inputs = canonical
            return document(case=case)
        return 201, JSON, case
    except (FileNotFoundError, KeyError):
        return failure(404, "当前账户与会话找不到所选的行情或来源档案。请重新选择。")
    except (PortfolioInputError, SnapshotIntegrityError) as exc:
        return failure(422, str(exc))
    except (ValueError, TypeError, OverflowError, RecursionError):
        return failure(422, "请核对行情指纹、研究时点、标的类别、单位和输入格式。")
    except (OSError, sqlite3.Error):
        return failure(503, "暂时无法读取或保存本地实验，请检查工作区存储。")
