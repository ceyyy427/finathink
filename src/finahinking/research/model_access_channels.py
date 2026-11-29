"""Fixed destinations for explicit, evidence-bound chat completions."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import time
from dataclasses import dataclass

from . import model_access_window as window
from .provider_config import _model_allowed
from .provider_transport import ProviderHttpTransport
from .transport_failures import ProviderTransportError


@dataclass(frozen=True)
class Channel:
    label: str
    model: str
    host: str = "127.0.0.1"
    manifest: str = ""
    weight: str = ""
    key_env: str = ""
    model_env: str = ""
    api_prefix: str = "/v1"
    adapter: str = "openai_compatible"

    @property
    def local(self):
        return bool(self.manifest)

    @property
    def output_format(self):
        return "json_object" if self.adapter == "deepseek_compatible" else "json_schema"

    def requested_model(self):
        model = os.environ.get(self.model_env, self.model) if self.model_env else self.model
        if not _model_allowed("openai_compatible", model) or model.casefold().startswith(("sk-", "sk_")):
            raise ValueError("请检查官方通道的模型标识。")
        return model

    def display_model(self):
        try:
            return self.requested_model()
        except ValueError:
            return "请检查模型配置"


# Upstream OCI manifest digests bind the exact GGUF model layers, including the
# DeepSeek distillation. A mutable local alias alone cannot establish weight identity.
CHANNELS = {
    "local-openai": Channel(
        "本机 Qwen · OpenAI 兼容协议", "qwen2.5:0.5b",
        manifest="a8b0c51577010a279d933d14c2a8ab4b268079d44c5c8830c0a93900f1827c67",
        weight="c5396e06af294bd101b30dce59131a76d2b773e76950acc870eda801d3ab0515",
    ),
    "local-deepseek": Channel(
        "本机 DeepSeek-R1 蒸馏模型", "deepseek-r1:1.5b",
        manifest="e0979632db5a88d1a53884cb2a941772d10ff5d055aabaa6801c4e36f3a6c2d7",
        weight="aabd4debf0c8f08881923f2c25fc0fdeed24435271c2b3e92c4af36704040dbc",
        adapter="deepseek_compatible",
    ),
    "openai-official": Channel(
        "OpenAI 官方 API", "gpt-4.1-mini", "api.openai.com",
        key_env="OPENAI_API_KEY", model_env="FINATHINK_OPENAI_MODEL",
    ),
    "deepseek-official": Channel(
        "DeepSeek 官方 API", "deepseek-flash", "api.deepseek.com",
        key_env="DEEPSEEK_API_KEY", model_env="FINATHINK_DEEPSEEK_MODEL", api_prefix="", adapter="deepseek_compatible",
    ),
}

STATUS_TEXT = {
    "MATCHED": "模型答案与冻结行情一致",
    "MISMATCH": "模型答案与冻结行情相反或不符",
    "ANSWER_INVALID": "模型返回的答案未通过格式核对",
    "PROTOCOL_INVALID": "响应未包含完整的模型回答",
    "RESPONSE_TOO_LARGE": "服务端响应超过读取上限",
    "MODEL_MISSING": "本机尚未安装所选模型",
    "WEIGHT_MISMATCH": "本机模型的权重版本与登记版本不符",
    "LOCAL_UNAVAILABLE": "无法连接本机 Ollama 服务",
    "OFFLINE": "当前工作区关闭了官方网络请求",
    "KEY_MISSING": "官方通道的环境变量尚未配置",
    "AUTH_REQUIRED": "端点要求认证，已收到 HTTP 401",
    "FORBIDDEN": "端点拒绝请求，已收到 HTTP 403",
    "RATE_LIMITED": "端点限流或额度受限，已收到 HTTP 429",
    "REDIRECT_REJECTED": "端点要求重定向，请求已结束",
    "HTTP_ERROR": "端点返回未成功的 HTTP 状态",
    "ENDPOINT_REACHED": "官方端点已回应匿名连通检查",
    "TRANSPORT": "网络或 TLS 连接失败",
    "TIMEOUT": "等待模型或网络响应超时",
    "PENDING": "请求已登记，最终响应待确认",
}

_ANSWER = {
    "type": "object", "properties": {"direction": {"type": "string", "enum": ["UP", "DOWN", "FLAT"]}},
    "required": ["direction"], "additionalProperties": False,
}
_INSTRUCTION = "判断收盘价变动方向。请只输出 JSON，direction 字段取 UP、DOWN 或 FLAT。"
_MAX_RESPONSE = 256 * 1024


def _loopback(method, path, payload=None):
    """No environment proxy, redirect handling, arbitrary host, or model pull."""
    connection = http.client.HTTPConnection("127.0.0.1", 11434, timeout=120)
    try:
        wire = json.dumps(payload, allow_nan=False).encode() if payload is not None else None
        connection.request(method, path, wire, {"Content-Type": "application/json"} if wire else {})
        response = connection.getresponse()
        if response.status != 200:
            return response.status, {}
        raw = response.read(_MAX_RESPONSE + 1)
        if len(raw) > _MAX_RESPONSE:
            raise ProviderTransportError("RESPONSE_TOO_LARGE")
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ProviderTransportError("NON_JSON")
        return response.status, result
    finally:
        connection.close()


def _probe(channel):
    """Send no bearer or material. A 401 still proves an authenticated TLS peer replied."""
    connection = http.client.HTTPSConnection(channel.host, timeout=12)
    try:
        connection.request("GET", channel.api_prefix + "/models", headers={"Accept": "application/json"})
        return connection.getresponse().status
    finally:
        connection.close()


def _http_status(code):
    if 300 <= code < 400:
        return "REDIRECT_REJECTED"
    return {401: "AUTH_REQUIRED", 403: "FORBIDDEN", 429: "RATE_LIMITED"}.get(code, "HTTP_ERROR")


def _attempt(receipt, stage, method, url):
    receipt["wire_requests"].append({"stage": stage, "method": method, "url": url, "http_status": None})
    receipt.update(method=method, url=url, http_status=None)
    if stage == "inference":
        receipt["inference_post_dispatched"] = None


def _received(receipt, code, *, tls):
    receipt["wire_requests"][-1]["http_status"] = code
    receipt.update(http_status=code, endpoint_reached=True, tls_verified=tls)
    if receipt["wire_requests"][-1]["stage"] == "inference":
        receipt["inference_post_dispatched"] = True


def _completion(channel, model, material, receipt):
    explain = material["task"] == "window-explanation"
    shape = {"type": "json_object"} if channel.output_format == "json_object" else {
        "type": "json_schema", "json_schema": {"name": "window_explanation" if explain else "comparison",
                                               "strict": True, "schema": window.SCHEMA if explain else _ANSWER},
    }
    if explain:
        query = {"instrument": material["instrument"], "observations": material["observations"],
                 "source_metrics": material["window_facts"]}
        content = json.dumps(query, ensure_ascii=False, allow_nan=False)
    else:
        prices = [row["close"] for row in material["observations"]]
        earlier, later = (str(int(price)) if price.is_integer() else repr(price) for price in prices)
        content = f"标的的收盘价先是 {earlier}，后来是 {later}。由前至后是上涨 (UP)、下跌 (DOWN) 或持平 (FLAT)？"
    cap = "max_completion_tokens" if channel.host == "api.openai.com" else "max_tokens"
    payload = {"model": model, "stream": False, cap: 512, "response_format": shape,
               "messages": [{"role": "system", "content": window.INSTRUCTION if explain else _INSTRUCTION},
                            {"role": "user", "content": content}]}
    if channel.local:
        payload["temperature"] = 0
        _attempt(receipt, "inference", "POST", "http://127.0.0.1:11434/v1/chat/completions")
        return _loopback("POST", "/v1/chat/completions", payload)
    key = os.environ.get(channel.key_env)
    if not key:
        return None, {}
    url = "https://" + channel.host + channel.api_prefix + "/chat/completions"
    _attempt(receipt, "inference", "POST", url)
    response = ProviderHttpTransport(max_response_bytes=_MAX_RESPONSE).request(
        "POST", url,
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"}, json=payload, timeout=30,
    )
    return response["status_code"], response["json"]


def _read_answer(channel, model, data, material, receipt):
    choices = data.get("choices") if isinstance(data, dict) else None
    reported = data.get("model") if isinstance(data, dict) else None
    if (not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict)
            or not _model_allowed("openai_compatible", reported) or reported.casefold().startswith(("sk-", "sk_"))
            or channel.local and reported != model):
        return "PROTOCOL_INVALID"
    choice = choices[0]
    message = choice.get("message")
    if not isinstance(message, dict) or message.get("role") != "assistant":
        return "PROTOCOL_INVALID"
    answer = message.get("content")
    if not isinstance(answer, str) or not answer.strip() or choice.get("finish_reason") != "stop":
        return "PROTOCOL_INVALID"
    receipt.update(reported_model=reported, answer_sha256=hashlib.sha256(answer.encode()).hexdigest(),
                   inference_completed=True, official_account_verified=not channel.local)
    usage = data.get("usage")
    if isinstance(usage, dict):
        receipt["usage"] = {key: usage[key] for key in ("prompt_tokens", "completion_tokens", "total_tokens")
                            if type(usage.get(key)) is int and 0 <= usage[key] <= 10**8}
    try:
        parsed = json.loads(answer)
    except (ValueError, RecursionError):
        return "ANSWER_INVALID"
    if material["task"] == "window-explanation":
        return window.verify_window(parsed, material, receipt)
    if (not isinstance(parsed, dict) or set(parsed) != {"direction"}
            or parsed["direction"] not in ("UP", "DOWN", "FLAT")):
        return "ANSWER_INVALID"
    receipt["model_direction"] = parsed["direction"]
    earlier, later = (row["close"] for row in material["observations"])
    expected = "UP" if later > earlier else "DOWN" if later < earlier else "FLAT"
    receipt["source_direction"] = expected
    return "MATCHED" if parsed["direction"] == expected else "MISMATCH"


def _invoke(channel, action, material, receipt, online):
    if not channel.local and not online:
        return "OFFLINE"
    if action == "probe":
        _attempt(receipt, "anonymous_probe", "GET", "https://" + channel.host + channel.api_prefix + "/models")
        code = _probe(channel)
        _received(receipt, code, tls=True)
        return "ENDPOINT_REACHED" if 200 <= code < 300 else _http_status(code)
    if channel.local:
        _attempt(receipt, "weight_check", "GET", "http://127.0.0.1:11434/api/tags")
        code, tags = _loopback("GET", "/api/tags")
        _received(receipt, code, tls=False)
        if code != 200:
            return _http_status(code)
        tags = tags.get("models")
        if not isinstance(tags, list):
            return "PROTOCOL_INVALID"
        entry = next((item for item in tags if isinstance(item, dict) and item.get("name") == channel.model), None)
        if entry is None:
            return "MODEL_MISSING"
        if entry.get("digest") != channel.manifest:
            return "WEIGHT_MISMATCH"
        receipt.update(manifest_sha256=channel.manifest, weight_sha256=channel.weight)
    code, result = _completion(channel, receipt["requested_model"], material, receipt)
    if code is None:
        return "KEY_MISSING"
    _received(receipt, code, tls=not channel.local)
    if code != 200:
        return _http_status(code)
    return _read_answer(channel, receipt["requested_model"], result, material, receipt)


def execute(channel, action, material, receipt, *, online):
    started = time.monotonic()
    receipt.update(wire_requests=[], inference_post_dispatched=False)
    try:
        status = _invoke(channel, action, material, receipt, online)
    except TimeoutError:
        status = "TIMEOUT"
    except ProviderTransportError as exc:
        status = {"RESPONSE_TOO_LARGE": "RESPONSE_TOO_LARGE", "TRANSPORT": "TRANSPORT"}.get(exc.code, "PROTOCOL_INVALID")
    except (http.client.HTTPException, OSError):
        status = "LOCAL_UNAVAILABLE" if channel.local else "TRANSPORT"
    except (ValueError, UnicodeError, RecursionError, OverflowError):
        status = "PROTOCOL_INVALID"
    receipt.update(status=status, duration_ms=round(1000 * (time.monotonic() - started)))
    return receipt
