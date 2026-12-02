"""Run, export and restore monthly re-selection over the ordinary local session."""

import sqlite3

from . import selection_study
from .casebook_format import CasebookError
from .practice_inputs import PracticeInputError
from .selection_replay_page import API, BASE, offline, page
from .selection_replay_study import METHOD, SCHEMA, archive, create, extend, verify

HTML, JSON = "text/html; charset=utf-8", "application/json"


def route(app, method, path, query, body):
    native = not path.startswith("/api/")
    base = BASE if native else API
    action = path.removeprefix(base)
    values, parent, context = {}, None, None

    def error(status, message):
        return ((status, HTML, page(app, values, item=context, parent=parent, error=message, action=action.strip("/"))) if native else
                (status, JSON, {"error": message}))

    try:
        if action not in ("", "/verify", "/restore", "/extend", "/parent") and (native or action != "/report"):
            return error(404, "找不到这个滚动研究入口。")
        if any(not isinstance(v, (tuple, list)) or len(v) != 1 or not isinstance(v[0], str) for v in query.values()):
            raise PracticeInputError("每个研究条件只需填写一次。")
        params = {k: v[0] for k, v in query.items()}
        if method == "GET":
            if not action and not params:
                recent = archive.recent(app)
                return ((200, HTML, page(app, {}, recent=recent)) if native else
                        (200, JSON, {"schema": SCHEMA, "method_version": METHOD, "recent": recent}))
            if not action and native and params.keys() == {"source"} and params["source"] in ("sample", "table"):
                return 200, HTML, page(app, params)
            if not action and native and params.keys() == {"selection_ref"}:
                parent = selection_study.archive.read(app, params["selection_ref"])
                if parent["inputs"]["frequency"] != "monthly" or not parent["results"]["training"]["selected"]:
                    parent = None
                    raise PracticeInputError("请选择已冻结入选方案的月度候选档案。")
                return 200, HTML, page(app, params, parent=parent)
            if params.keys() == {"ref"} and action in ("", "/parent"):
                item = archive.read(app, params["ref"])
                if action == "/parent":
                    if native:
                        from .selection_page import offline as original_report
                        return 200, HTML, original_report(item["parent"])
                    return 200, JSON, item["parent"]
                return (200, HTML, page(app, {}, item=item)) if native else (200, JSON, item)
            if action == "/report" and (params.keys() == {"ref"} or
                    (params.keys() == {"ref", "view"} and params["view"] == "summary")):
                return 200, HTML, offline(archive.read(app, params["ref"]), summary_only="view" in params)
            return error(405 if action in ("/verify", "/restore", "/extend") else 422, "请使用页面提供的研究档案或提交入口。")
        if method != "POST" or action not in ("", "/verify", "/restore", "/extend"):
            return error(405, "请使用页面提供的读取或提交方式。")
        if not isinstance(body, dict) or app._data_write_guard(body) is not None:
            return error(403, "请刷新本地页面后重新提交。")
        if params:
            raise PracticeInputError("请将研究条件放在表单或 JSON 正文中。")
        values = {k: v for k, v in body.items() if k != "_csrf"}
        if action == "/extend":
            if values.keys() != {"replay_ref", "csv"}:
                raise PracticeInputError("追加月份需要原滚动研究编号和同列名的新收益表。")
            context = archive.read(app, values["replay_ref"])
            item = extend(context, values["csv"])
        elif action:
            if values.keys() != {"document"}:
                raise PracticeInputError("请提交一份完整的滚动重选档案。")
            try:
                item, receipt = verify(values["document"])
            except (KeyError, IndexError, AttributeError):
                raise PracticeInputError("档案中的来源、候选或决策记录缺少必需字段。") from None
            if action == "/verify" or not receipt["matches"]:
                status = 409 if action == "/restore" else 200
                return ((status, HTML, page(app, values, receipt=receipt, action=action[1:])) if native else
                        (status, JSON, receipt))
        else:
            item = create(app, values)
        archive.save(app, item)
        if native:
            return 303, "text/plain", BASE + "?ref=" + item["study_ref"] + "#replay-results"
        return 200, JSON, item
    except KeyError:
        return error(404, "当前工作区和会话中没有这份档案。可以导入完整 JSON 后继续研究。")
    except (PracticeInputError, CasebookError) as exc:
        return error(422, str(exc))
    except (TypeError, ValueError, OverflowError, RecursionError):
        return error(422, "请检查候选资料、日期、规则和档案指纹。")
    except (OSError, sqlite3.Error):
        return error(503, "本机研究存储暂时不可用，请检查工作区后重试。")
