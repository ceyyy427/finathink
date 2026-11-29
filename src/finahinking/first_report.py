"""First-report guide for a local installation; the existing research engine owns every run."""

import json
import re
import sqlite3
from html import escape

from . import __version__
from .data.local_price_file import LocalPriceFileError, import_price_document
from .research.snapshot_summary import snapshot_summary

GUIDE = "/start"
IMPORT = "/api/research/snapshots/import-local"
QUESTION = "最近两个观测期的价格动量，扣除费用后表现如何，历史回撤有多大？"
JSON = "application/json"
HTML = "text/html; charset=utf-8"


def _inputs(summary, instrument):
    return {"snapshot_ref": summary["snapshot_ref"], "instrument": instrument,
            "as_of": summary["as_of"][:10], "question": QUESTION, "model_config_ref": "offline"}


def _selection(app, query):
    patterns = {"trial": r"[a-f0-9]{32}", "job": r"[A-Za-z0-9_-]{1,128}",
                "snapshot": r"[a-f0-9]{64}", "instrument": r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}"}
    if any(key not in patterns or len(values) != 1 or not re.fullmatch(patterns[key], values[0])
           for key, values in query.items()):
        raise ValueError()
    keys = set(query) - {"trial"}
    if keys not in (set(), {"job"}, {"snapshot"}, {"snapshot", "instrument"}):
        raise ValueError()
    job_id = query.get("job", [None])[0]
    if "trial" in query:
        from .first_report_trial import TrialStore

        attempt = TrialStore(app).get(query["trial"][0])
        if job_id and attempt["job_id"] != job_id:
            raise ValueError()
        job_id = attempt["job_id"]
        if not job_id and (attempt["release"] != __version__ or attempt["receipt"]):
            return {"closed_trial": True}
    if job_id:
        job = app.research_service.get_job(job_id)
        if job["model_config_ref"] != "offline" or job["question"] != QUESTION:
            raise ValueError()
        snapshot = app.research_service.snapshots.load(job["snapshot_ref"])
        return {"snapshot": snapshot_summary(snapshot, include_source=True), "job": {key: job[key] for key in
                ("job_id", "run_id", "status", "instrument", "as_of", "report_status", "report_url")}}
    if not keys:
        return {}
    snapshot = app.research_service.snapshots.load(query["snapshot"][0])
    summary = snapshot_summary(snapshot, include_source=True)
    instrument = query.get("instrument", summary["instruments"])[0]
    if instrument not in summary["instruments"] or snapshot.mode not in {"SAMPLE", "SYNTHETIC", "CAPTURED"}:
        raise ValueError()
    return {"snapshot": summary, "instrument": instrument,
            "readiness": app.research_service.readiness(_inputs(summary, instrument))}


def _connection_form(choices):
    if not choices:
        return '<p id="start-no-connections">本地尚未保存数据接口。</p><a href="/settings/data-connections">配置第一个接口</a>'
    options = "".join(f'<option value="{escape(ref)}">{escape(name)}</option>' for ref, name in choices)
    return f'''<form id="start-connection-form">
<label for="start-connection">已保存的接口</label><select id="start-connection" name="connection_id" required>{options}</select>
<label for="start-symbol">标的代码</label>
<input id="start-symbol" name="instrument" required maxlength="64" placeholder="接口中使用的代码" autocomplete="off">
<div class="first-input-row"><label>起始日（UTC）<input name="start" type="date" required></label>
<label>截止日（UTC）<input name="end" type="date" required></label></div>
<details class="first-details"><summary>声明价格和成交量口径</summary>
<label>价格币种<select name="price_currency"><option>UNKNOWN</option>{''.join(f'<option>{currency}</option>' for currency in ('CNY','USD','HKD','EUR','GBP','JPY'))}</select></label>
<label>成交量单位<select name="volume_unit"><option>UNKNOWN</option><option value="shares">股（shares）</option><option value="units">份（units）</option></select></label>
<label>价格口径<select name="adjustment"><option>UNKNOWN</option><option value="RAW">原始价格（RAW）</option></select></label></details>
<p>点击后向所选接口请求一次行情，并把快照保存在本机。</p>
<button id="start-capture" type="submit">获取并检查行情</button></form><a href="/settings/data-connections">管理数据接口</a>'''


