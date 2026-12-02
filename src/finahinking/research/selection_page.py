"""Native candidate selection forms and a self-contained report over the same evidence."""

from importlib.resources import files

from .return_layout import _STYLE, _e, _facts, _field, _n, _select, _table
from .return_panel import FREQUENCIES
from .return_sources import FRENCH3_URL, FRENCH_BASE
from .selection_inputs import BASIS

BASE = "/research/strategy-selection"
API = "/api" + BASE
TITLE = "候选策略比较"
SOURCES = {"sample": "合成样例", "table": "自己的收益表", "french": "美国十行业原表"}
_REASON = {"late": "披露晚于训练截止", "undated": "缺少可用时间", "missing": "收益缺失"}
_INDUSTRY_NAMES = {"NoDur": "非耐用消费品", "Durbl": "耐用消费品", "Manuf": "制造", "Enrgy": "能源",
                   "HiTec": "高科技", "Telcm": "电信", "Shops": "商贸及部分服务", "Hlth": "医疗",
                   "Utils": "公用事业", "Other": "其他行业"}
CHART_STYLE = """
.sel-plot{display:grid;gap:.65rem;margin:1rem 0;max-width:52rem}
.sel-line{display:grid;grid-template-columns:minmax(3.5rem,auto) minmax(3rem,1fr) 6rem;align-items:center;gap:.65rem}
.sel-line strong{text-align:end;font-variant-numeric:tabular-nums}
.sel-track{position:relative;height:1rem;background:linear-gradient(90deg,transparent 49.8%,#687574 49.8%,#687574 50.2%,transparent 50.2%)}
.sel-bar{position:absolute;top:.23rem;height:.55rem;background:#226b58;border-radius:2px}
.sel-minus{background:#99602a}.sel-section{scroll-margin-top:1.5rem}.sel-section h2{margin-top:.5rem}
@media(prefers-color-scheme:dark){.sel-bar{background:#53a58e}.sel-minus{background:#cf9052}}
@media print{.sel-section{break-inside:avoid}.sel-track,.sel-bar{print-color-adjust:exact}}
"""


def _hidden(name, value):
    return f'<input type="hidden" name="{_e(name)}" value="{_e(value)}">'


def _upload(key, label, values, *, archive=False, zipped=False):
    gap = " " if label[-1].isascii() else ""
    typ = ".json" if archive else ".zip,.csv" if zipped else ".csv"
    limit = 4_000_000 if archive else 650_000
    sign = ' data-encoding="base64"' if zipped else ""
    target = ' data-ret-target' if not zipped else ""
    kept = ""
    if zipped:
        kept = (f'<input type="hidden" name="{key}_file" data-ret-target value="{_e(values.get(key + "_file"))}">')
    field = key + "_csv" if zipped else key
    status = "已保留选中的原表。" if zipped and values.get(key + "_file") else ""
    return (f'<div data-ret-upload><label data-ret-picker hidden>选择{label}{gap}文件'
            f'<input type="file" accept="{typ}"{sign} data-limit="{limit}"></label>{kept}'
            f'<label>{label}{gap}正文<textarea name="{field}" data-ret-text{target} rows="4" spellcheck="false">'
            f'{_e(values.get(field))}</textarea></label><p role="status" class="lab-note">{status}</p>'
            '<button type="button" hidden data-ret-undo>撤回文件</button></div>')


