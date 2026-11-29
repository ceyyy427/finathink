"""Server-rendered screener, including an inspectable example from the actual ranks."""

from html import escape
from urllib.parse import urlencode

from .lab_snapshot_picker import snapshot_lookup_form
from .screening_lab import DEFAULT_LOOKBACK, DEFAULT_MAX_AGE, DEFAULT_WEIGHTS, FACTORS

BASE = "/research/screener"
TITLE = "横截面多因子筛选"
_CLASSES = {"ALL": "股票与 ETF", "EQUITY": "股票", "ETF": "ETF", "UNKNOWN": "未声明"}
_MODES = {"SAMPLE": "合成样例", "SYNTHETIC": "合成行情", "CAPTURED": "用户冻结行情",
          "LIVE": "已归档行情", "PAPER": "纸面行情"}


def _text(value, limit=120):
    return escape(str(value)[:limit], quote=True) if isinstance(value, (str, float, int)) else ""


def _form(csrf, choices, values):
    ref = values.get("snapshot_ref")
    options = ['<option value="">选择已冻结的行情</option>']
    for choice in choices:
        codes = choice["instruments"]
        assets = "、".join(codes[:3]) + (" 等" if len(codes) > 3 else "")
        label = f'{_MODES[choice["mode"]]} · {assets} · {choice["as_of"][:10]} · {choice["snapshot_ref"][:10]}'
        selected = " selected" if choice["snapshot_ref"] == ref else ""
        options.append(f'<option value="{choice["snapshot_ref"]}"{selected}>{escape(label)}</option>')
    types = "".join(f'<option value="{key}"{" selected" if values.get("asset_class", "ALL") == key else ""}>{label}</option>'
                    for key, label in _CLASSES.items() if key != "UNKNOWN")
    weights = values.get("weights") if isinstance(values.get("weights"), dict) else {}
    controls = []
    for name, label in FACTORS.items():
        number = weights.get(name, values.get(f"{name}_weight", DEFAULT_WEIGHTS[name]))
        controls.append(f'<label>{label}权重<input name="{name}_weight" type="number" step="any" min="0" required value="{_text(number)}"></label>')
    symbols = values.get("instruments", "")
    if isinstance(symbols, list):
        symbols = ", ".join(symbol for symbol in symbols if isinstance(symbol, str))
    return f'''<section aria-labelledby="screen-parameters"><h2 id="screen-parameters">筛选参数</h2>
<form class="lab-form" method="post" action="{BASE}#screen-results"><input type="hidden" name="_csrf" value="{escape(csrf)}">
<label>冻结行情<select name="snapshot_ref" required>{''.join(options)}</select></label>
<label>研究截止时点（UTC）<input name="as_of" maxlength="40" spellcheck="false" value="{_text(values.get('as_of', ''))}" aria-describedby="screen-cutoff-help"></label>
<p class="lab-note" id="screen-cutoff-help">留空使用快照截止时刻。日期按 UTC 日末计算，也可填写带时区的时间，如 2026-04-09T16:15:00Z。</p>
<label>标的类型<select name="asset_class">{types}</select></label>
<label>自选标的（可选）<input name="instruments" value="{_text(symbols, 13000)}" maxlength="13000" spellcheck="false" aria-describedby="screen-symbol-help"></label>
<p class="lab-note" id="screen-symbol-help">留空使用当时已有可见行情的标的。自选代码用逗号或空格分开。</p>
<label>回看期数<input name="lookback" type="number" min="2" max="252" required value="{_text(values.get('lookback', DEFAULT_LOOKBACK))}"></label>
<label>最近报价的最长日龄（自然日）<input name="max_age_days" type="number" min="0" max="365" required value="{_text(values.get('max_age_days', DEFAULT_MAX_AGE))}"></label>
<fieldset><legend>因子相对权重</legend>{''.join(controls)}<p class="lab-note">权重按合计换算。设为 0 可关闭该项。</p></fieldset>
<div class="lab-actions"><button type="submit" name="action" value="run"{' disabled' if not choices else ''}>运行筛选并保存</button></div></form></section>'''


def _number(value):
    return f"{value:,.12g}" if value is not None else "—"


def _factor_cell(row, factor, currency):
    metric = row["metrics"][factor]
    if metric is None:
        return '<td>未启用<br><small>贡献 0 分</small></td>'
    value = f"{metric:,.2f} {currency}" if factor == "liquidity" else f"{metric:.3%}"
    source = ""
    if factor == "liquidity":
        counts = row["liquidity_sources"]
        source = f'<br><small>实报 {counts["reported"]} 期 · 估算 {counts["close_times_volume"]} 期</small>'
    return (f'<td>{value}<br><small>分位 {row["percentiles"][factor]:.2f} · '
            f'贡献 {row["contributions"][factor]:.2f}</small>{source}</td>')


