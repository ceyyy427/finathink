"""Question-first native forms, a readable pitch and the paper validation ledger."""
from html import escape
from uuid import uuid4

from .pitch_factors import DEFAULT_QUESTION
from .pitch_study import DEFAULT_COST

BASE = "/research/pitch"
TITLE = "Pitch 研究与五池验证"
CLOCK = {"SYNTHETIC_REPLAY": "合成行情回放", "HISTORICAL_REPLAY": "历史回放", "PROSPECTIVE": "向前登记"}
STATE = {"observed": "已核对", "not_matured": "待到期", "coverage_gap": "行情有缺口",
         "price_basis": "缺少原始价格与币种", "numeric_range": "数值超界", "revision": "原有价格记录发生修订"}
ISSUE = {"missing_bar": "缺日线", "unpublished": "当时尚未公布", "suspended": "停牌",
         "unknown_session": "交易状态未知", "zero_volume": "零成交量"}


_LAYOUT = """<style>
.pitch-lab .pitch-pocket{display:none}.pitch-lab .lab-scroll table{min-width:34rem}
.pitch-lab .lab-scroll td,.pitch-lab .lab-scroll th{overflow-wrap:normal}
@media(max-width:700px){.pitch-lab .pitch-wide{display:none}.pitch-lab .pitch-pocket{display:grid;gap:.65rem;padding:0;list-style:none}
.pitch-pocket li{padding-block:.45rem;border-bottom:1px solid currentColor}.pitch-pocket h4,.pitch-pocket p{margin:.15rem 0}
.pitch-pocket dl{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:.25rem;margin:.35rem 0}
.pitch-pocket dt{font-size:.8em}.pitch-pocket dd{white-space:nowrap;margin:0;font-variant-numeric:tabular-nums;font-size:.92em}}
</style>"""


def h(value):
    return escape(str(value), quote=True)


def hidden(name, value):
    return f'<input type="hidden" name="{h(name)}" value="{h(value)}">'


def pct(x):
    return "—" if x is None else f"{100 * x:+.2f}%"


def number(x):
    return "—" if x is None else f"{x:.3f}"


def table(labels, rows, caption):
    titles = "".join(f'<th scope="col">{h(v)}</th>' for v in labels)
    body = "".join("<tr>" + "".join(f"<td>{value}</td>" for value in row) + "</tr>" for row in rows)
    return (f'<div class="lab-scroll" tabindex="0" role="region" aria-label="{h(caption)}">'
            f'<table><caption>{h(caption)}</caption><thead><tr>{titles}</tr></thead><tbody>{body}</tbody></table></div>')


def _data(choices, chosen):
    options = ['<option value="sample">公开合成行情 · 六个模拟标的</option>']
    for row in choices:
        ref = row["snapshot_ref"]
        opts = " selected" if ref == chosen else ""
        title = f'{row["dataset_id"]} · {len(row["instruments"])} 个标的 · {row["as_of"][:10]}'
        options.append(f'<option value="{h(ref)}"{opts}>{h(title)}</option>')
    unresolved = bool(chosen and chosen != "sample" and all(chosen != item["snapshot_ref"] for item in choices))
    if unresolved:
        options.insert(0, '<option value="" selected disabled>原行情未能载入，请重新选择</option>')
    if not choices and not unresolved:
        return hidden("snapshot_ref", "sample") + '<p>使用公开合成行情，含四只模拟股票和两只模拟 ETF。<a href="/research/csv-intake">导入自己的日线</a></p>'
    return '<label>研究行情<select name="snapshot_ref" required>' + "".join(options) + "</select></label>"


