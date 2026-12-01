"""Native return-evidence forms and the same readable results for offline export."""

from html import escape
from importlib.resources import files
from urllib.parse import urlencode, urlsplit

from .return_panel import FREQUENCIES, MODELS

BASE = "/research/return-evidence"
API = "/api" + BASE
TITLE = "收益证据实验室"
_SOURCES = {"sample": "合成样例", "table": "自己的收益表", "practice": "已存实作", "benchmark": "基准实验"}
_STATUS = {"ok": "已计算", "insufficient": "样本支持不足", "unavailable": "缺少可用数据"}
_METHODS = {
    "capm": ("Sharpe（1964）", "https://doi.org/10.1111/j.1540-6261.1964.tb02865.x"),
    "ff3": ("Fama 与 French（1993）", "https://doi.org/10.1016/0304-405X(93)90023-5"),
    "carhart4": ("Carhart（1997）", "https://doi.org/10.1111/j.1540-6261.1997.tb03808.x"),
    "ff5": ("Fama 与 French（2015）", "https://doi.org/10.1016/j.jfineco.2014.10.010"),
}
_FRENCH = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html"
_STYLE = """
.return-page{line-height:1.6;overflow-wrap:anywhere}
.return-page h2{margin-bottom:.5rem}.return-page h3{margin:1rem 0 .35rem}
.return-page p{margin-bottom:.8rem}.return-page details{margin:.8rem 0}
.return-page summary{width:fit-content;max-width:100%}
.ret-sources{display:flex;flex-wrap:wrap;gap:.35rem;margin:.3rem 0 1rem}
.ret-sources a,.ret-sources strong{display:inline-flex;align-items:center;min-height:2.65rem;
  padding:.3rem .75rem;border:1px solid #9cab9b;border-radius:.2rem;background:#fafbf6}
.ret-sources strong{background:#214c3c;color:white;border-color:#214c3c}
.ret-grid,.ret-numbers{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,12rem),1fr));gap:.65rem 1.2rem}
.return-page .ret-grid>label{margin:0;align-content:start}
.return-page .ret-numbers{padding:.8rem 0;margin:.5rem 0;border-block:1px solid #c3cfc2}
.ret-numbers dd{font-size:clamp(1.05rem,1.8vw,1.45rem);font-weight:650;font-variant-numeric:tabular-nums}
.ret-jump{display:flex;flex-wrap:wrap;gap:.4rem 1.25rem}
.ret-jump a{padding-block:.4rem}.ret-period{font-variant-numeric:tabular-nums}
.ret-section{scroll-margin-top:1rem}.ret-section .lab-scroll{max-height:28rem}
.ret-section th,.ret-section td{min-width:4.5em}.ret-section thead th{background:#f4f5ed}
.ret-plot{margin:1rem 0}.ret-plot figcaption{font-weight:650}
.ret-band{display:grid;grid-template-columns:10.5rem minmax(4rem,1fr) 11rem;gap:.3rem 1rem;align-items:center;margin:.65rem 0}
.ret-track{position:relative;height:1.3rem;border-block:1px solid #d6ddd2}
.ret-zero{position:absolute;top:-.22rem;bottom:-.22rem;border-inline-start:1px dashed #5a6358}
.ret-range{position:absolute;top:.51rem;height:.24rem;background:#376d55;min-width:1px}
.ret-mid{position:absolute;top:.30rem;width:.66rem;height:.66rem;border-radius:50%;background:#294b38;transform:translateX(-50%)}
.ret-table-num{white-space:nowrap;font-variant-numeric:tabular-nums}
.ret-actions{padding-block:.3rem}.return-page button.ret-secondary{background:transparent;color:#244d3c}.return-page [hidden]{display:none!important}
@media(max-width:650px){.ret-band{grid-template-columns:1fr 1fr}.ret-track{grid-column:1/-1;grid-row:2}
.ret-band .ret-table-num{text-align:end}.ret-sources>a,.ret-sources>strong{font-size:.86rem;padding-inline:.55rem}
.ret-section th,.ret-section td{min-width:5em}.ret-numbers{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media print{.return-page .lab-scroll{max-height:none;overflow:visible}.return-page .ret-jump{display:none}
.return-page details::details-content{content-visibility:visible}.return-page .lab-card{break-inside:auto}}
"""


def _e(value):
    return escape("" if value is None else str(value), quote=True)


