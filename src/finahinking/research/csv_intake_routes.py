"""Local CSV intake with an explicit mapping, review and immutable freeze."""

from html import escape
from urllib.parse import urlencode

from finahinking.data.local_price_file import MAX_PANEL_BYTES, LocalPriceFileError

from .csv_intake import FIELDS, META, REQUIRED, columns_and_mapping, example, preview
from .lab_inputs import coverage

BASE = "/research/csv-intake"
API = "/api" + BASE
JSON = "application/json"
HTML = "text/html; charset=utf-8"


def _e(value):
    return escape(value, quote=True) if isinstance(value, str) else ""


def _options(values, current):
    return "".join(f'<option value="{_e(v)}"{" selected" if current == v else ""}>{_e(v)}</option>' for v in values)


def _mapping(columns, mapping):
    controls = []
    for field, names in FIELDS.items():
        label = names[0] + ("（必填）" if field in REQUIRED else "（选填）")
        controls.append(f'<label>{label}<select aria-label="{label}" name="map.{field}"><option value="">选择源列</option>'
                        f'{_options(columns, mapping.get(field))}</select></label>')
    return '<fieldset class="lab-grid"><legend>行情字段与源列</legend>' + "".join(controls) + "</fieldset>"


def _metadata(values):
    fields = (("source_declaration", "来源说明", "例如：已授权的日频行情文件"),
              ("retrieved_at", "文件取得时间（带时区）", "2026-04-09T18:00:00Z"))
    controls = [f'<label>{label}<input name="{key}" value="{_e(values.get(key))}" placeholder="{hint}" '
                f'maxlength="{200 if key == "source_declaration" else 48}"></label>' for key, label, hint in fields]
    for key, label, choices in (("price_currency", "价格币种", ("UNKNOWN", "CNY", "USD", "HKD", "EUR", "GBP", "JPY")),
                                ("volume_unit", "成交量单位", ("UNKNOWN", "shares", "units")),
                                ("adjustment", "价格口径", ("UNKNOWN", "RAW"))):
        controls.append(f'<label>{label}<select name="{key}" aria-label="{label}">{_options(choices, values.get(key))}</select></label>')
    return '<fieldset class="lab-grid"><legend>数据声明</legend>' + "".join(controls) + '</fieldset>'


def _result(summary):
    ref = summary["snapshot_ref"]
    table = "".join(f'<tr><th scope="row">{_e(row["instrument"])}</th><td>{_e(row["asset_class"])}</td>'
                    f'<td>{row["rows"]}</td><td>{row["first_date"]} — {row["last_date"]}</td></tr>'
                    for row in summary["coverage"])
    warnings = "".join(f'<li>{_e(note)}</li>' for note in summary["warnings"])
    next_links = ""
    if summary["frozen"]:
        query = urlencode({"snapshot_ref": ref})
        next_links = (f'<div class="lab-actions"><a href="/research/screener?{query}">用这份行情筛选标的</a>'
                      f'<a href="/research/capabilities?{query}">选择研究问题</a></div>')
    return (f'<section class="lab-results" aria-labelledby="csv-result"><h2 id="csv-result" tabindex="-1">'
            f'{"快照已冻结" if summary["frozen"] else "核对行情预览"}</h2>'
            f'<p>{summary["record_count"]} 条记录 · {len(summary["coverage"])} 个标的 · 可用截至 {_e(summary["as_of"])}</p>'
            f'<div class="lab-scroll"><table class="lab-table"><caption>逐标的覆盖</caption><thead><tr><th>代码</th>'
            f'<th>分类</th><th>行数</th><th>观测日期范围（UTC）</th></tr></thead><tbody>{table}</tbody></table></div>'
            + (f'<ul class="lab-note">{warnings}</ul>' if warnings else "")
            + f'<p class="lab-note">行情指纹 <code>{ref}</code></p>{next_links}</section>')


