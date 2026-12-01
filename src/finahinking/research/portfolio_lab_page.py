"""Server-rendered portfolio comparison and diversification workbenches."""

from html import escape
from urllib.parse import urlencode

from finahinking.data.units import snapshot_units

from .lab_notebook import KINDS
from .lab_snapshot_picker import snapshot_lookup_form

TITLES = {"benchmark": "自选基准比较", "diversification": "持仓分散化诊断"}
_INTRO = {
    "benchmark": "用自己的股票、ETF 和现金权重对照一只自选基准，查明多赚或少赚的部分来自哪些持仓。",
    "diversification": "查看哪些持仓同涨同跌、各自贡献多少波动，以及按当前权重组合后抵消了多少风险。",
}
_MODE = {"SAMPLE": "公开合成样例", "SYNTHETIC": "合成行情", "CAPTURED": "已采集行情",
         "LIVE": "实采行情", "PAPER": "纸面行情"}
_CLASS = {"EQUITY": "股票", "ETF": "ETF", "CASH": "现金"}
_RUN = {"benchmark": "运行基准比较", "diversification": "运行分散化诊断"}


def _e(value):
    return escape(str(value), quote=True)


def _num(value, unit=""):
    if value is None:
        return "—"
    if value and abs(value) < .0001:
        return f"{value:.3g}{unit}"
    return f"{value:,.4f}".rstrip("0").rstrip(".") + unit


def _token(csrf):
    return f'<input type="hidden" name="_csrf" value="{_e(csrf)}">'


def _facts(items):
    cells = "".join(f'<div class="lab-stat"><dt>{_e(label)}</dt><dd>{_e(value)}</dd></div>'
                    for label, value in items)
    return f'<dl class="lab-facts portfolio-facts">{cells}</dl>'


def _grid(caption, headers, body):
    head = "".join(f'<th scope="col">{_e(name)}</th>' for name in headers)
    return (f'<div class="lab-scroll" role="region" aria-label="{_e(caption)}" tabindex="0">'
            f'<table class="lab-table"><caption>{_e(caption)}</caption>'
            f'<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>')


def _table(caption, headers, rows):
    body = "".join(f'<tr><th scope="row">{_e(row[0])}</th>'
                   + "".join(f"<td>{_e(value)}</td>" for value in row[1:]) + "</tr>" for row in rows)
    return _grid(caption, headers, body)


def _source_picker(kind, choices, ref, note, csrf):
    base = "/research/" + kind
    parts = ['<section class="lab-card"><h2>选择冻结行情</h2>']
    if choices:
        options = ['<option value="">请选择快照</option>']
        for choice in choices:
            choice_ref = choice["snapshot_ref"]
            selected = " selected" if choice_ref == ref else ""
            label = f'{choice["dataset_id"]} · {_MODE[choice["mode"]]} · {choice_ref[:12]}'
            options.append(f'<option value="{_e(choice_ref)}"{selected}>{_e(label)}</option>')
        parts.append(f'<form action="{base}" method="get" class="lab-filter"><label>已保存的行情快照'
                     f'<select name="snapshot_ref" aria-label="已保存的行情快照" required>{"".join(options)}</select></label>'
                     '<button type="submit">载入行情</button></form>')
    else:
        parts.append('<p>当前没有可选快照。可导入自己的日频行情，或准备公开合成样例。</p>')
    parts.append(snapshot_lookup_form(base, note))
    parts.append(f'<div class="lab-actions"><a href="/research/data-intake">导入自己的行情</a>'
                 f'<form method="post" action="{base}">{_token(csrf)}'
                 '<input type="hidden" name="action" value="sample">'
                 '<button type="submit">准备合成样例</button></form></div></section>')
    return "".join(parts)


def _source_link(case):
    ref = case["experiment_ref"]
    return f'<a href="/research/notebook?ref={_e(ref)}">{_e(KINDS[case["kind"]])} · {_e(ref[:12])}</a>'