def _n(value, digits=3):
    if value is None:
        return "—"
    if isinstance(value, int):
        return str(value)
    if 0 < abs(value) < 10 ** -digits:
        return f"{value:.2g}"
    return f"{value:,.{digits}f}".rstrip("0").rstrip(".") or "0"


def _ratio(value):
    return "—" if value is None else f"{value:.1%}"


def _source_link(name, url):
    if not url or urlsplit(url).scheme != "https":
        return _e(name)
    return f'<a href="{_e(url)}" rel="noreferrer">{_e(name)}</a>'


def _facts(entries):
    return '<dl class="ret-numbers">' + "".join(
        f"<div><dt>{_e(label)}</dt><dd>{_e(text)}</dd></div>" for label, text in entries
    ) + "</dl>"


def _table(caption, columns, rows):
    heads = "".join(f'<th scope="col">{_e(c)}</th>' for c in columns)
    body = "".join("<tr>" + "".join(f"<td>{_e(cell)}</td>" for cell in row) + "</tr>" for row in rows)
    return (f'<div class="lab-scroll" tabindex="0" role="region" aria-label="{_e(caption)}">'
            f'<table><caption>{_e(caption)}</caption><thead><tr>{heads}</tr></thead>'
            f'<tbody>{body}</tbody></table></div>')


def _field(values, key, label, attrs=""):
    value = values.get(key, "")
    return f'<label>{_e(label)}<input name="{key}" value="{_e(value)}" {attrs}></label>'


def _select(values, key, label, choices, default):
    selected = str(values.get(key) or default)
    options = "".join(f'<option value="{_e(k)}"{" selected" if k == selected else ""}>{_e(v)}</option>'
                      for k, v in choices.items())
    return f'<label>{_e(label)}<select name="{key}">{options}</select></label>'


def _method_options(values):
    return (_select(values, "model", "因子模型", MODELS, "auto")
               + _field(values, "lags", "HAC 最大滞后（期）", 'type="number" min="0" max="120" placeholder="自动"')
               + _field(values, "block_length", "自举平均块长（期）", 'type="number" min="1" max="120" placeholder="自动"')
               + _field(values, "window", "风险历史窗口（期）", 'type="number" min="20" max="1000" placeholder="月度 60，逐观测 250"')
               + _select(values, "confidence", "风险阈值置信水平", {"0.9": "90%", "0.95": "95%", "0.99": "99%"}, "0.95"))


def _rerun(csrf, item):
    return (f'<details class="lab-card"><summary>用同一份收益调整方法</summary>'
            f'<form class="lab-form" method="post" action="{BASE}/rerun#return-results" '
            'data-research-submit aria-label="对冻结收益重新估计">'
            f'<input type="hidden" name="_csrf" value="{_e(csrf)}">'
            f'<input type="hidden" name="study_ref" value="{_e(item["study_ref"])}">'
            f'<div class="ret-grid">{_method_options(item["inputs"]["options"])}</div>'
            '<button type="submit">按新参数复算</button></form></details>')


