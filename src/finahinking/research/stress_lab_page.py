"""Native HTML inputs and receipts for the portfolio stress experiment."""

from html import escape
from urllib.parse import urlencode

from .lab_snapshot_picker import snapshot_lookup_form

BASE = "/research/stress"
TITLE = "组合压力实验"
_CLASS = {"EQUITY": "股票", "ETF": "ETF", "CASH": "现金"}
_MODE = {"SAMPLE": "合成样例（SAMPLE）", "SYNTHETIC": "合成行情（SYNTHETIC）",
         "CAPTURED": "已采集行情（CAPTURED）", "LIVE": "实采行情（LIVE）", "PAPER": "纸面行情（PAPER）"}


def _e(value):
    return escape(str(value), quote=True)


def _num(value):
    if value is None:
        return "样本不足"
    if value and abs(value) < .0001:
        return f"{value:.3g}"
    return f"{value:,.4f}".rstrip("0").rstrip(".")


def _pct(value):
    return "样本不足" if value is None else f"{_num(value)}%"


def _token(csrf):
    return f'<input type="hidden" name="_csrf" value="{_e(csrf)}">'


def _form(snapshot, inputs, csrf, source_ref):
    readonly = " readonly" if source_ref else ""
    source_note = (f'<p class="lab-note">沿用来源实验的时点。<a href="{BASE}?snapshot_ref={_e(inputs["snapshot_ref"])}">'
                   '从这份快照另选研究日期</a>。</p>' if source_ref else "")
    positions = {row["instrument"]: row for row in inputs["holdings"]}
    declared = snapshot.provenance.get("asset_classes", {})
    classes = declared if isinstance(declared, dict) else {}
    rows, excluded = [], []
    for asset in snapshot.instruments:
        kind = classes.get(asset)
        if kind not in ("EQUITY", "ETF"):
            excluded.append(asset)
            continue
        name = _e(asset)
        row = positions.get(asset, {})
        rows.append(f'<tr><th scope="row">{name}</th><td>{_CLASS[kind]}</td><td>'
                    f'<input aria-label="{name} 持仓权重百分数" type="number" step="any" min="0" max="100" '
                    f'name="weight.{name}" value="{_e(row.get("weight_pct", 0))}" required></td><td>'
                    f'<input aria-label="{name} 假设涨跌百分数" type="number" step="any" min="-100" '
                    f'name="shock.{name}" value="{_e(row.get("shock_pct", 0))}" required></td></tr>')
    omission = ('<p class="lab-note">快照未声明以下标的的股票或 ETF 类别，暂未列入持仓表。'
                + _e("、".join(excluded)) + '</p>') if excluded else ""
    return (f'<form class="lab-form" method="post" action="{BASE}" aria-labelledby="stress-holdings">'
            + (f'<input type="hidden" name="source_ref" value="{_e(source_ref)}">' if source_ref else "")
            + _token(csrf) + '<input type="hidden" name="action" value="run">'
            f'<input type="hidden" name="snapshot_ref" value="{_e(inputs["snapshot_ref"])}">'
            '<h2 id="stress-holdings">持仓与情景</h2>'
            f'<p class="lab-note">{_e(snapshot.dataset_id)} · {_MODE[snapshot.mode]} · '
            f'快照截止 {_e(snapshot.as_of.isoformat())}</p>'
            f'{source_note}<label>研究截止时点（含时区）'
            f'<input name="as_of" value="{_e(inputs["as_of"])}"{readonly} required maxlength="48"></label>'
            '<p>为持有的证券填写权重和假设涨跌。权重为零可略过该行，负号表示下跌。</p>'
            '<div class="lab-scroll" role="region" aria-label="证券持仓" tabindex="0">'
            '<table class="lab-table"><caption>证券持仓与同步价格冲击</caption><thead><tr>'
            '<th scope="col">标的</th><th scope="col">类别</th><th scope="col">权重（%）</th>'
            '<th scope="col">假设涨跌（%）</th></tr></thead><tbody>'
            + "".join(rows) + '</tbody></table></div>' + omission
            + '<label>现金权重（%）'
            f'<input name="cash_pct" type="number" step="any" min="0" max="100" value="{_e(inputs["cash_pct"])}" required></label>'
            '<label>组合损失预算（%）'
            f'<input name="loss_budget_pct" type="number" step="any" min="0" max="100" value="{_e(inputs["loss_budget_pct"])}" required></label>'
            '<p class="lab-note">证券与现金权重合计 100%。损失预算按组合总值计算。</p>'
            '<div class="lab-actions"><button type="submit">运行压力实验</button></div></form>')