def _form(kind, snapshot, inputs, source, csrf):
    base = "/research/" + kind
    classes = snapshot.provenance.get("asset_classes")
    classes = classes if isinstance(classes, dict) else {}
    assets = [asset for asset in snapshot.instruments if classes.get(asset) in ("EQUITY", "ETF")]
    excluded = [asset for asset in snapshot.instruments if asset not in assets]
    try:
        currency = snapshot_units(snapshot.provenance.get("units")).get("price_currency", "UNKNOWN")
    except (ValueError, TypeError):
        currency = "UNKNOWN"
    basis = "原始收盘价" if snapshot.provenance.get("adjustment") == "RAW" else "价格口径未声明"
    positions = {row["instrument"]: row["weight_pct"] for row in inputs["holdings"]}
    parts = [f'<form class="lab-form" action="{base}#portfolio-result" method="post">{_token(csrf)}',
             '<input type="hidden" name="action" value="run">',
             f'<input type="hidden" name="snapshot_ref" value="{_e(inputs["snapshot_ref"])}">',
             '<h2>持仓与基准</h2>' if kind == "benchmark" else '<h2>诊断持仓</h2>',
             (f'<p>{_e(snapshot.dataset_id)} · {_MODE[snapshot.mode]}（{_e(snapshot.mode)}）'
             f' · 币种 {_e(currency)} · {basis} · 快照截止 {_e(snapshot.as_of.isoformat())}</p>')]
    if source:
        parts.append(f'<p>持仓来自 {_source_link(source)}。沿用该档案的行情与截止时点，可调整证券和现金权重。</p>'
                     f'<input type="hidden" name="source_ref" value="{_e(source["experiment_ref"])}">')
    readonly = " readonly" if source else ""
    parts.append('<label>研究截止时点（含时区）'
                 f'<input name="as_of" value="{_e(inputs["as_of"])}" required maxlength="48"{readonly}></label>')
    if kind == "benchmark":
        options = ['<option value="">请选择一只股票或 ETF</option>']
        for asset in assets:
            selected = " selected" if inputs.get("benchmark") == asset else ""
            options.append(f'<option value="{_e(asset)}"{selected}>{_e(asset)} · {_CLASS[classes[asset]]}</option>')
        parts.append(f'<label for="portfolio-benchmark">自选基准</label><select id="portfolio-benchmark" name="benchmark" required>{"".join(options)}</select>'
                     '<p class="lab-note">基准按 100% 持有该标的计算。组合可以单独持有它，也可完全不持有。</p>')
    rows = "".join(f'<tr><th scope="row">{_e(a)}</th><td>{_CLASS[classes[a]]}</td><td>'
                   f'<input name="weight.{_e(a)}" aria-label="{_e(a)} 持仓权重百分数" type="number"'
                   f' step="any" min="0" max="100" value="{_e(positions.get(a, 0))}" required></td></tr>' for a in assets)
    parts.append(_grid("证券持仓", ("标的", "类别", "期初权重（%）"), rows))
    if excluded:
        parts.append('<p class="lab-note">以下标的缺少股票或 ETF 类别，无法用作证券或基准。'
                     + _e("、".join(excluded)) + '</p>')
    parts.append('<label>现金权重（%）<input name="cash_pct" type="number" min="0" max="100" step="any" '
                 f'value="{_e(inputs["cash_pct"])}" required></label>'
                 '<p class="lab-note">证券与现金合计 100%。现金为同币种零收益，每个有效区间按填写的权重起算。</p>'
                 f'<div class="lab-actions"><button type="submit">{_RUN[kind]}</button></div></form>')
    return "".join(parts)


