"""Native forms and JSON routes for scoped model authorizations."""
from __future__ import annotations

import sqlite3
from html import escape
from urllib.parse import urlencode
from uuid import uuid4

from .contracts import stable_digest
from .lab_snapshot_picker import snapshot_choices
from .model_access import SYNTHETIC, AccessError, preview, submit
from .model_access_channels import CHANNELS, STATUS_TEXT
from .model_access_window import LIMITATIONS, STATEMENTS, TASKS

BASE = "/research/model-access"
API = "/api" + BASE
HTML = "text/html; charset=utf-8"
JSON = "application/json"
_DIRECTIONS = {"UP": "上涨", "DOWN": "下跌", "FLAT": "持平"}


def _h(value):
    return escape(str(value), quote=True)


def _hidden(name, value):
    return f'<input type="hidden" name="{_h(name)}" value="{_h(value)}">'


def _receipt(row):
    comparison = ""
    if "model_direction" in row:
        comparison = (f'<p>模型回答 <strong>{_DIRECTIONS[row["model_direction"]]}</strong> · '
                      f'行情核对 <strong>{_DIRECTIONS[row["source_direction"]]}</strong></p>')
    if "model_explanation" in row:
        answer = row["model_explanation"]
        labels = {"statement": "解释", "return_pct": "区间涨跌", "drawdown_pct": "最大回撤",
                  "return_refs": "起止引用", "drawdown_refs": "峰谷引用", "limitation": "局限"}
        checks = " · ".join(f'{label}{"通过" if row["window_checks"][key] else "不符"}' for key, label in labels.items())
        comparison = (f'<h4>模型选出的窗口解释</h4><p>{_h(STATEMENTS[answer["statement"]])}</p>'
                      f'<p>模型引用 {" → ".join(answer["return_refs"])}，给出区间涨跌 {_h(answer["return_pct"])}%。'
                      f'模型引用 {" → ".join(answer["drawdown_refs"])}，给出最大回撤 {_h(answer["drawdown_pct"])}%。</p>'
                      f'<p>模型选出的局限 · {_h(LIMITATIONS[answer["limitation"]])}</p>'
                      f'<p><strong>逐项核对</strong> {_h(checks)}</p>')
    sent = {True: "已发出", False: "未发出", None: "发送结果待核实"}[row["inference_post_dispatched"]]
    facts = [("来源", CHANNELS[row["channel"]].label), ("操作", "匿名连通检查" if row["action"] == "probe" else "一次模型推理"),
             ("推理 POST", sent),
             ("HTTP 响应", row["http_status"] or "未收到"), ("官方账户鉴权", "已通过" if row["official_account_verified"] else "未核验"),
             ("推理完成", "是" if row["inference_completed"] else "尚未证实")]
    if row.get("instrument"):
        facts.extend([("任务", TASKS[row["task"]]), ("标的", row["instrument"]), ("数据模式", row["data_mode"]),
                      ("研究截止", row["as_of"]), ("有效时间上限", row["effective_as_of"])])
    for i, step in enumerate(row["wire_requests"], 1):
        facts.append((f"实际请求 {i}", f'{step["method"]} {step["url"]} · HTTP {step["http_status"] or "待确认"}'))
    if row.get("requested_model"):
        facts.append(("请求模型", row["requested_model"]))
        facts.append(("输出协议", f'{row["adapter_kind"]} · {row["output_format"]}'))
    if row.get("reported_model"):
        facts.append(("返回模型", row["reported_model"]))
    if row.get("usage"):
        usage = row["usage"]
        counts = (f'输入 {usage.get("prompt_tokens", "未知")}，输出 {usage.get("completion_tokens", "未知")}，'
                  f'合计 {usage.get("total_tokens", "未知")}')
        facts.append(("提供方报告的 token 数", counts))
    for key, label in (("evidence_digest", "研究材料指纹"), ("manifest_sha256", "本机清单 SHA-256"),
                       ("weight_sha256", "清单登记的权重 SHA-256"), ("answer_sha256", "回答 SHA-256")):
        if row.get(key):
            facts.append((label, row[key]))
    details = "".join(f"<dt>{_h(k)}</dt><dd>{_h(v)}</dd>" for k, v in facts)
    state = STATUS_TEXT[row["status"]]
    stamp = row["created_at"]
    return (f'<article class="lab-card card" data-model-status="{_h(row["status"])}"><h3>{_h(state)}</h3>'
            f'<time datetime="{_h(stamp)}">{_h(stamp[:19].replace("T", " "))} UTC</time>'
            f'{comparison}<details><summary>查看调用凭据</summary><dl>{details}</dl></details></article>')