def _entry(csrf, v):
    src = v.get("source", "sample")
    src = src if isinstance(src, str) and src in SOURCES else "table"
    switches = "".join(f'<strong aria-current="page">{label}</strong>' if k == src else
                       f'<a href="{BASE}?source={k}#selection-input">{label}</a>' for k, label in SOURCES.items())
    if src == "sample":
        body = '<p>用三个合成策略的 120 个月收益练习。默认用前 96 个月选出一个策略，再看后 24 个月。</p>'
    elif src == "table":
        body = (f'<p>每期一行。填日期、基准和全部候选的简单收益，1.5 表示 1.5%。'
                f'<a href="{API}/example" download="候选策略示例.csv">下载 CSV 示例</a></p>'
                + _upload("csv", "候选收益 CSV", v)
                + '<details><summary>资料名称、币种和费用口径</summary><div class="ret-grid">'
                + _field(v, "title", "研究名称", 'maxlength="100"') + _field(v, "currency", "币种", 'maxlength="3" placeholder="CNY 或 USD"')
                + _select(v, "frequency", "收益频率", {"auto": "自动识别", **FREQUENCIES}, "auto")
                + _select(v, "basis", "费用口径", BASIS, "unknown") + '</div></details>')
    else:
        defaults = {"start": "2000-01", "end": "2024-12", **v}
        body = (f'<p>选择 Kenneth French 数据库的两份原表。研究使用月度市值加权行业收益，'
                f'市场总收益取 Mkt-RF 加 RF。<a href="{FRENCH_BASE}ftp/10_Industry_Portfolios_CSV.zip">下载十行业 ZIP</a>'
                f' · <a href="{FRENCH3_URL}">下载市场因子 ZIP</a></p>'
                + _upload("industry", "行业原表", v, zipped=True) + _upload("market", "市场因子原表", v, zipped=True)
                + '<div class="ret-grid">' + _field(defaults, "start", "开始月份") + _field(defaults, "end", "结束月份") + '</div>')
    return (f'<section class="lab-card sel-section" id="selection-input"><h2>比较哪组候选？</h2>'
            f'<nav class="ret-sources" aria-label="收益来源">{switches}</nav><form action="{BASE}" method="post" '
            f'class="lab-form" data-research-submit>{_hidden("_csrf", csrf)}{_hidden("source", src)}{body}'
            '<details><summary>指定训练截止</summary>'
            + _field(v, "train_end", "训练截止日期或月份", 'placeholder="默认取按日期排序的前 80% 行"')
            + '<p>截止当期计入训练。选最后一期可先冻结选择，以后再续填收益。</p></details>'
            '<button type="submit">比较并冻结入选方案</button></form></section>')


def _plot(train, test):
    vals = [(name, value) for name, value in (("训练期", train), ("留出期", test)) if value is not None]
    scale = max([abs(v) for _, v in vals] or [0]) or 1.
    bars = []
    for name, value in vals:
        width = abs(value) / scale * 48
        left = 50 - width if value < 0 else 50
        bars.append(f'<div class="sel-line"><span>{name}</span><span class="sel-track" aria-hidden="true">'
                    f'<i class="sel-bar{" sel-minus" if value < 0 else ""}" style="left:{left:.4f}%;width:{width:.4f}%"></i>'
                    f'</span><strong>{value:+.3f}</strong></div>')
    return '<figure class="sel-plot"><figcaption>相对基准的每期平均收益差（百分点）</figcaption>' + "".join(bars) + "</figure>"


def _references(p):
    sources = [
        ("整组比较 · White（2000）", "https://doi.org/10.1111/1468-0262.00152"),
        ("区块重抽 · Politis 与 Romano（1994）", "https://doi.org/10.1080/01621459.1994.10476870"),
        ("单项校正 · Holm（1979）", "https://www.jstor.org/stable/4615733"),
    ]
    if p["source"] == "french":
        sources[:0] = [("十行业组合构造", FRENCH_BASE + "Data_Library/det_10_ind_port.html"),
                       ("十行业月表 ZIP", FRENCH_BASE + "ftp/10_Industry_Portfolios_CSV.zip"), ("市场因子月表 ZIP", FRENCH3_URL)]
    links = "".join(f'<li><a href="{url}" rel="noreferrer">{name}</a></li>' for name, url in sources)
    labels = {"industry": "十行业 CSV", "market": "市场因子 CSV", "csv": "首次提交的 CSV"}
    fingerprints = "".join(f'<li>{labels[k]} · <code>{_e(v)}</code></li>' for k, v in sorted(p["files"].items()))
    for extra in p["extensions"]:
        fingerprints += (f'<li>追加 {_e(extra["start"])} 至 {_e(extra["end"])} · <code>{_e(extra["csv_sha256"])}</code></li>')
    return ('<details class="lab-card"><summary>查阅原表与统计方法</summary><ul>' + links
            + '</ul><p>CSV 正文的 SHA-256。原始 ZIP 使用解包后的 CSV 正文。</p><ul>' + fingerprints + '</ul></details>')


