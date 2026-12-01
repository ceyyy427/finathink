"""Question-led, server-rendered exercises with file and plain-text entry."""

from html import escape
from urllib.parse import urlencode

from .practice_catalog import DISTILLATION, FIELD_LABELS, LESSONS, PEOPLE
from .practice_french import LEGS_URL, MOM_URL
from .practice_inputs import csv_text, sample
from .practice_public import FENG_INTERVIEW, PUBLIC_CLOCK, PUBLIC_LINKS

BASE = "/research/practice"
API = "/api" + BASE
TITLE = "研究实作课"
ORIGINS = {"public": "公开原始材料", "sample": "合成教学样例", "custom": "自带材料", "snapshot": "冻结行情", "library": "自带 French 原表"}
COLUMNS = {
    "momentum": (("month", "月份"), ("winners_pct", "赢家平均 %"), ("losers_pct", "输家平均 %"),
                 ("mom_pct", "重算 Mom %"), ("reference_pct", "参考 %"), ("difference_pp", "差 / 百分点"), ("check", "核对")),
    "sma": (("close_at", "观测收盘 / UTC"), ("fast_ma", "快线"), ("slow_ma", "慢线"), ("signal", "收盘信号"),
            ("signal_for_fill", "本次委托信号时点"), ("fill", "纸面成交"), ("fill_price", "成交价格"),
            ("equity", "单位净值"), ("note", "说明")),
    "event": (("start_at", "起点 / UTC"), ("end_at", "终点 / UTC"), ("asset_return_pct", "标的收益 %"),
              ("market_return_pct", "市场收益 %"), ("ar_pp", "异常收益 / 百分点")),
    "holdings": (("manager", "机构"), ("instrument", "证券"), ("period_end", "期末"), ("quantity", "股数"),
                 ("delta_shares", "股数差"), ("delta_known_at", "差值最早可知 / UTC"), ("reported_flow", "披露现金净流"), ("currency", "币种"),
                 ("published_at", "公开时间 / UTC"), ("available_at", "取得时间 / UTC"), ("source_ref", "本期资料"), ("previous_source", "前期资料"), ("check", "依据")),
    "investor": (("published_at", "公开时间 / UTC"), ("available_at", "取得时间 / UTC"), ("source_ref", "原件位置"), ("observation", "可观察内容"),
                 ("source_kind", "类型"), ("subject", "原文署名"), ("grade", "可用证据"), ("review", "下一次核对")),
}
STATS = {
    "momentum": (("calculated", "已重算月份"), ("largest_gap_pp", "最大绝对差 / 百分点")),
    "sma": (("fills", "成交次数"), ("net_return_pct", "费用后净变动 %"), ("fee_bps", "每边费用 / 基点")),
    "event": (("gap_excess_pp", "首期之前的相对跳空 / 百分点"), ("car_pp", "窗口累计异常收益 / 百分点")),
    "holdings": (("superseded", "已替代的报告版本"), ("after_cutoff", "当时尚不可用")),
    "investor": (("public_observation", "可匿名研究的公开观察"), ("leads", "需回溯的线索"), ("after_cutoff", "当时尚不可用")),
}


def esc(value):
    return escape(str(value), quote=True)


def href(path, **query):
    return esc(path + "?" + urlencode(query))


def hidden(key, value):
    return f'<input type="hidden" name="{esc(key)}" value="{esc(value)}">'


def _heading(label, text):
    return f'<header class="lab-intro"><h1>{esc(label)}</h1><p>{esc(text)}</p></header>'


def _value(value):
    if value is None or value == "":
        return "—"
    if isinstance(value, float):
        return f"{value:,.6f}".rstrip("0").rstrip(".")
    return str(value)


def _cell(value):
    if isinstance(value, str) and value in PUBLIC_LINKS:
        return f'<a href="{esc(value)}">{esc(PUBLIC_LINKS[value])}</a>'
    return esc(_value(value))