def _study_form(csrf, values):
    current = values.get("source", "sample")
    if not isinstance(current, str) or current not in _SOURCES:
        current = "sample"
    switches = "".join(
        f'<strong aria-current="page">{_e(label)}</strong>' if key == current else
        f'<a href="{BASE}?source={key}#return-inputs">{_e(label)}</a>'
        for key, label in _SOURCES.items()
    )
    table = (
        '<p>每行填一个观测期。收益以百分数填写，1.5 表示 1.5%。加入 benchmark 可核对收益差，'
        f'加入 rf 和因子列可做归因。<a href="{API}/example" download="finathink-return-example.csv">下载收益表 CSV 示例</a></p>'
        '<label hidden data-lab-file-label>选择本地收益 CSV<input type="file" accept=".csv,text/csv" '
        'data-lab-file data-max-bytes="650000"></label>'
        f'<label>收益表 CSV 正文<textarea name="csv" rows="4" spellcheck="false" data-lab-document '
        f'placeholder="date,portfolio,benchmark">{_e(values.get("csv"))}</textarea></label>'
        '<p role="status" class="lab-note" data-lab-file-status></p>'
        '<button type="button" hidden data-lab-file-undo>撤回收益文件</button>'
    )
    panel = ""
    can_run = True
    if current == "table":
        panel = _field(values, "source_name", "收益表名称（可选）", 'maxlength="100"') + table
    elif current in {"practice", "benchmark"}:
        key = current + "_ref"
        is_practice = current == "practice"
        label = "动量实作" if is_practice else "基准实验"
        upstream = "/research/practice?lesson=momentum" if is_practice else "/research/benchmark"
        choices = {r["ref"]: r["label"] for r in values.get("source_choices", [])}
        ref = values.get(key)
        if values.get("source_title"):
            panel = (f'<input type="hidden" name="{key}" value="{_e(ref)}">'
                     f'<p>已带入{label}记录「{_e(values["source_title"])}」。</p>')
        elif choices:
            panel = _select(values, key, f"已保存的{label}", choices, next(iter(choices)))
        elif ref:
            panel = (f'<input type="hidden" name="{key}" value="{_e(ref)}">'
                     f'<p>已选择{label}记录 <code>{_e(str(ref)[:12])}</code>。</p>')
        else:
            can_run = False
            panel = f'<p>当前工作区还没有可用于检验的{label}记录。</p>'
        panel += f'<p><a href="{upstream}">打开{label}</a></p>'
    else:
        panel = '<p>使用 300 个月的合成组合、基准和因子演算，样例覆盖 2000 至 2024 年。</p>'
    if current == "table":
        frequency = (_select(values, "frequency", "观测频率", {"auto": "按资料识别", **FREQUENCIES}, "auto")
                     + _field(values, "currency", "收益计价币种（可选）", 'pattern="[A-Za-z]{3}" maxlength="3" placeholder="USD 或 CNY"'))
    else:
        unit = "每个观测区间" if current == "benchmark" else "每月"
        panel += f'<p class="lab-note">收益频率为{unit}。</p>' if can_run else ""
        frequency = '<input type="hidden" name="frequency" value="auto">'
    period_fields = (frequency + _field(values, "start", "开始日期或月份", 'placeholder="YYYY-MM 或 YYYY-MM-DD"')
                     + _field(values, "end", "结束日期或月份", 'placeholder="YYYY-MM 或 YYYY-MM-DD"')
                     + _field(values, "as_of", "资料可用截止（可选，含时区）", 'placeholder="2024-08-01T00:00:00Z"'))
    previous_file = values.get("factor_file", "")
    if not isinstance(previous_file, str) or len(previous_file) > 866668:
        previous_file = ""
    file_state = "已保留上次提交的因子文件，可替换或撤回。" if previous_file else ""
    factor = (f'<p>可用 Kenneth French 美国月度三因子或五因子原表按月补充归因资料。美国因子以美元计价，请与组合收益统一币种。'
              f'{_source_link("French Data Library", _FRENCH)}</p>'
              '<div data-ret-upload><label hidden data-ret-picker>选择一份因子 ZIP 或 CSV'
              '<input type="file" accept=".zip,.csv" data-encoding="base64" data-limit="650000"></label>'
              f'<input type="hidden" name="factor_file" value="{_e(previous_file)}" data-ret-target>'
              f'<label>因子 CSV 正文<textarea name="factor_csv" rows="3" spellcheck="false" data-ret-text>{_e(values.get("factor_csv"))}</textarea></label>'
              f'<p role="status" class="lab-note">{file_state}</p>'
              '<button type="button" hidden data-ret-undo>撤回因子文件</button></div>'
              + _field(values, "factor_available_at", "这份因子文件的实际取得时间（可选，含时区）", 'placeholder="2024-08-15T00:00:00Z"'))
    settings_open = any(values.get(k) not in (None, "", "auto", "0.95", .95)
                        for k in ("start", "end", "as_of", "currency", "model", "lags", "block_length", "window", "confidence"))
    factor_section = ""
    if current in {"table", "practice"}:
        opened = ' open' if previous_file or values.get("factor_csv") or values.get("factor_available_at") else ""
        factor_section = f'<details{opened}><summary>加入月度因子原表</summary>{factor}</details>'
    controls = (
        f'<details{" open" if settings_open else ""}><summary>调整研究期间和方法</summary>'
        f'<div class="ret-grid">{period_fields}{_method_options(values)}</div></details>{factor_section}'
        '<button type="submit">运行收益证据实验</button>'
    ) if can_run else ""
    return (
        f'<section id="return-inputs" class="ret-section"><h2 id="return-input-title">选择收益资料</h2>'
        f'<nav class="ret-sources" aria-label="资料来源">{switches}</nav>'
        f'<form class="lab-form" action="{BASE}#return-results" method="post" data-research-submit '
        'data-file-subject="收益" data-file-action="运行实验" aria-labelledby="return-input-title">'
        f'<input type="hidden" name="_csrf" value="{_e(csrf)}"><input type="hidden" name="source" value="{current}">'
        f'{panel}{controls}</form></section>'
    )



