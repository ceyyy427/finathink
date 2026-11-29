"""Protected native forms and JSON requests for the same local screen."""

import sqlite3

from .lab_inputs import prepare_sample
from .lab_notebook import record_experiment, require_ref
from .lab_snapshot_picker import SnapshotIntegrityError, read_snapshot, snapshot_choices
from .screening_lab import (
    DEFAULT_LOOKBACK,
    DEFAULT_MAX_AGE,
    DEFAULT_WEIGHTS,
    FACTORS,
    ScreeningInputError,
    screen_experiment,
)
from .screening_lab_page import BASE, render_page

API = "/api" + BASE
HTML = "text/html; charset=utf-8"
JSON = "application/json"


def _short_window(snapshot):
    dates = {}
    for row in snapshot.available_observations():
        dates.setdefault(row.instrument, set()).add(row.timestamp.tz_convert("UTC").date())
    if dates:
        common = set.intersection(*dates.values())
        if 3 <= len(common) <= DEFAULT_LOOKBACK and all(days == common for days in dates.values()):
            return len(common) - 1
    return None


def _ref(value):
    try:
        return require_ref(value)
    except ValueError:
        raise ScreeningInputError("请选择一个已冻结的行情快照。") from None


def _parameters(values):
    values = dict(values)
    flat = {f"{key}_weight" for key in FACTORS}
    if flat & values.keys():
        if not flat <= values.keys() or "weights" in values:
            raise ScreeningInputError("请完整提交同一组动量、低波动和流动性权重。")
        values["weights"] = {key: values.pop(f"{key}_weight") for key in FACTORS}
    return values


def route(app, method, clean, query, body):
    if clean not in {BASE, API, API + "/sample"}:
        return None
    native = clean == BASE
    if method != "POST" and not (native and method == "GET"):
        return 405, JSON, {"error": "请使用筛选页面读取参数，或明确提交筛选操作。"}
    choices, lookup_note, values = [], "", {}
    try:
        if method == "GET":
            if (set(query) - {"snapshot_ref", "as_of"} or
                    any(not isinstance(items, list) or len(items) != 1 for items in query.values())):
                raise ScreeningInputError("请从冻结行情或筛选入口读取参数。")
            values = {key: items[0] for key, items in query.items()}
            selected = None
            notice = ""
            if "snapshot_ref" in values:
                selected = read_snapshot(app, _ref(values["snapshot_ref"]))
                short = _short_window(selected) if "as_of" not in values else None
                if short is not None:
                    values["lookback"] = short
                    notice = f'这份快照覆盖 {values["lookback"] + 1} 个相同观测日，已将回看期数预填为 {values["lookback"]}。'
            choices, lookup_note = snapshot_choices(app, selected)
            return 200, HTML, render_page(app, choices, values, notice=notice, lookup_note=lookup_note)
        denied = app._data_write_guard(body)
        if denied is not None:
            return denied
        if query:
            raise ScreeningInputError("提交筛选时请在表单或请求体中填写完整输入。")
        values = {key: value for key, value in body.items() if key != "_csrf"}
        action = values.pop("action", "run") if native else ("sample" if clean.endswith("/sample") else "run")
        if action == "sample":
            if values:
                raise ScreeningInputError("准备合成样例无需提交其他筛选参数。")
            sample = prepare_sample(app)
            params = {"snapshot_ref": sample["snapshot_ref"], "as_of": sample["as_of"], "lookback": DEFAULT_LOOKBACK,
                      "max_age_days": DEFAULT_MAX_AGE, "asset_class": "ALL", "instruments": [], "weights": dict(DEFAULT_WEIGHTS)}
            if native:
                notice = f'合成样例已准备，共 {len(sample["instruments"])} 个标的、{sample["record_count"]} 条行情。确认参数后可运行筛选。'
                choices, lookup_note = snapshot_choices(app, read_snapshot(app, sample["snapshot_ref"]))
                return 200, HTML, render_page(app, choices, params, notice=notice, lookup_note=lookup_note)
            return 200, JSON, {**sample, "inputs": params}
        if action != "run":
            raise ScreeningInputError("请使用页面上的准备样例或运行筛选操作。")
        snapshot = read_snapshot(app, _ref(values.get("snapshot_ref")))
        if native:
            choices, lookup_note = snapshot_choices(app, snapshot)
        params, result = screen_experiment(snapshot, _parameters(values))
        item = record_experiment(app, "screen", params, result)
        if native:
            return 200, HTML, render_page(app, choices, params, item=item, lookup_note=lookup_note)
        return 201, JSON, item
    except FileNotFoundError:
        status, error = 404, "找不到所选冻结行情，请从行情导入页选择快照。"
    except (ScreeningInputError, SnapshotIntegrityError) as exc:
        status, error = 422, str(exc)
    except (ValueError, TypeError, OverflowError, RecursionError):
        status, error = 422, "行情或实验内容未通过校验，请核对冻结快照和筛选参数。"
    except (OSError, sqlite3.Error):
        status, error = 503, "暂时无法读取行情或保存筛选实验，请检查本地存储后重试。"
    if native:
        return status, HTML, render_page(app, choices, values, error=error, lookup_note=lookup_note)
    return status, JSON, {"error": error}
