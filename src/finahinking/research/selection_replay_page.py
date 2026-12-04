"""Native forms and offline evidence for rolling selection and switch costs."""

from importlib.resources import files

from .return_layout import _STYLE, _e, _facts, _field, _hidden, _n, _select, _table, _upload
from .selection_inputs import BASIS, candidate_label
from .selection_replay_study import MAX_BYTES

BASE = "/research/selection-replay"
API = "/api" + BASE
TITLE = "滚动重选"
FORECAST_METHOD = "https://otexts.com/fpp3/tscv.html"
FRENCH_LIBRARY = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library/det_10_ind_port.html"
SWITCH = {"initial": "首次配置", "unchanged": "继续持有", "changed": "换选", "unknown": "此前持有待核",
          "unselected": "训练样本不足"}
CLOCK = {"pending": "等待留出期", "retrospective": "历史回顾", "available_at_cutoff": "按当时可用时间筛选", "mixed": "各期披露口径不同"}
PERIOD = {"observed": "已配对", "missing": "收益缺失", "unselected": "该期未选出方案", "unknown_switch": "换选状态待核"}
LIMIT = {"pending": "等待首个留出月。", "incomplete": "完整期间有待补齐的月份。",
         "no_switches": "全程没有换选，无法从这段路径估计临界成本。",
         "already_behind": "即使换选成本为零，重选的期末本金也低于固定持有。",
         "wipeout": "有方案的本金降至零，临界成本无法辨认。"}
CSS = """
.roll-page .roll-ledger{padding-inline-start:1.15rem;border-inline-start:3px solid #38725e}
.roll-chart{margin:1rem 0 0;max-width:58rem}.roll-chart figcaption{font-weight:650;margin-block-end:.65rem}
.roll-row{display:grid;grid-template-columns:minmax(7.8rem,auto) minmax(2rem,1fr) minmax(6rem,auto);
  align-items:center;gap:.65rem;margin-block:.48rem;font-variant-numeric:tabular-nums}
.roll-row strong{text-align:end}.roll-track{background:#dce4dc;height:.58rem;border-radius:.12rem;overflow:hidden}
.roll-track i{display:block;height:100%;background:#396a59}.roll-fixed i{background:#996627}
.roll-market i{background:#67778b}.roll-gross i{background:#849c91}
.roll-page .roll-caption{margin-block:.75rem .2rem}.roll-page code{overflow-wrap:anywhere}
@media(max-width:500px){.roll-row{grid-template-columns:minmax(6rem,auto) minmax(1rem,1fr) minmax(4.5rem,auto);gap:.35rem}}
@media screen and (prefers-color-scheme:dark){
 body.roll-report,.roll-page{color-scheme:dark;background:#17201b;color:#e9eee5}
 .roll-page :is(.lab-card,.lab-form){background:#202c25;border-color:#576a5a}
 .roll-page :is(.lab-intro p,.lab-note,dt){color:#bdc9bd}.roll-page :is(h1,h2,h3,summary,caption){color:#e9eee5}
 .roll-page a{color:#b1dec0}.roll-page .ret-sources a{background:#27372e}
 .roll-page .ret-sources strong,.roll-page button{background:#c7e5cf;color:#183427}
 .roll-page .lab-form :is(input:not([type=hidden]),select,textarea){color:#e9eee5;background:#16231b;border-color:#7f9283}
 .roll-page th,.roll-page .ret-section thead th{background:#26372c;color:#d8e6d9}
 .roll-page td,.roll-page th{border-color:#516057}.roll-track{background:#36473c}
 .roll-track i{background:#9ad6ae}.roll-fixed i{background:#dfa966}
 .roll-market i{background:#a5b8d4}.roll-gross i{background:#7e9b88}
 .roll-page :focus-visible{outline-color:#f2c475}
}
@media print{.roll-track,.roll-track i{print-color-adjust:exact}}
"""