def _guide(app, initial, trial):
    trial_url = "/start/trial" + ("?trial=" + trial if trial else "")
    if initial.get("closed_trial"):
        return f'''<article class="first-guide"><h1>第一份研究报告</h1><p>这次试用已经记录或属于先前版本。打开原试用记录，可以保留结果并开始当前版本的新尝试。</p>
<a href="{trial_url}">查看这次试用记录</a> · <a href="/start">使用普通首跑向导</a></article>'''
    trial_text = "记录试用结果或阻断" if trial else "自愿记录首次试用"
    state = escape(json.dumps(initial, ensure_ascii=False), quote=True)
    job = initial.get("job", {})
    offline_fallback = ""
    if job.get("report_status") == "AVAILABLE" and job.get("report_url"):
        href = escape(job["report_url"])
        offline_fallback = f'<a download="finathink-{escape(job["run_id"])}.html" href="{href}">下载独立 HTML 报告</a>'
    return f'''<article class="first-guide" data-first-report data-initial="{state}" data-question="{escape(QUESTION)}" data-trial="{trial}">
<header class="first-guide-header"><h1>第一份研究报告</h1>
<p>用一段日频行情，检验价格动量，查看费用与历史回撤。研究在本机运行，完成后可带走一份离线 HTML。</p></header>
<div class="first-guide-columns"><section aria-labelledby="start-source-title"><h2 id="start-source-title">选择数据来源</h2>
<fieldset id="start-sources" disabled><legend class="sr-only">准备报告所用的行情</legend>
<div class="first-choice"><h3>先用内置样例</h3>
<p>60 条合成行情，同一组数据可以重复实验。无需账号、模型或网络。</p>
<button type="button" id="start-sample" class="first-primary">准备内置样例</button></div>
<div class="first-choice"><h3>使用自己的行情</h3>
<p>选择本机的标准 JSON 文件。来源说明、标的和数据指纹会随报告保存。</p>
<form id="start-file-form">
<label for="start-file">日频行情文件</label><input id="start-file" type="file" accept=".json,application/json" required aria-describedby="start-file-limit">
<p id="start-file-limit">UTF-8 JSON，最多 256 KiB、1000 条记录，单个标的。</p>
<button type="submit" id="start-import">导入并检查文件</button>
</form>
<details class="first-details" id="start-schema"><summary>查看 JSON 格式与字段</summary>
<p>文件顶层是一个对象。一个标的至少需要 4 个不同 UTC 日期的日频观测才能生成报告。</p>
<dl><dt>source_declaration</dt><dd>说明数据来自哪里，使用合成数据时请注明。报告会展示这段文字。</dd>
<dt>retrieved_at</dt><dd>取得这组行情的时间，所有时间均需带时区，例如 2026-01-20T16:00:00Z。</dd>
<dt>price_currency / volume_unit</dt><dd>价格币种可填 CNY、USD、HKD、EUR、GBP、JPY。成交量已换算为股时填 shares，按份填 units。未知可填 UNKNOWN。</dd>
<dt>adjustment</dt><dd>原始价格填 RAW，口径未知填 UNKNOWN。</dd>
<dt>records</dt><dd>记录数组，每项含 instrument、timestamp、available_at、open、high、low、close、volume。available_at 是当时能获得该条数据的时间。可选字段 amount、industry、suspended 需在各行保持一致。</dd></dl></details>
<details class="first-details" id="start-saved"><summary>从已保存的接口获取</summary>
{_connection_form(app._data_connections.choices())}</details></div></fieldset></section>
<section id="start-review" class="first-review" aria-labelledby="start-review-title">
<h2 id="start-review-title" tabindex="-1">核对并生成报告</h2><p class="first-question">{QUESTION}</p>
<input type="hidden" name="_csrf" value="{escape(app.csrf_token)}">
<p id="start-status" role="status" aria-live="polite">正在加载本地研究操作…</p>
<p id="start-error" class="first-error" role="alert" tabindex="-1" hidden></p>
<div id="start-facts" hidden><dl><dt>数据来源</dt><dd id="start-origin"></dd><dt>研究范围</dt><dd id="start-scope"></dd></dl>
<p id="start-declaration"></p><details class="first-details"><summary>查看快照指纹与口径</summary>
<p>快照指纹 <code id="start-fingerprint"></code></p><p id="start-conventions"></p></details></div>
<details id="start-checks" class="first-details" hidden><summary>查看输入检查与限制</summary><ul></ul></details>
<div class="first-actions"><button id="start-submit" type="button" class="first-primary" disabled>生成离线报告</button>
<button id="start-refresh" type="button" hidden>重新读取</button>
<a id="start-open" hidden>打开报告</a><a id="start-download" class="first-primary" hidden>下载独立 HTML</a></div><p><a href="/research/capabilities">下一步可以研究什么？浏览能力矩阵</a></p>
<p id="start-download-help" hidden>保存后直接用浏览器打开 .html 文件，即使关闭 Finathink 或断开网络，也能阅读结论、数据来源和证据。</p>
<a id="start-job" hidden>查看完整任务记录</a>
<noscript><p>准备数据或生成新报告需要启用浏览器 JavaScript。已下载的 HTML 可以直接阅读。</p>{offline_fallback}</noscript>
</section></div>
<footer class="first-links"><a href="/research/jobs">打开研究任务</a><a id="start-trial" href="{trial_url}">{trial_text}</a></footer></article>'''