def _source_picker(sources, selected_ref, csrf, lookup_note):
    if sources:
        options = []
        for choice in sources:
            ref = choice["snapshot_ref"]
            selected = " selected" if selected_ref == ref else ""
            options.append(f'<option value="{_e(ref)}"{selected}>{_e(choice["dataset_id"])} · '
                           f'{_e(choice["mode"])} · {_e(ref[:10])}</option>')
        picker = (f'<form method="get" action="{BASE}"><label>已保存的行情快照'
                  '<select name="snapshot_ref" required><option value="">请选择快照</option>'
                  + "".join(options) + '</select></label><button type="submit">载入行情</button></form>')
    else:
        picker = '<p>列表中暂无可用行情。可导入自己的股票和 ETF 价格，或从合成样例开始。</p>'
    return ('<section class="lab-card" aria-labelledby="stress-sources"><h2 id="stress-sources">选择行情</h2>'
            + picker + snapshot_lookup_form(BASE, lookup_note)
            + f'<div class="lab-actions"><a href="/research/data-intake">准备自己的行情</a>'
            f'<form method="post" action="{BASE}">' + _token(csrf)
            + '<input type="hidden" name="action" value="sample"><button type="submit" class="button-secondary">'
            '准备合成样例</button></form></div></section>')


def _reverse_report(value):
    status = value["status"]
    required = value["required_scale"]
    if status == "REACHABLE":
        outcome = f'基础冲击同时放大到 <strong>{_num(required)} 倍</strong>，组合损失达到 {_pct(value["loss_budget_pct"])}。'
    elif status == "ZERO_BUDGET":
        outcome = '损失预算为零，在冲击倍数为 0 时已到达预算。'
    elif status == "ZERO_SENSITIVITY":
        outcome = '组合对这组冲击的净敏感度为零，沿此方向无法达到损失预算。'
    elif status == "NON_LOSS_DIRECTION":
        outcome = '这组冲击令组合净值上升，沿此方向无法达到损失预算。'
    else:
        outcome = '损失预算超出这组冲击的可行范围，达到目标会要求个别持仓跌破价格下限。'
    boundary = (f'当 {_e("、".join(value["binding_instruments"]))} 下跌 100% 时，冲击倍数的上限为 '
                f'{_num(value["max_scale"])}。') if value["max_scale"] is not None else '各持仓给定的冲击均为零或上涨。'
    shocks = "，".join(f'{_e(row["instrument"])} {_pct(row["shock_pct"])}' for row in value["required_shocks"])
    return ('<section class="lab-card" aria-labelledby="stress-reverse"><h2 id="stress-reverse">'
            '多大的冲击会触及预算？</h2><p>' + outcome + '</p><p>' + boundary
            + f'沿此方向的最大可达损失为 {_pct(value["max_loss_pct"])}。</p>'
            + (f'<p>触及预算时的各持仓涨跌为 {shocks}。</p>' if shocks else '') + '</section>')