def _rule_form(csrf, values, origin, *, table=False, rerun=False):
    fields = {"lookback": 60, "holding": 12, "switch_bps": 10, **values}
    rules = (_field(fields, "lookback", "回看月数", 'type="number" min="24" max="240" required')
             + _field(fields, "holding", "每隔几个月重选", 'type="number" min="1" max="24" required')
             + _field(fields, "switch_bps", "每次实际换选的成本（基点）", 'type="number" min="0" max="1000" step="any" required'))
    body = "".join(_hidden(k, v) for k, v in origin.items()) + _hidden("_csrf", csrf)
    if table:
        body += ('<p>每月一行，列为日期、基准和试过的全部候选，1.5 表示收益 1.5%。'
                 '<a href="/api/research/strategy-selection/example" download="候选收益.csv">下载 CSV 示例</a></p>'
                 + _upload("csv", "候选月收益 CSV", values)
                 + '<details><summary>首个决策日和资料说明</summary><div class="ret-grid">'
                 + _field(values, "train_end", "首次训练截止月份", 'placeholder="默认从首月起积满一个回看窗口"')
                 + _field(values, "title", "资料名称", 'maxlength="100"')
                 + _field(values, "currency", "计价币种", 'maxlength="3" placeholder="如 CNY"')
                 + _select(values, "basis", "候选收益费用口径", BASIS, "unknown") + '</div></details>')
    rules_open = " open" if rerun or {"lookback", "holding", "switch_bps"}.intersection(values) else ""
    body += (f'<details{rules_open}><summary>调整回看窗口、重选间隔和成本</summary><div class="ret-grid">{rules}</div>'
             '<p>10 个基点等于本金的 0.1%。仅在换到另一个候选时计一次，首次配置和继续持有均免计。</p></details>')
    return (f'<form action="{BASE}" method="post" class="lab-form" data-research-submit>{body}'
            f'<button type="submit">{"按新规则复算" if rerun else "运行滚动重选"}</button></form>')


def _entry(csrf, values, parent):
    if parent:
        source = {"selection_ref": parent["study_ref"]}
        intro = (f'<p>已带入「{_e(parent["provenance"]["title"])}」。首次决策日为 '
                 f'{_e(parent["inputs"]["train_end"])}，固定持有方案为{_e(parent["results"]["training"]["selected"])}。</p>')
        return intro + _rule_form(csrf, values, source)
    if values.get("selection_ref"):
        return _rule_form(csrf, values, {"selection_ref": values["selection_ref"]})
    if values.get("replay_ref"):
        return _rule_form(csrf, values, {"replay_ref": values["replay_ref"]}, rerun=True)
    table = values.get("source") == "table" or "csv" in values
    choices = ('<nav class="ret-sources" aria-label="候选资料来源">'
               + (f'<a href="{BASE}#replay-input">合成样例</a><strong aria-current="page">自己的收益表</strong>'
                  if table else f'<strong aria-current="page">合成样例</strong><a href="{BASE}?source=table#replay-input">自己的收益表</a>')
               + '<a href="/research/strategy-selection?source=french#selection-input">从美国十行业原表开始</a></nav>')
    intro = '' if table else '<p>用三个合成策略的十年月度收益练习。前五年确定固定方案，后五年逐次重选。</p>'
    return choices + intro + _rule_form(csrf, values, {"source": "table" if table else "sample"}, table=table)


def _price(value):
    if value is None:
        return "—"
    return f"{value:.4g}" if abs(value) >= 1e9 else f"{value:,.2f}"


def _wealth(summary):
    series = [(key, label, summary[key + "_return_pct"]) for key, label in (
        ("net", "重选 · 计换选成本"), ("fixed", "固定持有"), ("benchmark", "原基准"), ("gross", "重选 · 计费前"))]
    if all(value is None for _, _, value in series):
        return ""
    scale = max([100., *(100 + value for _, _, value in series if value is not None)])
    bars = []
    for key, label, value in series:
        amount = None if value is None else max(0., 100 + value)
        width = 0 if amount is None else amount / scale * 100
        style = "market" if key == "benchmark" else key
        bars.append(f'<div class="roll-row"><span>{label}</span><span class="roll-track roll-{style}" aria-hidden="true">'
                    f'<i style="width:{width:.6f}%"></i></span><strong>{_price(amount)}</strong></div>')
    return '<figure class="roll-chart"><figcaption>从相同的 100 单位本金出发，期末剩多少？</figcaption>' + ''.join(bars) + '</figure>'