def _coverage(value):
    parts = [(f'<section class="lab-card"><h3>报价与区间覆盖</h3><p>共 {value["visible_dates"]} 个可见报价日，'
             f'{value["common_dates"]} 日具备全部所需价格。采用 {value["return_intervals"]} 个相邻区间，'
             f'跳过 {value["skipped_intervals"]} 个区间，其中 {value["unconfirmed_calendar_intervals"]} 个跨越全快照缺报的工作日。</p>')]
    if value["intervals"]:
        parts.append(f'<p>最早区间起于 {_e(value["first_return_start"])}，最晚区间止于 {_e(value["last_return_end"])}。'
                     f'共有 {len(value["segments"])} 个连续时段，单个区间最长 {value["max_interval_calendar_days"]} 个日历日。</p>'
                     f'<details><summary>逐段核对 {value["return_intervals"]} 个起止日</summary>'
                     '<ol class="portfolio-dates">' + "".join(f'<li>{_e(a)} → {_e(b)}</li>'
                     for a, b in value["intervals"]) + '</ol></details>')
    if value["by_instrument"]:
        parts.append(_table("各标的对共同日历的覆盖", ("标的", "可见日", "可用日", "停牌", "状态未知", "最近可用日"),
                            [(row["instrument"], row["visible_dates"], row["usable_dates"], row["suspended_dates"],
                              row["unknown_suspension_dates"], row["last_usable_date"] or "—")
                             for row in value["by_instrument"]]))
    parts.append('</section>')
    return "".join(parts)


def _contribution_table(title, rows):
    return _table(title, ("标的", "类别", "组合权重", "基准权重", "组合贡献", "基准贡献", "超额贡献"),
                  [(row["instrument"], _CLASS[row["asset_class"]], _num(row["weight_pct"], "%"),
                    _num(row["benchmark_weight_pct"], "%"), _num(row["portfolio_contribution_pct"]),
                    _num(row["benchmark_contribution_pct"]), _num(row["excess_contribution_pct"])) for row in rows])


def _benchmark_report(result):
    summary, coverage = result["summary"], result["coverage"]
    segments = coverage["segments"]
    parts = []
    if segments:
        segment = segments[-1]
        parts.append(f'<section class="lab-card"><h3>最近连续时段的累计表现</h3><p>{_e(segment["start"])} 至 '
                     f'{_e(segment["end"])} · {segment["return_intervals"]} 个区间 · 基准 {_e(result["benchmark"])}</p>')
        parts.append(_facts([("组合累计收益", _num(segment["portfolio_return_pct"], "%")),
                             ("基准累计收益", _num(segment["benchmark_return_pct"], "%")),
                             ("累计超额", _num(segment["excess_return_pct"], " 个百分点"))]))
        if len(segments) > 1:
            parts.append('<p>报价中断后两侧分别从净值 1 起算。各连续时段的累计收益独立列示。</p>')
            parts.append(_table("各连续时段的累计表现", ("起日", "止日", "区间数", "组合", "基准", "超额（百分点）"),
                                [(s["start"], s["end"], s["return_intervals"], _num(s["portfolio_return_pct"], "%"),
                                  _num(s["benchmark_return_pct"], "%"), _num(s["excess_return_pct"])) for s in segments]))
        parts.append('<details><summary>最近连续时段的累积贡献</summary>'
                     '<p>各期按组合或基准当期的期初净值折算，每列加总至该时段的累计表现。</p>'
                     + _contribution_table("累积贡献（百分点）", result["latest_segment_attribution"])
                     + '</details></section>')
    parts.append(f'<section class="lab-card"><h3>所有有效区间的相对表现</h3>'
                 f'<p>共有 {coverage["return_intervals"]} 个区间，每段在均值和样本标准差中各占一份。</p>')
    if summary["status"] == "NO_COMMON_INTERVALS":
        parts.append('<p role="status">没有共同有效区间。请核对持仓和基准两端的公开时间、停牌状态及报价覆盖。</p>')
    elif summary["status"] == "ONE_INTERVAL":
        parts.append('<p role="status">仅有一段收益。跟踪误差至少需要两个有效区间。</p>')
    parts.append(_facts([("每段平均组合收益", _num(summary["portfolio_mean_pct"], "%")),
                         ("每段平均基准收益", _num(summary["benchmark_mean_pct"], "%")),
                         ("每段平均超额", _num(summary["excess_mean_pct"], " 个百分点")),
                         ("每段跟踪误差", _num(summary["tracking_error_pct"], "%"))]))
    parts.append('<p>各项平均收益乘以权重，得到该标的对组合或基准的平均贡献。最后一列加总为每段平均超额。</p>'
                 + _contribution_table("平均每段收益贡献（百分点）", result["attribution"]) + '</section>')
    return "".join(parts)


