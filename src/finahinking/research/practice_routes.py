"""Native and JSON entry points for paper research practice and verified, local receipts."""

import sqlite3

from .lab_snapshot_picker import SnapshotIntegrityError, read_snapshot, snapshot_choices
from .practice_catalog import LESSONS, PEOPLE
from .practice_engine import prepare
from .practice_inputs import PracticeInputError, csv_text, instant, sample
from .practice_page import API, BASE, page
from .practice_store import read_practice, recent_practice, write_practice

JSON = "application/json"
HTML = "text/html; charset=utf-8"


def _catalog():
    return {"lessons": [{"lesson": key, "title": unit.title, "question": unit.question,
                         "source_url": unit.source_url, "fields": unit.fields, "optional_fields": unit.optional}
                        for key, unit in LESSONS.items()],
            "people": [{"person": slug, "name": p[0], "topic": p[1]} for slug, p in PEOPLE.items()]}


def _query(query):
    if any(not isinstance(v, (list, tuple)) or len(v) != 1 or not isinstance(v[0], str) for v in query.values()):
        raise PracticeInputError("每个参数只填一次。")
    return {k: v[0] for k, v in query.items()}


def _from_item(item):
    values = {"lesson": item["lesson"], "source": item["source"], **item["options"]}
    if item["source"] == "custom":
        values["csv"] = csv_text(item["lesson"], item["inputs"])
    if item["source"] == "snapshot":
        values.update({k: item["provenance"][k] for k in ("snapshot_ref", "instrument")})
    return values


def route(app, method, path, query, body):
    if path not in {BASE, API, API + "/example"}:
        return None
    native = path == BASE
    values, choices, snapshot = {}, [], None

    def document(status=200, **kwargs):
        return status, HTML, page(app, values, choices=choices, snapshot=snapshot, **kwargs)

    def failure(status, message):
        # Malformed client types should never be interpolated as selector keys on the error page.
        if not isinstance(values.get("lesson"), str):
            values.pop("lesson", None)
        if not isinstance(values.get("person"), str):
            values.pop("person", None)
        return document(status, error=message) if native else (status, JSON, {"error": message})

    try:
        params = _query(query)
        if method == "GET":
            if path.endswith("/example"):
                key = params.get("lesson")
                if set(params) != {"lesson"} or key not in LESSONS:
                    raise PracticeInputError("下载示例时请选择一项练习。")
                return 200, "text/csv; charset=utf-8", csv_text(key, sample(key))
            if set(params) == {"ref"}:
                item = read_practice(app, params["ref"])
                values = _from_item(item)
                return document(item=item) if native else (200, JSON, item)
            if not params:
                return document(recent=recent_practice(app)) if native else (200, JSON, _catalog())
            key = params.get("lesson")
            if not native or key not in LESSONS:
                raise PracticeInputError("请选择一项已登记的练习或一份本地档案。")
            allowed = {"lesson"}
            if key == "investor":
                allowed.add("person")
                if "person" in params and params["person"] not in PEOPLE:
                    raise PracticeInputError("请选择已登记的人物研究主题。")
            if key == "event" and "published_at" in params:
                allowed.add("published_at")
                public = instant(params["published_at"], "事件公开时间")
                if "received_at" in params:
                    allowed.add("received_at")
                    if instant(params["received_at"], "材料取得时间") < public:
                        raise PracticeInputError("材料取得时间早于公开时间，请核对两者的时区。")
            if key == "sma":
                allowed.add("snapshot_ref")
                if params.get("snapshot_ref"):
                    allowed.add("instrument")
                    snapshot = read_snapshot(app, params["snapshot_ref"])
                    if "instrument" in params and params["instrument"] not in snapshot.instruments:
                        raise PracticeInputError("这只标的不在所选行情内，请从快照重新选择。")
                else:
                    choices, _ = snapshot_choices(app)
            if set(params) - allowed:
                raise PracticeInputError("带入的参数与本课口径不匹配，请从实作页重新选择。")
            values = {**params, "open_custom": key == "event" and "published_at" in params}
            return document()
        if method != "POST" or path.endswith("/example"):
            return failure(405, "请打开研究实作页面，或提交本课的材料和研究条件。")
        if app._data_write_guard(body) is not None:
            return failure(403, "本地页面授权已失效，请刷新后重试。")
        if params:
            raise PracticeInputError("请将练习参数放在表单或请求正文中。")
        values = {k: v for k, v in body.items() if k != "_csrf"}
        item = write_practice(app, prepare(app, values))
        if native:
            return 303, "text/plain", BASE + "?ref=" + item["practice_ref"] + "#practice-result"
        return 200, JSON, item
    except KeyError:
        return failure(404, "当前账户与会话中没有这份练习。请从最近练习重新打开。")
    except FileNotFoundError:
        return failure(404, "未找到该份冻结行情。请检查工作区或重新选择快照。")
    except (PracticeInputError, SnapshotIntegrityError) as exc:
        return failure(422, str(exc))
    except (ValueError, TypeError, RecursionError, OverflowError):
        return failure(422, "材料、时间或档案指纹的格式无效。请核对当前表单中的值。")
    except (OSError, sqlite3.Error):
        return failure(503, "暂时无法访问本地练习档案，请检查工作区存储后重试。")