def route(app, method, path, query, body):
    if path == IMPORT:
        if method != "POST":
            return 405, JSON, {"error": "请在首份报告页面选择文件并显式导入。"}
        denied = app._data_write_guard(body)
        if denied is not None:
            return denied
        try:
            if set(body) != {"_csrf", "document"}:
                raise LocalPriceFileError("请提交一个标准行情 JSON 文件。")
            snapshot = import_price_document(body["document"], app.research_service.snapshots)
            return 201, JSON, snapshot_summary(snapshot, include_source=True)
        except LocalPriceFileError as exc:
            return 422, JSON, {"error": str(exc)}
        except (OSError, ValueError, sqlite3.Error):
            return 503, JSON, {"error": "本地快照暂时无法保存。请检查磁盘空间、文件权限和原有快照完整性。"}
    if method != "GET":
        return 405, JSON, {"error": "请从页面选择数据来源。"}
    try:
        initial = _selection(app, query)
        trial = query.get("trial", [""])[0]
        return 200, HTML, app.render_shell(GUIDE, "第一份研究报告", _guide(app, initial, trial), styles=("/assets/first-report.css",))
    except (ValueError, KeyError, TypeError, FileNotFoundError, OSError, sqlite3.Error) as exc:
        status = 404 if isinstance(exc, (KeyError, FileNotFoundError)) else 503 if isinstance(exc, (OSError, sqlite3.Error)) else 422
        message = {404: "找不到上次选择的快照或任务，请回到向导重新选择。",
                   422: "链接中的研究记录或输入有误，请回到向导重新选择。",
                   503: "无法读取本地记录，请检查磁盘空间及文件权限后重试。"}[status]
        content = f'<article class="first-guide"><h1>第一份研究报告</h1><p role="alert">{message}</p><a href="/start">返回首份报告向导</a> · <a href="/research/jobs">查看研究任务</a> · <a href="/start/trial">打开试用记录</a></article>'
        return status, HTML, app.render_shell(GUIDE, "第一份研究报告", content, styles=("/assets/first-report.css",))