def _form(app, values, choices, models, methods, *, error=False):
    ref = values.get("snapshot_ref", "")
    expanded = " open" if error or values.get("as_of") or values.get("user_instrument") or values.get("method_job") else ""
    stamp = str(values.get("as_of", ""))
    clock_input = "text" if len(stamp) > 10 else "date"
    advanced = (f'<details{expanded}><summary>调整观察日期、费用或个人选择</summary><div class="lab-fields">'
                f'<label>历史回放截止日（可选）<input type="{clock_input}" name="as_of" maxlength="40" value="{h(stamp)}"></label>'
                f'<label>单边费用（基点）<input type="number" name="cost_bps" min="0" max="200" step="any" value="{h(values.get("cost_bps", DEFAULT_COST))}"></label>'
                f'<label>我的观察标的（可选）<input name="user_instrument" maxlength="128" value="{h(values.get("user_instrument", ""))}" list="pitch-symbols"></label>')
    chosen = next((item for item in choices if item["snapshot_ref"] == ref), None)
    symbols = chosen["instruments"] if chosen else ("EQ-A", "EQ-B", "EQ-C", "EQ-D", "ETF-A", "ETF-B")
    advanced += '<datalist id="pitch-symbols">' + "".join(f'<option value="{h(s)}"></option>' for s in symbols) + "</datalist>"
    if methods:
        advanced += ('<label>公开人物方法的冻结报告<select name="method_job"><option value="">跳过</option>' +
                     "".join(f'<option value="{h(job)}"{" selected" if values.get("method_job") == job else ""}>{h(symbol)} · {h(job[:12])}</option>' for job, symbol in methods) +
                     '</select></label>')
    advanced += ('</div><p>每 100 基点为 1%。导入行情默认从本次研究向后登记。选择过去日期后按历史回放展示。</p></details>')
    ai = ""
    if models:
        options = "".join(f'<option value="{h(key)}"{" selected" if values.get("provider") == key else ""}>{h(label)}</option>' for key, label in models.items())
        expanded_model = " open" if values.get("provider") else ""
        ai = (f'<details{expanded_model}><summary>让已配置的模型提一个候选</summary><label>候选来源<select name="provider">'
              '<option value="">使用本地规则</option>' + options + '</select></label>'
              '<label><input type="checkbox" name="allow_model" value="true">授权向所选模型发送上面的研究问题一次。外部模型可能计费。</label>'
              '<p>模型只能提出价格机制与窗口，行情留在本地计算。</p></details>')
    practice = ""
    if values.get("practice_ref"):
        pref = h(values["practice_ref"])
        practice = (hidden("practice_ref", values["practice_ref"]) +
                    f'<p>已带入<a href="/research/practice?ref={pref}">实作证据</a>。这份材料随研究保留，人物归因另行核验。</p>')
    return (f'<form class="lab-form" method="post" data-research-submit action="{BASE}#pitch-results" aria-label="形成研究 Pitch">'
            + hidden("_csrf", app.csrf_token) + hidden("request_id", uuid4().hex) + practice +
            f'<label>你想检验什么？<textarea name="question" required rows="2" maxlength="300">{h(values.get("question", DEFAULT_QUESTION))}</textarea></label>'
            + _data(choices, ref) + advanced + ai + '<button type="submit">运行研究并核对五池</button></form>')


def _validation(pitch):
    data, selected = pitch["validation"], pitch["validation"]["selected_ref"]
    hold = data["holdout"]
    train = []
    for row in data["training"]:
        res = row["train"]
        train.append((h(row["title"]), f'<code>{h(row["formula"])}</code>', f'{res["observed"]} / {data["training_scheduled"]}',
                      pct(res["mean_excess"]), number(res["mean_rank_ic"]), "进入留出检验" if row["formula_ref"] == selected else "保留对照"))
    steps = table(("候选", "实际公式", "可比训练窗", "净超额", "秩相关", "处理"), train, "训练段筛选")
    if hold["periods"]:
        windows = [(h(p["signal"]), h(p["through"]), h("、".join(p["picks"]) or "—"), pct(p.get("net")),
                    pct(p.get("benchmark")), pct(p.get("excess"))) for p in hold["periods"]]
        steps += table(("信号日", "到期日", "高分组", "扣费后收益", "等权基准", "超额"), windows, "胜出公式的留出检验")
    source = "本地规则提出候选" if not pitch["model"] else f'模型 {pitch["model"]["model"]} 提出第一条公式，其余为本地对照'
    names = ("假设与验证流程", "受限候选公式", "综合证据与反例", "回测验收")
    methods = " · ".join(f'<a href="/library/methods?asset=method-{h(skill)}">{name}</a>'
                         for skill, name in zip(pitch["skills"], names, strict=True))
    return (f'<details class="lab-card"><summary>核对因子公式与训练、留出窗口</summary><p>{h(source)}。'
            f'训练段与留出段以 {h(data["split_at"][:10])} 分隔。窗口互不重叠。{h(data["policy"])}</p>{steps}'
            '<p>取已公布且可交易的原始日线。按下一个 UTC 观测日的开盘报价估算，第五个观测日收盘计出，费用双边计提；'
            '对照为相同可排名标的的等权毛收益。全组缺报的日期无法凭行情推断交易所是否开市。'
            '源日线未含独立开盘时钟，跨时区或夜盘的实际可成交时点须单独核对。原始价格也受拆股、除权影响。</p>'
            f'<p>研究方法 · {methods}</p></details>')


