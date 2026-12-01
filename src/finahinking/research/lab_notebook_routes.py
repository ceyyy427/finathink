"""Local experiment history, per-asset comparisons, frozen replay and portable HTML."""

import json
import sqlite3
from html import escape
from urllib.parse import urlencode

from finahinking.workbench_ui import report_css

from .lab_notebook import KINDS, compare, get_experiment, recent_experiments, replay

BASE = "/research/notebook"
API = "/api" + BASE
HTML = "text/html; charset=utf-8"
JSON = "application/json"
LABELS = {"snapshot_ref": "行情指纹", "as_of": "研究截止时点", "lookback": "回看期数", "weights": "因子权重",
          "weight_pct": "持仓权重 (%)", "shock_pct": "持仓冲击 (%)", "holdings": "持仓", "rows": "入围标的",
          "instrument": "标的", "asset_class": "资产分类", "rank": "名次", "score": "综合得分", "inputs": "输入",
          "result": "结果", "cash_pct": "现金 (%)", "loss_budget_pct": "损失预算 (%)", "return_pct": "收益 (%)",
          "loss_pct": "损失 (%)", "var_pct": "历史 VaR (%)", "es_pct": "历史 ES (%)", "coverage": "覆盖范围",
          "scenario": "压力情景", "historical": "历史尾部", "concentration": "集中度", "attribution": "损益归因",
          "reverse_stress": "逆向压力", "momentum": "动量", "liquidity": "流动性", "volatility": "波动",
          "excluded": "排除标的", "method_version": "方法版本", "contributions": "贡献", "observations": "观测数",
          "required_scale": "所需冲击倍数", "status": "状态", "hhi": "赫芬达尔指数", "method": "方法"}


def _val(value):
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (dict, list)):
        return escape(json.dumps(value, ensure_ascii=False, sort_keys=True))
    return escape(str(value))