def _results(item):
    t, h = item["results"]["training"], item["results"]["holdout"]
    p, inputs = item["provenance"], item["inputs"]
    def label(name):
        return f"{_INDUSTRY_NAMES[name]}（{name}）" if p["source"] == "french" and name in _INDUSTRY_NAMES else name
    winner, ranking = t["selected"], t["ranking"]
    name = label(winner) if winner else "等待补齐共同训练期"
    clock = ("训练期仅使用截止日 UTC 日终前已取得的完整行。" if t["clock"] == "available_at_cutoff" else
             "训练期按历史日期回顾，原表未提供当年的首次可用时间。")
    fact = _facts([("比较范围", f'{len(inputs["candidates"])} 个候选'), ("训练截止", t["cutoff"]),
                   ("共同训练期", f'{t["periods"]} / {t["expected"]}'), ("留出期有效观测", str(h["periods"]))])
    compare = _plot(ranking[0]["mean_active_pp"], h["mean_active_pp"]) if winner else ""
    pp = t["reality_check_p"]
    inference = ("现有训练资料不足以给出整组 p 值。" if pp is None else
                 f'整组 p 值为 {_n(pp, 4)}。' + ("在 5% 水平上，有证据表明至少一个候选领先基准。"
                 if pp <= .05 else "在 5% 水平上，这组数据不足以认定有候选的期望收益高于基准。"))
    table = _table("训练期全部候选", ["候选名称", "平均收益差（百分点）", "单项 p 值", "Holm 校正 p 值"],
                   ((label(r["name"]), _n(r["mean_active_pp"], 4), _n(r["raw_p"], 4), _n(r["holm_p"], 4)) for r in ranking))
    ties = (f'<p>训练均值精确至小数点后 12 位时并列的候选为{_e("、".join(t["tied"]))}。按冻结名称顺序选择。</p>'
            if len(t["tied"]) > 1 else "")
    exclusion = ""
    if t["excluded"]:
        exclusion = '<details><summary>查看排除的训练行</summary>' + _table("排除原因", ["日期", "排除原因", "缺失的收益"],
                    ((r["date"], _REASON[r["reason"]], "、".join((["基准"] if r["benchmark_missing"] else []) + [inputs["candidates"][j] for j in r["missing_columns"]]))
                     for r in t["excluded"])) + "</details>"
    intervals = []
    for key, method in (("hac_ci_pp", "Newey–West"), ("bootstrap_ci_pp", "平稳区块自举")):
        if h[key] is not None:
            intervals.append((method, _n(h[key][0], 4), _n(h[key][1], 4)))
    holdout_table = _table("留出期均值的 95% 区间（百分点）", ["方法", "下界", "上界"], intervals) if intervals else ""
    interval = (f'<p>{_e(h["first"])} 至 {_e(h["last"])}，共 {_e(h["periods"])} 个可比较观测，'
                f'预期 {_e(h["expected"])} 期。</p>' if h["first"] else "")
    origin = SOURCES[p["source"]]
    if p["vintages"]:
        origin += f' · 行业 {p["vintages"]["industry"]} 版，市场 {p["vintages"]["market"]} 版'
    extension = f'，已追加 {len(p["extensions"])} 次后续数据' if p["extensions"] else ""
    metadata = (f"{FREQUENCIES[inputs['frequency']]}收益" if p["source"] == "sample" and not p["extensions"]
                else f"{inputs['currency'] or '币种未声明'} · {BASIS[inputs['basis']]}")
    return (f'<section id="selection-results" class="lab-card sel-section"><h2>{_e(p["title"])}</h2>'
            f'<p>{origin} · {_e(metadata)}{extension}</p>{fact}'
            f'<h3>冻结选择 · {_e(name)}</h3>{compare}{ties}<p>{_e(clock)}</p></section>'
            f'<section id="family" class="lab-card sel-section"><h2>挑过全部候选，这个领先还有多强？</h2>'
            f'<p>{inference}</p>{table}<p>{_e(t["detail"])}</p>'
            f'<p>共同训练覆盖率 {t["coverage"]:.1%}。重抽 {t["replications"]:,} 次，平均块长 {t["block"]} 期。'
            '整组检验只覆盖这次提交的候选。</p>' + exclusion + '</section>'
            f'<section id="holdout" class="lab-card sel-section"><h2>入选方案在后来表现如何？</h2>{interval}'
            f'<p>{_e(h["summary"])}</p>{holdout_table}<details><summary>查看冻结编号</summary>'
            f'<p>训练选择 <code>{_e(t["freeze_ref"])}</code></p><p>完整研究 <code>{_e(item["study_ref"])}</code></p>'
            '</details></section>' + _references(p))


