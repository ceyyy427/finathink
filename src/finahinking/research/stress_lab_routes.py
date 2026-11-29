"""Read-only portfolio setup and explicitly submitted stress experiments."""

import math
import re
import sqlite3

from .lab_inputs import prepare_sample
from .lab_notebook import ExperimentSourceError, get_experiment, record_experiment, require_ref
from .lab_snapshot_picker import SnapshotIntegrityError, read_snapshot, snapshot_choices
from .stress_lab import MAX_HOLDINGS, StressInputError, evaluate
from .stress_lab_page import BASE, TITLE, page

API = "/api" + BASE
JSON = "application/json"
HTML = "text/html; charset=utf-8"


def _defaults(snapshot, *, selected=(), sample=False, as_of=None):
    holdings = []
    cash = 100
    if sample:
        types = snapshot.provenance["asset_classes"]
        equity = next(key for key in snapshot.instruments if types[key] == "EQUITY")
        etf = next(key for key in snapshot.instruments if types[key] == "ETF")
        holdings = [{"instrument": equity, "weight_pct": 50, "shock_pct": -12},
                    {"instrument": etf, "weight_pct": 30, "shock_pct": -6}]
        cash = 20
    elif selected:
        # Allocate the last 0.0001 percentage points to the first candidates so
        # even a three-way split can be posted directly from a decimal HTML form.
        share, residual = divmod(1_000_000, len(selected))
        holdings = [{"instrument": asset, "weight_pct": (share + int(index < residual)) / 10_000,
                     "shock_pct": -10} for index, asset in enumerate(selected)]
        cash = 0
    return {"snapshot_ref": snapshot.fingerprint, "as_of": as_of or snapshot.as_of.isoformat(),
            "holdings": holdings, "cash_pct": cash, "loss_budget_pct": 10}


def _one(query, key):
    values = query.get(key)
    if not isinstance(values, (tuple, list)) or len(values) != 1 or not isinstance(values[0], str):
        raise StressInputError("请使用一个完整的行情或筛选档案引用。")
    return values[0]


def _from_screen(app, query):
    if set(query) - {"from_screen", "instrument"}:
        raise StressInputError("从筛选结果进入时，只需筛选档案引用和候选标的。")
    case = get_experiment(app, require_ref(_one(query, "from_screen")))
    if case["kind"] != "screen":
        raise StressInputError("此档案属于其他实验。请从横截面筛选结果选择候选标的。")
    rows = case["result"]["rows"]
    candidates = [row["instrument"] for row in rows]
    request = query.get("instrument", candidates[:3])
    if (not isinstance(request, (list, tuple)) or len(request) > MAX_HOLDINGS
            or any(not isinstance(asset, str) or asset not in candidates for asset in request)
            or len(set(request)) != len(request)):
        raise StressInputError("请只选择这次筛选中通过的标的，且每个标的只能选择一次。")
    selected = [asset for asset in candidates if asset in request]
    snapshot = read_snapshot(app, case["inputs"]["snapshot_ref"])
    if any(asset not in snapshot.instruments for asset in selected):
        raise StressInputError("筛选候选与冻结快照不匹配，请核对来源实验。")
    inputs = _defaults(snapshot, selected=selected, as_of=case["inputs"]["as_of"])
    if selected:
        note = (f'已从筛选档案按排名带入 {len(selected)} 项候选，按等权预填（四位小数分配尾差）。'
                '各项假设下跌 10%，可继续编辑后运行。')
    else:
        note = '筛选结果没有入选标的。当前现金权重为 100%，可从本快照手动填写持仓。'
    return snapshot, inputs, note


