"""Native, keyboard-accessible forms for optional first-report trials."""
import html
import json
import secrets
import sqlite3

from . import __version__
from .trial_receipts import BLOCKERS, EDITS, validate_receipt

BASE = "/start/trial"


def _page(app, content):
    inspector = app._inspector("回执中会有什么", {
        "参与记录": "发行版本、匿名参与编号和尝试编号",
        "试用经过": "阻断原因、维护者是否改过数据或代码",
        "完成报告": "本机核验的数据模式和发布指纹",
    })
    return app.render_shell(BASE, "自愿记录首份报告试用", content, inspector=inspector,
                            eyebrow="首份研究报告")


def _hidden(name, value):
    return f'<input type="hidden" name="{name}" value="{html.escape(value, quote=True)}">'


def _options(options):
    return "".join(f'<option value="{key}">{label}</option>' for key, label in options.items())


def render_landing(app, participant, recent):
    previous = ""
    if recent:
        entries = []
        for row in recent:
            if row["receipt"]:
                outcome = validate_receipt(json.loads(row["receipt"]))["outcome"]
                label = "已记录阻断" if outcome == "blocked" else "已记录完成"
            else:
                label = "进行中"
            if row["kind"] == "automation":
                label = "自动化验证 · " + label
            trial = html.escape(row["attempt"], quote=True)
            participant_label = html.escape(row["participant"])
            version = html.escape(row["release"])
            entries.append(f'<li><a href="{BASE}?trial={trial}">{label} · v{version} · 参与编号 {participant_label}</a></li>')
        previous = f'<section class="section"><h2>本机最近的尝试</h2><ul>{"".join(entries)}</ul></section>'
    return _page(app,
        '<header><h1>自愿记录首份报告试用</h1>'
        '<p>从安装到打开首份完整报告，你可以记录顺利完成的步骤，也可以记录卡住的位置。'
        '记录保存在本机。下载 JSON 后，由你决定是否将它交给邀请你试用的人。</p>'
        '<p><a href="/start">直接使用首跑指南</a></p></header>'
        f'{previous}<section class="section"><h2>开始一次尝试</h2>'
        '<p>每位试用者使用一个随机参与编号。再次试用、更换电脑或已经记录过安装阻断时，沿用原编号。</p>'
        f'<form method="post" action="{BASE}/enroll">'
        f'{_hidden("_csrf", app.csrf_token)}{_hidden("trial", secrets.token_hex(16))}{_hidden("kind", "human")}'
        '<p><label for="trial-participant">匿名参与编号</label><br>'
        f'<input id="trial-participant" name="participant" value="{html.escape(participant, quote=True)}" '
        'required pattern="[0-9a-f]{32}" maxlength="32" size="32" autocomplete="off" spellcheck="false"></p>'
        '<p><label><input type="checkbox" name="consent" value="yes" required> '
        '我本人自愿参加，并同意在本机保存这次匿名试用记录。</label></p>'
        '<button type="submit">同意并开始试用</button></form></section>')


def render_attempt(app, row):
    attempt = html.escape(row["attempt"], quote=True)
    participant = html.escape(row["participant"], quote=True)
    origin = '<p>自动化验证回执，单独统计。</p>' if row["kind"] == "automation" else ""
    version = html.escape(row["release"])
    header = ('<header><h1>首份报告试用记录</h1>'
              f'<p>试用版本 v{version} · 匿名参与编号 '
              f'<code style="overflow-wrap:anywhere">{participant}</code></p>{origin}</header>')
    if row["receipt"]:
        receipt = validate_receipt(json.loads(row["receipt"]))
        if receipt["outcome"] == "blocked":
            headline = "已记录本次阻断"
            detail = BLOCKERS[receipt["blocker"]]
        else:
            headline = "已记录报告完成"
            detail = f'记录时，应用已核验本次任务发布的完整报告。数据模式为 {receipt["data_mode"]}。'
        return _page(app, header + f'<section class="section"><h2>{headline}</h2><p>{detail}</p>'
                     f'<p>维护者手工改动：{EDITS[receipt["maintainer_edits"]]}。</p>'
                     f'<p><a download="finathink-trial-{attempt}.json" href="{BASE}/receipt/{attempt}.json">'
                     '下载本次匿名回执 JSON</a></p>'
                     f'<p><a download="finathink-trial-history-{attempt}.json" href="{BASE}/history/{attempt}.json">'
                     '下载本参与编号在此版本的全部已记录结果</a></p>'
                     '<p>分享时可使用全部结果，连同之前下载的安装阻断文件一起核对。'
                     '回执不含研究问题、原始数据、账号或本机路径。</p>'
                     f'<p><a href="{BASE}?participant={participant}">使用同一编号开始新尝试</a>'
                     f' · <a href="{BASE}">查看本机尝试</a></p></section>')

    start = f"/start?trial={attempt}"
    report = ""
    current = row["release"] == __version__
    if current and row["job_id"]:
        start += "&amp;job=" + html.escape(row["job_id"], quote=True)
        try:
            job = app.research_service.get_job(row["job_id"])
            if job["report_status"] == "AVAILABLE" and job["report_url"]:
                report = f'<p><a href="{html.escape(job["report_url"], quote=True)}">打开本次完整报告</a></p>'
        except (KeyError, ValueError, OSError, TypeError, sqlite3.Error):
            pass  # Keep the blocker form available even if the research store is damaged.
    complete = ('<button type="submit" name="outcome" value="report-opened">'
                '我已打开完整报告，保存完成结果</button>') if report else ""
    if current:
        guide = ('<h2>开始或继续研究</h2>'
                 f'<p><a href="{start}">进入本次首跑指南</a></p>{report}'
                 '<p>从这里生成报告后，回到本页记录结果。如果卡住，也可以直接记录原因。</p>')
    else:
        guide = (f'<h2>旧版本的未完成尝试</h2><p>这次尝试始于 v{version}。'
                 '你可以保留为未完成，或在下方保存当时实际遇到的阻断。</p>'
                 f'<p><a href="{BASE}?participant={participant}">沿用此参与编号开始 v{__version__} 的尝试</a></p>')
    return _page(app, header +
        f'<section class="section">{guide}</section>'
        '<section class="section"><h2>记录本次结果</h2>'
        f'<form method="post" action="{BASE}/finish">{_hidden("_csrf", app.csrf_token)}{_hidden("trial", row["attempt"])}'
        '<p><label for="trial-edit">从安装到这次结果，维护者是否为你手工修改过数据或代码？</label><br>'
        '<select id="trial-edit" name="maintainer_edits" required><option value="">请选择</option>'
        f'{_options(EDITS)}</select></p>'
        '<p><label for="trial-blocker">遇到的阻断</label><br>'
        '<select id="trial-blocker" name="blocker"><option value="">顺利完成时留空</option>'
        f'{_options(BLOCKERS)}</select></p>'
        f'{complete} <button type="submit" name="outcome" value="blocked">保存阻断原因</button>'
        f'</form><p><a href="{BASE}?trial={attempt}">重新查看本次状态</a></p></section>')


def render_error(app, message, attempt=None):
    target = BASE + ("?trial=" + html.escape(attempt, quote=True) if attempt else "")
    return _page(app, '<h1>请检查试用记录</h1>'
                 f'<p role="alert">{html.escape(message)}</p><p><a href="{target}">返回试用记录</a></p>')
