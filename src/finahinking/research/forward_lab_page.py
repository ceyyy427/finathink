"""Native controls, period-by-period evidence and coverage for rank validation."""

from decimal import Decimal
from html import escape

from .forward_lab import CONTROLS, DEFAULTS, MIN_IC_PAIRS
from .lab_snapshot_picker import snapshot_lookup_form
from .screening_lab import DEFAULT_LOOKBACK, DEFAULT_MAX_AGE, DEFAULT_WEIGHTS, FACTORS

BASE = "/research/rank-validation"
TITLE = "排名验证"
_CLASSES = {"ALL": "股票与 ETF", "EQUITY": "股票", "ETF": "ETF"}
_MODES = {"SAMPLE": "合成样例", "SYNTHETIC": "合成行情", "CAPTURED": "用户冻结行情",
          "LIVE": "已归档行情", "PAPER": "纸面行情"}
_STATUS = {
    "comparable": "前后组可比较", "no_ranks": "没有可排名标的", "not_matured": "尚未到期，可见观测日不足",
    "unknown_price_basis": "缺少 RAW 原始收盘价声明", "insufficient_ranks": "排名人数不足以组成两组",
    "overlapping_ties": "并列跨越前后组边界，两组无法区分", "incomplete_groups": "前组或后组缺少完整标签",
    "defined": "可计算", "insufficient_pairs": f"有效配对少于 {MIN_IC_PAIRS} 项",
    "constant_scores": "有效配对的筛选得分全部相同", "constant_returns": "有效配对的后续收益全部相同",
    "observed": "已观察", "missing_at_evaluation": "评估时该日行情缺失或尚未公布",
    "multiple_daily_bars": "同一 UTC 日期有多条行情", "invalid_availability": "可用时间早于观测时间",
    "suspended": "标记为停牌", "unknown_suspension": "停牌状态未声明", "numeric_range": "收盘价比率超出范围",
    "formed": "已按信号日得分分组",
}


def _text(value, limit=13000):
    return escape(str(value)[:limit], quote=True) if isinstance(value, (str, float, int)) else ""


def _scaled(value, suffix="%"):
    if value is None:
        return "—"
    number = Decimal(str(value)).scaleb(2)
    return (f"{number:.2f}" if abs(number) < 1_000_000 else f"{number:.3E}") + suffix


def _ic(value):
    return "—" if value is None else f"{value:.4f}"


def _range(days):
    return f"{days[0]} 至 {days[-1]}" if days else "尚无观测日"


def _table(caption, headings, rows, css=""):
    title = _text(caption)
    heads = "".join(f'<th scope="col">{name}</th>' for name in headings)
    entries = "".join(f'<tr><th scope="row">{row[0]}</th>'
                      + "".join(f"<td>{cell}</td>" for cell in row[1:]) + "</tr>" for row in rows)
    return (f'<div class="lab-scroll" role="region" aria-label="{title}，可横向滚动" tabindex="0">'
            f'<table class="lab-table {css}"><caption>{title}</caption><thead><tr>{heads}</tr></thead>'
            f'<tbody>{entries}</tbody></table></div>')


def _sources(csrf, choices, note, ref):
    picker = "<p>当前列表没有可用快照，可以准备合成样例或导入自己的日频行情。</p>"
    if choices:
        options = []
        for choice in choices:
            selected = " selected" if choice["snapshot_ref"] == ref else ""
            label = f'{choice["dataset_id"]} · {len(choice["instruments"])} 个标的 · {choice["as_of"][:10]} · {choice["snapshot_ref"][:10]}'
            options.append(f'<option value="{choice["snapshot_ref"]}"{selected}>{_text(label)}</option>')
        picker = (f'<form class="lab-filter" method="get" action="{BASE}"><label>已冻结的行情'
                  '<select name="snapshot_ref" required><option value="">选择一份快照</option>'
                  + "".join(options) + '</select></label><button type="submit">载入行情</button></form>')
    return (f'<section class="lab-card" aria-labelledby="forward-sources"><h2 id="forward-sources">选择行情</h2>{picker}'
            + snapshot_lookup_form(BASE, note) + f'<div class="lab-actions"><form method="post" action="{BASE}">'
            f'<input type="hidden" name="_csrf" value="{_text(csrf)}">'
            '<button type="submit" name="action" value="sample">准备合成样例</button></form>'
            '<a href="/research/data-intake">导入自己的行情</a></div></section>')