def _form(token, view, *, remote):
    evidence = view["evidence"]
    common = (_hidden("_csrf", token) + _hidden("action", "run") + _hidden("authorized", "true")
              + _hidden("request_id", uuid4().hex) + "".join(_hidden(k, evidence[k]) for k in
                                                            ("snapshot_ref", "instrument", "evidence_digest", "task", "as_of")))
    options = "".join(f'<option value="{_h(ch["id"])}">{_h(ch["label"])} · {_h(ch["model"])}</option>'
                      for ch in view["channels"] if (ch["execution"] == "OFFICIAL_HOSTED") == remote)
    label = "官方通道" if remote else "本机通道"
    name = "official" if remote else "local"
    consent = ('<label><input type="checkbox" name="allow_remote" value="true" required> '
               '同意将上方所选标的、行情和本次任务指标发送到所选官方端点，使用该账户额度。</label>' if remote else "")
    button = "授权并请求官方模型" if remote else "运行一次本机推理"
    disabled = " disabled" if remote and not view["online"] else ""
    return (f'<form method="post" action="{BASE}" class="form-grid lab-form">{common}'
            f'<label for="model-channel-{name}">{label}</label><select id="model-channel-{name}" '
            f'name="channel">{options}</select>{consent}<button type="submit"{disabled}>{button}</button></form>')


def _snapshot_picker(app, material, assets, cutoff):
    current = material["snapshot_ref"]
    option_data = [(SYNTHETIC, "公开合成行情 · SYNTH、SYNTH-B")]
    choices, note = snapshot_choices(app)
    for item in choices:
        ref = item["snapshot_ref"]
        option_data.append((ref, f'{item["as_of"][:10]} · {", ".join(item["instruments"][:3])} · {ref[:10]}'))
    if all(ref != current for ref, _ in option_data):
        option_data.append((current, f'{material["instrument"]} · {current[:10]}'))
    options = "".join(f'<option value="{_h(ref)}"{" selected" if ref == current else ""}>{_h(label)}</option>'
                      for ref, label in option_data)
    task_input = _hidden("task", material["task"])
    cutoff_input = _hidden("as_of", cutoff)
    choose = (f'<form method="get" action="{BASE}" class="form-grid lab-form">{task_input}{cutoff_input}<label for="model-source">行情来源</label>'
              f'<select id="model-source" name="snapshot_ref">{options}</select><button type="submit" '
              'class="button-secondary">预览所选行情</button></form>')
    if note:
        choose += (f'<p class="lab-note">{_h(note)}</p><details><summary>按指纹读取其他快照</summary>'
                   f'<form method="get" action="{BASE}" class="lab-form">{task_input}{cutoff_input}'
                   '<label>快照完整指纹<input name="snapshot_ref" pattern="[0-9a-f]{64}" minlength="64" maxlength="64" '
                   'required></label><button type="submit">读取快照</button></form></details>')
    if len(assets) > 1:
        asset_options = "".join(f'<option{" selected" if a == material["instrument"] else ""}>{_h(a)}</option>'
                                for a in assets)
        choose += (f'<form method="get" action="{BASE}" class="form-grid lab-form">{task_input}{cutoff_input}{_hidden("snapshot_ref", current)}'
                   '<label for="model-symbol">快照中的标的</label><select name="instrument" id="model-symbol">'
                   f'{asset_options}</select><button class="button-secondary">预览该标的</button></form>')
    tasks = "".join(f'<option value="{key}"{" selected" if key == material["task"] else ""}>{label}</option>'
                    for key, label in TASKS.items())
    return (choose + f'<form method="get" action="{BASE}" class="form-grid lab-form">{_hidden("snapshot_ref", current)}'
            f'{_hidden("instrument", material["instrument"])}<label for="model-task">研究任务</label>'
            f'<select id="model-task" name="task">{tasks}</select><label for="model-cutoff">研究截止时点</label>'
            f'<input id="model-cutoff" name="as_of" maxlength="48" value="{_h(cutoff)}" '
            'placeholder="留空使用快照截止时点"><button type="submit">预览任务材料</button></form>')