def _table(headers, rows):
    heads = "".join(f'<th scope="col">{h}</th>' for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return f'<div class="lab-scroll"><table class="lab-table"><thead><tr>{heads}</tr></thead><tbody>{body}</tbody></table></div>'


def _summary(item):
    result = item["result"]
    if item["kind"] == "screen":
        rows = result.get("rows", [])
        return (f'<p>本次入围 {len(rows)} 项，排除 {len(result.get("excluded", []))} 项。</p>'
                + _table(("名次", "标的", "分类", "综合得分"),
                         [[_val(r.get(k)) for k in ("rank", "instrument", "asset_class", "score")] for r in rows]))
    if item["kind"] in {"forward", "benchmark", "diversification"}:
        fields = {"forward": (("comparable_periods", "可比窗口数"), ("mean_spread", "最高组减最低组平均收益（比例）"),
                              ("hit_rate", "正差窗口占比"), ("mean_rank_ic", "平均秩相关")),
                  "benchmark": (("portfolio_mean_pct", "组合区间均值 (%)"), ("benchmark_mean_pct", "基准区间均值 (%)"),
                                ("excess_mean_pct", "平均超额（百分点）"), ("tracking_error_pct", "跟踪误差 (%)")),
                  "diversification": (("portfolio_volatility_pct", "组合波动 (%)"),
                                      ("weighted_standalone_volatility_pct", "加权单项波动 (%)"),
                                      ("diversification_ratio", "分散比"))}[item["kind"]]
        return _table(("研究指标", "计算结果"), [(label, _val(result["summary"].get(key))) for key, label in fields])
    metrics = [("情景损益 (%)", result["scenario"].get("return_pct")),
               ("历史 VaR (%)", result["historical"].get("var_pct")),
               ("历史 ES (%)", result["historical"].get("es_pct")),
               ("达到损失预算的冲击倍数", result["reverse_stress"].get("required_scale"))]
    return _table(("组合指标", "计算结果"), [(name, _val(value)) for name, value in metrics])


def _detail(item):
    inputs, ref = item["inputs"], item["experiment_ref"]
    raw = json.dumps({"inputs": inputs, "result": item["result"]}, indent=2, sort_keys=True, ensure_ascii=False)
    source = (f'<p>起始实验指纹 <code>{item["source_ref"]}</code></p>' if "source_ref" in item else "")
    return f'''<section class="lab-results"><h2>{KINDS[item['kind']]}</h2><p>研究截止 {_val(inputs['as_of'])}</p>
{_summary(item)}{source}<dl class="lab-facts"><div><dt>实验指纹</dt><dd><code>{ref}</code></dd></div><div><dt>行情指纹</dt><dd><code>{_val(inputs['snapshot_ref'])}</code></dd></div></dl>
<details class="lab-card"><summary>展开全部输入、数值、依据和方法版本</summary><pre>{escape(raw)}</pre></details></section>'''


def _offline(item, reading_view=False):
    # The original export URL participates in archived byte-for-byte verification.
    style = """body{font:16px/1.65 system-ui,sans-serif;color:#1a3329;background:#faf8f2;max-width:55rem;margin:auto;padding:clamp(1rem,5vw,4rem)}
h1,h2{font-family:Georgia,serif}h1{border-bottom:2px solid #294d3d;padding-bottom:.4em}table{border-collapse:collapse;width:100%}th,td{padding:.5em;text-align:left;border-bottom:1px solid #c4cec6}
pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:.86em}code,dd{overflow-wrap:anywhere}dd{margin:0}dt,summary{font-weight:650}details{margin-top:1em}"""
    if reading_view:
        style = report_css()
    return (f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">'
            f'<title>{KINDS[item["kind"]]} · 研究档案 · Finathink</title><style>{style}</style></head><body>'
            f'<main><h1>Finathink 研究档案</h1>{_detail(item)}</main></body></html>')


def _changes(data):
    if not data or not data["count"]:
        return "<p>没有字段变化。</p>"
    rows = []
    for r in data["items"]:
        name = " / ".join(escape(LABELS.get(k, k)) for k in r["field"])
        state = {"added": "新增", "removed": "移除", "changed": "变更"}[r["change"]]
        rows.append([name, state, _val(r["before"]), _val(r["after"]), _val(r.get("delta"))])
    return (f'<p>共 {data["count"]} 处变化，显示 {len(rows)} 处。</p>'
            + _table(("字段 / 标的", "变化", "原值", "新值", "差额"), rows))


def _comparison(data):
    if data["comparable"]:
        status = "同类实验、同快照、同时点。数值差额为后者减去前者。"
    else:
        status = "研究类型、行情或时点不同。请核对两份记录的范围，跨口径不计算数值差额。"
    return ('<section class="lab-results"><h2>对比结果</h2>'
            f'<p>{status}</p><h3>输入变化</h3>{_changes(data["inputs"])}<h3>结果变化</h3>'
            + (_changes(data["results"]) if data["results"] is not None else "<p>两种实验使用不同的结果结构。</p>") + '</section>')


def _query(query, name, default=""):
    values = query.get(name, [default])
    if len(values) != 1:
        raise ValueError("每个参数仅可填写一次。")
    return values[0]


def _page(app, query, *, recalc=None, error=""):
    selected = _query(query, "ref")
    page = int(_query(query, "page", "1"))
    right = _query(query, "compare")
    records, more = recent_experiments(app, page)
    rows = [[f'<a href="{BASE}?ref={r["experiment_ref"]}">{KINDS[r["kind"]]} · {r["experiment_ref"][:12]}</a>',
             _val(r["created"][:19].replace("T", " "))] for r in records]
    history = (_table(("实验 / 指纹", "归档时间 · UTC"), rows) if rows else
               '<p>本页还没有实验。运行一次<a href="/research/screener">横截面筛选</a>或<a href="/research/stress">组合压力实验</a>即可在这里找到结果。</p>')
    nav = ((f'<a href="?page={page-1}">上一页</a>' if page > 1 else "")
           + (f'<a href="?page={page+1}">下一页</a>' if more else ""))
    detail = ""
    if right and not selected:
        raise ValueError("先选择要对比的第一份档案。")
    if selected:
        item = get_experiment(app, selected)
        detail = _detail(item)
        params = {key: item["inputs"][key] for key in ("snapshot_ref", "as_of")}
        params["task"] = "window-explanation"
        assets = item["result"].get("rows", []) if item["kind"] == "screen" else item["inputs"].get("holdings", [])
        if assets:
            params["instrument"] = assets[0]["instrument"]
        model_query = escape(urlencode(params), quote=True)
        actions = [("打包这项研究", "/research/casebook?ref=" + selected)]
        if "source_ref" in item:
            actions.append(("查看起始实验", BASE + "?ref=" + item["source_ref"]))
        if item["kind"] == "screen":
            actions.extend([("验证这套排名", "/research/rank-validation?from_screen=" + selected),
                            ("检验入围持仓", "/research/stress?from_screen=" + selected)])
        if item["kind"] == "benchmark":
            actions.append(("核对收益证据", "/research/return-evidence?benchmark_ref=" + selected))
        if item["kind"] in {"stress", "benchmark", "diversification"}:
            for kind in ("benchmark", "diversification"):
                if kind != item["kind"]:
                    actions.append((KINDS[kind], "/research/" + kind + "?from_experiment=" + selected))
        next_steps = "".join(f'<a href="{link}">{label}</a>' for label, link in actions)
        options = "".join(f'<option value="{r["experiment_ref"]}">{KINDS[r["kind"]]} · {r["experiment_ref"][:12]}</option>'
                          for r in records if r["experiment_ref"] != selected)
        detail += f'''<div class="lab-actions"><form action="{BASE}" method="post"><input type="hidden" name="_csrf" value="{escape(app.csrf_token)}"><input type="hidden" name="ref" value="{selected}"><button>用冻结输入复算</button></form>
<a download="finathink-{selected[:12]}.html" href="{BASE}/export?ref={selected}&amp;view=reading">下载离线 HTML</a>
<a href="/research/model-access?{model_query}">解释这份行情</a>{next_steps}</div>
<form action="{BASE}" method="get" class="lab-form lab-filter"><input type="hidden" name="ref" value="{selected}">
<label>第二份档案的完整指纹<input name="compare" list="lab-other" required value="{escape(right)}" pattern="[a-f0-9]{{64}}" maxlength="64"></label>
<datalist id="lab-other">{options}</datalist><button>逐项对比</button></form>'''
        if right:
            detail += _comparison(compare(item, get_experiment(app, right)))
    if recalc:
        detail += (f'<section class="lab-results" role="status"><h2>复算{"一致" if recalc["status"] == "MATCH" else "存在差异"}</h2>'
                   f'<p>归档结果 <code>{recalc["archived_sha256"]}</code></p><p>复算结果 <code>{recalc["recomputed_sha256"]}</code></p>'
                   f'{_changes(recalc["differences"])}</section>')
    error_html = f'<p class="lab-error" role="alert">{escape(error)}</p>' if error else ""
    inner = f'''<article class="lab-page"><header class="lab-intro"><h1>研究实验档案</h1><p>每次入档保存计算参数、行情指纹和逐项结果。选两份实验比较差异，或用原快照重新计算。</p></header>
{error_html}{detail}<section class="lab-results"><h2>已归档实验</h2>{history}<nav class="lab-actions" aria-label="实验分页">{nav}</nav></section></article>'''
    return app.render_shell(BASE, "研究实验档案", inner, styles=("/assets/research-labs.css",))


def route(app, method, path, query, body):
    api = path.startswith("/api/")
    try:
        if method == "GET" and path == BASE + "/export":
            view = _query(query, "view")
            if set(query) - {"ref", "view"} or view not in ("", "reading"):
                raise ValueError("导出版式无效。")
            return 200, HTML, _offline(get_experiment(app, _query(query, "ref")), reading_view=view == "reading")
        if method == "GET" and path in {BASE, API}:
            if set(query) - {"ref", "compare", "page"}:
                raise ValueError("查询字段无效。")
            if not api:
                return 200, HTML, _page(app, query)
            ref, other = _query(query, "ref"), _query(query, "compare")
            if ref:
                item = get_experiment(app, ref)
                return 200, JSON, compare(item, get_experiment(app, other)) if other else item
            if other:
                raise ValueError("需要两份实验指纹。")
            rows, more = recent_experiments(app, int(_query(query, "page", "1")))
            return 200, JSON, {"experiments": rows, "has_more": more}
        if method == "POST" and path in {BASE, API + "/replay"}:
            if (guard := app._data_write_guard(body)):
                return guard
            if set(body) != {"ref", "_csrf"}:
                raise ValueError("复算仅接收已归档的实验指纹。")
            result = replay(app, body["ref"])
            return (200, JSON, result) if api else (200, HTML, _page(app, {"ref": [body["ref"]]}, recalc=result))
        return 405, JSON, {"error": "此地址不支持该实验操作。"}
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError) as exc:
        missing = isinstance(exc, (KeyError, FileNotFoundError))
        status = 404 if missing else 503 if isinstance(exc, (sqlite3.Error, OSError)) else 422
        message = {404: "当前工作区找不到指定的实验或冻结行情。", 503: "档案暂时不可读，请检查本地工作区。",
                   422: "实验引用、页码、版本或内容校验未通过。"}[status]
        if api:
            return status, JSON, {"error": message}
        return status, HTML, app.render_shell(BASE, "研究实验档案", f'<article class="lab-page"><h1>研究实验档案</h1><p role="alert">{message}</p><a href="{BASE}">返回实验列表</a></article>', styles=("/assets/research-labs.css",))