def _td(value):
    cell_class = ' class="practice-number"' if type(value) in (int, float) else ""
    return f"<td{cell_class}>{_cell(value)}</td>"


def _table(caption, columns, rows):
    th = "".join(f'<th scope="col">{esc(label)}</th>' for _, label in columns)
    body = "".join("<tr>" + "".join(_td(row.get(k)) for k, _ in columns)
                   + "</tr>" for row in rows)
    return (f'<div class="lab-scroll" tabindex="0" role="region" aria-label="{esc(caption)}"><table class="lab-table practice-table">'
            f'<caption>{esc(caption)}</caption><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>')


def _cards(recent):
    cards = "".join(f'<li><a href="{href(BASE, lesson=key)}">{esc(info.question)}</a>'
                    f'<p>{esc(info.title)}</p></li>' for key, info in LESSONS.items())
    history = "".join(f'<li><a href="{href(BASE, ref=ref)}">{esc(LESSONS[lesson].title)} · {esc(ORIGINS[origin])}'
                      f' · {esc(ref[:8])}</a></li>' for ref, lesson, origin in recent
                      if lesson in LESSONS and origin in ORIGINS)
    return (_heading(TITLE, "选一个想弄明白的问题。先跟着样例算一次，再换成自己的材料。")
            + f'<ul class="lab-card">{cards}</ul>'
            + (f'<details class="lab-card"><summary>最近做过的练习</summary><ul>{history}</ul></details>' if history else ""))


def _setting(key, label, raw, *, number=False, extra=""):
    typ = "number" if number else "text"
    return f'<label>{esc(label)}<input type="{typ}" name="{key}" value="{esc(raw)}" {extra}></label>'


def _options(key, values, *, custom=False):
    fields = ""
    if key == "sma":
        fields += _setting("fast", "快线窗口（根）", values.get("fast", 10), number=True, extra='min="1" max="120"')
        fields += _setting("slow", "慢线窗口（根）", values.get("slow", 30), number=True, extra='min="2" max="250"')
        fields += _setting("fee_bps", "每边费用（基点，1 基点 = 0.01%）", values.get("fee_bps", 5),
                           number=True, extra='min="0" max="1000" step="any"')
    if key == "event":
        fields += _setting("received_at", "实际取得时间（与公开同时可留空）", values.get("received_at", ""))
        fields += _setting("horizon", "观察期数", values.get("horizon", 2), number=True, extra='min="1" max="30"')
    if key in {"event", "holdings", "investor"}:
        fields += _setting("as_of", "只看这个时点已可用的材料", values.get("as_of", ""),
                           extra='placeholder="留空使用材料的最后可用时点"')
    if fields:
        fields = f'<details><summary>调整研究条件</summary>{fields}</details>'
    if key == "event":
        published = values.get("published_at", "" if custom else "2025-03-03T16:00:00+08:00")
        fields = _setting("published_at", "事件首次公开时间", published,
                          extra='required placeholder="2025-03-03T16:00:00+08:00"') + fields
    if key == "investor":
        fields = hidden("person", values.get("person", "linyuan")) + fields
    return fields


def _form_prefix(csrf, key, source):
    return (f'<form class="lab-form" action="{BASE}" method="post" data-research-submit data-file-subject="材料" '
            f'data-file-action="运行练习">{hidden("_csrf", csrf)}{hidden("lesson", key)}{hidden("source", source)}')