def _ledger(pitch, receipt):
    title = '<h3>五种来源分别表现如何？</h3>'
    ph = {p["origin"]: p for p in receipt["pools"]} if receipt else {}
    rows, pocket = [], []
    for pool in pitch["pools"]:
        labels = [h(r["instrument"]) for r in pool["members"]]
        values = []
        for row in ph.get(pool["origin"], {}).get("horizons", []):
            value = ("无成员" if not row["members"] else f'已核对 {row["observed"]}/{row["members"]}' if row["mean_net"] is None
                     else pct(row["mean_net"]))
            values.append(h(value))
        reason = h(pool["empty_reason"])
        if not labels and pool["origin"] == "PUBLIC_METHOD":
            reason += ' <a href="/research/practice?lesson=investor">从公开材料开始</a>'
        if not labels and pool["origin"] == "MODEL" and not pitch.get("model"):
            reason += ' <a href="/settings/providers">设置模型连接</a>'
        name = h(pool["title"])
        description = "、".join(labels) or reason
        rows.append([name, description, *values])
        small = ""
        if labels and receipt:
            cells = []
            for metric in ph[pool["origin"]]["horizons"]:
                outcomes = [r["status"] for r in receipt["rows"] if r["horizon"] == metric["horizon"] and pool["origin"] in r["origins"]]
                label = (pct(metric["mean_net"]) if metric["mean_net"] is not None else "待到期" if all(v == "not_matured" for v in outcomes)
                         else f'{metric["observed"]}/{metric["members"]} 项')
                cells.append(f'<div><dt>T+{metric["horizon"]}</dt><dd>{h(label)}</dd></div>')
            small = "<dl>" + "".join(cells) + "</dl>"
        pocket.append(f"<li><h4>{name}</h4><p>{description}</p>{small}</li>")
    labels = ("来源", "形成时的标的或空池原因", *(["T+1", "T+5", "T+20", "T+60"] if receipt else []))
    summary = ('<div class="pitch-wide">' + table(labels, rows, "各池成员与平均净收益") + '</div>'
               + '<ul class="pitch-pocket" aria-label="各池成员与平均净收益">' + "".join(pocket) + '</ul>')
    basis = "".join(f'<li>{h(pool["title"])} · {h(m["instrument"])} · {h(m["reason"])} <code>{h(m["source_ref"][:12])}</code></li>'
                    for pool in pitch["pools"] for m in pool["members"])
    detail = ""
    if receipt:
        for row in receipt["rows"]:
            issue = ISSUE.get(row.get("issue"), "")
            state = STATE[row["status"]] + (f' · {row["issue_date"]} {issue}' if issue else "")
            if row["status"] == "not_matured":
                state += f' · 已有 {row["days_seen"]}/{row["horizon"]} 个观测日'
            detail += (f'<tr><td>{h(row["instrument"])}</td><td>T+{row["horizon"]}</td><td>{h(state)}</td>'
                       f'<td>{h(row["target_date"] or "—")}</td><td>{pct(row.get("gross"))}</td><td>{pct(row.get("net"))}</td></tr>')
        if detail:
            detail = ('<div class="lab-scroll" role="region" tabindex="0" aria-label="逐标的远期核对"><table><caption>逐标的远期核对</caption>'
                      '<thead><tr><th>标的</th><th>窗口</th><th>状态</th><th>观测日</th><th>毛收益</th><th>净收益</th></tr></thead>'
                      f'<tbody>{detail}</tbody></table></div>')
    return title + summary + ('<details class="lab-card"><summary>查看入池依据与到期明细</summary><ul>'
                              + basis + '</ul>' + detail + '<p>五池名称参照 '
                              '<a href="https://github.com/yuanwang589-dev/deepseek-harness-quant/blob/9f72ab7e64799aecfc79cf3b913359acea1dd9b9/ui_v2/pages/pitchtrack.html" rel="noreferrer">'
                              'DeepSeek HARNESS Quant 的来源分组</a>。表中数值来自这份冻结行情。</p></details>')


