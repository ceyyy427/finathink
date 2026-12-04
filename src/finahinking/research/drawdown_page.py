"""Native, keyboard-operable underwater plots shared by the workbench and offline report."""

from datetime import date
from importlib.resources import files
from itertools import groupby
from math import floor, log10
from urllib.parse import urlencode

from .drawdown_study import MAX_BYTES
from .return_layout import _e, _hidden, _n, _table, _upload

BASE = "/research/drawdown-recovery"
API = "/api" + BASE
TITLE = "回撤与恢复"
TRACKS = ("portfolio", "benchmark", "relative")
LABELS = {"portfolio": "组合", "benchmark": "基准", "relative": "相对财富"}
STATES = {"recovered": "已收复", "open": "期末仍在水下", "interrupted": "资料中断"}
FREQUENCY = {"monthly": "月度", "observation": "逐期"}
SOURCE = {"sample": "内置样例", "return": "冻结收益证据", "rolling": "冻结滚动重选"}
DATA = {"synthetic": "合成数据", "user": "用户数据", "library": "公开资料", "mixed": "混合来源"}
ORIGINAL = {"return": ("/research/return-evidence", "return_ref", "原收益研究"),
            "rolling": ("/research/selection-replay", "replay_ref", "原滚动研究")}

CSS = """
.dd-page{--ink:#183a37;--muted:#50665e;--rule:#bac7bb;--paper:#fbfaf5;--grid:#c2cec6;--accent:#246357;
 --tint:#e2ede6;--marker:#a84c28;--back:#f4f4ed;color:var(--ink);overflow-wrap:anywhere}
.dd-page h1,.dd-page h2,.dd-page h3{color:var(--ink)}
.dd-head{padding:1.4rem 0 1.1rem;border-block-start:3px solid var(--accent)}
.dd-head h1{font-size:clamp(2.4rem,5vw,4.2rem);margin:0 0 .45rem;line-height:1.1}
.dd-head p,.dd-source p,.dd-page figcaption,.dd-page .dd-note{color:var(--muted);line-height:1.55}
.dd-source{margin-bottom:1rem;padding:.9rem 1.1rem;border-inline-start:3px solid var(--accent);background:var(--tint)}
.dd-source strong{font-weight:680}.dd-source p{margin:.2rem 0 0}
.dd-page fieldset.dd-switch{padding:0;margin:0;border:0}.dd-switch legend{font-size:1rem;font-weight:650;padding:.4rem 0}
.dd-views{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:0;position:relative}
.dd-views input.dd-pick{position:absolute;width:1px;height:1px;margin:0;opacity:0;clip-path:inset(50%)}
.dd-views label.dd-label{padding:.55rem 1.15rem;cursor:pointer;margin:0;border:1px solid var(--rule);
 border-inline-end:0;background:var(--paper);font-size:.9rem;line-height:1.55;text-align:center;display:block}
.dd-views label.dd-label:last-of-type{border-inline-end:1px solid var(--rule);border-radius:0 .25rem .25rem 0}
.dd-views label.dd-label:first-of-type{border-radius:.25rem 0 0 .25rem}
.dd-pick:checked+label.dd-label{background:var(--ink);color:var(--paper);box-shadow:inset 0 -3px var(--accent)}
.dd-pick:focus-visible+label.dd-label{outline:3px solid var(--marker);outline-offset:2px;position:relative;z-index:1}
.dd-stage{grid-column:1/-1;min-width:0}
.dd-panel{display:none}
#dd-portfolio:checked~.dd-stage>.dd-portfolio,#dd-benchmark:checked~.dd-stage>.dd-benchmark,
#dd-relative:checked~.dd-stage>.dd-relative{display:block}
.dd-page .dd-result,.dd-page .lab-card{background:var(--paper);border:1px solid var(--rule);border-radius:.25rem}
.dd-result{margin:.95rem 0;padding:clamp(1rem,2vw,1.75rem)}.dd-result h2{margin:0 0 .3rem}
.dd-result p{margin:0 0 .75rem}.dd-summary{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,2fr);gap:clamp(1rem,3vw,2.75rem);align-items:center}
.dd-card-metric{border-inline-start:3px solid var(--marker);padding-inline-start:.85rem;font-size:.83rem}
.dd-card-metric strong{display:block;line-height:1.14;font-family:Georgia,"Songti SC",serif;
 font-size:clamp(2.2rem,4.6vw,4.3rem);font-weight:500;font-variant-numeric:lining-nums tabular-nums}
.dd-page .dd-card-metric p{margin:.5rem 0 0}
.dd-figure{margin:0}.dd-plot{display:grid;grid-template-columns:3.4rem minmax(0,1fr);gap:.45rem}
.dd-figure figcaption{font-size:.82rem;margin:0 0 .4rem}
.dd-axis{display:flex;flex-direction:column;justify-content:space-between;text-align:right;font-variant-numeric:tabular-nums;
 font-size:.75rem;color:var(--muted)}.dd-plot svg{display:block;width:100%;height:clamp(6.8rem,12vw,10rem);overflow:visible}
.dd-grid{fill:none;stroke:var(--grid);stroke-width:1;vector-effect:non-scaling-stroke}
.dd-fill{fill:var(--tint)}.dd-line{fill:none;stroke:var(--accent);stroke-width:2;vector-effect:non-scaling-stroke}
.dd-dot{fill:var(--accent)}.dd-draw{position:relative}.dd-marker{position:absolute;transform:translate(-50%,-50%);
 width:.48rem;height:.48rem;border:1px solid var(--paper);border-radius:100%;background:var(--marker)}.dd-dates{display:flex;justify-content:space-between;gap:.3rem;margin-inline-start:3.85rem;
 color:var(--muted);font-size:.75rem;font-variant-numeric:tabular-nums}
.dd-facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,8.7rem),1fr));gap:.55rem 1rem;
 margin:1rem 0 .55rem;padding-block-start:.75rem;border-block-start:1px solid var(--rule)}
.dd-follow{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,15rem),1fr));background:var(--tint);
 gap:.8rem 1.5rem;padding:.85rem 1rem;border-radius:.2rem;margin:.8rem 0}.dd-follow p{margin:0;font-size:.84rem}
.dd-follow strong{font-size:1.1rem;font-weight:620}.dd-follow dt{font-size:.82rem;color:var(--muted)}
.dd-facts dt{font-size:.82rem;color:var(--muted)}.dd-facts dd{font-weight:650;font-variant-numeric:tabular-nums}
.dd-page .lab-scroll{max-height:26rem}.dd-page table{font-variant-numeric:tabular-nums}
.dd-page th,.dd-page td{min-width:4rem}.dd-page td:first-child{white-space:nowrap}.dd-page caption{font-size:.9rem}
.dd-page details summary{padding:.35rem 0}.dd-page .dd-links{display:flex;gap:.35rem 1rem;flex-wrap:wrap;align-items:center}
.dd-links a{display:inline-flex;align-items:center;min-height:2.75rem}.dd-page a{color:var(--accent)}
.dd-page .dd-empty{padding:1rem 0;margin:0}.dd-page .dd-note{font-size:.88rem;margin:.65rem 0 0}
.dd-page code{font-variant-numeric:tabular-nums}
@media(max-width:650px){.dd-summary{grid-template-columns:1fr}.dd-views label.dd-label{padding:.55rem .2rem}
 .dd-facts{grid-template-columns:repeat(2,minmax(0,1fr))}.dd-head{padding:.9rem 0}.dd-plot svg{height:7rem}}
@media screen and (prefers-color-scheme:dark){
 .dd-page,.dd-body{--ink:#e3ece2;--muted:#b6c8bd;--rule:#52685e;--paper:#1d2a25;--tint:#30463c;
 --accent:#a2d8bc;--marker:#edac82;--back:#16211d;background:var(--back);color:var(--ink);--grid:#546a5e;color-scheme:dark}
 .dd-page .lab-form,.dd-page .lab-form textarea{background:var(--paper);color:var(--ink);border-color:var(--rule)}
 .dd-page .lab-form button{background:var(--accent);color:var(--paper)}.dd-page .lab-note,.dd-page th{color:var(--muted)}
 .dd-page td,.dd-page th{border-color:var(--rule)}.dd-page .dd-label:hover{background:var(--tint)}
 .dd-page :focus-visible{outline-color:var(--marker)}
}
@media (prefers-reduced-motion:no-preference){.dd-label{transition:background-color .12s ease-out,color .12s ease-out}}
@media print{.dd-views{display:block}.dd-page .dd-panel{display:block}.dd-switch legend,.dd-label,.dd-links,.dd-online{display:none!important}
 .dd-result{break-inside:avoid}.dd-page .lab-scroll{max-height:none;overflow:visible}}
"""


