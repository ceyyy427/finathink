"""Research, portable verification and self-contained reports over the local HTML and JSON interfaces."""

import sqlite3

from .casebook_format import CasebookError
from .lab_notebook import benchmark_choices, get_experiment, require_ref
from .lab_snapshot_picker import SnapshotIntegrityError
from .portfolio_daily import PortfolioInputError
from .practice_inputs import PracticeInputError
from .practice_store import momentum_choices, read_practice
from .return_archive import read, recent, save
from .return_evidence import SCHEMA, SECTIONS, VERSION, create, read_document, rerun, verify
from .return_panel import FREQUENCIES, MAX_ROWS, MODELS
from .return_sources import example_csv

BASE = "/research/return-evidence"
API = "/api" + BASE
JSON = "application/json"
HTML = "text/html; charset=utf-8"


def route(app, method, path, query, body):
    actions = ("", "/verify", "/restore", "/rerun")
    native = path in {BASE + s for s in actions}
    if not native and path not in {API + s for s in (*actions, "/report", "/example")}:
        return 404, JSON, {"error": "未找到这个收益证据入口。"}
    values = {}

    def document(status=200, **kwargs):
        from .return_evidence_page import page
        shown = dict(values)
        source = shown.get("source")
        if source in ("benchmark", "practice") and "source_title" not in shown and status < 500:
            choices = benchmark_choices(app) if source == "benchmark" else momentum_choices(app)
            shown["source_choices"] = choices
            if choices:
                shown.setdefault(source + "_ref", choices[0]["ref"])
        return status, HTML, page(app, shown, **kwargs)

    def failure(status, message):
        return document(status, error=message) if native else (status, JSON, {"error": message})

    try:
        if any(not isinstance(v, (list, tuple)) or len(v) != 1 or not isinstance(v[0], str) for v in query.values()):
            raise PracticeInputError("每个研究参数只需填写一次。")
        params = {k: v[0] for k, v in query.items()}
        if method == "GET" and path in (BASE, API, API + "/report", API + "/example"):
            if path == API + "/example" and not params:
                return 200, "text/csv; charset=utf-8", example_csv()
            if path in (BASE, API, API + "/report") and set(params) == {"ref"}:
                item = read(app, params["ref"])
                if path == API + "/report":
                    from .return_evidence_page import offline
                    return 200, HTML, offline(item)
                return document(item=item) if native else (200, JSON, item)
            if not params and path == API:
                return 200, JSON, {"schema": SCHEMA, "method_version": VERSION, "questions": list(SECTIONS),
                                   "models": MODELS, "frequencies": FREQUENCIES, "max_periods": MAX_ROWS,
                                   "recent": recent(app)}
            if not params and path == BASE:
                return document(recent=recent(app))
            if path == BASE and set(params) == {"source"} and params["source"] in ("sample", "table", "practice", "benchmark", "selection", "rolling"):
                values = {"source": params["source"]}
                return document()
            if path == BASE and set(params) == {"replay_ref"}:
                from .selection_replay_study import archive

                item = archive.read(app, params["replay_ref"])
                if not item["results"]["summary"]["paired"]:
                    raise PracticeInputError("请先在滚动重选中取得可比较的留出月份。")
                values = {"source": "rolling", **params, "source_title": item["provenance"]["title"]}
                return document()
            if path == BASE and set(params) == {"selection_ref"}:
                from .selection_study import archive

                item = archive.read(app, params["selection_ref"])
                if not item["results"]["holdout"]["periods"]:
                    raise PracticeInputError("这份候选研究尚无可比较的留出期收益。")
                values = {"source": "selection", **params, "source_title": item["results"]["training"]["selected"]}
                return document()
            if path == BASE and set(params) in ({"benchmark_ref"}, {"practice_ref"}):
                key = next(iter(params))
                ref = require_ref(params[key])
                if key == "benchmark_ref":
                    item = get_experiment(app, ref)
                    if item["kind"] != "benchmark":
                        raise PracticeInputError("请选择一份基准比较记录。")
                    values = {"source": "benchmark", key: ref, "source_title": item["inputs"]["benchmark"]}
                else:
                    item = read_practice(app, ref)
                    if item["lesson"] != "momentum":
                        raise PracticeInputError("请选择包含月度组合收益的动量实作记录。")
                    values = {"source": "practice", key: ref, "source_title": "赢家与输家组合月收益"}
                return document()
            raise PracticeInputError("请选择本地收益档案、来源记录或 CSV 示例。")
        if method != "POST" or path in (API + "/report", API + "/example"):
            return failure(405, "请用页面的研究或复核按钮提交材料。")
        if app._data_write_guard(body) is not None:
            return failure(403, "本地页面授权已失效，请刷新后重试。")
        if params:
            raise PracticeInputError("请把研究条件放入表单或 JSON 正文。")
        values = {k: v for k, v in body.items() if k != "_csrf"}
        if path.endswith(("/verify", "/restore")):
            if set(values) != {"document"}:
                raise PracticeInputError("复核需要一份导出的完整收益档案。")
            candidate = read_document(values["document"])
            receipt = verify(candidate)
            if path.endswith("/verify"):
                return document(verification=receipt) if native else (200, JSON, receipt)
            if not receipt["matches"]:
                return (document(409, verification=receipt, error="复算发现差异，档案尚未保存。") if native
                        else (409, JSON, receipt))
            item = save(app, candidate)
        elif path.endswith("/rerun"):
            ref = values.pop("study_ref", None)
            original = read(app, ref)
            changes = values["options"] if set(values) == {"options"} else values
            item = save(app, rerun(original, changes))
        else:
            item = save(app, create(app, values))
        if native:
            return 303, "text/plain", BASE + "?ref=" + item["study_ref"] + "#return-results"
        return 200, JSON, item
    except KeyError:
        return failure(404, "当前账户和会话中没有这份来源或收益档案，请从原研究重新打开。")
    except FileNotFoundError:
        return failure(404, "找不到来源实验使用的冻结行情，请核对工作区或恢复备份。")
    except (PracticeInputError, CasebookError, PortfolioInputError, SnapshotIntegrityError) as exc:
        return failure(422, str(exc))
    except (TypeError, ValueError, OverflowError, RecursionError):
        return failure(422, "研究的指纹、日期或参数格式有误，请核对提交的输入。")
    except (OSError, sqlite3.Error):
        return failure(503, "目前无法读写收益档案，请检查本地存储后重试。")
