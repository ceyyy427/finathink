"""Local web and API entry points for frozen candidate selection."""

import sqlite3

from .casebook_format import CasebookError
from .practice_inputs import PracticeInputError
from .selection_inputs import MAX_CANDIDATES, sample_csv
from .selection_page import API, BASE, SOURCES, offline, page
from .selection_study import METHOD, SCHEMA, archive, create, extend, verify

JSON, HTML = "application/json", "text/html; charset=utf-8"
ACTIONS = {"", "verify", "restore", "extend"}


def route(app, method, path, query, body):
    native = not path.startswith("/api/")
    base = BASE if native else API
    action = path.removeprefix(base).removeprefix("/")
    values, item = {}, None

    def fail(status, message):
        return ((status, HTML, page(app, values, item=item, error=message, action=action)) if native
                else (status, JSON, {"error": message}))

    try:
        if action not in ACTIONS and (native or action not in {"example", "report"}):
            return fail(404, "找不到这个候选比较入口。")
        if any(not isinstance(v, (tuple, list)) or len(v) != 1 or not isinstance(v[0], str) for v in query.values()):
            raise PracticeInputError("每个研究条件只需填写一次。")
        params = {k: v[0] for k, v in query.items()}
        if method == "GET":
            if action == "example" and not params:
                return 200, "text/csv; charset=utf-8", sample_csv()
            if action in ("", "report") and set(params) == {"ref"}:
                item = archive.read(app, params["ref"])
                if action == "report":
                    return 200, HTML, offline(item)
                return (200, HTML, page(app, {}, item=item)) if native else (200, JSON, item)
            if native and not action and set(params) == {"source"} and params["source"] in SOURCES:
                return 200, HTML, page(app, params)
            if not action and not params:
                recent = archive.recent(app)
                return ((200, HTML, page(app, {}, recent=recent)) if native else
                        (200, JSON, {"schema": SCHEMA, "method_version": METHOD, "max_candidates": MAX_CANDIDATES, "recent": recent}))
            return fail(422 if not action or action == "report" else 405, "请从候选比较页打开一份档案，或用表单提交材料。")
        if method != "POST" or action not in ACTIONS:
            return fail(405, "请使用页面提供的读取或提交方式。")
        if not isinstance(body, dict) or app._data_write_guard(body) is not None:
            return fail(403, "请刷新本地页面后再次提交。")
        if params:
            raise PracticeInputError("研究条件请放入请求正文。")
        values = {k: v for k, v in body.items() if k != "_csrf"}
        if action in {"verify", "restore"}:
            if set(values) != {"document"}:
                raise PracticeInputError("请提供一份完整的候选比较 JSON。")
            imported, receipt = verify(values["document"])
            if action == "verify" or not receipt["matches"]:
                status = 409 if action == "restore" else 200
                return ((status, HTML, page(app, values, receipt=receipt, action=action)) if native
                        else (status, JSON, receipt))
            item = archive.save(app, imported)
        elif action == "extend":
            if set(values) != {"study_ref", "csv"}:
                raise PracticeInputError("追加时请提供原研究编号和后续收益 CSV。")
            item = archive.read(app, values["study_ref"])
            item = archive.save(app, extend(item, values["csv"]))
        else:
            item = archive.save(app, create(values))
        return (303, "text/plain", BASE + "?ref=" + item["study_ref"] + "#selection-results") if native else (200, JSON, item)
    except KeyError:
        return fail(404, "当前工作区和会话中找不到这份研究。")
    except (PracticeInputError, CasebookError) as exc:
        return fail(422, str(exc))
    except (ValueError, TypeError, RecursionError, OverflowError):
        return fail(422, "请核对档案结构、参数类型和研究指纹。")
    except (sqlite3.Error, OSError):
        return fail(503, "本机研究存储暂时不可用，请检查工作区后重试。")