def _pct(value):
    return "—" if value is None else _n(value, 2) + "%"


def _scale(tracks):
    largest = max((track["summary"]["max_depth_pct"] or 0 for track in tracks.values()), default=0)
    if largest <= 0:
        return 1.
    base = 10 ** floor(log10(max(largest, 1e-6)))
    return next(step * base for step in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10) if step * base >= largest)


def _chart(key, track, scale, frequency):
    points = track["points"]
    if not track["summary"]["valid"]:
        return '<p class="dd-empty">当前资料没有能绘制这条曲线的收益。</p>'
    dates = [date.fromisoformat(p["date"]) for p in points]
    positions = [d.year * 12 + d.month if frequency == "monthly" else d.toordinal() for d in dates]
    span = positions[-1] - positions[0]
    x_coords = [4 + 692 * (x - positions[0]) / span if span else 350 for x in positions]
    paths = []
    for segment, group in groupby(zip(points, x_coords, strict=True), key=lambda pair: pair[0]["segment"]):
        if segment is None:
            continue
        coords = [(x, 2 + 96 * p["depth_pct"] / scale) for p, x in group]
        if len(coords) == 1:
            x, y = coords[0]
            paths.append(f'<circle class="dd-dot" cx="{x:.3f}" cy="{y:.3f}" r="1.9"/>')
            continue
        line = "M" + " L".join(f"{x:.3f},{y:.3f}" for x, y in coords)
        paths.append(f'<path class="dd-fill" d="{line} L{coords[-1][0]:.3f},2 L{coords[0][0]:.3f},2 Z"/>'
                     f'<path class="dd-line" d="{line}"/>')
    mark = track["worst"]
    markers_html = []
    key_text = ""
    if mark:
        markers = {mark["trough"]: "最深谷底"}
        if mark["recovered"]:
            markers[mark["recovered"]] = "该次收复"
        for p, x in zip(points, x_coords, strict=True):
            if p["date"] in markers:
                y = 2 + 96 * p["depth_pct"] / scale
                markers_html.append(f'<span class="dd-marker" style="left:{x / 7:.4f}%;top:{y:.4f}%" '
                                    f'title="{markers[p["date"]]} · {_e(p["date"])} · {_pct(p["depth_pct"])}" aria-hidden="true"></span>')
        key_text = "。圆点标出最深谷底" + ("与收复日" if mark["recovered"] else "")
    ticks = f'<span>0%</span><span>{_pct(scale / 2)}</span><span>{_pct(scale)}</span>'
    return (f'<figure class="dd-figure"><figcaption>{LABELS[key]}距前高的跌幅 · 向下越深，回撤越大{key_text}</figcaption>'
            f'<div class="dd-plot"><div class="dd-axis" aria-hidden="true">{ticks}</div>'
            f'<div class="dd-draw"><svg role="img" aria-label="{LABELS[key]}回撤曲线，最深 {_pct(track["summary"]["max_depth_pct"])}" '
            'viewBox="0 0 700 100" preserveAspectRatio="none">'
            '<path class="dd-grid" d="M4,2 H696 M4,50 H696 M4,98 H696"/>'
            + "".join(paths) + '</svg>' + "".join(markers_html) + '</div></div>'
            + f'<div class="dd-dates"><span>{_e(points[0]["date"])}</span><span>{_e(points[-1]["date"])}</span></div></figure>')


