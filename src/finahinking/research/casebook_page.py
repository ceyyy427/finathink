"""Native selection, disclosure and independent replay receipts for casebooks."""

import json
from collections import defaultdict
from html import escape

import pandas as pd

from .casebook_format import MAX_PACKAGE_BYTES
from .lab_notebook import KINDS, canonical, recent_experiments

BASE = "/research/casebook"
TITLE = "研究包与独立复核"


def _input(name, value):
    return f'<input type="hidden" name="{name}" value="{escape(value, quote=True)}">'


def _table(headers, body, caption, *, css="lab-table"):
    head = "".join(f'<th scope="col">{field}</th>' for field in headers)
    rows = "".join('<tr>' + ''.join(f'<td>{cell}</td>' for cell in row) + '</tr>' for row in body)
    return (f'<div class="lab-scroll" role="region" aria-label="{caption}" tabindex="0"><table class="{css}">'
            f'<caption>{caption}</caption><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>')


def _selection(app, refs, page):
    records, more = recent_experiments(app, page, size=12)
    if not records and page == 1:
        return ('<section class="lab-card"><h2>从实验档案创建研究包</h2><p>当前工作区还没有实验。'
                '<a href="/research/screener">运行横截面筛选</a>后，就能选择需要带走的档案。</p></section>')
    visible = {item['experiment_ref'] for item in records}
    selected = set(refs)
    other_pages = ''.join(_input('ref', ref) for ref in refs if ref not in visible)
    options = []
    for item in records:
        ref = item['experiment_ref']
        name = KINDS[item['kind']]
        choice = (f'<label><span><input type="checkbox" name="ref" value="{ref}"'
                  f'{" checked" if ref in selected else ""}> {name} · <code>{ref[:12]}</code></span></label>')
        options.append((choice, escape(item['created'][:19].replace('T', ' ')),
                        f'<a href="/research/notebook?ref={ref}" aria-label="查看{name} {ref[:12]} 的档案">查看档案</a>'))
    nav = ((f'<button name="page" value="{page-1}">上一页</button>' if page > 1 else '') +
           (f'<button name="page" value="{page+1}">下一页</button>' if more else ''))
    table = _table(('选择实验', '归档时间 · UTC', '档案'), options, f'当前工作区的实验 · 第 {page} 页')
    return (f'<form class="lab-form" action="{BASE}" method="get"><h2>从实验档案创建研究包</h2>'
            '<p>勾选使用同一份冻结行情的实验。连同上游最多 12 份，每份实验上限 2 MB；行情上限 5000 条、4 MiB。</p>'
            f'{other_pages}{table}<div class="lab-actions"><button name="page" value="{page}">预览导出范围</button>{nav}</div></form>')


def _data_scope(snapshot):
    groups = defaultdict(list)
    for row in snapshot['observations']:
        groups[row['instrument']].append(row)
    classes = snapshot['provenance'].get('asset_classes') or {}
    coverage = []
    for asset, rows in sorted(groups.items()):
        times = [pd.Timestamp(row['timestamp']).tz_convert('UTC') for row in rows]
        sources = sorted({row['source'] + '（' + row['provider'] + '）' for row in rows})
        coverage.append((escape(asset), escape(classes.get(asset, 'UNKNOWN')), str(len(rows)),
                         min(times).date().isoformat(), max(times).date().isoformat(), escape('、'.join(sources))))
    provenance = snapshot['provenance']
    declaration = provenance.get('source_declaration') or provenance.get('source') or provenance.get('provider')
    label = escape(declaration) if declaration else '逐标的原始来源见下表'
    units = provenance.get('units') or {}
    source_details = escape(json.dumps({'provenance': provenance, 'limitations': snapshot['limitations']}, ensure_ascii=False, indent=2))
    return (f'<h3>整份冻结行情</h3><p><strong>{escape(snapshot["dataset_id"])}</strong> · {escape(snapshot["mode"])} · '
            f'{len(groups)} 个标的 · {len(snapshot["observations"])} 条观测。快照截止 {escape(snapshot["as_of"])}。</p>'
            f'<p>来源声明为「{label}」。价格币种 {escape(units.get("price_currency", "UNKNOWN"))}，'
            f'成交量单位 {escape(units.get("volume_unit", "UNKNOWN"))}，价格口径 {escape(provenance.get("adjustment", "UNKNOWN"))}。</p>'
            + '<p>每条记录保留开、高、低、收、量、观测和可用时间，以及源记录已有的成交额、行业、停牌状态和取得信息。</p>'
            + _table(('标的', '分类', '观测数', '首日 · UTC', '末日 · UTC', '来源（提供方）'), coverage, '随包带走的全部标的与日期')
            + f'<p class="lab-note">冻结行情指纹 <code>{snapshot["fingerprint"]}</code></p>'
              f'<details><summary>查看完整来源、单位与原始限制说明</summary><pre>{source_details}</pre></details>')


