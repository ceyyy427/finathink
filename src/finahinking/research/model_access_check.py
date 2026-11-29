"""Run public synthetic checks through a temporary Finathink HTTP workspace."""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import platform
import re
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode

from finahinking import __version__
from finahinking.local_app import LocalAppConfig, LocalApplication, create_server

from .model_access_channels import CHANNELS, _loopback
from .model_access_routes import API, BASE


def _http(port, method, path, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=145)
    try:
        encoded = json.dumps(body).encode() if body is not None else None
        conn.request(method, path, encoded, {"Content-Type": "application/json"} if encoded else {})
        response = conn.getresponse()
        raw = response.read(1024 * 1024 + 1)
        if response.status != 200 or len(raw) > 1024 * 1024:
            raise ValueError(f"模型接入工作区返回 HTTP {response.status}。")
        return json.loads(raw) if path.startswith(API) else raw.decode()
    finally:
        conn.close()


def _weights(directory, channel):
    name, tag = channel.model.split(":")
    manifest = directory / "manifests" / "registry.ollama.ai" / "library" / name / tag
    with manifest.open("rb") as stream:
        raw = stream.read(8193)
    if len(raw) > 8192 or hashlib.sha256(raw).hexdigest() != channel.manifest:
        raise ValueError("本地模型清单与公开登记不一致。")
    layer = next(layer for layer in json.loads(raw)["layers"] if layer["mediaType"] == "application/vnd.ollama.image.model")
    if layer["digest"] != "sha256:" + channel.weight:
        raise ValueError("模型清单的权重摘要不一致。")
    blob = directory / "blobs" / ("sha256-" + channel.weight)
    if blob.stat().st_size != layer["size"]:
        raise ValueError("模型权重长度不一致。")
    with blob.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != channel.weight:
            raise ValueError("模型权重校验失败。")
    return {"sha256_verified": True, "bytes": layer["size"],
            "upstream_manifest": f"https://registry.ollama.ai/v2/library/{name}/manifests/{tag}",
            "model_card": f"https://ollama.com/library/{name}:{tag}"}


def _check(port, channel_id, action, task):
    page = _http(port, "GET", BASE)
    token = re.search(r'<input type="hidden" name="_csrf" value="([A-Za-z0-9_-]{16,160})"', page)
    if not token:
        raise ValueError("模型页面缺少本机表单授权。")
    query = "?" + urlencode({"instrument": "SYNTH-B" if channel_id == "local-deepseek" else "SYNTH",
                             "task": task}) if action == "run" else ""
    view = _http(port, "GET", API + query)
    receipt_input = {"_csrf": token[1], "channel": channel_id, "request_id": view["request_id"], "authorized": True}
    material = view["evidence"]
    if action == "run":
        if material["source"] != "PUBLIC_SYNTHETIC":
            raise ValueError("验证只接受内置的公开合成材料。")
        receipt_input.update({k: material[k] for k in ("snapshot_ref", "instrument", "evidence_digest", "task", "as_of")})
        if not CHANNELS[channel_id].local:
            receipt_input["allow_remote"] = True
    result = _http(port, "POST", f"{API}/{action}", receipt_input)
    if _http(port, "GET", API)["history"][0] != result:
        raise ValueError("实际回执与本地已保存记录不一致。")
    # Public verification only publishes fields produced by our fixed validators.
    public = {k: result[k] for k in (
        "channel", "action", "task", "execution", "endpoint", "requested_model", "reported_model", "authorization",
        "protocol", "adapter_kind", "output_format", "method", "url", "status", "http_status", "endpoint_reached",
        "tls_verified", "inference_completed",
        "official_account_verified", "data_mode", "evidence_digest", "source_direction", "model_direction",
        "usage", "manifest_sha256", "weight_sha256", "answer_sha256", "duration_ms", "wire_requests",
        "as_of", "effective_as_of", "inference_post_dispatched", "model_explanation", "source_window", "window_checks") if k in result}
    if action == "run":
        public["research_material"] = {k: material[k] for k in ("instrument", "price_currency", "as_of", "observations")}
    return public


def verify(*, local=False, probe=False, official=(), weights_directory=None):
    actions = ([(k, "run", "price-direction") for k in ("local-openai", "local-deepseek")] +
               [("local-openai", "run", "window-explanation")] if local else [])
    actions += ([(k, "probe", None) for k in ("openai-official", "deepseek-official")] if probe else [])
    actions += [(key, "run", "price-direction") for key in official]
    receipts = []
    report = {"schema_version": "model-access-check.v1", "data": "PUBLIC_SYNTHETIC", "receipts": receipts,
              "finathink_version": __version__, "python_version": platform.python_version(),
              "system": platform.system(), "machine": platform.machine(), "started_at": datetime.now(UTC).isoformat()}
    if local:
        code, info = _loopback("GET", "/api/version")
        version = info.get("version")
        if code != 200 or not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+(?:[-.][A-Za-z0-9.-]{1,32})?", version):
            raise ValueError("请先启动本机 Ollama。")
        report["ollama_version"] = version
    with tempfile.TemporaryDirectory(prefix="finathink-model-check-") as directory:
        app = LocalApplication(LocalAppConfig(db_path=str(Path(directory) / "research.sqlite3"), offline=not (probe or official)))
        server = create_server(app, port=0)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            verified_weights = {}
            for key, action, task in actions:
                receipt = _check(server.server_port, key, action, task)
                if weights_directory is not None and CHANNELS[key].local:
                    if key not in verified_weights:
                        verified_weights[key] = _weights(weights_directory, CHANNELS[key])
                    receipt["on_disk_weights"] = verified_weights[key]
                receipts.append(receipt)
        finally:
            server.shutdown()
            server.server_close()
            worker.join(5)
            app.close()
    report["completed_at"] = datetime.now(UTC).isoformat()
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description="通过正常研究页面，用公开合成行情验证模型接入。")
    parser.add_argument("--local", action="store_true", help="运行两种已安装的本机权重")
    parser.add_argument("--probe-official", action="store_true", help="匿名检查两个官方端点，不读取账户凭证")
    parser.add_argument("--official", action="append", choices=("openai-official", "deepseek-official"), default=[],
                        help="授权使用选定服务的标准 API Key，发送一次合成研究请求")
    parser.add_argument("--verify-weights", type=Path, metavar="OLLAMA_MODELS_DIR",
                        help="重新计算所选本机 Ollama 清单和 GGUF 权重的 SHA-256")
    parser.add_argument("--output", type=Path, help="将脱敏回执写入指定 JSON 文件")
    args = parser.parse_args(argv)
    if not (args.local or args.probe_official or args.official):
        parser.error("请明确选择 --local、--probe-official 或 --official。")
    if args.verify_weights and not args.local:
        parser.error("--verify-weights 需要同时选择 --local。")
    try:
        result = verify(local=args.local, probe=args.probe_official, official=args.official,
                        weights_directory=args.verify_weights)
    except (OSError, ValueError, KeyError, StopIteration, http.client.HTTPException):
        parser.exit(1, "验证未完成，请检查本机服务、模型文件与应用路由。\n")
    text = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text, end="")
    failed = any((r["status"] != "MATCHED" if r["action"] == "run" else
                  r["status"] not in {"ENDPOINT_REACHED", "AUTH_REQUIRED", "FORBIDDEN"} or not r["tls_verified"])
                 for r in result["receipts"])
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