def _facts(entries):
    return '<dl class="dd-facts">' + ''.join(f'<div><dt>{_e(label)}</dt><dd>{_e(value)}</dd></div>'
                                             for label, value in entries) + '</dl>'


def _end_and_longest(track, unit):
    rows = track["points"]
    if not rows:
        return ""
    end = rows[-1]
    status = {"missing": "该期缺少收益", "zero_benchmark": "基准本金已归零",
              "zero_portfolio_base": "配对段的期初组合财富为零"}.get(end["status"])
    latest = status or ("位于本段前高" if end["depth_pct"] == 0 else "距本段前高 " + _pct(end["depth_pct"]))
    left = f'<div><dt>截至 {_e(end["date"])}</dt><dd><strong>{_e(latest)}</strong></dd></div>'
    right = ""
    if track["episodes"]:
        longest = max(track["episodes"], key=lambda e: e["periods"])
        right = (f'<div><dt>观察到历时最长的一次回撤</dt><dd><strong>{longest["periods"]} {unit}</strong>'
                 f'<p>{_e(longest["peak"] or "该段期初")} 至 {_e(longest["end"])} · {STATES[longest["status"]]}</p></dd></div>')
    return f'<dl class="dd-follow">{left}{right}</dl>'


def _depth_panel(key, track, scale, document, summary_only):
    s, w, source = track["summary"], track["worst"], document["source"]
    unit = "个月" if source["frequency"] == "monthly" else "期"
    label = {"portfolio": source["portfolio_label"], "benchmark": source["benchmark_label"], "relative": "相对财富"}[key]
    detail = ("组合财富除以同期基准财富，衡量相对优势从前高回吐多少。" if key == "relative" else
              "每个连续段从期初本金起算，此后沿用段内最高净值。")
    if w:
        outcome = STATES[w["status"]]
        if w["status"] == "recovered":
            outcome += f' · 谷底后 {w["from_trough"]} {unit}'
        entries = [("前高", w["peak"] or "该段期初"), ("谷底", w["trough"]),
                   ("收复前高", w["recovered"] or STATES[w["status"]]), ("峰至收复" if w["recovered"] else "从前高至段末", f'{w["periods"]} {unit}')]
        note = f'{w["trough"]} 触及谷底'
    else:
        entries, note = [], ("记录中的财富始终处于前高" if s["valid"] else "待补收益资料")
        outcome = ""
    measure = (f'<div class="dd-card-metric">最深回撤<strong>{_pct(s["max_depth_pct"])}</strong>'
               f'<p>{_e(note)}</p>{("<p>" + _e(outcome) + "</p>") if outcome else ""}</div>')
    facts = _facts(entries) if entries else ""
    coverage = (f'{s["valid"]} / {s["observations"]} 期可计算，分成 {s["segments"]} 个连续段。'
                f'合计 {s["underwater_periods"]} 期处于水下。')
    if s["interrupted_count"]:
        coverage += f'其中 {s["interrupted_count"]} 段回撤遇到资料中断，收复时间待考。'
    missing_reasons = {p["status"] for p in track["points"] if p["segment"] is None}
    if "zero_portfolio_base" in missing_reasons:
        coverage += '组合此前已归零，新配对段的起始财富为零，无法计算该段相对跌幅。'
    if "zero_benchmark" in missing_reasons:
        coverage += '基准财富为零时，相对财富的分母为零，相应区间留空。'
    ledger = ""
    if track["episodes"]:
        rows = ((e["peak"] or "该段期初", e["trough"], _pct(e["depth_pct"]), e["recovered"] or "—",
                 f'{e["periods"]} {unit}', e["end"], STATES[e["status"]]) for e in track["episodes"])
        ledger = ('<details><summary>查看每次回撤与恢复</summary>' +
                  _table(f'{LABELS[key]}历次回撤', ["前高", "谷底", "跌幅", "收复日期", "历时", "观察至", "结果"], rows) +
                  '</details>')
    graph = "" if summary_only else _chart(key, track, scale, source["frequency"])
    metric_class = "dd-summary" if graph else "dd-summary-only"
    return (f'<section class="dd-panel dd-{key}" aria-labelledby="dd-title-{key}"><div class="dd-result">'
            f'<h2 id="dd-title-{key}">{_e(label)}的回撤</h2><p class="dd-note">{detail}</p>'
            f'<div class="{metric_class}">{measure}{graph}</div>{facts}'
            f'{_end_and_longest(track, unit)}<p class="dd-note">{coverage}</p>{ledger}</div></section>')


