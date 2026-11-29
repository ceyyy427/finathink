"""Explicit local downloads, file verification, and scope-bound admission."""

import re
import sqlite3
from html import escape

from .casebook import export_package, restore_package, selected_refs, verify_package
from .casebook_format import CasebookError, ReviewChanged, parse_file
from .casebook_page import BASE, TITLE, page
from .lab_notebook import canonical, require_ref
from .lab_snapshot_picker import SnapshotIntegrityError

API = "/api" + BASE
JSON = "application/json"
HTML = "text/html; charset=utf-8"
DOWNLOAD = "application/vnd.finathink.case+json"
ACTIONS = {"export", "verify", "restore"}


def _selection(query):
    pages = query.get("page", ["1"])
    if (set(query) - {"ref", "page"} or not isinstance(pages, list) or len(pages) != 1
            or not isinstance(pages[0], str) or not re.fullmatch(r"[1-9][0-9]{0,6}", pages[0])
            or int(pages[0]) > 1_000_000):
        raise CasebookError("请使用正整数页码，并从当前工作区选择实验。")
    refs = selected_refs(query["ref"]) if "ref" in query else []
    return refs, int(pages[0])


def _failure(app, native, status, message):
    if not native:
        return status, JSON, {"error": message}
    body = (f'<article class="lab-page"><h1>{TITLE}</h1><p role="alert" class="lab-error">{escape(message)}</p>'
            f'<a href="{BASE}">返回研究包，重新选择或复核文件</a></article>')
    return status, HTML, app.render_shell(BASE, TITLE, body, styles=("/assets/research-labs.css",))


def route(app, method, path, query, body):
    native = path == BASE
    if not native and path not in {API + "/" + operation for operation in ACTIONS}:
        return _failure(app, False, 404, "未找到此研究包操作。")
    try:
        if native and method == "GET":
            refs, current = _selection(query)
            package = export_package(app, refs, include_snapshot=True) if refs else None
            return 200, HTML, page(app, refs=refs, current=current, package=package)
        if method != "POST":
            return _failure(app, native, 405, "请从研究包页面明确提交导出、复核或导入操作。")
        if app._data_write_guard(body) is not None:
            return _failure(app, native, 403, "页面验证未通过，请刷新本机工作区后重新提交。")
        if query:
            raise CasebookError("请在请求体中提交研究包操作，不要附加查询字段。")
        values = dict(body)
        values.pop("_csrf")
        action = values.pop("action", None) if native else path.rsplit("/", 1)[1]
        if action == "export":
            if native and "preview_sha256" not in values:
                raise CasebookError("请先预览导出范围，再确认下载。")
            preview = require_ref(values.pop("preview_sha256")) if native else None
            if set(values) - {"refs", "include_snapshot"}:
                raise CasebookError("导出仅接受所选实验指纹和完整行情确认。")
            refs, consent = values.get("refs"), values.get("include_snapshot")
            if native:
                refs = [refs] if isinstance(refs, str) else refs
                consent = consent == "true"
            package = export_package(app, refs, include_snapshot=consent)
            if preview is not None and preview != package["package_sha256"]:
                return _failure(app, native, 409, "内容与预览不一致，请重新预览导出范围。")
            return (200, DOWNLOAD, canonical(package)) if native else (200, JSON, package)
        if action not in ("verify", "restore"):
            raise CasebookError("请选择复核或显式导入研究包。")
        reviewed = values.pop("reviewed_sha256", None) if native else None
        if set(values) != {"package"}:
            raise CasebookError("请只提交完整研究包文件，由当前应用独立复核。")
        if native and action == "restore" and (not isinstance(reviewed, str) or not reviewed):
            raise CasebookError("请先复核文件，再确认导入这份研究包。")
        package = parse_file(values["package"]) if native else values["package"]
        receipt = (verify_package(package) if action == "verify" else
                   restore_package(app, package, reviewed_sha256=reviewed))
        status = 409 if action == "restore" and receipt["status"] != "MATCH" else 200
        return ((status, HTML, page(app, receipt=receipt, document=canonical(package))) if native else
                (status, JSON, receipt))
    except ReviewChanged as exc:
        return _failure(app, native, 409, str(exc))
    except (CasebookError, SnapshotIntegrityError) as exc:
        return _failure(app, native, 422, str(exc))
    except (FileNotFoundError, KeyError):
        return _failure(app, native, 404, "当前工作区找不到所选实验、上游档案或冻结行情。")
    except (TypeError, ValueError, ArithmeticError, RecursionError):
        return _failure(app, native, 422, "档案、来源关系或数据格式未通过校验。请检查原始实验与行情。")
    except (OSError, sqlite3.Error):
        return _failure(app, native, 503, "当前工作区的行情或实验档案暂时无法读写，请检查本机磁盘后重试。")
