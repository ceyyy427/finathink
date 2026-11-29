"""Read-only setup and explicit submission for historical rank validation."""

import sqlite3

import pandas as pd

from .forward_lab import DEFAULTS, ForwardInputError, evaluate
from .forward_lab_page import BASE, TITLE, page
from .lab_inputs import prepare_sample
from .lab_notebook import get_experiment, record_experiment, require_ref
from .lab_snapshot_picker import SnapshotIntegrityError, read_snapshot, snapshot_choices
from .screening_lab import ScreeningInputError, _instant, normalize_inputs
from .screening_lab_routes import _parameters as screen_parameters

API = "/api" + BASE
JSON = "application/json"
HTML = "text/html; charset=utf-8"
RULE_LABELS = {"asset_class": "资产类型", "instruments": "自选标的",
               "lookback": "回看期数", "max_age_days": "行情有效天数", "weights": "因子权重"}


def _defaults(snapshot, source):
    rule = source["inputs"] if source else normalize_inputs(snapshot, {})
    evaluation = max(pd.Timestamp(rule["as_of"]), snapshot.as_of.tz_convert("UTC"))
    return {**rule, **DEFAULTS, "evaluation_as_of": evaluation.isoformat()}


def _source(app, value):
    item = get_experiment(app, require_ref(value))
    if item["kind"] != "screen":
        raise ForwardInputError("请选择一份横截面筛选档案作为排名验证的来源。")
    return item


def route(app, method, path, query, body):
    if path not in {BASE, API, API + "/sample"}:
        return None
    native = path == BASE
    choices, note, values, source = [], "", {}, None

    def document(status=200, **info):
        inner = page(app.csrf_token, choices, values, source=source, lookup_note=note, **info)
        return status, HTML, app.render_shell(BASE, TITLE, inner, styles=("/assets/research-labs.css",))

    def failure(status, message):
        return document(status, error=message) if native else (status, JSON, {"error": message})

    try:
        if native and method == "GET":
            selected = None
            if query:
                if (set(query) not in ({"from_screen"}, {"snapshot_ref"}) or
                        any(not isinstance(items, (list, tuple)) or len(items) != 1 for items in query.values())):
                    raise ForwardInputError("请从一份筛选档案或一个冻结快照进入排名验证。")
                if "from_screen" in query:
                    source = _source(app, query["from_screen"][0])
                    ref = source["inputs"]["snapshot_ref"]
                else:
                    ref = require_ref(query["snapshot_ref"][0])
                selected = read_snapshot(app, ref)
                values = _defaults(selected, source)
            choices, note = snapshot_choices(app, selected)
            return document()
        if method != "POST":
            return failure(405, "请打开排名验证页面，或提交准备样例、运行验证操作。")
        if app._data_write_guard(body) is not None:
            return failure(403, "本地页面授权已失效，请刷新后重试。")
        if query:
            raise ForwardInputError("提交排名验证时，请在请求体或表单内填写参数。")
        values = {key: value for key, value in body.items() if key != "_csrf"}
        action = values.pop("action", "run") if native else ("sample" if path.endswith("/sample") else "run")
        if action == "sample":
            if values:
                raise ForwardInputError("准备公开合成样例无需填写其他参数。")
            summary = prepare_sample(app)
            snapshot = read_snapshot(app, summary["snapshot_ref"])
            values = _defaults(snapshot, None)
            if native:
                choices, note = snapshot_choices(app, snapshot)
                return document(notice="已载入六个模拟标的的 90 个观测日。确认信号与持有期后可运行验证。")
            return 200, JSON, {**summary, "inputs": values}
        if action != "run":
            raise ForwardInputError("请选择准备样例或运行排名验证。")
        if "from_screen" in values and "source_ref" in values:
            raise ForwardInputError("每次验证只可指定一个来源筛选档案。")
        for key in ("from_screen", "source_ref"):
            if key in values:
                source = _source(app, values.pop(key))
        submitted = screen_parameters(values)
        if source:
            values = {**source["inputs"], **submitted}
            if values["snapshot_ref"] != source["inputs"]["snapshot_ref"]:
                raise ForwardInputError("来源筛选与本次验证需要使用同一份冻结行情。")
            if _instant(values["as_of"]) != pd.Timestamp(source["inputs"]["as_of"]):
                raise ForwardInputError("来源筛选的最后信号时点已固定。要更改此时点，请从冻结快照另开验证。")
        else:
            values = submitted
        if not values.get("snapshot_ref"):
            raise ForwardInputError("请先选择冻结行情，或准备一份合成样例。")
        snapshot = read_snapshot(app, require_ref(values["snapshot_ref"]))
        if native:
            choices, note = snapshot_choices(app, snapshot)
        values, result = evaluate(snapshot, values)
        ref = source["experiment_ref"] if source else None
        item = record_experiment(app, "forward", values, result, source_ref=ref)
        if native:
            changed = [label for key, label in RULE_LABELS.items()
                       if source and source["inputs"][key] != values[key]]
            notice = ("本次验证已修改来源筛选的" + "、".join(changed) + "。原参数可在来源档案中查看。"
                      if changed else "")
            return document(item=item, notice=notice)
        return 201, JSON, item
    except (FileNotFoundError, KeyError):
        return failure(404, "当前账户与会话找不到所选快照或来源档案，请重新选择。")
    except (ForwardInputError, ScreeningInputError, SnapshotIntegrityError) as exc:
        return failure(422, str(exc))
    except (ValueError, TypeError, OverflowError, RecursionError):
        return failure(422, "输入格式或档案内容校验失败，请核对完整指纹、研究时点和参数。")
    except (OSError, sqlite3.Error):
        return failure(503, "暂时无法读取行情或保存排名验证，请检查工作区存储后重试。")