def _result(app, pitch, receipt, choices):
    decision = pitch["decision"]
    validation = pitch["validation"]
    hold = validation["holdout"]
    explanation = (f'训练期选定「{h(decision["selected"])}」。后续 {hold["observed"]} 个可比窗口的平均净超额为 '
                   f'<strong>{pct(hold["mean_excess"])}</strong>，平均秩相关为 {number(hold["mean_rank_ic"])}。'
                   if decision["selected"] else '可比训练窗还不足，系统已保留候选与数据缺口。')
    practice = (f'<p><a href="/research/practice?ref={h(pitch["practice"]["practice_ref"])}">查看本次引用的实作证据</a></p>'
                if pitch.get("practice") else "")
    gaps = "".join(f"<li>{h(gap)}</li>" for gap in pitch.get("data_gaps", ()))
    coverage = f'<h3>需要补哪些行情？</h3><ul>{gaps}</ul>' if gaps else ""
    ref = h(pitch["pitch_ref"])
    symbols = {m["instrument"] for p in pitch["pools"] for m in p["members"]}
    cutoff = (receipt or {}).get("as_of", pitch["formation"])
    other = [c for c in choices if c["snapshot_ref"] != pitch["snapshot_ref"] and c["mode"] == pitch["mode"]
             and c["as_of"][:10] >= cutoff[:10] and symbols.issubset(c["instruments"])]
    follow = '<p><a href="/research/csv-intake">补入后续日线</a></p>' if receipt and any(r["status"] == "not_matured" for r in receipt["rows"]) else ""
    if other:
        options = "".join(f'<option value="{h(c["snapshot_ref"])}">{h(c["dataset_id"])} · {h(c["as_of"][:10])}</option>' for c in other)
        follow = (f'<details><summary>用后续行情更新核对</summary><form class="lab-form" method="post" data-research-submit action="{BASE}#pitch-results">'
                  + hidden("_csrf", app.csrf_token) + hidden("action", "observe") + hidden("pitch_ref", ref) +
                  f'<label>延长行情<select name="observation_ref" required><option value="">选择一份行情</option>{options}</select></label>'
                  '<button type="submit">按原名单核对</button></form></details>')
    return (f'<section class="lab-results" id="pitch-results" aria-labelledby="pitch-verdict" tabindex="-1">'
            f'<p class="lab-note">{h(CLOCK[pitch["clock"]])} · 纸面研究 · 数据 <strong>{h(pitch["dataset"])}</strong></p>'
            f'<h2 id="pitch-verdict">{h(decision["verdict"])}</h2><p>{h(pitch["question"])}</p><p>{explanation}</p>'
            f'<p>{h(decision["thesis"])}</p><details><summary>触发条件、风险和失效条件</summary>'
            f'<p>{h(decision["catalyst"])} {h(decision["risk"])}</p><p>{h(decision["invalidation"])}</p>'
            f'<p>信号材料截止 {h(pitch["formation"])}，远期观察从 {h(pitch["decision_at"])} 后的下一个观测日开始。</p></details>'
            + coverage + _validation(pitch) + _ledger(pitch, receipt) + follow + practice +
            f'<div class="lab-actions"><a href="{BASE}?ref={ref}">这份 Pitch 的固定链接</a>'
            f'<a href="/api/research/pitch?ref={ref}">完整计算记录</a>'
            '<a href="/research/factor-suites#multi-factor-discovery">继续研究更多因子</a></div></section>')


def page(app, values, choices, models, methods, history, pitch=None, receipt=None, error=""):
    error_text = f'<p class="lab-error" role="alert">{h(error)}</p>' if error else ""
    output = _result(app, pitch, receipt, choices) if pitch else ""
    form = _form(app, values, choices, models, methods, error=bool(error))
    if pitch:
        form = '<details class="lab-card"><summary>换一个问题或调整参数</summary>' + form + '</details>'
    latest = ""
    if history:
        links = "".join(f'<li><a href="{BASE}?ref={h(ref)}">{h(question)}</a></li>' for ref, question in history)
        latest = f'<details class="lab-card"><summary>最近的 Pitch</summary><ul>{links}</ul></details>'
    return (_LAYOUT + f'<article class="lab-page pitch-lab"><header class="lab-intro"><h1>{TITLE}</h1>'
            '<p>提出一个能被行情推翻的问题。系统先检验公式，再冻结纸面选择，逐期核对结果。</p>'
            f'</header>{error_text}{output}{form}{latest}</article>')