def _ranks(item):
    result, ref = item["result"], item["experiment_ref"]
    if not result["rows"]:
        return '<p role="status">本次没有可排名的标的。请查看数据覆盖，或调整截止时点、类型和回看期数。</p>'
    currency = result["units"]["liquidity"]
    entries = []
    for index, row in enumerate(result["rows"]):
        code = escape(row["instrument"])
        cells = "".join(_factor_cell(row, factor, currency) for factor in FACTORS)
        entries.append(f'''<tr><td>{row['rank']}</td><th scope="row"><label class="screen-check"><input type="checkbox" name="instrument" value="{code}" aria-label="选择 {code}"{' checked' if index < 3 else ''}><span>{code}<br><small>{_CLASSES[row['asset_class']]}</small></span></label></th>
<td><strong>{row['score']:.2f}</strong></td>{cells}</tr>''')
    return f'''<form action="/research/stress" method="get"><input type="hidden" name="from_screen" value="{escape(ref)}">
<p class="lab-note screen-scroll-hint">左右滑动可查看全部因子，键盘可在表格内按左右方向键。</p>
<div class="lab-scroll" role="region" aria-label="候选排名，可横向滚动" tabindex="0"><table class="lab-table screen-wide"><caption>入围标的、因子原值和得分贡献</caption>
<thead><tr><th scope="col">名次</th><th scope="col">候选标的</th><th scope="col">总分</th><th scope="col">动量</th><th scope="col">每期波动</th><th scope="col">每期平均成交额</th></tr></thead>
<tbody>{''.join(entries)}</tbody></table></div><div class="lab-actions"><button type="submit">将所选标的带入组合实验</button></div>
<p class="lab-note">勾选框决定带入组合的标的。全部取消时，组合页按排名预填候选。</p></form>'''


def _example(result):
    example = result["worked_example"]
    if not example:
        return ""
    row = result["rows"][0]
    currency = result["units"]["price_currency"]
    volume_unit = {"shares": "股或基金份额", "units": "份", "UNKNOWN": "单位未声明"}[result["units"]["volume_unit"]]
    source_label = {"reported": "实报", "close_times_volume": "收盘价 × 成交量", None: "—"}
    entries = []
    for bar in example["observations"]:
        change = "—" if bar["return"] is None else f'{bar["return"]:.4%}'
        entries.append(f'''<tr><th scope="row">{bar['date']}</th><td>{_number(bar['close'])}</td><td>{change}</td><td>{_number(bar['volume'])}</td><td>{_number(bar['turnover'])}</td>
<td>{source_label[bar['turnover_source']]}</td><td><time datetime="{bar['available_at']}">{bar['available_at']}</time></td></tr>''')
    terms = " + ".join(f'{label} {row["contributions"][key]:.4f}' for key, label in FACTORS.items())
    return f'''<details class="lab-card"><summary>逐日复核第一名 · {escape(example['instrument'])}</summary>
<p>总分 {row['score']:.4f}，各项贡献为 {terms}。下表列出本次窗口使用的原始观测和可用时刻。</p>
<div class="lab-scroll" role="region" aria-label="逐日行情，可横向滚动" tabindex="0"><table class="lab-table screen-wide"><caption>{escape(example['instrument'])} 的计算依据</caption>
<thead><tr><th scope="col">UTC 观测日</th><th scope="col">收盘价（{currency}）</th><th scope="col">本期收益</th><th scope="col">成交量（{volume_unit}）</th><th scope="col">成交额（{currency}）</th><th scope="col">成交额来源</th><th scope="col">可用时间（UTC）</th></tr></thead><tbody>{''.join(entries)}</tbody></table></div></details>'''


