"""Shared native layouts for the return and candidate-selection workbenches."""

from html import escape
from urllib.parse import urlsplit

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


def _hidden(name, value):
    return f'<input type="hidden" name="{_e(name)}" value="{_e(value)}">'


def _upload(key, label, values, *, archive=False, zipped=False, archive_limit=4_000_000):
    gap = " " if label[-1].isascii() else ""
    typ = ".json" if archive else ".zip,.csv" if zipped else ".csv"
    limit = archive_limit if archive else 650_000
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