def _results(item, *, summary_only):
    result, params = item["results"], item["settings"]
    s, parent = result["summary"], item["parent"]
    source = parent["provenance"]["source"]
    def name(key):
        return candidate_label(key, source) if key else "待补资料"
    desc = {"sample": "合成教学数据", "table": "用户提交的月度收益表", "french": "French 美国十行业月表"}[source]
    if parent["provenance"]["extensions"]:
        desc += "，含后续追加记录"
    fixed = name(s["fixed"])
    dates = f'{s["first"]} 至 {s["last"]}' if s["expected"] else "等待首次决策后的月度收益"
    facts = _facts([("固定持有", fixed), ("已作选择", f'{s["qualified_folds"]} / {s["folds"]} 期'),
                    ("已知换选", f'{s["switches"]} 次'), ("可比月份", f'{s["paired"]} / {s["expected"]}')])
    incomplete = ""
    if s["status"] == "pending":
        incomplete = '<p role="status">首个决策日后还没有收益。准备好新的月度记录后，可以沿用同一组候选和重选规则继续观察。</p>'
    elif s["status"] == "incomplete":
        incomplete = '<p role="status">资料尚未覆盖整条持有路径。逐月账本列出缺项，补齐后可计算完整期间的复利。</p>'
    if s.get("overflow_tracks"):
        incomplete += '<p>部分复利结果超出可表示的数值范围，已在图中留空。逐月账本可供核对。</p>'
    head = (f'<section id="replay-results" class="lab-card ret-section" tabindex="-1"><h2>{_e(item["provenance"]["title"])}</h2>'
            f'<p>{desc} · {_e(parent["inputs"]["currency"] or "币种未声明")} · {BASIS[parent["inputs"]["basis"]]}</p>'
            f'<p><span class="ret-period">{_e(dates)}</span> · {CLOCK[s["clock"]]}</p>{facts}{incomplete}{_wealth(s)}</section>')
    threshold = s["break_even_bps"]
    explanation = (f'每次换选的假设成本达到 <strong>{_n(threshold, 3)} 个基点</strong> 时，两条路径的期末本金相同。'
                   if threshold is not None else _e(LIMIT.get(s["break_even_reason"], "这段路径的临界成本无法估计。")))
    cost = (f'<section id="switch-cost" class="lab-card ret-section"><h2>多少换选成本会抹平优势？</h2>'
            f'<p class="roll-ledger">{explanation}</p><p>本次按每次 {_n(params["switch_bps"])} 个基点测算。'
            '实际换选时先从上期末本金扣费，再计入本月收益。首次配置和续持免计。'
            '候选内部交易费用沿用原表口径。</p></section>')
    folds = _table("每次重选的依据与持有区间", ["决策截止", "回看起点", "共同月 / 窗口月", "当时资料", "入选方案",
                    "训练月均超额（百分点）", "动作", "计划持有月份"],
                   ((r["cutoff"], r["train_start"], f'{r["common"]} / {r["expected"]}', CLOCK[r["clock"]],
                     name(r["winner"]) + (f'，并列 {len(r["tied"])} 项' if len(r["tied"]) > 1 else ""),
                     _n(r["mean_active_pp"], 4), SWITCH[r["switch"]], f'{r["hold_start"][:7]} 至 {r["hold_end"][:7]}')
                    for r in result["folds"]))
    excluded = [r for r in result["folds"] if r["common"] < r["expected"]]
    coverage = ""
    if excluded:
        coverage = ('<details><summary>哪些月份未能用于排名？</summary>'
                    + _table("各决策日训练月份的排除原因", ["决策截止", "月份缺失", "缺披露时点", "当时尚未披露", "收益缺失"],
                             ((r["cutoff"], *(r["excluded"][k] for k in ("absent", "undated", "late", "missing"))) for r in excluded))
                    + '</details>')
    clock_note = ('<p>标为「历史回顾」的窗口使用这次取得的历史资料，原表缺少逐月首次披露时间。</p>'
                  if s["clock"] in {"retrospective", "mixed"} else '')
    decisions = (f'<section id="replay-decisions" class="lab-card ret-section"><h2>每次用什么资料做决定？</h2>'
                 f'<p>回看 {_e(params["lookback"])} 个月，每 {_e(params["holding"])} 个月重选。'
                 f'固定方案沿用 {_e(parent["inputs"]["train_end"])} 的原始选择。每次决定从次月起生效。</p>'
                 + clock_note + (folds if result["folds"] else '') + coverage + '</section>')
    ledger = ""
    if result["periods"] and not summary_only:
        months = _table("逐月持有与收益", ["月份", "入选方案", "重选计费前（%）", "换选成本（基点）", "重选计费后（%）",
                      "固定持有（%）", "原基准（%）", "覆盖"],
                      ((r["date"][:7], name(r["winner"]), _n(r["gross_pct"], 4), _n(r["cost_bps"]),
                        _n(r["net_pct"], 4), _n(r["fixed_pct"], 4), _n(r["benchmark_pct"], 4), PERIOD[r["status"]])
                       for r in result["periods"]))
        ledger = '<details class="lab-card ret-section"><summary>查看逐月收益与费用</summary>' + months + '</details>'
    p = parent["provenance"]
    source_link = (f' · <a href="{FRENCH_LIBRARY}" rel="noreferrer">十行业组合构造与原表</a>'
                   if source == "french" else "")
    versions = (f'<p>原表版本为行业 {_e(p["vintages"]["industry"])}、市场 {_e(p["vintages"]["market"])}。'
                '历史月表按当次取得的版本回顾。</p>' if source == "french" else "")
    hashes = "".join(f'<li>{_e(label)} <code>{_e(p["files"][key])}</code></li>' for key, label in (
        ("industry", "行业 CSV"), ("market", "市场 CSV"), ("csv", "首次提交的收益 CSV")) if key in p["files"])
    hashes += "".join(f'<li>追加收益 {_e(e["start"])} 至 {_e(e["end"])} <code>{_e(e["csv_sha256"])}</code></li>'
                      for e in p["extensions"])
    sources = ('<details class="lab-card"><summary>查阅资料版本与复算依据</summary>' + versions
               + '<p>每个训练窗至少需要 24 个共同月份，并覆盖指定窗口的 80%。同一期的候选和基准都齐备才参与排名。'
                 '有披露时间时按决策日 UTC 日终筛选，当时缺少披露时点的行会排除。</p>'
               + f'<p><a href="{FORECAST_METHOD}" rel="noreferrer">Hyndman 与 Athanasopoulos · 滚动起点评估</a>{source_link}</p>'
               + f'<ul>{hashes}</ul><p>原候选档案 <code>{parent["study_ref"]}</code></p>'
               + f'<p>滚动研究 <code>{item["study_ref"]}</code></p></details>')
    return head + cost + decisions + ledger + sources