def page(app, text="", columns=(), mapping=None, metadata=None, summary=None, error=""):
    notice = f'<p class="lab-error" role="alert">{_e(error)}</p>' if error else ""
    fields = _mapping(columns, mapping or {}) + _metadata(metadata or {}) if columns else ""
    buttons = '<button name="action" value="columns">识别列名</button>'
    if columns:
        buttons += '<button name="action" value="preview">预览数据覆盖</button>'
    if summary and not summary["frozen"]:
        buttons += (f'<input type="hidden" name="preview_ref" value="{summary["preview_ref"]}">'
                    '<button name="action" value="freeze">冻结这份预览</button>')
    inner = f'''<article class="lab-page"><header class="lab-intro"><h1>导入 CSV 行情</h1>
<p>保留自己的列名。选择行情字段、声明单位，核对每个标的的日期后生成可复算的快照。</p></header>
{notice}{_result(summary) if summary else ""}<form class="lab-form" method="post" action="{BASE}">
<input type="hidden" name="_csrf" value="{_e(app.csrf_token)}">
<label hidden data-lab-file-label>选择本地 UTF-8 CSV 文件<input type="file" accept=".csv,text/csv" data-lab-file></label>
<label>CSV 行情<textarea name="csv" rows="6" required spellcheck="false" data-lab-document>{_e(text)}</textarea></label>
<p class="lab-note">最多 20 个标的、5000 行、1.5 MB。观测时间与首次可用时间均需带时区。未知停牌状态可留空。</p>
{fields}<div class="lab-actions">{buttons}</div></form><div class="lab-actions">
<a href="{BASE}?example=1">试用中文列名样例</a><a href="{API}/example" download="finathink-prices.csv">下载示例 CSV</a>
<a href="/research/data-intake">导入 JSON 行情</a></div></article>'''
    return app.render_shell(BASE, "导入 CSV 行情", inner, styles=("/assets/research-labs.css",),
                            scripts=("/assets/research-labs.js",))


def route(app, method, path, query, body):
    api = path.startswith("/api/")
    if method == "GET" and path == API + "/example":
        return 200, "text/csv; charset=utf-8", example()[0]
    if method == "GET" and path == BASE and query in ({}, {"example": ["1"]}):
        if query:
            text, meta = example()
            return 200, HTML, page(app, text, **columns_and_mapping(text), metadata=meta)
        return 200, HTML, page(app)
    if path not in {BASE, API + "/columns", API + "/preview", API + "/freeze"}:
        return 404, JSON, {"error": "未找到这项 CSV 行情操作。"}
    if method != "POST":
        return 405, JSON, {"error": "请从 CSV 导入页提交行情。"}
    if (guard := app._data_write_guard(body)):
        return guard
    action = path.rsplit("/", 1)[1] if api else body.get("action")
    text = body.get("csv", "")
    meta = body.get("metadata") if api else {k: body.get(k, "") for k in META}
    mapping = body.get("mapping") if api else {k: body["map." + k] for k in FIELDS if body.get("map." + k)}
    retained = text if isinstance(text, str) and len(text) <= MAX_PANEL_BYTES else ""
    detected = {}
    status = 422
    try:
        allowed = ({"mapping", "metadata"} if api else META | {"action", *("map." + k for k in FIELDS)})
        if set(body) - (allowed | {"_csrf", "csv", "preview_ref"}) or query or action not in ("columns", "preview", "freeze"):
            raise LocalPriceFileError("请使用页面中的列识别、预览或冻结操作。")
        detected = columns_and_mapping(text)
        if action == "columns":
            return (200, JSON, detected) if api else (200, HTML, page(app, text, **detected, metadata=meta))
        snapshot, proof = preview(text, mapping, meta)
        summary = {**coverage(snapshot), "preview_ref": proof, "frozen": action == "freeze"}
        if action == "freeze":
            if proof != body.get("preview_ref"):
                status = 409
                raise LocalPriceFileError("文件、映射或数据声明已变化。请重新预览，再冻结。")
            app.research_service.snapshots.save(snapshot)
        return (200, JSON, summary) if api else (200, HTML, page(app, text, detected["columns"], mapping, meta, summary))
    except (LocalPriceFileError, ValueError, UnicodeError, TypeError, RecursionError, OSError) as exc:
        if isinstance(exc, OSError):
            status = 503
        msg = str(exc) if isinstance(exc, LocalPriceFileError) else (
            "快照暂时无法保存，请检查工作区。" if status == 503 else "请核对 CSV 编码、字段映射及数据声明。")
        return (status, JSON, {"error": msg}) if api else (
            status, HTML, page(app, retained, detected.get("columns", ()), mapping if isinstance(mapping, dict) else {},
                               meta if isinstance(meta, dict) else {}, error=msg))