def _intervals(data):
    rows = [r for r in data["rows"] if r.get("ci_low_pp") is not None and r.get("ci_high_pp") is not None]
    if not rows:
        return ""
    mean = data["metrics"]["mean_active_pp"]
    lower = min(0, mean, *(r["ci_low_pp"] for r in rows))
    upper = max(0, mean, *(r["ci_high_pp"] for r in rows))
    span = upper - lower
    if not span > 0:
        return ""
    def position(value):
        return 3 + 94 * ((value - lower) / span)
    bands = []
    for r in rows:
        lo, hi = r["ci_low_pp"], r["ci_high_pp"]
        bands.append(f'<div class="ret-band"><span>{_e(r["label"])}</span>'
                     f'<span class="ret-track" aria-hidden="true"><i class="ret-zero" style="left:{position(0):.3f}%"></i>'
                     f'<i class="ret-range" style="left:{position(lo):.3f}%;width:{position(hi)-position(lo):.3f}%"></i>'
                     f'<i class="ret-mid" style="left:{position(mean):.3f}%"></i></span>'
                     f'<span class="ret-table-num">[{_n(lo)}, {_n(hi)}]</span></div>')
    return ('<figure class="ret-plot"><figcaption>每期平均收益差的 95% 区间（百分点）</figcaption>'
            + "".join(bands) + '<p class="lab-note">圆点为已观察均值，虚线为零。</p></figure>')


def _uncertainty(data):
    m = data["metrics"]
    info = _facts([("配对观测期", _n(m.get("paired_observations"))), ("覆盖率", _ratio(m.get("coverage_pct") / 100) if m.get("coverage_pct") is not None else "—"),
                   ("连续段", _n(m.get("segments"))), ("平均收益差 / 百分点", _n(m.get("mean_active_pp")))])
    methods = "".join(
        f'<h3>{_e(r["label"])}</h3><p>{_e(r["detail"])}'
        + (f' 标准误为 {_n(r["se_pp"])} 个百分点。' if r.get("se_pp") is not None else "") + '</p>'
        for r in data["rows"]
    )
    settings = data.get("settings", {})
    if settings:
        methods += (f'<p>可容纳 {_n(m["nonoverlap_blocks"])} 个无重叠参考块。本次执行 '
                    f'{m["bootstrap_replications"]} 次重抽，随机种子 {settings["bootstrap_seed"]}。'
                    '区间依赖连续段内近似平稳和弱依赖。缺口处截断滞后，重抽保留各段权重。</p>')
    links = " · ".join(_source_link(r["label"], r.get("source_url")) for r in data["rows"])
    return info + _intervals(data) + f'<details><summary>区间方法和样本条件</summary>{methods}<p>{links}</p></details>'