def _page(app, view, result=None):
    e = view["evidence"]
    source = {"PUBLIC_SYNTHETIC": "公开合成行情", "FROZEN_SNAPSHOT": "已冻结快照"}[e["source"]]
    mode = {"SAMPLE": "合成样例", "SYNTHETIC": "合成", "CAPTURED": "已采集", "LIVE": "实时采集", "PAPER": "纸面"}.get(e["data_mode"], e["data_mode"])
    rows = "".join(f'<tr><th scope="row">{_h(item.get("ref", i))}</th><td>{_h(item["timestamp"])}</td><td>{_h(item["available_at"])}</td>'
                   f'<td>{_h(item["close"])}</td></tr>' for i, item in enumerate(e["observations"], 1))
    task_desc = "<p>模型判断最近两条收盘价的方向，Finathink 校验回答。</p>"
    caption = "本次比较的两条行情"
    if e["task"] == "window-explanation":
        facts = e["window_facts"]
        caption = "本次解释的价格窗口"
        task_desc = (f'<p>窗口包含截至研究时点最近的 {len(e["observations"])} 条可用收盘价，最多 8 条。'
                     f'按 {" → ".join(facts["return_refs"])} 计算，区间涨跌为 <strong>{facts["return_pct"]}%</strong>。'
                     f'窗口内最大收盘价回撤为 <strong>{facts["drawdown_pct"]}%</strong>，'
                     f'峰谷引用为 {" → ".join(facts["drawdown_refs"])}。</p>'
                     '<p>回撤按此前最高收盘价计，出现相同最大回撤时取最先完成的区间。百分比保留四位小数，方向按原价判断。无回撤时峰谷记为 NONE。'
                     '模型读取这些指标，从定性描述中选择解释与局限，并返回数值和证据行供系统逐项核对。</p>')
    price_unit = "未声明币种" if e["price_currency"] == "UNKNOWN" else e["price_currency"]
    results = ('<section class="lab-card card" aria-labelledby="model-result-title"><h2 id="model-result-title">'
               '本次回执</h2>' + _receipt(result) + '</section>') if result else ""
    recent = "".join(_receipt(r) for r in view["history"] if not result or result["request_id"] != r["request_id"])
    recent = recent or "<p>暂无其他调用记录。</p>"
    probe_fields = "".join(_hidden(k, v) for k, v in {
        "_csrf": app.csrf_token, "authorized": "true", "action": "probe",
        "return_snapshot_ref": e["snapshot_ref"], "return_instrument": e["instrument"],
        "return_task": e["task"], "return_as_of": e["as_of"],
    }.items())
    official_state = "当前允许显式官方请求。" if view["online"] else (
        "当前为离线模式。如需官方网络请求，以 FINAHINKING_OFFLINE=0 启动 Finathink。")
    disabled = "" if view["online"] else " disabled"
    query = urlencode({"snapshot_ref": e["snapshot_ref"]}) if e["source"] == "FROZEN_SNAPSHOT" else ""
    workbench = "/research/model-workbench" + ("?" + query if query else "")
    markup = (
        '<article class="lab-page" data-model-access><header class="lab-intro"><h1>模型接入</h1>'
        '<p>选择一只标的，比较两点收盘价或解释一段行情的涨跌与回撤，核对模型引用的证据。</p></header>'
        f'{results}<section class="lab-card card" aria-labelledby="model-material"><h2 id="model-material">研究材料</h2>'
        f'{_snapshot_picker(app, e, view["instruments"], view["cutoff_input"])}<h3>{_h(e["instrument"])} · {_h(source)}</h3>'
        f'<p>数据模式为{_h(mode)}，研究截止于 {_h(e["as_of"])}，材料的有效时间上限为 {_h(e["effective_as_of"])}。</p>'
        f'<h3>{TASKS[e["task"]]}</h3>{task_desc}<div class="lab-table-wrap table-scroll"><table><caption>{caption}</caption>'
        f'<thead><tr><th scope="col">引用</th><th scope="col">行情时间</th><th scope="col">可用时间</th><th scope="col">收盘价（{_h(price_unit)}）</th></tr></thead>'
        f'<tbody>{rows}</tbody></table></div><details><summary>冻结材料指纹</summary><code>{e["evidence_digest"]}</code></details>'
        '<a href="/research/data-intake">准备自己的行情快照</a></section>'
        '<section class="lab-card card" aria-labelledby="model-local"><h2 id="model-local">本机推理</h2>'
        '<p>选择模型后，Finathink 将研究材料发给本机 Ollama。这个通道免个人 API Key。</p>'
        f'{_form(app.csrf_token, view, remote=False)}<details><summary>首次使用本机模型</summary>'
        '<p>启动 Ollama，并在终端安装所需的公开权重。连接地址固定为 <code>127.0.0.1:11434</code>。</p>'
        '<pre><code>ollama pull qwen2.5:0.5b\nollama pull deepseek-r1:1.5b</code></pre>'
        '<p>Qwen 权重约 398 MB，DeepSeek-R1-Distill-Qwen 权重约 1.1 GB。'
        '<a href="https://ollama.com/library/qwen2.5:0.5b">Qwen 模型卡</a> · '
        '<a href="https://ollama.com/library/deepseek-r1:1.5b">DeepSeek 蒸馏模型卡</a></p></details></section>'
        '<section class="lab-card card" aria-labelledby="model-hosted"><h2 id="model-hosted">官方托管模型</h2>'
        f'<p>{official_state} 匿名检查只访问模型列表。账户鉴权在官方模型实际返回完整回答后单独记录。</p>'
        '<details><summary>配置官方 API</summary><p>在启动应用的进程环境中配置所选服务的 '
        '<code>OPENAI_API_KEY</code> 或 <code>DEEPSEEK_API_KEY</code>。可用 '
        '<code>FINATHINK_OPENAI_MODEL</code> 或 <code>FINATHINK_DEEPSEEK_MODEL</code> 指定账户可用的模型。</p>'
        '<p><a href="https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create">'
        'OpenAI 官方接口</a> · <a href="https://api-docs.deepseek.com/api/create-chat-completion/">DeepSeek 官方接口</a></p></details>'
        f'{_form(app.csrf_token, view, remote=True)}<form action="{BASE}" method="post" class="form-grid lab-form">'
        f'{probe_fields}{_hidden("request_id", uuid4().hex)}<label for="model-probe">检查官方端点</label>'
        '<select id="model-probe" name="channel"><option value="openai-official">OpenAI</option>'
        f'<option value="deepseek-official">DeepSeek</option></select><button type="submit" class="button-secondary"{disabled}>'
        '匿名检查连通性</button></form></section>'
        f'<section class="lab-card card" aria-label="最近回执"><h2>最近回执</h2>{recent}</section>'
        f'<a href="{_h(workbench)}">打开多角色研究台</a></article>')
    return app.render_shell(BASE, "模型接入", markup, styles=("/assets/research-labs.css",))