def _view(document, *, track="portfolio", summary_only=False):
    source, tracks = document["source"], document["tracks"]
    scale = _scale(tracks)
    options = ''.join(f'<input class="dd-pick" type="radio" name="dd-track" id="dd-{k}"'
                      + (' checked' if k == track else '')
                      + f'><label class="dd-label" for="dd-{k}">{LABELS[k]}</label>' for k in TRACKS)
    panels = ''.join(_depth_panel(k, tracks[k], scale, document, summary_only) for k in TRACKS)
    rows = ((p["date"], *(_pct(t["depth_pct"]) for t in (p, b, r))) for p, b, r in zip(
        *(tracks[k]["points"] for k in TRACKS), strict=True))
    ledger = "" if summary_only else (
        '<details class="lab-card"><summary>核对逐期回撤</summary><p>各列以百分比记录距离同段前高的跌幅。'
        '0% 表示位于前高，空缺的观测显示为横线。</p>' +
        _table("逐期回撤读数", ["日期", "组合", "基准", "相对财富"], rows) + '</details>')
    context = "内置合成样例" if source["kind"] == "sample" else (
        SOURCE[source["kind"]] + " · " + DATA.get(source["data_mode"], source["data_mode"]))
    clock = "" if source["kind"] == "sample" else f'<p>{_e(source["clock"])}</p>'
    return (f'<div class="dd-source"><strong>{_e(source["title"])}</strong>'
            f'<p>{_e(context)} · '
            f'{FREQUENCY[source["frequency"]]} · {_e(source["start"] or "—")} 至 {_e(source["end"] or "—")}</p>'
            f'{clock}</div>'
            '<fieldset class="dd-switch" id="drawdown-paths"><legend>选择观察路径</legend>'
            f'<div class="dd-views">{options}<div class="dd-stage">{panels}</div></div></fieldset>{ledger}')