def _attribution(data):
    m, d, hold = data["metrics"], data.get("diagnostics", {}), data.get("holdout", {})
    chosen = data.get("model")
    info = _facts([("因子模型", MODELS.get(chosen, "尚无可用模型")), ("完整观测", _n(m.get("n_obs"))),
                   ("全样本截距 / 百分点", _n(m.get("alpha_pp"))), ("样本内 R²", _ratio(m.get("r_squared")))])
    terms = [(r["label"], f'{_n(r["estimate"])} {r["estimate_unit"]}', f'{_n(r["standard_error"])} {r["estimate_unit"]}',
              _n(r["mean_contribution_pp"])) for r in data["rows"]]
    if terms:
        info += _table("同期因子敞口与平均贡献", ("回归项", "估计系数", "HAC 标准误", "贡献 / 百分点"), terms)
    timing = ("训练时按已有取得时间筛选。" if hold.get("training_availability") == "release_timestamps"
              else "训练与留出仅按观测日期划分，缺少历史版次的取得时间。")
    train_end, test_start = hold.get("train_calendar_end"), hold.get("holdout_calendar_start")
    details = ('<p>因变量为组合收益减无风险收益。斜率乘同期因子均值得到平均贡献。'
               '完整样本估计用来解释历史。留出期使用训练系数和同期已经实现的因子。</p>')
    if train_end and test_start:
        details += (f'<p>训练截至 {_e(train_end)}，有效 {_n(hold.get("train_n"))} 期。留出从 {_e(test_start)} 开始，'
                    f'有效 {_n(hold.get("holdout_n"))} 期。{timing}</p>')
    if hold.get("status") == "ok":
        details += (f'<p>留出归因误差 RMSE 为 {_n(hold["rmse_pp"])} 个百分点，MAE 为 {_n(hold["mae_pp"])} '
                    f'个百分点。对照训练均值计算的留出 R² 为 {_ratio(hold.get("r_squared_vs_train_mean"))}。</p>')
    missing = [f"{_e(k)} 缺 {v} 期" for k, v in d.get("missing_by_field", {}).items() if v]
    if missing:
        details += "<p>" + "，".join(missing) + "。</p>"
    if chosen in _METHODS:
        details += "<p>" + _source_link(*_METHODS[chosen]) + "</p>"
    return info + f'<details><summary>训练与留出期、归因口径</summary>{details}</details>'


def _tail(data):
    m, d = data["metrics"], data.get("details", {})
    info = _facts([("已核对预测", _n(m.get("forecast_count"))), ("超限次数", _n(m.get("breach_count"))),
                   ("实际超限率", _ratio(m.get("breach_rate"))), ("名义超限率", _ratio(m.get("expected_breach_rate")))])
    scores = data["rows"]
    if scores:
        last = scores[-1]
        info += (f'<p>截至 {_e(last["training_end"])} 的 {_n(m["window"])} 期历史，对 {_e(last["date"])} '
                 f'给出的 VaR 为 {_n(last["var_loss_pct"])}%，ES 为 {_n(last["es_loss_pct"])}%。'
                 f'该期实际损失 {_n(last["realized_loss_pct"])}%。损失为收益的相反数。</p>')
        rows = ((r["date"], r["training_start"], r["training_end"], _n(r["realized_loss_pct"]),
                 _n(r["var_loss_pct"]), _n(r["es_loss_pct"]), "超限" if r["breach"] else
                 "等于阈值" if r["realized_loss_pct"] == r["var_loss_pct"] else "界内",
                 "核对披露时间" if r.get("timing_basis") == "release_timestamps" else "按日期回顾")
                for r in reversed(scores))
        info += f'<details><summary>查看 {len(scores)} 期预测与实际损失</summary>' + _table(
            "逐期预测（最近在前）", ("核对期", "窗口首期", "窗口末期", "实际损失 / %", "VaR / %", "ES / %", "核对", "时间依据"), rows
        ) + "</details>"
    tests = d.get("tests", {})
    details = ('<p>历史 VaR 取窗口内损失的经验分位数。ES 取最坏尾部的加权平均。'
               '每个预测仅使用本期以前、同一连续段内的数据，实际损失严格大于 VaR 计作超限。</p>')
    if "timestamp_checked_forecasts" in m:
        details += (f'<p>其中 {_n(m["timestamp_checked_forecasts"])} 期已核对历史披露时间，'
                    f'{_n(m["date_order_only_forecasts"])} 期按日期回顾。'
                    f'另有 {_n(m["withheld_unknown"])} 期因时点缺失、{_n(m["withheld_late"])} 期因披露延迟未作预测。</p>')
    if tests:
        rows = ((name, _n(tests[key].get("observations")), _n(m.get(lr)), _n(m.get(p)), tests[key]["reason"])
                for key, name, lr, p in (
                    ("kupiec", "Kupiec 总体覆盖", "kupiec_lr", "kupiec_p_value"),
                    ("independence", "一阶独立性", "independence_lr", "independence_p_value"),
                    ("conditional_coverage", "条件覆盖", "conditional_coverage_lr", "conditional_coverage_p_value"),
                ))
        details += _table("VaR 覆盖与相邻超限检验", ("检验", "观察数", "似然比", "渐近 p 值", "可用性"), rows)
        if m.get("coverage_exact_p_value") is not None:
            details += f'<p>按各期独立、名义超限率固定计算的双侧精确二项 p 值为 {_n(m["coverage_exact_p_value"])}。</p>'
    links = " · ".join(_source_link(r["title"], r["url"]) for r in d.get("sources", []))
    return info + f'<details><summary>VaR 超限检验与 ES 口径</summary>{details}<p>{links}</p></details>'