def _experiment_scope(package):
    selected = set(package['selected_refs'])
    sections = []
    for item in package['experiments']:
        ref, inputs = item['experiment_ref'], item['inputs']
        role = '所选实验' if ref in selected else '必要上游'
        parent = item.get('source_ref')
        source = f'<code>{parent}</code>' if parent else '独立归档'
        if 'holdings' in inputs:
            holdings = []
            for row in inputs['holdings']:
                entry = f'{escape(row["instrument"])} {row["weight_pct"]:g}%'
                if 'shock_pct' in row:
                    entry += f'（情景 {row["shock_pct"]:g}%）'
                holdings.append(entry)
            holdings.append(f'现金 {inputs["cash_pct"]:g}%')
            positions = '<p>持仓与现金为' + '、'.join(holdings) + '。</p>'
        else:
            universe = '、'.join(map(escape, inputs.get('instruments') or [])) or '当时可见的全部标的'
            positions = f'<p>筛选范围为{universe}。</p>'
        raw_inputs = escape(json.dumps(inputs, ensure_ascii=False, indent=2))
        sections.append(f'<div class="lab-card"><h3>{role} · {KINDS[item["kind"]]}</h3>'
                        f'<p>研究截止 {escape(inputs["as_of"])} · {escape(str(item["result"].get("method_version", "未记录方法版本")))}</p>{positions}'
                        f'<p class="lab-note">档案 <code>{ref}</code><br>直接来源 {source}</p>'
                        f'<details><summary>查看此档案随包携带的全部输入</summary><pre>{raw_inputs}</pre></details></div>')
    return ''.join(sections)


def _preview(app, package):
    selected, total = package['selected_refs'], len(package['experiments'])
    params = ''.join(_input('refs', ref) for ref in selected)
    return (f'<section class="lab-results" id="case-preview"><h2>核对将带走的内容</h2>'
            f'<p>{len(selected)} 份所选实验、{total-len(selected)} 份必要上游，以及它们使用的 1 份完整快照。'
            '文件会保留原始行情、来源声明、筛选参数、持仓和逐项结果。取得文件的人可以读取这些数据。'
            '行情涵盖整份快照，可能包括本次研究截止之后的观测。</p>'
            f'{_data_scope(package["snapshot"])}<h3>随包实验与来源关系</h3>{_experiment_scope(package)}'
            f'<form method="post" action="{BASE}" class="lab-form">{_input("_csrf", app.csrf_token)}'
            f'{_input("preview_sha256", package["package_sha256"])}{params}'
            '<label><span><input type="checkbox" name="include_snapshot" value="true" required> '
            '我确认导出上面列出的完整行情、原始来源和实验内容。</span></label>'
            '<div class="lab-actions"><button name="action" value="export">下载研究包 JSON</button></div></form></section>')