def _form_number(raw):
    if (not isinstance(raw, str) or len(raw) > 80 or not re.fullmatch(
            r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", raw)):
        raise StressInputError("每项百分数请填写一个有限数值。")
    value = float(raw)
    if not math.isfinite(value):
        raise StressInputError("百分数必须是有限数值。")
    return value


def _native_inputs(values, snapshot):
    scalar = {"action", "snapshot_ref", "as_of", "cash_pct", "loss_budget_pct"}
    if not scalar <= values.keys():
        raise StressInputError("请填写截止时点、现金和预算后提交持仓表。")
    weight_keys = {key[7:] for key in values if isinstance(key, str) and key.startswith("weight.")}
    shock_keys = {key[6:] for key in values if isinstance(key, str) and key.startswith("shock.")}
    paired = {"weight." + key for key in weight_keys} | {"shock." + key for key in shock_keys}
    if (weight_keys != shock_keys or set(values) - scalar != paired
            or not weight_keys <= set(snapshot.instruments)):
        raise StressInputError("证券权重与涨跌需要逐项对应，并使用快照内的代码。")
    holdings = []
    for asset in sorted(weight_keys):
        weight = _form_number(values["weight." + asset])
        shock = _form_number(values["shock." + asset])
        if weight or shock < -100:
            holdings.append({"instrument": asset, "weight_pct": weight, "shock_pct": shock})
    return {"snapshot_ref": values["snapshot_ref"], "as_of": values["as_of"], "holdings": holdings,
            "cash_pct": _form_number(values["cash_pct"]),
            "loss_budget_pct": _form_number(values["loss_budget_pct"])}


def _document(app, status=200, *, sources=None, **view):
    lookup_note = ""
    if sources is None:
        sources, lookup_note = snapshot_choices(app, view.get("snapshot"))
    body = page(app.csrf_token, sources=sources, lookup_note=lookup_note, **view)
    return status, HTML, app.render_shell(BASE, TITLE, body, styles=("/assets/research-labs.css",))


def route(app, method, clean, query, body):
    if clean not in {BASE, API, API + "/sample"}:
        return None
    native = clean == BASE
    snapshot = inputs = source_ref = None

    def failure(status, message):
        if native:
            return _document(app, status, sources=(), snapshot=snapshot, inputs=inputs, source_ref=source_ref, error=message)
        return status, JSON, {"error": message}

    try:
        if native and method == "GET":
            if not query:
                return _document(app)
            if "from_screen" in query:
                snapshot, inputs, note = _from_screen(app, query)
                return _document(app, snapshot=snapshot, inputs=inputs, note=note, source_ref=_one(query, "from_screen"))
            if set(query) != {"snapshot_ref"}:
                raise StressInputError("请选择一个已保存的快照或从筛选结果进入。")
            snapshot = read_snapshot(app, _one(query, "snapshot_ref"))
            inputs = _defaults(snapshot)
            return _document(app, snapshot=snapshot, inputs=inputs,
                             note="行情已载入，现金初始权重为 100%。填写证券权重时请相应调整现金。")
        if method != "POST":
            return failure(405, "请打开压力实验页面，或通过提交操作准备行情和运行实验。")
        if app._data_write_guard(body) is not None:
            return failure(403, "本地页面授权已失效，请刷新后重试。")
        if query:
            raise StressInputError("提交实验时请在表单或请求体中提供完整输入。")
        values = {key: value for key, value in body.items() if key != "_csrf"}
        if clean == API + "/sample" or (native and values.get("action") == "sample"):
            if values != ({"action": "sample"} if native else {}):
                raise StressInputError("准备样例时只需提交样例操作。")
            summary = prepare_sample(app)
            snapshot = app.research_service.snapshots.load(summary["snapshot_ref"])
            inputs = _defaults(snapshot, sample=True)
            if native:
                return _document(app, snapshot=snapshot, inputs=inputs,
                                 note="已准备公开合成样例，预填股票 50%、ETF 30% 与现金 20%。")
            return 200, JSON, {**summary, "inputs": inputs}
        if native and values.get("action") != "run":
            raise StressInputError("请选择准备样例或运行压力实验。")
        snapshot = read_snapshot(app, values.get("snapshot_ref"))
        source_ref = values.pop("source_ref", None)
        inputs = _native_inputs(values, snapshot) if native else values
        canonical, result = evaluate(snapshot, inputs)
        case = record_experiment(app, "stress", canonical, result, source_ref=source_ref)
        if native:
            return _document(app, snapshot=snapshot, inputs=canonical, case=case)
        return 201, JSON, case
    except (FileNotFoundError, KeyError):
        return failure(404, "当前工作区没有所选的快照或实验档案，请重新选择。")
    except (StressInputError, SnapshotIntegrityError, ExperimentSourceError) as exc:
        return failure(422, str(exc))
    except (ValueError, TypeError, OverflowError, RecursionError):
        return failure(422, "请核对输入格式、完整指纹、时区与冻结行情。")
    except (OSError, sqlite3.Error):
        return failure(503, "暂时无法读取或保存本地实验，请检查工作区存储。")