def _form(csrf, values, source):
    source_input = ""
    if source:
        ref = _text(source["experiment_ref"])
        source_input = (f'<input type="hidden" name="from_screen" value="{ref}">'
                        f'<p>已带入<a href="/research/notebook?ref={ref}">来源筛选 {ref[:12]}</a>的完整标的范围和规则。'
                        '修改的规则将随本次验证保存，来源档案保留原值。最后信号时点取自来源筛选，'
                        f'<a href="{BASE}?snapshot_ref={_text(source["inputs"]["snapshot_ref"])}">从同一快照另选信号时点</a>。</p>')
    classes = "".join(f'<option value="{key}"{" selected" if values.get("asset_class", "ALL") == key else ""}>{label}</option>'
                      for key, label in _CLASSES.items())
    symbols = values.get("instruments", "")
    if isinstance(symbols, list):
        symbols = ", ".join(symbol for symbol in symbols if isinstance(symbol, str))
    weights = values.get("weights") if isinstance(values.get("weights"), dict) else {}
    weight_fields = []
    for key, label in FACTORS.items():
        value = weights.get(key, values.get(key + "_weight", DEFAULT_WEIGHTS[key]))
        weight_fields.append(f'<label>{label}权重<input type="number" name="{key}_weight" min="0" '
                             f'step="any" required value="{_text(value)}"></label>')
    controls = []
    for key, (label, low, high) in CONTROLS.items():
        controls.append(f'<label>{label}<input type="number" name="{key}" min="{low}" max="{high}" '
                        f'required value="{_text(values.get(key, DEFAULTS[key]))}"></label>')
    return f'''<form class="lab-form" method="post" action="{BASE}#forward-results" aria-labelledby="forward-inputs">
<h2 id="forward-inputs">验证参数</h2><input type="hidden" name="_csrf" value="{_text(csrf)}">
<input type="hidden" name="snapshot_ref" value="{_text(values['snapshot_ref'])}">
{source_input}<p class="lab-note">冻结行情 <code>{_text(values['snapshot_ref'])}</code></p>
<fieldset><legend>历史信号与评估时点</legend>
<label>最后一次信号截止时点<input name="as_of" maxlength="40" spellcheck="false"{' readonly' if source else ' required'}
value="{_text(values.get('as_of', ''))}" aria-describedby="forward-clock-help"></label>
<label>评估截止时点<input name="evaluation_as_of" maxlength="40" required spellcheck="false"
value="{_text(values.get('evaluation_as_of', ''))}" aria-describedby="forward-clock-help"></label>
<p class="lab-note" id="forward-clock-help">日期取 UTC 日末，也可填写带时区的 ISO 时间。各期从最后一次信号按自然日等距向前排，保留相同的 UTC 时刻。评估截止决定哪些后续收盘价已经公布。</p>
{''.join(controls)}</fieldset><fieldset><legend>每期重新执行的筛选规则</legend>
<label>标的类型<select name="asset_class">{classes}</select></label>
<label>自选标的（可选）<input name="instruments" maxlength="13000" spellcheck="false" value="{_text(symbols)}"
aria-describedby="forward-universe-help"></label><p class="lab-note" id="forward-universe-help">代码以空格或逗号分开。留空时，每个信号只在当时已有可见行情的标的中筛选。</p>
<label>回看期数<input name="lookback" type="number" min="2" max="252" required value="{_text(values.get('lookback', DEFAULT_LOOKBACK))}"></label>
<label>最近报价的最长日龄（自然日）<input name="max_age_days" type="number" min="0" max="365" required value="{_text(values.get('max_age_days', DEFAULT_MAX_AGE))}"></label>
{''.join(weight_fields)}<p class="lab-note">权重按合计换算，设为 0 可关闭该因子。</p></fieldset>
<div class="lab-actions"><button type="submit" name="action" value="run">运行排名验证并保存</button></div></form>'''