def _receipt(receipt):
    if receipt is None:
        return ''
    match = receipt['status'] == 'MATCH'
    restored = 'restored_refs' in receipt
    heading = '研究包已导入' if restored else ('独立复核一致' if match else '独立复核发现差异')
    message = ('可在<a href="/research/notebook">研究实验档案</a>中查看已导入的实验。' if restored else
               '本次复核只读取文件。可在下方确认将这些实验导入当前工作区。' if match else
               '复核已完成。请检查每项指纹和指标差异，从来源工作区重新取得要导入的研究包。')
    sections = []
    for row in receipt['experiments']:
        label = '一致' if row['status'] == 'MATCH' else '有差异'
        hashes = [('档案结果', row['archived_sha256']), ('本机复算结果', row['recomputed_sha256'])]
        if row['record_sha256'] != row['experiment_ref']:
            hashes.append(('文件中的实际档案内容', row['record_sha256']))
        details = ''.join(f'<div><dt>{name}</dt><dd><code>{value}</code></dd></div>' for name, value in hashes)
        changes = row['differences']
        diff = ''
        if changes['items']:
            diff_rows = [(' / '.join(map(escape, d['field'])), {'changed':'变更', 'added':'新增', 'removed':'移除'}[d['change']],
                          escape(canonical(d['before'])), escape(canonical(d['after']))) for d in changes['items']]
            diff = _table(('字段', '变化', '档案原值', '本机复算值'), diff_rows, '逐字段差异')
            if changes['truncated']:
                diff += '<p class="lab-note">这里只列出部分字段差异。</p>'
        sections.append(f'<section class="lab-card"><h3>{KINDS[row["kind"]]} · {label}（{row["status"]}）</h3>'
                        f'<p class="lab-note">实验指纹 <code>{row["experiment_ref"]}</code></p>'
                        f'<dl class="lab-facts">{details}</dl>{diff}</section>')
    fingerprint_rows = [(label, f'<code>{receipt[a]}</code>', f'<code>{receipt[b]}</code>') for label, a, b in
                        [('研究包', 'package_sha256', 'recomputed_package_sha256'), ('冻结行情', 'snapshot_ref', 'recomputed_snapshot_ref')]]
    return (f'<section class="lab-results" id="case-receipt"><h2>{heading}</h2><p role="status">{message}</p>'
            + _table(('对象', '文件声明指纹', '实际内容指纹'), fingerprint_rows, 'SHA-256 内容校验',
                     css='lab-table casebook-fingerprints')
            + ''.join(sections) + '</section>')


def _file_form(app, document, receipt):
    restore = reviewed = ''
    if receipt and receipt['status'] == 'MATCH' and 'restored_refs' not in receipt:
        reviewed = _input('reviewed_sha256', receipt['recomputed_package_sha256'])
        count = len(receipt['experiments'])
        restore = f'<button name="action" value="restore" data-case-restore>确认导入已复核的 {count} 份实验</button>'
    return (f'<form method="post" action="{BASE}" class="lab-form" id="case-import"><h2>在当前工作区复核文件</h2>'
            f'{_input("_csrf", app.csrf_token)}{reviewed}'
            '<p id="case-file-help">选取本机研究包或粘贴完整 JSON。文件上限 8 MiB，复核在本机使用包内行情重新计算每份结果。</p>'
            '<label hidden data-case-file-label>选择本机研究包<input type="file" accept=".json,application/json,application/vnd.finathink.case+json" data-case-file></label>'
            '<details open data-case-manual><summary>粘贴或查看研究包内容</summary><label for="case-json">研究包 JSON</label>'
            f'<textarea id="case-json" name="package" required rows="5" maxlength="{MAX_PACKAGE_BYTES}" '
            f'spellcheck="false" aria-describedby="case-file-help">{escape(document, quote=False)}</textarea></details>'
            '<p role="status" aria-live="polite" data-case-file-status></p>'
            '<button type="button" hidden data-case-file-undo>撤回文件选择</button>'
            f'<div class="lab-actions"><button name="action" value="verify">独立复核研究包</button>{restore}</div></form>')


def page(app, *, refs=(), current=1, package=None, document='', receipt=None):
    selection = _selection(app, refs, current)
    file_form = _file_form(app, document, receipt)
    actions = file_form + selection if receipt else selection + file_form
    body = (f'<article class="lab-page"><header class="lab-intro"><h1>{TITLE}</h1>'
            '<p>把一项研究及其冻结行情带到另一台电脑，逐项核对结果指纹，再决定是否导入。</p></header>'
            + _receipt(receipt) + (_preview(app, package) if package is not None else '') + actions + '</article>')
    return app.render_shell(BASE, TITLE, body, styles=("/assets/research-labs.css",), scripts=("/assets/casebook.js",))