def page(app, values, *, item=None, error="", receipt=None, recent=(), action=""):
    csrf = app.csrf_token
    inner = (f'<header class="lab-intro"><h1>{TITLE}</h1><p>在相同日期比较所有试过的方案。'
             '用前一段收益选出一个，再用后一段核对它还能领先多少。</p></header>')
    if error:
        inner += f'<p class="lab-error" role="alert">{_e(error)}</p>'
    if item:
        ref = item["study_ref"]
        inner += _results(item) + (f'<nav class="lab-actions" aria-label="研究资料"><a href="{API}?ref={ref}" '
                 f'download="finathink-selection-{ref[:8]}.json">下载冻结证据 JSON</a><a href="{API}/report?ref={ref}" '
                 f'download="finathink-selection-{ref[:8]}.html">下载离线报告 HTML</a></nav>')
        if item["results"]["holdout"]["periods"]:
            inner += f'<p><a href="/research/return-evidence?selection_ref={ref}">用入选方案的留出期继续研究收益与风险</a></p>'
        if item["results"]["training"]["selected"]:
            inner += (f'<details class="lab-card"{" open" if action == "extend" else ""}><summary>追加后续收益</summary>'
                      '<p>沿用原表的候选、币种和费用口径，填最后一期之后的新日期。每次追加都会留下独立档案。</p>'
                      f'<form class="lab-form" method="post" action="{BASE}/extend" data-research-submit>'
                      + _hidden("_csrf", csrf) + _hidden("study_ref", ref) + _upload("csv", "后续收益 CSV", values)
                      + '<button>固定原选择并追加</button></form></details>')
        inner += f'<p><a href="{BASE}">新建候选比较</a></p>'
    else:
        inner += _entry(csrf, values)
    check = ""
    if receipt:
        title = "复核一致" if receipt["matches"] else "复核发现差异"
        diffs = ''.join(f'<li><code>{_e(x["path"])}</code></li>' for x in receipt["differences"])
        check = (f'<div role="status"><h3>{title}</h3><p>逐项核对 {receipt["checked"]} 项，发现 {receipt["difference_count"]} 项差异。</p>'
                 + (f'<ul>{diffs}</ul>' if diffs else "") + '</div>')
    inner += (f'<details class="lab-card"{" open" if receipt or action in ("verify","restore") else ""}><summary>复核导出档案</summary>{check}'
              f'<form class="lab-form" action="{BASE}/verify" method="post" data-research-submit>' + _hidden("_csrf", csrf)
              + _upload("document", "冻结证据 JSON", values, archive=True) + '<div class="lab-actions"><button>重新计算并核对</button>'
              f'<button formaction="{BASE}/restore">复核并保存到本机</button></div></form></details>')
    if recent:
        links = "".join(f'<li><a href="{BASE}?ref={_e(r["study_ref"])}">{_e(r["title"])} · {_e(r["end"])}</a></li>' for r in recent)
        inner += f'<details class="lab-card"><summary>最近的候选比较</summary><ul>{links}</ul></details>'
    inner += '<p><a href="/knowledge/items/overfitting">为什么试过的所有方案都要计入？</a></p>'
    return app.render_shell(BASE, TITLE, f'<style>{_STYLE}{CHART_STYLE}</style><article class="lab-page return-page">{inner}</article>',
                            eyebrow="量化研究", styles=("/assets/research-labs.css",),
                            scripts=("/assets/research-labs.js", "/assets/return-evidence.js"))


def offline(item):
    css = files("finahinking").joinpath("_package_data", "assets", "research-labs.css").read_text(encoding="utf-8")
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; form-action \'none\'">'
            f'<title>候选策略比较报告</title><style>body{{margin:0;background:#f7f6ef;font:16px/1.6 system-ui,sans-serif}}'
            f'{css}{_STYLE}{CHART_STYLE}</style><main class="lab-page return-page"><h1>候选策略比较报告</h1>{_results(item)}</main></html>')