def route(app, method, clean, query, body):
    if clean not in (BASE, API) and not clean.startswith(API + "/"):
        return None
    api = clean != BASE
    try:
        if clean not in (BASE, API, API + "/run", API + "/probe"):
            raise AccessError("没有这项模型操作。", 404)
        scope = stable_digest([app.config.principal_id, app.config.session_id])
        if method == "GET" and clean in (BASE, API):
            if set(query) - {"snapshot_ref", "instrument", "as_of", "task"} or any(
                    not isinstance(v, list) or len(v) != 1 or not isinstance(v[0], str) for v in query.values()):
                raise AccessError("请从研究材料选择页打开快照和标的。")
            view = preview(app, query.get("snapshot_ref", [SYNTHETIC])[0],
                           query.get("instrument", [None])[0], task=query.get("task", ["price-direction"])[0],
                           as_of=query.get("as_of", [None])[0], scope=scope)
            return (200, JSON, view) if api else (200, HTML, _page(app, view))
        if method != "POST" or clean == API:
            raise AccessError("请使用页面列出的读取或提交操作。", 405)
        if app._data_write_guard(body):
            raise AccessError("本地页面授权已失效，请刷新后重试。", 403)
        if query:
            raise AccessError("请在表单中提交模型选择。")
        values = {k: v for k, v in body.items() if k != "_csrf"}
        action = clean.split("/")[-1] if api else values.pop("action", "")
        return_view = None
        if not api and action == "probe":
            return_view = preview(app, values.pop("return_snapshot_ref", SYNTHETIC),
                                  values.pop("return_instrument", None), task=values.pop("return_task", "price-direction"),
                                  as_of=values.pop("return_as_of", None), scope=scope)
        result = submit(app, action, values, scope=scope)
        if api:
            return 200, JSON, result
        view = return_view or preview(app, result.get("snapshot_ref") or SYNTHETIC, result.get("instrument"),
                                      task=result.get("task") or "price-direction", as_of=result.get("as_of"), scope=scope)
        return 200, HTML, _page(app, view, result)
    except (AccessError, ValueError, OSError, sqlite3.Error) as exc:
        status, message = 503, "暂时无法读取本地研究材料或保存调用回执。"
        if isinstance(exc, AccessError):
            status, message = exc.status, str(exc)
        elif isinstance(exc, ValueError):
            status, message = 422, "请检查所选模型、材料和本机配置。"
        if api:
            return status, JSON, {"error": message}
        failure = (f'<article class="lab-page"><h1>模型接入</h1><p role="alert">{_h(message)}</p>'
                   f'<a href="{BASE}">重新选择研究材料</a></article>')
        return status, HTML, app.render_shell(BASE, "模型接入", failure, styles=("/assets/research-labs.css",))