def _own_data(csrf, key, values, opened):
    template = href(API + "/example", lesson=key)
    fields = "、".join(FIELD_LABELS[k] for k in LESSONS[key].fields)
    passthrough = (
        "材料类型可填原始报告、交易所、一手访谈或转载；归因方式可填本人署名、具名受访、机构、席位或未确认。"
        "可加标的和材料取得时间。取得时间留空时按公布即能取得。"
        if key == "investor" else
        "金额与三位币种配对，两期注明拆股口径。可加材料取得时间，留空按公布即能取得。"
        if key == "holdings" else
        "公开与行情时间使用带时区的完整时间。所有价格使用同一币种和调整口径。"
        if key in {"event", "sma"} else
        "组合月收益以百分数填入。可加“参考动量”一列来核对差异。")
    return (f'<details class="lab-card"{" open" if opened else ""}><summary>用自己的材料</summary>'
            f'<p>{esc(passthrough)}</p><a href="{template}" download="finathink-{key}.csv">下载本课 CSV 示例</a>'
            + _form_prefix(csrf, key, "custom")
            + '<label hidden data-lab-file-label>选择本地 CSV 文件<input type="file" accept=".csv,text/csv" '
              'data-lab-file data-max-bytes="240000"></label>'
              '<label>粘贴含表头的材料<textarea name="csv" rows="5" required spellcheck="false" data-lab-document'
            + f' placeholder="{esc(fields)}">{esc(values.get("csv", ""))}</textarea></label>'
              '<p class="lab-note" role="status" data-lab-file-status></p>'
              '<button type="button" hidden data-lab-file-undo>撤回文件选择</button>'
            + _options(key, values, custom=True) + '<button type="submit">用这份材料计算</button></form></details>')


def _library_form(csrf, values, opened):
    filters = ('<details><summary>只核对一段月份</summary>'
               + _setting("first_month", "开始月份", values.get("first_month", ""), extra='placeholder="YYYY-MM"')
               + _setting("last_month", "结束月份", values.get("last_month", ""), extra='placeholder="YYYY-MM"')
               + '</details>')
    return (f'<details class="lab-card"{" open" if opened else ""}><summary>直接使用 French 数据库的两张原表</summary>'
            '<p>同时选择六个组合与 Mom 两份原表，系统按内容认出文件并对齐共同月份。</p>'
            f'<p><a href="{LEGS_URL}">六个组合 · 原始 ZIP</a> · <a href="{MOM_URL}">Mom · 原始 ZIP</a></p>'
            + f'<form class="lab-form" method="post" action="{BASE}" hidden data-research-submit data-practice-library-files>'
            + hidden("_csrf", csrf) + hidden("lesson", "momentum") + hidden("source", "library")
            + '<label>选择两份原始 ZIP 或 CSV<input type="file" accept=".zip,.csv" multiple required></label>'
              '<input type="hidden" name="file_a" data-encoded-table><input type="hidden" name="file_b" data-encoded-table>'
              '<p role="status" class="lab-note"></p><button type="button" hidden data-practice-file-undo>撤回文件选择</button>'
            + filters + '<button type="submit" disabled>核对这两份原表</button></form>'
            + '<details><summary>粘贴 CSV 正文</summary>' + _form_prefix(csrf, "momentum", "library")
            + f'<label>第一份原表<textarea name="portfolios" rows="3" required>{esc(values.get("portfolios", ""))}</textarea></label>'
            + f'<label>第二份原表<textarea name="reference" rows="3" required>{esc(values.get("reference", ""))}</textarea></label>'
            + filters + '<button type="submit">对齐月份并核对</button></form></details></details>')


def _snapshot_form(csrf, snapshot, values, choices):
    if snapshot is None:
        links = "".join(f'<li><a href="{href(BASE, lesson="sma", snapshot_ref=s["snapshot_ref"])}">'
                        f'{esc(s["dataset_id"])} · {esc(s["snapshot_ref"][:10])}</a></li>' for s in choices)
        if not links:
            return ""
        return f'<details class="lab-card"><summary>用已有的冻结行情</summary><ul>{links}</ul></details>'
    if len(snapshot.instruments) == 1:
        symbol = hidden("instrument", snapshot.instruments[0]) + f'<p>标的 {esc(snapshot.instruments[0])}</p>'
    else:
        options = ['<option value="">选择标的</option>']
        for s in snapshot.instruments:
            selected = " selected" if values.get("instrument") == s else ""
            options.append(f'<option value="{esc(s)}"{selected}>{esc(s)}</option>')
        symbol = '<label>研究哪只标的<select name="instrument" required>' + "".join(options) + '</select></label>'
    return (_form_prefix(csrf, "sma", "snapshot") + f'<h2>{esc(snapshot.dataset_id)}</h2>'
            + hidden("snapshot_ref", snapshot.fingerprint) + symbol + _options("sma", values)
            + '<button type="submit">用冻结行情复刻</button></form>')