def _diversification_report(result):
    summary = result["summary"]
    status = summary["status"]
    notes = {"CASH_ONLY": "全现金按零收益计量，组合和现金的波动均为零，没有证券收益样本。分散比率和相关系数无定义。",
             "ZERO_PORTFOLIO_VOLATILITY": "组合波动为零，分散比率及贡献占比无定义。组合完全对冲时，有自身波动的持仓无法作 Euler 分配。",
             "INSUFFICIENT_INTERVALS": "有效区间不足两段。样本波动、证券间相关和分散比率需要至少两个共同区间。"}
    n = result["coverage"]["return_intervals"]
    parts = [(f'<section class="lab-card"><h3>组合波动与分散效果</h3><p>{n} 个共同区间 · '
             f'样本分母 {_num(summary["sample_denominator"])} · 每段波动</p>')]
    if status in notes:
        parts.append(f'<p role="status">{notes[status]}</p>')
    parts.append(_facts([("组合波动", _num(summary["portfolio_volatility_pct"], "%")),
                         ("加权单项波动", _num(summary["weighted_standalone_volatility_pct"], "%")),
                         ("分散比率", _num(summary["diversification_ratio"], " 倍"))]))
    parts.append('<p>加权单项波动是各证券按组合权重分别计量的波动之和。该数值除以组合波动，即为分散比率。</p></section>')
    corr = result["correlation"]
    names = corr["instruments"]
    matrix = []
    for name, values in zip(names, corr["matrix"]):
        cells = []
        for value in values:
            direction = "positive" if value is not None and value > 0 else "negative" if value is not None and value < 0 else "flat"
            cells.append(f'<td class="portfolio-corr-{direction}">{_num(value)}</td>')
        matrix.append(f'<tr><th scope="row">{_e(name)}</th>{"".join(cells)}</tr>')
    parts.append('<section class="lab-card"><h3>持仓相关矩阵</h3><p>+1 表示完全同向，−1 表示完全反向。'
                 '现金或其他零方差项的相关系数无定义，显示为「—」。</p>'
                 + _grid("同一组区间上的收益相关", ("标的", *names), "".join(matrix)) + '</section>')
    parts.append('<section class="lab-card"><h3>各持仓的波动贡献</h3>'
                 '<p>波动贡献为期初权重 × 与组合的样本协方差 ÷ 组合波动。负贡献表示该持仓抵消了部分组合波动。'
                 '组合波动为正时，整列贡献加总至组合波动。</p>')
    parts.append(_table("Euler 波动归因", ("标的", "类别", "权重", "单项波动", "与组合协方差（百分点²）", "波动贡献（百分点）", "贡献占比"),
                        [(r["instrument"], _CLASS[r["asset_class"]], _num(r["weight_pct"], "%"),
                          _num(r["standalone_volatility_pct"], "%"), _num(r["covariance_with_portfolio_pct2"]),
                          _num(r["volatility_contribution_pct"]), _num(r["contribution_share_pct"], "%"))
                         for r in result["attribution"]]))
    parts.append('</section>')
    return "".join(parts)


