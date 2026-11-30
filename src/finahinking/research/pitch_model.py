"""One explicitly authorized proposal, with only the question and a bounded grammar on the wire."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from .credentials import LocalProviderCredentialStore
from .lab_notebook import _scope, canonical, digest
from .model_access_channels import CHANNELS, _loopback
from .pitch_factors import MECHANISMS, WINDOWS, PitchError, candidate_specs
from .provider_adapters import _response_parts
from .provider_transport import ProviderHttpTransport

LOCAL = "local:qwen"
_SCHEMA = {"type": "object", "properties": {
    "mechanism": {"type": "string", "enum": list(MECHANISMS)},
    "window": {"type": "integer", "enum": list(WINDOWS)}},
    "required": ["mechanism", "window"], "additionalProperties": False}
_INSTRUCTION = ("Pick one testable daily price mechanism for the research question. "
                "reversal tests a short-term rebound, momentum tests persistence, low_vol tests stable returns. "
                "Reply only with one JSON object: mechanism (reversal, momentum or low_vol), "
                "window (3, 5, 10 or 20). No assets, advice or performance estimates.")


def channels(app):
    result = {}
    folder = Path(os.environ.get("OLLAMA_MODELS") or (Path.home() / ".ollama" / "models"))
    if (folder / "manifests/registry.ollama.ai/library/qwen2.5/0.5b").is_file():
        result[LOCAL] = "本机 Qwen · 仅在这台电脑运行"
    if not app.config.offline:
        for cfg in app._provider_configs.current_configs():
            if cfg.enabled and cfg.adapter_kind != "offline" and cfg.endpoint:
                result[cfg.provider_id] = f"{cfg.provider_id} · {cfg.model_for_role('research')} · {urlsplit(cfg.endpoint).hostname}"
    return result


def _call(app, key, question):
    cfg = None
    if key == LOCAL:
        channel = CHANNELS["local-openai"]
        model = channel.model
        code, tags = _loopback("GET", "/api/tags")
        if code != 200 or not any(row.get("name") == model and row.get("digest") == channel.manifest
                                  for row in tags.get("models", ()) if isinstance(row, dict)):
            raise PitchError("本机 Qwen 权重尚未就绪，请启动已安装的模型，或继续使用本地规则。", 409)
    else:
        cfg = next((c for c in app._provider_configs.current_configs() if c.provider_id == key), None)
        if app.config.offline or cfg is None or not cfg.enabled or not cfg.endpoint or cfg.adapter_kind == "offline":
            raise PitchError("模型连接已改变，请刷新页面重新选择。", 409)
        model = cfg.model_for_role("research")
    response_format = ({"type": "json_schema", "json_schema": {"name": "factor_proposal", "strict": True, "schema": _SCHEMA}}
                       if key == LOCAL else {"type": "json_object"})
    wire = {"model": model, "messages": [{"role": "system", "content": _INSTRUCTION},
                                         {"role": "user", "content": question}],
            "stream": False, "response_format": response_format}
    if cfg is None:
        status, result = _loopback("POST", "/v1/chat/completions", {**wire, "temperature": 0, "max_tokens": 96})
    else:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if cfg.credential_ref:
            store = app._diagnostic_provider_credentials or LocalProviderCredentialStore()
            try:
                key_value = store.resolve(cfg.credential_ref)
            except (ValueError, KeyError, OSError, RuntimeError):
                raise PitchError("当前模型凭据不可用，请在模型连接中更新后再运行。", 409) from None
            if not isinstance(key_value, str) or not key_value or key_value in question:
                raise PitchError("无法使用当前凭据和问题，请检查模型连接。", 409)
            headers["Authorization"] = "Bearer " + key_value
        transport = app._diagnostic_provider_transport or ProviderHttpTransport()
        cap = "max_completion_tokens" if urlsplit(cfg.endpoint).hostname == "api.openai.com" else "max_tokens"
        response = transport.request("POST", cfg.endpoint, headers=headers, json={**wire, cap: 192}, timeout=20)
        status, result = _response_parts(response)
    if status != 200:
        raise PitchError(f"模型返回 HTTP {status}。本次没有生成候选，可以改用本地规则继续。", 502)
    if not isinstance(result, dict) or not isinstance(result.get("choices"), list) or len(result["choices"]) != 1:
        raise PitchError("模型回复缺少完整候选，未纳入研究。", 422)
    choice = result["choices"][0]
    msg = choice.get("message") if isinstance(choice, dict) and choice.get("finish_reason") == "stop" else None
    raw = msg.get("content") if isinstance(msg, dict) and not msg.get("tool_calls") else None
    if not isinstance(raw, str) or len(raw) > 512:
        raise PitchError("模型回复缺少完整候选，未纳入研究。", 422)
    try:
        answer = json.loads(raw)
        first = candidate_specs([answer])[0]
    except (ValueError, TypeError, RecursionError):
        raise PitchError("模型提出了未登记的机制或窗口。未经校验的回复未进入计算。", 422) from None
    return {"mechanism": first["mechanism"], "window": first["window"], "provider": key, "model": model,
            "response_ref": digest(answer), "question_ref": digest(question)}


def propose(app, key, question, snapshot_ref, identity, allow):
    if allow not in (True, "true", "on") or key not in channels(app):
        raise PitchError("请先选择可用模型，并确认将上面的研究问题用于一次模型调用。", 403)
    if not isinstance(identity, str) or not re.fullmatch(r"[a-f0-9]{32}", identity):
        raise PitchError("请刷新页面取得一次性调用标识。")
    scope, binding = _scope(app), digest([question, snapshot_ref, key, channels(app)[key]])
    queue = app.research_service.queue
    with queue._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS pitch_model_requests (
                   scope TEXT NOT NULL, id TEXT NOT NULL, binding TEXT NOT NULL, result TEXT,
                   PRIMARY KEY(scope,id))""")
        prior = db.execute("SELECT binding,result FROM pitch_model_requests WHERE scope=? AND id=?",
                           (scope, identity)).fetchone()
        if prior:
            if prior["binding"] != binding or prior["result"] is None:
                raise PitchError("这次模型请求已提交，请等待结果或重新打开研究。", 409)
            result = json.loads(prior["result"])
            if "error" in result:
                raise PitchError(result["error"], result["status"])
            return result
        db.execute("INSERT INTO pitch_model_requests VALUES (?,?,?,NULL)", (scope, identity, binding))
    try:
        result = _call(app, key, question)
    except PitchError as exc:
        result = {"error": str(exc), "status": exc.status}
    except (OSError, TimeoutError, RuntimeError, ValueError, TypeError, KeyError):
        result = {"error": "未能完整收到模型回复。可以改用本地规则，或重新授权一次模型调用。", "status": 502}
    with queue._connect() as db:
        db.execute("UPDATE pitch_model_requests SET result=? WHERE scope=? AND id=? AND binding=?",
                   (canonical(result), scope, identity, binding))
    if "error" in result:
        raise PitchError(result["error"], result["status"])
    return result