def _result(item):
    key, data = item["lesson"], item["result"]
    mode = ORIGINS[item["source"]]
    if item["source"] == "snapshot":
        mode += " · " + {"SAMPLE": "合成样例", "SYNTHETIC": "合成行情"}.get(item["provenance"]["snapshot_mode"], "自带快照")
    stats = "".join(f'<div class="lab-stat"><dt>{esc(label)}</dt><dd>{esc(_value(data["metrics"].get(k)))}</dd></div>'
                    for k, label in STATS[key])
    rows = data["rows"]
    display = rows
    caption = f"逐项计算 · 共 {len(rows)} 行"
    if key == "sma" and any(r["signal"] or r["fill"] for r in rows):
        display = [r for r in rows if r["signal"] or r["fill"]]
        caption = f"信号与成交 · 共 {len(display)} 行"
    if len(display) > 24:
        caption += "，列出前 24 行"
    table = _table(caption, COLUMNS[key], display[:24]) if rows else ""
    if item["source"] == "public":
        table = f'<p>{esc(PUBLIC_CLOCK)}</p>' + table
    if item["source"] == "library":
        alignment = item["provenance"].get("alignment")
        if alignment:
            left, right = alignment["portfolios_only"], alignment["reference_only"]
            coverage = f"{alignment['common']} 个共同月份。仅组合表有 {len(left)} 个月，仅参考表有 {len(right)} 个月。"
            if left or right:
                coverage += " 单边月份保存在下载记录里。"
            table = f'<p>{esc(coverage)}</p>' + table
    if key == "sma":
        fill_note = ("快照未记录开盘时钟。本次在信号后的下一条收盘计价。"
                     if data["metrics"]["fill_model"] == "next_close" else "本次在信号后的下一次开盘计价。")
        table = f'<p>{fill_note} 末期仍持有的头寸按最后收盘估值。</p>' + table
    source_ref = item["practice_ref"]
    question = data.get("hypothesis", LESSONS[key].pitch)
    handoff = {"question": question, "practice_ref": source_ref}
    if item["source"] == "snapshot":
        handoff["snapshot_ref"] = item["provenance"]["snapshot_ref"]
    event_link = (f'<a href="{href("/research/return-evidence", practice_ref=source_ref)}">检验赢家组合的收益与风险</a>'
                  if key == "momentum" else "")
    if key == "investor" and rows and item["source"] == "custom":
        candidate = next((r for r in rows if r["grade"] != "线索"), None)
        if candidate:
            event_href = href(BASE, lesson="event", published_at=candidate["published_at"], received_at=candidate["available_at"])
            event_link = f'<a href="{event_href}">用首条公开材料的时点研究事件</a>'
    return (f'<section class="lab-results" aria-labelledby="practice-result"><h2 id="practice-result">本次算出了什么</h2>'
            f'<p>{esc(mode)} · {esc(data["headline"])}</p><dl class="lab-facts">{stats}</dl>{table}'
            f'<p>{esc(LESSONS[key].challenge)}</p>'
            + (f'<p>{esc(data["attribution_check"])} {esc(data["counterexample"])}</p>' if key == "investor" else "")
            + f'<h3>接下来能检验什么？</h3><p>{esc(question)}</p><div class="lab-actions">'
            f'<a href="{href("/research/pitch", **handoff)}">带着问题进入 Pitch</a>{event_link}'
            f'<a href="{href(API, ref=source_ref)}" download="finathink-{key}-{source_ref[:8]}.json">下载完整输入与结果</a>'
            f'<a href="{href(BASE, ref=source_ref)}">这次练习的固定链接</a></div></section>')