def _period_detail(period, currency):
    counts, signal, holding = period["coverage"], period["signal_window"], period["holding_window"]
    groups = period["groups"]
    group_rows = []
    for key, title in (("top", "前组"), ("bottom", "后组")):
        group = groups[key]
        members = "、".join(_text(name) for name in group["members"]) or "—"
        group_rows.append([title, members, f'{group["labeled"]} / {len(group["members"])}',
                           _scaled(group["mean_return"])])
    group_table = _table("按信号日得分确定的成员", ["分组", "标的", "有效标签 / 人数", "等权收益"], group_rows)
    evidence = []

    def published(value):
        if value is None:
            return "—"
        day, clock = value.removesuffix("+00:00").split("T")
        return f'<time datetime="{_text(value)}">{_text(day)}<br>{_text(clock)} UTC</time>'

    for row in period["rows"]:
        label = row["label"]
        issue = _STATUS[label["status"]]
        if label["issue_date"]:
            issue += " · " + label["issue_date"]
        evidence.append([_text(row["instrument"]), str(row["rank"]), f'{row["score"]:.2f}',
                         published(row["signal_available_at"]), f'{label["valid_days"]} / {holding["required_days"]}',
                         "—" if label["entry_close"] is None else f'{label["entry_close"]:.12g}',
                         "—" if label["exit_close"] is None else f'{label["exit_close"]:.12g}',
                         _scaled(label["return"]), issue, published(label["available_at"])])
    observation_table = _table("各标的排名和后续收盘价", ["标的", "名次", "得分", "信号行情最晚公布时间",
                               "有效 / 所需日数", f"起始收盘（{currency}）", f"结束收盘（{currency}）",
                               "后续收益", "标签状态", "标签最晚公布时间"],
                               evidence, "forward-observations") if evidence else ""
    if evidence:
        observation_table = ('<p class="lab-note forward-scroll-hint">左右滑动表格或聚焦后按左右方向键，'
                             '可核对收盘价、收益和标签状态。</p>' + observation_table)
    exclusions = ""
    if period["excluded"]:
        exclusions = _table("信号时排除的标的", ["标的", "筛选原因"],
                            [[_text(row["instrument"]), _text(row["reason"])] for row in period["excluded"]])
    entry, exit_day = holding["entry_date"] or "待观察", holding["exit_date"] or "待观察"
    return f'''<details class="lab-card"><summary>{period["signal_as_of"][:10]} · {_STATUS[period["status"]]} · {counts["labeled"]} 项有效标签</summary>
<p>信号时点 <code>{period["signal_as_of"]}</code>，行情可见至 <code>{period["signal_cutoff"]}</code>。
回看 {_range(signal["dates"])}，已有 {len(signal["dates"])} / 所需 {signal["required_days"]} 日。
共筛选 {counts["universe"]} 项，入围 {counts["eligible"]} 项，排除 {counts["excluded"]} 项。</p>
<p>持有窗口从 {entry} 至 {exit_day}，评估时可见 {len(holding["dates"])} / 所需 {holding["required_days"]} 个观测日。
{_STATUS[groups["status"]]}。前后组收益差 {_scaled(period["spread"], " 个百分点")}。Rank IC {_ic(period["rank_ic"])}（{_STATUS[period["ic_status"]]}）。</p>
{group_table}{observation_table}{exclusions}</details>'''


