"""Local, scoped HTML and JSON entry points for an end-to-end paper pitch."""
import sqlite3

from .lab_notebook import require_ref
from .lab_snapshot_picker import read_snapshot, snapshot_choices
from .pitch_factors import PitchError, question_text
from .pitch_model import channels
from .pitch_observation import latest_observation, observe
from .pitch_page import BASE, TITLE, page
from .pitch_study import create, get_pitch, recent, source_jobs

API = "/api" + BASE
JSON = "application/json"
HTML = "text/html; charset=utf-8"


def route(app, method, path, query, body):
    if path not in {BASE, API, API + "/observe"}:
        return None
    native = path == BASE
    values, choices, history, models, methods = {}, [], [], {}, []
    current, report = None, None

    def html(status=200, error=""):
        inner = page(app, values, choices, models, methods, history, current, report, error)
        return status, HTML, app.render_shell(BASE, TITLE, inner, styles=("/assets/research-labs.css",))

    def fail(status, message):
        nonlocal values, report
        if native and method == "POST" and status != 403:
            try:
                if current and "pitch_ref" in values:
                    values = current.get("inputs", {}).copy()
                    report = latest_observation(app, current["pitch_ref"])
                load_choices()
            except (FileNotFoundError, KeyError, ValueError, TypeError, OverflowError, OSError, sqlite3.Error):
                pass
        return html(status, message) if native else (status, JSON, {"error": message})

    def load_choices():
        nonlocal choices, history, models, methods
        ref = values.get("snapshot_ref")
        selected = read_snapshot(app, require_ref(ref)) if ref and ref != "sample" else None
        choices, _ = snapshot_choices(app, selected)
        if native and method == "GET" and not ref:
            user_choices = [c for c in choices if c["mode"] not in {"SAMPLE", "SYNTHETIC"}]
            if len(user_choices) == 1:
                ref = user_choices[0]["snapshot_ref"]
                values["snapshot_ref"] = ref
        if selected is None:
            choices = [c for c in choices if c["dataset_id"] != "research-labs-sample-v1"]
        history, models = recent(app), channels(app)
        methods = source_jobs(app, ref) if ref and ref != "sample" else []

    try:
        if method == "GET":
            if path.endswith("/observe") or (query and any(not isinstance(v, (list, tuple)) or len(v) != 1 for v in query.values())):
                raise PitchError("请从单一行情、问题或一份已保存的 Pitch 打开。")
            if "ref" in query:
                if set(query) != {"ref"}:
                    raise PitchError("已保存的研究有完整输入，请单独按指纹打开。")
                current = get_pitch(app, query["ref"][0])
                report = latest_observation(app, current["pitch_ref"])
                if not native:
                    return 200, JSON, {**current, "observation": report}
                values = current.get("inputs", {"question": current["question"], "snapshot_ref": current["snapshot_ref"],
                                                "cost_bps": current["validation"]["cost_per_side_bps"]}).copy()
                if current.get("practice"):
                    values["practice_ref"] = current["practice"]["practice_ref"]
            else:
                if set(query) - {"snapshot_ref", "question", "practice_ref"}:
                    raise PitchError("请从一个问题或一份冻结行情开始。")
                values = {k: v[0] for k, v in query.items()}
                if "question" in values:
                    values["question"] = question_text(values["question"])
                if values.get("practice_ref"):
                    from .practice_store import read_practice
                    read_practice(app, require_ref(values["practice_ref"]))
            load_choices()
            if not native:
                return 200, JSON, {"inputs": values, "snapshots": choices, "providers": models,
                                   "recent": [{"pitch_ref": ref, "question": q} for ref, q in history]}
            return html()
        if method != "POST":
            return fail(405, "请打开研究页面或提交本地研究表单。")
        if app._data_write_guard(body) is not None:
            return fail(403, "本地页面授权已失效，请刷新后重试。")
        if query:
            raise PitchError("请在表单或请求体中提交研究参数。")
        values = {k: v for k, v in body.items() if k != "_csrf"}
        action = values.pop("action", "create") if native else ("observe" if path.endswith("/observe") else "create")
        if action == "observe":
            current = get_pitch(app, values.get("pitch_ref"))
            report = observe(app, values)
            if not native:
                return 200, JSON, report
        elif action == "create":
            current = create(app, values)
            # Membership is committed before later bars are read. Even a coverage
            # error in observation leaves the original, reopenable proposal intact.
            report = observe(app, {"pitch_ref": current["pitch_ref"]})
            if not native:
                return 201, JSON, {**current, "observation": report}
        else:
            raise PitchError("请运行研究或使用后续行情核对。")
        return 303, "text/plain", f"{BASE}?ref={current['pitch_ref']}#pitch-results"
    except PitchError as exc:
        return fail(exc.status, str(exc))
    except (FileNotFoundError, KeyError):
        return fail(404, "此工作区找不到行情或引用材料，请从已保存的研究重新选择。")
    except (ValueError, TypeError, OverflowError, RecursionError):
        return fail(422, "请核对日期、行情指纹和所选来源，再试一次。")
    except (OSError, sqlite3.Error):
        return fail(503, "工作区暂时无法读取或保存研究，请检查本地存储后重试。")