def page(app, values, *, item=None, parent=None, recent=(), error="", receipt=None, action=""):
    csrf = app.csrf_token
    inner = (f'<header class="lab-intro"><h1>{TITLE}</h1><p>每到决策截止月，用此前的收益重选。'
             '再用后来的同一段行情，对照固定持有和换选成本。</p></header>')
    if error:
        inner += f'<p class="lab-error" role="alert">{_e(error)}</p>'
    if item:
        ref = item["study_ref"]
        inner += _results(item, summary_only=False)
        inner += (f'<nav class="lab-actions" aria-label="保存滚动研究"><a href="{API}/report?ref={ref}" '
                  f'download="重选-{ref[:8]}.html">下载完整报告 HTML</a> '
                  f'<a href="{API}/report?ref={ref}&amp;view=summary" download="重选摘要-{ref[:8]}.html">分享决策摘要 HTML</a> '
                  f'<a href="{API}?ref={ref}" download="重选-{ref[:8]}.json">下载复算档案 JSON</a></nav>'
                  '<p>摘要保留决策和结果。完整报告含逐月账本，JSON 还含最初提交的候选收益。</p>')
        if item["results"]["periods"]:
            inner += f'<p><a href="/research/drawdown-recovery?replay_ref={ref}">查看重选和固定持有的回撤与恢复</a></p>'
        if item["results"]["summary"]["paired"]:
            inner += f'<p><a href="/research/return-evidence?replay_ref={ref}">检验计费后重选相对固定持有的收益与风险</a></p>'
        inner += ('<details class="lab-card"><summary>用同一份资料调整规则</summary>'
                  + _rule_form(csrf, item["settings"], {"replay_ref": ref}, rerun=True) + '</details>'
                  + f'<details class="lab-card"{" open" if action == "extend" or item["results"]["summary"]["status"] == "pending" else ""}>'
                    '<summary>追加后续月份</summary><p>新收益沿用原列名。工作台保留此前的资料和重选规则，另存这次追加后的研究。</p>'
                  + f'<form method="post" action="{BASE}/extend" class="lab-form" data-research-submit>{_hidden("_csrf", csrf)}'
                  + _hidden("replay_ref", ref) + _upload("csv", "后续月收益 CSV", values if action == "extend" else {})
                  + '<button>保留规则并追加</button></form></details>'
                  + f'<p><a href="{BASE}/parent?ref={ref}">查看原候选比较</a> · '
                  + f'<a href="{API}/parent?ref={ref}" download="候选-{ref[:8]}.json">下载原候选档案</a> · <a href="{BASE}">开始另一份研究</a></p>')
    elif action not in {"verify", "restore"}:
        inner += '<section class="lab-card" id="replay-input"><h2>使用哪份候选收益？</h2>' + _entry(csrf, values, parent) + '</section>'
    check = ""
    if receipt:
        diffs = ''.join(f'<li><code>{_e(x["path"])}</code></li>' for x in receipt["differences"])
        check = (f'<div role="status"><h3>{"复核一致" if receipt["matches"] else "复核发现差异"}</h3>'
                 f'<p>原候选研究核对 {receipt["parent_checked"]} 项，滚动研究核对 {receipt["replay_checked"]} 项，'
                 f'合计差异 {receipt["difference_count"]} 项。</p>' + (f'<ul>{diffs}</ul>' if diffs else '') + '</div>')
    inner += (f'<details class="lab-card"{" open" if action in {"verify","restore"} else ""}><summary>复核或恢复滚动档案</summary>{check}'
              f'<form class="lab-form" method="post" action="{BASE}/verify" data-research-submit>{_hidden("_csrf", csrf)}'
              + _upload("document", "滚动研究 JSON", values, archive=True, archive_limit=MAX_BYTES)
              + f'<div class="lab-actions"><button>独立复核</button><button formaction="{BASE}/restore">复核并存入当前工作区</button></div>'
                '</form></details>')
    if recent:
        links = ''.join(f'<li><a href="{BASE}?ref={r["study_ref"]}">{_e(r["title"])} · {_e(r["end"])}</a></li>' for r in recent)
        inner += '<details class="lab-card"><summary>最近的滚动研究</summary><ul>' + links + '</ul></details>'
    return app.render_shell(BASE, TITLE, f'<style>{_STYLE}{CSS}</style><article class="lab-page return-page roll-page">{inner}</article>',
                            eyebrow="量化研究", styles=("/assets/research-labs.css",),
                            scripts=("/assets/research-labs.js", "/assets/return-evidence.js"))


def offline(item, *, summary_only=False):
    title = "滚动重选决策摘要" if summary_only else "滚动重选研究报告"
    css = files("finahinking").joinpath("_package_data", "assets", "research-labs.css").read_text(encoding="utf-8")
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; form-action \'none\'">'
            f'<title>{title}</title><style>body{{margin:0;background:#f7f6ef;font:16px/1.6 system-ui,sans-serif}}'
            f'{css}{_STYLE}{CSS}</style></head><body class="roll-report"><main class="lab-page return-page roll-page"><h1>{title}</h1>'
            + _results(item, summary_only=summary_only) + '</main></body></html>')