def _results(item):
    result = item["result"]
    summary = result["summary"]
    currency = result["units"]["price_currency"]
    currency = "币种未声明" if currency == "UNKNOWN" else _text(currency)
    entries = []
    for period in result["periods"]:
        hit = "—" if period["hit"] is None else ("命中" if period["hit"] else "未命中")
        coverage = period["coverage"]
        entries.append([period["signal_as_of"][:10], f'{coverage["labeled"]} / {coverage["eligible"]}',
                        _scaled(period["spread"], " 个百分点"), hit, _ic(period["rank_ic"]), _STATUS[period["status"]]])
    overview = _table("各信号期的验证结果", ["UTC 信号日", "有效标签 / 入围", "前组减后组", "命中", "Rank IC", "状态"],
                      entries, "forward-overview")
    return f'''<section class="lab-results" aria-labelledby="forward-results"><h2 id="forward-results" tabindex="-1">排名验证结果</h2>
<p><strong>{summary["comparable_periods"]} / {summary["period_count"]} 期可比较前后组</strong>，其中 {summary["hits"]} 期前组收益更高。
命中率 {_scaled(summary["hit_rate"])}，各可比期等权平均收益差 {_scaled(summary["mean_spread"], " 个百分点")}。</p>
<p>共有 {summary["labeled_samples"]} / {summary["ranked_samples"]} 个标的期次具备完整标签。
{summary["ic_periods"]} 期可计算截面 Rank IC，均值 {_ic(summary["mean_rank_ic"])}。</p>
<p class="lab-note">{_MODES[result["data_mode"]]} · 评估请求至 <code>{result["evaluation_as_of"]}</code>，冻结行情实际可见至 <code>{result["evaluation_cutoff"]}</code>。</p>
{overview}<h3>逐期复核</h3>{''.join(_period_detail(period, currency) for period in result["periods"])}
<p class="lab-note">验证方法 <code>{result["method_version"]}</code> · 筛选方法 <code>{result["screen_method_version"]}</code></p>
<div class="lab-actions"><a href="/research/notebook?ref={_text(item["experiment_ref"])}">在研究档案查看、比较或复算</a></div></section>'''


def page(csrf, choices, values, *, source=None, item=None, error="", notice="", lookup_note=""):
    message = f'<p class="lab-error" role="alert">{_text(error)}</p>' if error else ""
    if notice:
        message += f'<p class="lab-note" role="status">{_text(notice)}</p>'
    ref = values.get("snapshot_ref")
    form = _form(csrf, values, source) if isinstance(ref, str) and ref else ""
    return f'''<style>.forward-lab .lab-scroll{{margin-bottom:.9rem}}.forward-lab .forward-overview{{min-width:38rem}}
.forward-lab .forward-observations{{min-width:64rem}}.forward-observations th:first-child{{position:sticky;left:0;background:#fbfaf6;min-width:5rem;max-width:10rem}}
.forward-scroll-hint{{display:none}}@media(max-width:700px){{.forward-scroll-hint{{display:block}}}}</style>
<article class="lab-page forward-lab"><header class="lab-intro"><h1>{TITLE}</h1>
<p>过去按同一套规则排在前面的标的，后来跑赢了后组吗？逐期查看当时的排名、随后公布的收盘价和实际覆盖。</p></header>
{message}{_results(item) if item else ''}{form}{_sources(csrf, choices, lookup_note, ref)}
<details class="lab-card"><summary>排名、后续收益与命中率的计算口径</summary>
<p>每个信号独立运行横截面筛选。观测时间和可用时间均须在该信号时点与快照截止之内。因子方向、并列得分与数据排除规则沿用同一版筛选器。遇休市日会沿用仍符合所设日龄的可见行情，相邻信号可能取到同一个回看窗口。</p>
<p>信号 UTC 日期后的首个观测日收盘作为起点，再经过所设持有期数取结束日收盘。各期日历取该期入围标的在评估时已公布的 UTC 观测日并集，包含已公布的停牌日。全体都缺报的日期无法从快照确认，较晚的评估可能补入迟到的观测日。</p>
<p>每项收益等于结束收盘价除以起始收盘价再减 1，保留 12 位小数。整个持有窗口每日都须有唯一、正常交易、时序有效的原始报价。原始价格含拆股和除息的价格变化。这是一项事后研究，实际成交价格、费用、滑点与现金分红需另行建模。</p>
<p>前组和后组各按设定名额从两端取人，边界同分全部纳入。名额不足或两组合并到同一得分时，该期无法比较。每组固定成员的收益均已观察才取等权均值，前组减后组的差保留 12 位小数。差值严格大于零记一次命中，命中率取命中次数除以可比期数。</p>
<p>截面 Rank IC 是有效配对的信号得分秩与后续收益秩之间的皮尔逊相关，并列取平均秩。至少需要 {MIN_IC_PAIRS} 对，且两列各有变化。跨期均值对有效期等权。重叠持有窗可能重复使用同一段行情。</p>
</details></article>'''
