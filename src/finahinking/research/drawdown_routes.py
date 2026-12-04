"""Read-only research views and independent verification against the scoped parent archive."""

import sqlite3

from .casebook_format import CasebookError
from .drawdown_page import offline, page
from .drawdown_study import build, verify
from .practice_inputs import PracticeInputError

BASE = "/research/drawdown-recovery"
API = "/api" + BASE
JSON, HTML = "application/json", "text/html; charset=utf-8"


def route(app, method, path, query, body):
    native = not path.startswith("/api/")

    def error(status, message):
        return (status, HTML, page(app, None, error=message)) if native else (status, JSON, {"error": message})

    try:
        if path not in (BASE, API, API + "/report", BASE + "/verify", API + "/verify"):
            return error(404, "找不到这个回撤研究入口。")
        if path.endswith("/verify"):
            if method != "POST":
                return error(405, "请从复核表单提交结果文件。")
            if not isinstance(body, dict) or app._data_write_guard(body) is not None:
                return error(403, "请刷新本地页面后重新提交。")
            if query or body.keys() != {"_csrf", "document"}:
                return error(422, "请提交一份回撤结果 JSON。")
            item, receipt = verify(app, body["document"])
            return (200, HTML, page(app, item, receipt=receipt)) if native else (200, JSON, receipt)
        if method != "GET":
            return error(405, "请从研究页打开回撤结果。")
        if any(not isinstance(v, (tuple, list)) or len(v) != 1 or not isinstance(v[0], str) for v in query.values()):
            return error(422, "每次只需选择一份研究档案。")
        params = {k: v[0] for k, v in query.items()}
        track = params.pop("track", "portfolio") if native else "portfolio"
        if track not in ("portfolio", "benchmark", "relative"):
            return error(422, "请选择组合、基准或相对财富。")
        summary = path == API + "/report" and params.get("view") == "summary"
        if summary:
            params.pop("view")
        item = build(app, params)
        if native:
            return 200, HTML, page(app, item, track=track)
        return (200, HTML, offline(item, summary_only=summary)) if path.endswith("/report") else (200, JSON, item)
    except KeyError:
        return error(404, "当前工作区找不到这份来源档案。请先在收益证据或滚动重选页恢复原 JSON。")
    except (PracticeInputError, CasebookError, ValueError) as exc:
        return error(422, str(exc))
    except (TypeError, RecursionError, OverflowError):
        return error(422, "请检查结果文件中的字段、数值和嵌套层数。")
    except (OSError, sqlite3.Error):
        return error(503, "读取本地档案失败，请检查工作区后重试。")