def _report(case):
    result = case["result"]
    scenario, historical = result["scenario"], result["historical"]
    coverage, concentration = result["coverage"], result["concentration"]
    budget_label = {"OVER": "超过预算", "AT": "触及预算", "WITHIN": "预算以内"}[scenario["budget_status"]]
    facts = (("情景损益", _pct(scenario["return_pct"])),
             ("损失预算", f'{_pct(scenario["loss_budget_pct"])} · {budget_label}'),
             ("历史 VaR（95%）", _pct(historical["var_pct"])),
             ("历史 ES（95%）", _pct(historical["es_pct"])))
    stats = "".join(f'<div class="lab-stat"><dt>{label}</dt><dd>{value}</dd></div>' for label, value in facts)
    rows = "".join(
        f'<tr><th scope="row">{_e("现金" if row["asset_class"] == "CASH" else row["instrument"])}</th><td>{_CLASS[row["asset_class"]]}</td>'
        f'<td>{_pct(row["weight_pct"])}</td><td>{_pct(row["shock_pct"])}</td>'
        f'<td>{_num(row["contribution_pct"])}</td></tr>' for row in scenario["attribution"]
    )
    weights = concentration["class_weights_pct"]
    largest = (f'最大证券持仓为 {_e(concentration["largest_security"])}，占比 '
               f'{_pct(concentration["largest_security_weight_pct"])}。') if concentration["largest_security"] else ""
    cover_rows = "".join(f'<tr><th scope="row">{_e(row["instrument"])}</th><td>{row["visible_dates"]}</td>'
                         f'<td>{row["usable_dates"]}</td><td>{row["suspended_dates"]}</td>'
                         f'<td>{row["unknown_suspension_dates"]}</td><td>{_e(row["last_usable_date"] or "—")}</td></tr>'
                         for row in coverage["by_instrument"])
    if historical["status"] == "CASH_ONLY":
        history_note = '全现金组合按现金涨跌为零的假设显示零风险，历史报价区间为 0。'
    elif historical["status"] == "INSUFFICIENT_HISTORY":
        history_note = f'95% 尾部统计至少需要 {historical["minimum_intervals"]} 段共同收益，当前样本不足。'
    else:
        history_note = 'VaR 是该样本的 95% 损失分位数，ES 是最差 5% 区间的加权平均损失。'
    range_note = (f'实际收益区间从 {_e(coverage["first_return_start"])} 至 {_e(coverage["last_return_end"])}，'
                  f'单段最长 {coverage["max_interval_calendar_days"]} 个日历日。'
                  if coverage["return_intervals"] else '')
    age = coverage["last_common_age_days"]
    age_note = f'最近一个共同报价日距研究截止日 {age} 个日历日。' if age is not None else ''
    worst = historical["worst_interval"]
    worst_note = (f'最差区间为 {_e(worst["start"])} 至 {_e(worst["end"])}，'
                  f'组合收益 {_pct(worst["return_pct"])}。') if worst else ''
    assumptions = "".join(f'<li>{_e(item)}</li>' for item in result["assumptions"])
    link = "/research/notebook?" + urlencode({"ref": case["experiment_ref"]})
    return ('<section class="lab-results" aria-labelledby="stress-receipt"><h2 id="stress-receipt">'
            f'组合压力结果</h2><p>{_MODE[result["data_mode"]]} · {_e(result["price_currency"])} · 原始收盘价</p>'
            f'<p>研究截止 {_e(case["inputs"]["as_of"])}，行情可见截至 {_e(result["visibility_cutoff"])}。</p>'
            f'<dl class="lab-facts">{stats}</dl>'
            '<section class="lab-card"><h2>持仓贡献与集中度</h2>'
            '<div class="lab-scroll" role="region" aria-label="损益贡献" tabindex="0">'
            '<table class="lab-table"><caption>各持仓对组合情景损益的贡献</caption><thead><tr>'
            '<th scope="col">标的</th><th scope="col">类别</th><th scope="col">持仓权重</th>'
            '<th scope="col">假设涨跌</th><th scope="col">损益贡献（百分点）</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div><p>含现金 HHI 为 {_num(concentration["hhi"])}。{largest}'
            f'股票占 {_pct(weights["EQUITY"])}，ETF 占 {_pct(weights["ETF"])}，现金占 {_pct(weights["CASH"])}。</p></section>'
            + _reverse_report(result["reverse_stress"])
            + f'<section class="lab-card"><h2>历史数据覆盖</h2><p>{coverage["visible_dates"]} 个可见报价日期中，'
            f'{coverage["common_dates"]} 个日期有全部证券的可用价格。共取得 {coverage["return_intervals"]} 段收益，'
            f'跳过 {coverage["skipped_intervals"]} 段不完整区间。</p><p>{range_note}{age_note}{worst_note}{history_note}</p>'
            + ('<div class="lab-scroll" role="region" aria-label="行情覆盖" tabindex="0">'
               '<table class="lab-table"><caption>各标的的日期覆盖</caption><thead><tr>'
               '<th scope="col">标的</th><th scope="col">可见日数</th><th scope="col">可用日数</th>'
               '<th scope="col">停牌日数</th><th scope="col">停牌状态未知日数</th><th scope="col">最近可用日期</th>'
               f'</tr></thead><tbody>{cover_rows}</tbody></table></div>' if cover_rows else '')
            + f'</section><details class="lab-card"><summary>假设与计算口径</summary><ul>{assumptions}</ul>'
            f'<p>计算版本 {_e(result["method_version"])} · 快照指纹 <code>{_e(case["inputs"]["snapshot_ref"])}</code></p>'
            '</details><p class="lab-actions">'
            f'<a href="/research/benchmark?from_experiment={case["experiment_ref"]}">与指定基准比较</a> · '
            f'<a href="/research/diversification?from_experiment={case["experiment_ref"]}">查看分散化诊断</a> · '
            f'<a href="{_e(link)}">查看本次实验档案</a></p></section>')


def page(csrf, *, sources=(), snapshot=None, inputs=None, case=None, source_ref=None, note="", error="", lookup_note=""):
    body = [('<article class="lab-page" data-stress-lab><header class="lab-intro"><h1>组合压力实验</h1>'
             '<p>输入股票、ETF 和现金的权重，查看假设涨跌下的组合损益，以及触及损失预算所需的冲击。</p></header>')]
    if error:
        body.append(f'<p class="lab-error" role="alert">{_e(error)}</p>')
    if note:
        body.append(f'<p class="lab-note" role="status">{_e(note)}</p>')
    if case:
        body.append(_report(case))
    if snapshot is not None and inputs is not None:
        body.append(_form(snapshot, inputs, csrf, source_ref or (case or {}).get("source_ref")))
    if error:
        body.append(f'<p class="lab-actions"><a href="{BASE}">重新选择行情</a></p>')
    else:
        body.append(_source_picker(sources, inputs["snapshot_ref"] if inputs else None, csrf, lookup_note))
    body.append('</article>')
    return "".join(body)
