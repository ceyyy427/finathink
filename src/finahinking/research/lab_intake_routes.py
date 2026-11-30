"""Preview a user-supplied market panel and freeze only that exact preview."""

import json
from html import escape
from urllib.parse import urlencode

from finahinking.data.local_price_file import MAX_PANEL_BYTES, LocalPriceFileError, price_snapshot

from .lab_inputs import coverage, format_example
from .lab_snapshot_picker import read_snapshot

BASE = "/research/data-intake"
API = "/api" + BASE


def _page(app, *, document="", summary=None, saved=False, error=""):
    ref = summary["snapshot_ref"] if summary else ""
    notice = f'<p class="lab-error" role="alert">{escape(error)}</p>' if error else ""
    preview = ""
    if summary:
        cells = "".join(f'<tr><th scope="row">{escape(row["instrument"])}</th><td>{escape(row["asset_class"])}</td>'
                        f'<td>{row["rows"]}</td><td>{row["first_date"]}</td><td>{row["last_date"]}</td></tr>'
                        for row in summary["coverage"])
        params = urlencode({"snapshot_ref": ref})
        links = (f'<div class="lab-actions"><a href="/research/screener?{params}">用这份行情筛选标的</a>'
                 f'<a href="/research/capabilities?{params}">选择研究问题</a>'
                 f'<a href="/research/stress?{params}">检验持仓风险</a>'
                 f'<a href="/research/model-access?{params}">用模型解释行情</a></div>') if saved else ""
        notes = "".join(f'<li>{escape(w)}</li>' for w in summary["warnings"])
        warnings = f'<ul class="lab-note">{notes}</ul>' if notes else ""
        preview = f'''<section class="lab-results"><h2>{"快照已冻结" if saved else "核对预览"}</h2>
<p>{escape(summary["source"][1])} · {escape(summary["conventions"]["price_currency"])} · {summary["record_count"]} 条 · 数据可用截至 {escape(summary["as_of"])}</p>{warnings}
<div class="lab-scroll"><table class="lab-table"><caption>各标的数据覆盖</caption><thead><tr><th>标的</th><th>分类</th><th>行数</th><th>首日</th><th>末日</th></tr></thead><tbody>{cells}</tbody></table></div>
<details><summary>查看行情指纹</summary><code>{ref}</code></details>{links}</section>'''
    if saved:
        return app.render_shell(BASE, "冻结行情", '<article class="lab-page"><h1>冻结行情</h1>'
                                + preview + f'<p><a href="/research/csv-intake">再导入 CSV</a> · '
                                f'<a href="{BASE}">再导入 JSON</a></p></article>', styles=("/assets/research-labs.css",))
    freeze = ('<button type="submit" name="action" value="freeze">冻结这份预览</button>'
              if ref and not saved else "")
    return app.render_shell(BASE, "多标的行情导入", f'''<article class="lab-page"><header class="lab-intro"><h1>多标的行情导入</h1>
<p>导入股票与 ETF 的日频行情。先逐标的核对覆盖范围，再用同一份数据做筛选和压力实验。</p></header>
<p class="lab-actions"><a href="/research/csv-intake">从 CSV 文件映射列名并导入</a></p>{notice}{preview}<form class="lab-form" action="{BASE}" method="post"><input type="hidden" name="_csrf" value="{escape(app.csrf_token)}">
<input type="hidden" name="preview_ref" value="{ref}"><label hidden data-lab-file-label>选择本地 JSON 文件<input type="file" accept=".json,application/json" data-lab-file></label>
<label>行情 JSON<textarea required rows="9" name="document" data-lab-document spellcheck="false" aria-describedby="lab-format">{escape(document)}</textarea></label>
<p class="lab-note" role="status" data-lab-file-status></p><button type="button" hidden data-lab-file-undo>撤回文件选择</button>
<p id="lab-format">支持 1–20 个标的、最多 5000 条日频记录、1.5 MB。每条记录包含带时区的观测时间与首次可用时间。股票填写 EQUITY，基金填写 ETF。</p>
<div class="lab-actions"><button type="submit" name="action" value="preview">预览数据覆盖</button>{freeze}<a href="{API}/example" download="finathink-market-format.json">下载 JSON 格式示例</a></div></form>
<details class="lab-card"><summary>查看可复制的文件格式</summary><pre>{escape(json.dumps(format_example(), ensure_ascii=False, indent=2))}</pre></details>
<p class="lab-note">数据来自已保存的 API 接口时，也可以在<a href="/settings/data-connections">数据接口</a>中冻结快照。</p></article>''',
                            styles=("/assets/research-labs.css",), scripts=("/assets/research-labs.js",))


def route(app, method, path, query, body):
    api = path.startswith("/api/")
    if method == "GET" and path == BASE:
        if set(query) == {"ref"} and len(query["ref"]) == 1:
            try:
                summary = coverage(read_snapshot(app, query["ref"][0]))
                return 200, "text/html; charset=utf-8", _page(app, summary=summary, saved=True)
            except FileNotFoundError:
                return 404, "text/html; charset=utf-8", _page(app, error="此工作区找不到这份行情。可以重新导入或从备份恢复。")
            except (OSError, ValueError):
                return 422, "text/html; charset=utf-8", _page(app, error="行情指纹无法核对，请重新打开保存的快照。")
        return 200, "text/html; charset=utf-8", _page(app)
    if method == "GET" and path == API + "/example":
        return 200, "application/json", format_example()
    if path not in (BASE, API + "/preview", API + "/freeze"):
        return 404, "application/json", {"error": "未找到此数据操作。"}
    if method != "POST":
        return 405, "application/json", {"error": "请从行情导入表单预览或冻结。"}
    if (guard := app._data_write_guard(body)):
        return guard
    action = path.rsplit("/", 1)[1] if api else body.get("action")
    status = 422
    try:
        if set(body) - {"_csrf", "action", "document", "preview_ref"} or action not in ("preview", "freeze"):
            raise LocalPriceFileError("请选择预览或冻结，并提供行情文件。")
        value = body.get("document")
        if isinstance(value, str):
            if len(value.encode("utf-8")) > MAX_PANEL_BYTES:
                raise LocalPriceFileError("文件超过 1.5 MB，请缩短日期区间。")
            value = json.loads(value)
        snapshot = price_snapshot(value, multi=True)
        summary = coverage(snapshot)
        if action == "freeze":
            if body.get("preview_ref") != summary["snapshot_ref"]:
                status = 409
                raise LocalPriceFileError("数据与上一次预览不一致。请重新预览，核对后再冻结。")
            app.research_service.snapshots.save(snapshot)
            if not api:
                return 303, "text/plain", BASE + "?ref=" + snapshot.fingerprint
        response = {**summary, "frozen": action == "freeze"}
        if api:
            return 200, "application/json", response
        return 200, "text/html; charset=utf-8", _page(
            app, document=json.dumps(value, ensure_ascii=False, separators=(",", ":")),
            summary=summary, saved=action == "freeze")
    except (LocalPriceFileError, json.JSONDecodeError, UnicodeError, RecursionError, OSError, ValueError) as exc:
        if isinstance(exc, OSError):
            status = 503
        message = str(exc) if isinstance(exc, LocalPriceFileError) else (
            "快照暂时无法保存，请检查工作区后重试。" if status == 503 else "请检查 JSON 格式、数据内容和快照完整性。")
        if api:
            return status, "application/json", {"error": message}
        supplied = body.get("document")
        retained = supplied if isinstance(supplied, str) and len(supplied) <= MAX_PANEL_BYTES else ""
        return status, "text/html; charset=utf-8", _page(app, error=message, document=retained)