def _method(doc):
    source = doc["source"]
    return ('<details class="lab-card"><summary>计算口径与来源指纹</summary>'
            '<p>每期先计入简单收益，再比较该期末财富与本段前高。资料缺失或声明新连续段时，分别建段。'
            '段首第一期就出现亏损时，前高记为「该段期初」。净值停留在同一前高时，使用最后一次前高日期。</p>'
            '<p>历时从前高计至首次收复或本段最后可观察的一期。月度收益按月计，逐期收益按观测期计。'
            '仍在水下的路径随新资料继续观察。</p>'
            f'<p>方法版本 <code>{_e(doc["method_version"])}</code></p>'
            f'<p>来源指纹 <code>{_e(source["ref"])}</code></p><p>回撤研究指纹 <code>{_e(doc["study_ref"])}</code></p></details>')


def _links(doc):
    src = doc["source"]
    query = ""
    original = ""
    if src["kind"] in ORIGINAL:
        path, field, label = ORIGINAL[src["kind"]]
        query = "?" + urlencode({field: src["ref"]})
        parent = path + "?" + urlencode({"ref": src["ref"]})
        original = (f'<a href="{_e(parent)}">查看{label}</a>'
                    f'<a href="/api{_e(parent)}" download="来源-{_e(src["ref"][:8])}.json">下载原档案 JSON</a>')
    summary = query + ("&" if query else "?") + "view=summary"
    return ('<nav class="dd-links" aria-label="报告与来源">'
            f'<a href="{API}/report{_e(query)}" download="回撤与恢复-{_e(doc["study_ref"][:8])}.html">下载离线报告 HTML</a>'
            f'<a href="{API}/report{_e(summary)}" download="回撤摘要-{_e(doc["study_ref"][:8])}.html">分享回撤摘要 HTML</a>'
            f'<a href="{API}{_e(query)}" download="回撤与恢复-{_e(doc["study_ref"][:8])}.json">下载回撤结果 JSON</a>'
            f'{original}<a href="/research/return-evidence?source=table">用自己的收益表研究</a></nav>')


def page(app, doc, *, error="", receipt=None, track="portfolio"):
    content = '<header class="dd-head"><h1>回撤与恢复</h1><p>沿着每一期收益，查看跌得最深的一段，以及回到前高用了多久。</p></header>'
    if error:
        content += f'<p class="lab-error" role="alert">{_e(error)}</p><p><a href="{BASE}">打开内置样例</a></p>'
    if doc:
        content += _view(doc, track=track) + _links(doc) + _method(doc)
    check = ""
    if receipt:
        check = (f'<div role="status"><h3>{"复核一致" if receipt["matches"] else "复核发现差异"}</h3>'
                 f'<p>核对 {receipt["checked"]} 项，差异 {receipt["difference_count"]} 项。</p>')
        if receipt["differences"]:
            check += '<ul>' + ''.join(f'<li><code>{_e(row["path"])}</code></li>' for row in receipt["differences"]) + '</ul>'
        check += '</div>'
    content += (f'<details class="lab-card dd-online"{" open" if receipt or error else ""}><summary>复核回撤结果</summary>'
                f'{check}<p>选择已导出的回撤结果。在新的工作区，先恢复生成它的原收益或滚动档案。内置样例可以直接复核。</p>'
                f'<form method="post" action="{BASE}/verify" class="lab-form" data-research-submit>'
                + _hidden("_csrf", app.csrf_token) + _upload("document", "回撤结果 JSON", {}, archive=True, archive_limit=MAX_BYTES)
                + '<button type="submit">独立复核</button></form></details>')
    return app.render_shell(BASE, TITLE, f'<style>{CSS}</style><article class="lab-page dd-page">{content}</article>',
                            eyebrow="量化研究", styles=("/assets/research-labs.css",),
                            scripts=("/assets/research-labs.js", "/assets/return-evidence.js"))


def offline(doc, *, summary_only=False):
    title = "回撤与恢复摘要" if summary_only else "回撤与恢复研究报告"
    css = files("finahinking").joinpath("_package_data", "assets", "research-labs.css").read_text(encoding="utf-8")
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; form-action \'none\'">'
            f'<title>{title}</title><style>body{{margin:0;background:#f4f4ed;font:16px/1.6 system-ui,sans-serif}}'
            f'{css}{CSS}</style></head><body class="dd-body"><main class="lab-page dd-page">'
            f'<header class="dd-head"><h1>{title}</h1></header>' + _view(doc, summary_only=summary_only) + _method(doc) + '</main></body></html>')