_SECTIONS = (("uncertainty", "收益差与不确定性", _uncertainty), ("attribution", "因子归因", _attribution),
             ("tail", "尾部风险回测", _tail))


_GUIDES = {
    "uncertainty": ("平均每期跑赢基准多少？", "用同一期的组合和基准收益计算均值，并查看两种考虑连续相关性的区间。", "confidence-interval", "置信区间"),
    "attribution": ("哪些因子能解释组合收益？", "用组合、无风险收益和同期因子估计因子暴露，再检查留出期误差。", "regression", "回归分析"),
    "tail": ("实际亏损多常超过风险阈值？", "用每期之前的历史损失设定 VaR 和 ES，再逐期核对已实现损失。", "value-at-risk", "风险价值"),
}


def _guides():
    entries = []
    for key, title, _ in _SECTIONS:
        question, text, slug, name = _GUIDES[key]
        entries.append(f'<details class="lab-card ret-section" id="{key}"><summary>{title} · {_e(question)}</summary>'
                       f'<p>{_e(text)} <a href="/knowledge/items/{slug}">{_e(name)}</a></p></details>')
    return "".join(entries)


def _results(item, *, live=False):
    inputs, p, results = item["inputs"], item["provenance"], item["results"]
    c = p.get("coverage", {})
    nav = " ".join(f'<a href="#{key}">{name}</a>' for key, name, _ in _SECTIONS)
    bounds = [c.get(k) or "—" for k in ("start", "end")]
    if inputs["frequency"] == "monthly":
        bounds = [value[:7] for value in bounds]
    scope = _facts([("研究期间", " 至 ".join(bounds)),
                    ("观测频率", FREQUENCIES.get(inputs["frequency"], inputs["frequency"])),
                    ("纳入期数", _n(c.get("used"))), ("连续段数", _n(c.get("segments")))])
    source = f'<p>{_e(p.get("description"))}</p>' if p.get("description") else ""
    currency = f'{p["price_currency"]} 计价' if p.get("price_currency") else "币种未声明"
    source += (f'<p class="lab-note">{_e(_SOURCES.get(p.get("source"), p.get("source")))} · {_e(currency)} · '
               f'{_n(c.get("known_dates"))} 期有可用时间。'
               + (f'资料可用截止为 {_e(c["as_of"])}。' if c.get("as_of") else "") + "</p>")
    factor_table = p.get("factor_table")
    if factor_table:
        fields = "、".join(_e(k) for k in factor_table["fields"])
        basis = ("组合与美国因子均按美元计价。" if p.get("price_currency") == "USD"
                 else "美国因子按美元计价。组合未声明币种，本次归因假设组合收益也以美元计价。")
        source += (f'<p>外部 French 月度因子原表含 {fields}，覆盖 {_e(factor_table["first_month"])} 至 '
                   f'{_e(factor_table["last_month"])}。收益表中 {_n(factor_table["matched"])} 期匹配，'
                   f'{_n(factor_table["unmatched"])} 期缺少匹配。'
                   f'因子文件取得时间为 {_e(factor_table.get("available_at") or "未记录")}。'
                   f'历史归因使用所给文件版本。{basis}</p>')
    if p.get("source") == "practice" and p.get("origin") == "library":
        source += '<p>这份动量实作使用所提供版次的 French 收益资料进行历史复算。</p>'
    header = (f'<section id="return-results" class="ret-section" aria-labelledby="ret-result-title">'
              f'<h2 id="ret-result-title">研究结果</h2><h3>{_e(p.get("title"))}</h3>{source}{scope}'
              f'<nav class="ret-jump" aria-label="结果章节">{nav}</nav></section>')
    sections = []
    for key, label, render in _SECTIONS:
        data = results[key]
        status = _STATUS.get(data["status"], data["status"])
        _, _, slug, concept = _GUIDES[key]
        link = f'<p class="lab-note"><a href="/knowledge/items/{slug}">{_e(concept)}的定义</a></p>' if live else ""
        sections.append(f'<section class="lab-card ret-section" id="{key}" aria-labelledby="ret-h-{key}">'
                        f'<h2 id="ret-h-{key}">{label}</h2><p><strong>{_e(status)}</strong> · '
                        f'{_e(data["summary"])}</p>{render(data)}{link}</section>')
    return header + "".join(sections)