def _worked_example(kind):
    if kind == "benchmark":
        return ('<details class="lab-card"><summary>手算两段收益与基准之差</summary>'
                '<p>股票 A 两段分别涨 10%、跌 10%，基准 B 分别为 0%、涨 10%。'
                '股票 A 占 50%、B 占 30%、现金占 20% 时，组合两段收益为 5%、−2%，基准为 0%、10%。'
                '每段平均超额为 (5−12)÷2 = −3.5 个百分点，跟踪误差为 17÷√2 ≈ 12.0208%。</p>'
                '<p>组合累计 1.05 × 0.98 − 1 = 2.9%，基准累计 10%，累计超额为 −7.1 个百分点。</p></details>')
    return ('<details class="lab-card"><summary>手算反向持仓的波动贡献</summary>'
            '<p>A 两段分别涨 10%、跌 10%，B 则跌 5%、涨 5%，相关为 −1。'
            '持有 A 60%、B 40% 时，组合收益为 4%、−4%。每段组合样本波动为 4√2 ≈ 5.6569%，'
            '加权单项波动为 8√2 ≈ 11.3137%，分散比率为 2。</p>'
            '<p>A 和 B 的波动贡献分别为 6√2 与 −2√2 个百分点，加总为 4√2 个百分点。</p></details>')


def page(kind, csrf, *, choices=(), picker_note="", snapshot=None, inputs=None,
         source=None, case=None, note="", error=""):
    title = TITLES[kind]
    body = [(f'<article class="lab-page portfolio-page" data-{kind}-lab><header class="lab-intro">'
            f'<h1>{title}</h1><p>{_INTRO[kind]}</p></header>')]
    if error:
        body.append(f'<p class="lab-error" role="alert">{_e(error)}</p>')
    if note:
        body.append(f'<p class="lab-note" role="status">{_e(note)}</p>')
    if case:
        result = case["result"]
        body.append(f'<section id="portfolio-result" class="lab-results" aria-labelledby="portfolio-receipt">'
                    f'<h2 id="portfolio-receipt">{title}结果</h2><p>{_MODE[result["data_mode"]]}（{_e(result["data_mode"])}）'
                    f' · {_e(result["price_currency"])} · 原始收盘价</p><p>研究截止 {_e(inputs["as_of"])}'
                    f'，行情可见截至 {_e(result["visibility_cutoff"])}。</p>')
        if source:
            body.append(f'<p>本次来源 {_source_link(source)}</p>')
        body.append(_benchmark_report(result) if kind == "benchmark" else _diversification_report(result))
        body.append(_coverage(result["coverage"]))
        methods = "".join(f'<li>{_e(note)}</li>' for note in result["assumptions"])
        body.append(f'<details class="lab-card"><summary>方法与冻结输入</summary><ul>{methods}</ul>'
                    f'<p>方法版本 {_e(result["method_version"])} · 行情指纹 <code>{_e(inputs["snapshot_ref"])}</code></p></details>')
        other = "diversification" if kind == "benchmark" else "benchmark"
        args = urlencode({"from_experiment": case["experiment_ref"]})
        evidence = (f'<a href="/research/return-evidence?benchmark_ref={_e(case["experiment_ref"])}">检验跑赢基准的证据</a>'
                    if kind == "benchmark" else "")
        body.append(f'<nav class="lab-actions" aria-label="继续研究">{evidence}<a href="/research/notebook?ref={_e(case["experiment_ref"])}">'
                    f'查看本次实验档案</a><a href="/research/{other}?{args}">用同一持仓做{TITLES[other]}</a>'
                    f'<a href="/research/{kind}?{args}">调整本次持仓后再比较</a></nav></section>')
    if snapshot is not None and inputs is not None:
        body.append(_form(kind, snapshot, inputs, case or source, csrf))
    if error:
        body.append(f'<p class="lab-actions"><a href="/research/{kind}">重新选择行情</a></p>')
    else:
        body.append(_source_picker(kind, choices, inputs.get("snapshot_ref") if inputs else None, picker_note, csrf))
    body.append(_worked_example(kind))
    body.append('</article>')
    return "".join(body)