def _results(item):
    result = item["result"]
    counts = result["coverage"]
    window = result["window"]
    dates = window["dates"]
    period = f'{dates[0]} 至 {dates[-1]}' if dates else '还没有可用观测日'
    excluded = []
    for row in result["excluded"]:
        last = row["last_observed_at"][:10] if row["last_observed_at"] else "—"
        excluded.append(f'''<tr><th scope="row">{escape(row['instrument'])}</th><td>{last}</td>
<td>{row['window_days']} / {window['required_days']}</td><td>{escape(row['reason'])}</td></tr>''')
    missing = f'''<h3>排除标的</h3><div class="lab-scroll" role="region" aria-label="排除原因，可横向滚动" tabindex="0"><table class="lab-table"><caption>最近可见报价与窗口覆盖</caption><thead><tr><th scope="col">标的</th><th scope="col">最近观测日</th><th scope="col">已有 / 所需日数</th><th scope="col">原因</th></tr></thead><tbody>{''.join(excluded)}</tbody></table></div>''' if excluded else ""
    note = "当前只有一个可比标的，各启用因子均取中性分位 50。" if counts["eligible"] == 1 else ""
    link = escape("/research/notebook?" + urlencode({"ref": item["experiment_ref"]}))
    weights = " · ".join(f'{label} {result["weight_shares"][key]:.1%}' for key, label in FACTORS.items())
    requested = escape(result['as_of'].replace('T', ' ').removesuffix('+00:00'))
    timing = f'研究截止 {requested} UTC。'
    if result['visibility_cutoff'] != result['as_of']:
        available = escape(result['visibility_cutoff'].replace('T', ' ').removesuffix('+00:00'))
        timing += f'本快照的可用时间止于 {available} UTC。'
    return f'''<section class="lab-results" aria-labelledby="screen-results"><h2 id="screen-results" tabindex="-1">筛选结果</h2>
<p><strong>{counts['eligible']} 项入围</strong>，共筛选 {counts['universe']} 项，排除 {counts['excluded']} 项。{note}</p>
<p>{_MODES[result['data_mode']]} · {escape(period)} · {len(dates)} 个 UTC 观测日</p>{_ranks(item)}{missing}
<p>{timing}合成权重为 {weights}。</p>{_example(result)}
<p class="lab-note">冻结快照 <code>{item['inputs']['snapshot_ref']}</code> · 方法 <code>{escape(result['method_version'])}</code></p>
<div class="lab-actions"><a href="/research/rank-validation?from_screen={item['experiment_ref']}">检验这套排名在后续窗口的表现</a><a href="{link}">在研究档案中查看、比较或复算</a></div></section>'''


def render_page(app, choices=(), values=None, *, item=None, notice="", error="", lookup_note=""):
    values = values or {}
    message = f'<p class="lab-error" role="alert">{escape(error)}</p>' if error else ""
    if error and not choices:
        message += f'<p><a href="{BASE}">重新选择行情</a></p>'
    if notice:
        message += f'<p class="lab-note" role="status">{escape(notice)}</p>'
    mark = f'''<style>.lab-page .screen-wide{{min-width:45rem}}.lab-page .screen-check{{display:inline-flex;align-items:center;gap:.45rem;min-height:2.75rem}}.lab-page .screen-check input{{width:1.15rem;height:1.15rem;min-height:1.15rem;min-width:1.15rem;flex:none;margin:0}}.screen-scroll-hint{{display:none}}@media(max-width:700px){{.screen-scroll-hint{{display:block}}}}</style>
<article class="lab-page"><header class="lab-intro"><h1>{TITLE}</h1>
<p>在同一截止时点比较股票和 ETF。查看哪些标的入围、各项指标给了多少分，再把候选带入组合实验。</p></header>{message}{_results(item) if item else ''}
<div class="lab-actions"><form action="{BASE}" method="post"><input type="hidden" name="_csrf" value="{escape(app.csrf_token)}"><button type="submit" name="action" value="sample">准备合成样例</button></form>
<a href="/research/data-intake">导入自己的行情</a></div>{_form(app.csrf_token, choices, values)}
{snapshot_lookup_form(BASE, lookup_note)}
<details class="lab-card"><summary>查看计算方法与数据范围</summary>
<p>观测时间和可用时间都须在研究时点与快照截止之内。股票与 ETF 分类采用快照的声明。以所选标的中有合格交易行情的 UTC 日期确定同一比较窗口，每日需要一条、停牌状态明确且正常的记录。</p>
<p>动量等于期末收盘价除以期初收盘价再减 1。低波动使用相邻原始收盘价收益的样本标准差，每期计量。原始价格保留拆股、除息等影响。流动性使用最近各期的平均成交额，同一币种优先使用实报金额，缺失时用原始收盘价乘以股数或份数估算。</p>
<p>动量与成交额越高、波动越低，对应的分位越高。可比标的从 0 到 100 分等距排列。判断并列时，动量和波动比值保留 12 位小数，成交额保留 12 位有效数字。同值取平均分位。分位乘以权重占比得到贡献，各项相加后总分保留 10 位小数。同分共享名次并按代码展示。</p>
</details></article>'''
    return app.render_shell(BASE, TITLE, mark, styles=("/assets/research-labs.css",))