def _verification(csrf, values, receipt):
    answer = ""
    if receipt is not None:
        same = receipt["matches"]
        label = "复核一致" if same else "复核发现差异"
        paths = "".join(f'<li><code>{_e(row["path"])}</code></li>' for row in receipt["differences"])
        answer = (f'<section id="return-verification" role="status"><h3>{label}</h3>'
                  f'<p>已核对 {_n(receipt["checked"])} 项，发现 {_n(receipt["difference_count"])} 项差异。</p>'
                  + (f'<ul>{paths}</ul>' if paths else "") + '</section>')
    return (f'<details class="lab-card"{" open" if receipt is not None or values.get("document") else ""}>'
            f'<summary>独立复核已导出的 JSON</summary>{answer}<form method="post" class="lab-form" '
            f'action="{BASE}/verify#return-verification" data-research-submit aria-label="复核收益证据">'
            f'<input type="hidden" name="_csrf" value="{_e(csrf)}"><div data-ret-upload>'
            '<label hidden data-ret-picker>选择证据 JSON 文件<input type="file" accept=".json,application/json" data-limit="4000000"></label>'
            f'<label>证据 JSON 正文<textarea name="document" rows="4" required spellcheck="false" data-ret-target data-ret-text>'
            f'{_e(values.get("document"))}</textarea></label><p role="status" class="lab-note"></p>'
            '<button type="button" hidden data-ret-undo>撤回证据文件</button></div>'
            '<div class="lab-actions"><button type="submit">重新计算并核对</button>'
            f'<button type="submit" class="ret-secondary" formaction="{BASE}/restore#return-results">复核并保存到此工作区</button>'
            '</div></form></details>')


def page(app, values, *, item=None, error="", recent=(), verification=None):
    header = (f'<header class="lab-intro"><h1>{TITLE}</h1>'
              '<p>用同一份收益记录，核对组合相对基准的差异、因子贡献和逐期风险预测。</p></header>')
    inner = header + (f'<p role="alert" class="lab-error">{_e(error)}</p>' if error else "")
    if item:
        ref = item["study_ref"]
        query = _e(urlencode({"ref": ref}))
        inner += (_results(item, live=True) + f'<nav class="lab-actions ret-actions" aria-label="保存研究结果">'
                  f'<a href="{API}?{query}" download="finathink-returns-{_e(ref[:8])}.json">下载完整证据 JSON</a>'
                  f'<a href="{API}/report?{query}" download="finathink-returns-{_e(ref[:8])}.html">下载离线报告 HTML</a>'
                  f'<a href="{BASE}?{query}#return-results">本次研究的固定链接</a></nav>')
        inner += _rerun(app.csrf_token, item)
    form = _study_form(app.csrf_token, values)
    if item:
        form = '<details class="lab-card"><summary>新建另一份研究</summary>' + form + '</details>'
    inner += form + ("" if item else _guides()) + _verification(app.csrf_token, values, verification)
    if recent:
        entries = "".join(f'<li><a href="{BASE}?{_e(urlencode({"ref": r["study_ref"]}))}#return-results">'
                          f'{_e(r["title"])} · {_e(r.get("start"))} 至 {_e(r.get("end"))}</a></li>' for r in recent)
        inner += f'<details class="lab-card"><summary>最近的收益研究</summary><ul>{entries}</ul></details>'
    return app.render_shell(BASE, TITLE, f'<style>{_STYLE}</style><article class="lab-page return-page">{inner}</article>',
                            eyebrow="量化研究", styles=("/assets/research-labs.css",),
                            scripts=("/assets/research-labs.js", "/assets/return-evidence.js"))


def offline(item):
    css = files("finahinking").joinpath("_package_data", "assets", "research-labs.css").read_text(encoding="utf-8")
    ref = _e(item["study_ref"])
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; form-action \'none\'">'
            f'<title>{TITLE} · 离线报告</title><style>body{{background:#f5f3eb;margin:0;font:16px/1.6 '
            f'system-ui,sans-serif}}{css}{_STYLE}</style></head><body><main class="lab-page return-page">'
            f'<header class="lab-intro"><h1>收益证据报告</h1><p>研究编号 <code>{ref}</code></p></header>'
            + _results(item) + '</main></body></html>')