def page(app, values, *, item=None, error="", choices=(), snapshot=None, recent=()):
    key = values.get("lesson")
    alert = f'<p class="lab-error" role="alert">{esc(error)}</p>' if error else ""
    if key not in LESSONS:
        inner = alert + _cards(recent)
    else:
        info = LESSONS[key]
        current = values.get("person", "linyuan")
        if current not in PEOPLE:
            current = "linyuan"
        inner = f'<a href="{BASE}">全部实作</a>' + _heading(info.question, info.description) + alert
        if key == "investor":
            people = "".join((f'<strong aria-current="true">{esc(p[0])}</strong>' if k == current else
                              f'<a href="{href(BASE, lesson=key, person=k)}">{esc(p[0])}</a>') for k, p in PEOPLE.items())
            name, lens, hypothesis, read, challenge = PEOPLE[current]
            source = DISTILLATION + f"/niu-san-{current}/SKILL.md"
            inner += (f'<section class="lab-card"><h2>选择人物主题</h2><nav class="lab-actions" aria-label="人物主题">{people}</nav>'
                      f'<h3>{esc(name)} · {esc(lens)}</h3><p>{esc(hypothesis)}</p><p>{esc(read)} {esc(challenge)}</p>'
                      f'<a href="{source}">此主题的方法来源</a></section>')
            if current == "fengliu":
                inner += (f'<p>公开访谈讨论逆向投资。下方的量化问题由本课提出。'
                          f'<a href="{esc(FENG_INTERVIEW)}">阅读安仲文对冯柳的采访</a></p>')
        if item:
            inner += _result(item)
        sample_values = dict(values) if values.get("source", "sample") == "sample" else {"person": current}
        if values.get("open_custom") or values.get("source") == "custom":
            sample_values.pop("published_at", None)
        sample_form = (_form_prefix(app.csrf_token, key, "sample") + _options(key, sample_values)
                       + '<button type="submit">用合成样例演算</button></form>')
        if snapshot is not None:
            inner += _snapshot_form(app.csrf_token, snapshot, values, choices)
        public_case = key == "holdings" or key == "investor" and current == "fengliu"
        if public_case:
            label = "用两份年报核对持股变化" if key == "holdings" else "核对冯柳访谈的原件"
            inner += (_form_prefix(app.csrf_token, key, "public") + _options(key, values)
                      + f'<button type="submit">{label}</button></form>')
        if item or snapshot is not None or values.get("open_custom") or public_case:
            sample_form = '<details class="lab-card"><summary>再用合成样例练习</summary>' + sample_form + '</details>'
        inner += sample_form + _own_data(app.csrf_token, key, values,
                                         bool(values.get("open_custom") or error and values.get("source") == "custom"))
        if key == "sma" and snapshot is None:
            inner += _snapshot_form(app.csrf_token, None, values, choices)
        if key == "momentum":
            inner += _library_form(app.csrf_token, values, bool(error and values.get("source") == "library"))
        example_rows = sample(key)
        preview = csv_text(key, example_rows[:4])
        inner += (f'<details class="lab-card"><summary>公式、样例与原始方法</summary><p>{esc(info.method)}</p>'
                  f'<p>{esc(info.boundary)}</p><pre>{esc(preview)}</pre>'
                  f'<a href="{esc(info.source_url)}">{esc(info.source_name)}</a></details>')
    return app.render_shell(BASE, TITLE, '<article class="lab-page">' + inner + '</article>', eyebrow="研究实践",
                            styles=("/assets/research-labs.css",), scripts=("/assets/research-labs.js", "/assets/practice-import.js"))
