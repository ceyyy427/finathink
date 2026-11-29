"""Offline checks for material binding, fixed transports, and model evidence."""
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace

import pytest

from finahinking.local_app import LocalAppConfig, LocalApplication
from finahinking.p8_2.contracts import DatasetSnapshot, MarketObservation
from finahinking.research import model_access_channels as wire
from finahinking.research.model_access_routes import API, BASE, route
from finahinking.research.model_access_window import source_facts


@pytest.fixture
def app(tmp_path):
    app = LocalApplication(LocalAppConfig(db_path=str(tmp_path / "workspace.sqlite3"), offline=False))
    try:
        yield app
    finally:
        app.close()


def read(app, ref=None, symbol=None):
    query = {"snapshot_ref": [ref]} if ref is not None else {}
    if symbol is not None:
        query["instrument"] = [symbol]
    return route(app, "GET", API, query, None)


def admission(app, channel="local-openai", *, ref=None, symbol=None, action="run"):
    status, _, view = read(app, ref, symbol)
    assert status == 200
    values = {"_csrf": app.csrf_token, "channel": channel, "authorized": True, "request_id": view["request_id"]}
    if action == "run":
        values.update({k: view["evidence"][k] for k in ("snapshot_ref", "instrument", "evidence_digest")})
        if not wire.CHANNELS[channel].local:
            values["allow_remote"] = True
    return values


def post(app, values, action="run"):
    return route(app, "POST", f"{API}/{action}", {}, values)


def completion(model, answer="UP"):
    return {"model": model, "choices": [{"finish_reason": "stop", "message": {
        "role": "assistant", "content": json.dumps({"direction": answer}), "reasoning_content": "private-thought"}}],
        "usage": {"prompt_tokens": 13, "completion_tokens": 9, "total_tokens": 22, "unpublished": "extra"}}


def mock_local(monkeypatch, key="local-openai", *, answer="UP"):
    channel = wire.CHANNELS[key]
    requests = []

    def call(method, path, payload=None):
        requests.append((method, path, payload))
        if path == "/api/tags":
            return 200, {"models": [{"name": channel.model, "digest": channel.manifest}]}
        assert (method, path) == ("POST", "/v1/chat/completions")
        return 200, completion(channel.model, answer)

    monkeypatch.setattr(wire, "_loopback", call)
    return requests


def test_get_and_invalid_authorizations_make_no_model_request(app, monkeypatch):
    def denied(*args, **kwargs):
        pytest.fail("unexpected transport or credential lookup")

    monkeypatch.setattr(wire, "_loopback", denied)
    monkeypatch.setattr(wire, "_probe", denied)
    monkeypatch.setattr(wire.ProviderHttpTransport, "request", denied)
    monkeypatch.setattr(wire, "os", SimpleNamespace(environ=SimpleNamespace(
        get=lambda name, default=None: default if name.startswith("FINATHINK_") else denied())))
    code, format_, page = route(app, "GET", BASE, {}, None)
    assert code == 200 and format_.startswith("text/html") and "公开合成行情" in page
    assert 'method="post"' in page and "/assets/research-labs.css" in page
    assert read(app)[2]["history"] == []
    valid = admission(app)
    for changed, expected in [
        ({"_csrf": ""}, 403), ({"authorized": 1}, 403), ({"endpoint": "http://other.invalid"}, 422),
        ({"channel": "unlisted"}, 422), ({"evidence_digest": "0" * 64}, 409),
        ({"instrument": None}, 422), ({"snapshot_ref": "../escape"}, 422), ({"request_id": "bad"}, 422),
    ]:
        assert post(app, {**valid, **changed})[0] == expected
    assert read(app)[2]["history"] == []
    assert route(app, "GET", API + "/run", {}, None)[0] == 405
    assert route(app, "POST", API + "/unknown", {}, valid)[0] == 404
    assert read(app, "0" * 64)[0] == 404
    assert route(app, "GET", API, {"snapshot_ref": ["synthetic", "other"]}, None)[0] == 422
    assert app._research_application is None and not (app.artifact_root / "research-jobs.sqlite3").exists()


@pytest.mark.parametrize("key", ["local-openai", "local-deepseek"])
def test_pinned_weights_and_scoped_idempotent_receipt_in_offline_mode(app, monkeypatch, key):
    app.config = replace(app.config, offline=True)
    calls = mock_local(monkeypatch, key)
    request = admission(app, key)
    with ThreadPoolExecutor(max_workers=3) as pool:
        statuses = list(pool.map(lambda _: post(app, request)[0], range(3)))
    code, _, result = post(app, request)
    assert statuses == [200] * 3 and code == 200
    assert [item[1] for item in calls] == ["/api/tags", "/v1/chat/completions"]
    assert calls[1][2]["response_format"]["type"] == ("json_object" if key == "local-deepseek" else "json_schema")
    assert "100" in calls[1][2]["messages"][1]["content"] and "112" in calls[1][2]["messages"][1]["content"]
    assert result["inference_completed"] and result["status"] == "MATCHED"
    assert result["model_direction"] == result["source_direction"] == "UP"
    assert result["authorization"] == "NONE" and not result["official_account_verified"]
    assert result["manifest_sha256"] == wire.CHANNELS[key].manifest
    assert result["weight_sha256"] == wire.CHANNELS[key].weight
    assert len(result["answer_sha256"]) == 64 and result["usage"]["total_tokens"] == 22
    assert not {"private-thought", "unpublished"} & set(json.dumps(result).split('"'))
    assert read(app)[2]["history"] == [result]
    code, _, page = route(app, "POST", BASE, {}, {**request, "action": "run"})
    assert code == 200 and 'data-model-status="MATCHED"' in page and "本次回执" in page
    alternate = "local-openai" if key == "local-deepseek" else "local-deepseek"
    assert post(app, {**request, "channel": alternate})[0] == 409
    app.config = replace(app.config, principal_id="separate-principal")
    assert not read(app)[2]["history"]
    app.config = replace(app.config, principal_id="local-user", session_id="separate-session")
    assert not read(app)[2]["history"]


def test_frozen_data_is_point_in_time_and_never_replaced_with_the_sample(app, monkeypatch):
    def row(asset, day, close):
        when = f"2026-04-0{day}T15:00:00Z"
        return MarketObservation(asset, when, close, close + 1, close - 1, close, available_at=when)

    series = (row("A", 1, 8), row("A", 2, 7), replace(row("A", 3, 77), available_at="2026-06-01T00:00:00Z"),
              row("ETF", 1, 40))
    snap = DatasetSnapshot("user-test", series, mode="CAPTURED", as_of="2026-04-04T00:00:00Z",
                           provenance={"provider": "private-source-label"})
    ref = app.research_service.snapshots.save(snap)
    material = read(app, ref, "A")[2]["evidence"]
    assert material["source"] == "FROZEN_SNAPSHOT" and material["snapshot_ref"] == ref
    assert [r["close"] for r in material["observations"]] == [8.0, 7.0]
    assert read(app, ref, "ETF")[0] == 422 and read(app, ref, "missing")[0] == 422
    calls = mock_local(monkeypatch)
    result = post(app, admission(app, ref=ref, symbol="A"))[2]
    assert result["status"] == "MISMATCH" and result["model_direction"] == "UP" and result["source_direction"] == "DOWN"
    wire_input = calls[-1][-1]["messages"][-1]["content"]
    assert ref not in wire_input and "private-source-label" not in wire_input and "77" not in wire_input


@pytest.mark.parametrize(("code", "tags", "expected"), [
    (307, {}, "REDIRECT_REJECTED"), (404, {}, "HTTP_ERROR"), (200, {"models": []}, "MODEL_MISSING"),
    (200, {"models": [{"name": "deepseek-r1:1.5b", "digest": "0" * 64}]}, "WEIGHT_MISMATCH"),
    (200, {"models": "bad"}, "PROTOCOL_INVALID"),
])
def test_unverified_weights_are_not_invoked(app, monkeypatch, code, tags, expected):
    methods = []
    monkeypatch.setattr(wire, "_loopback", lambda method, *args: (methods.append(method) or code, tags))
    values = admission(app, "local-deepseek")
    result = app.route("POST", API + "/run", body=values)[2]
    assert methods == ["GET"] and result["status"] == expected and not result["inference_completed"]
    url = "http://127.0.0.1:11434/api/tags"
    assert result["method"] == "GET" and result["url"] == url and result["http_status"] == code
    assert result["inference_post_dispatched"] is False and result["wire_requests"] == [
        {"stage": "weight_check", "method": "GET", "url": url, "http_status": code}]
    status, _, html = app.route("POST", BASE, body={**values, "action": "run"})
    assert status == 200 and f"GET {url} · HTTP {code}" in html and "未发出" in html and methods == ["GET"]


@pytest.mark.parametrize(("key", "endpoint", "env"), [
    ("openai-official", "https://api.openai.com/v1/chat/completions", "OPENAI_API_KEY"),
    ("deepseek-official", "https://api.deepseek.com/chat/completions", "DEEPSEEK_API_KEY"),
])
def test_official_only_after_explicit_consent_and_completed_response(app, monkeypatch, key, endpoint, env):
    creds = {"FINATHINK_OPENAI_MODEL": "gpt-4.1-mini", "FINATHINK_DEEPSEEK_MODEL": "deepseek-flash"}
    monkeypatch.setattr(wire, "os", SimpleNamespace(environ=creds))
    request = admission(app, key)
    assert post(app, {**request, "allow_remote": False})[0] == 403
    assert post(app, request)[2]["status"] == "KEY_MISSING"
    creds[env] = "TEST-VALUE-DO-NOT-PUBLISH"
    calls = []

    def send(self, method, url, *, headers, json, timeout):
        calls.append((url, headers["Authorization"]))
        return {"status_code": 200, "json": completion(json["model"])}

    monkeypatch.setattr(wire.ProviderHttpTransport, "request", send)
    app.config = replace(app.config, offline=True)
    assert post(app, admission(app, key))[2]["status"] == "OFFLINE"
    assert not calls
    app.config = replace(app.config, offline=False)
    result = post(app, admission(app, key))[2]
    assert calls == [(endpoint, "Bearer TEST-VALUE-DO-NOT-PUBLISH")]
    assert result["official_account_verified"] and result["tls_verified"] and result["inference_completed"]
    assert result["status"] == "MATCHED" and "TEST-VALUE" not in json.dumps(read(app)[2])


def test_anonymous_probe_does_not_resolve_credentials_follow_redirects_or_verify_account(app, monkeypatch):
    class NoKeys(dict):
        def get(self, key, default=None):
            assert key not in {"OPENAI_API_KEY", "DEEPSEEK_API_KEY"}
            return super().get(key, default)

    monkeypatch.setattr(wire, "os", SimpleNamespace(environ=NoKeys()))
    received = []

    class Connection:
        def __init__(self, host, timeout):
            received.append(host)

        def request(self, method, path, *, headers):
            received.append((method, path, headers))

        def getresponse(self):
            return SimpleNamespace(status=307)

        def close(self):
            pass

    monkeypatch.setattr(wire.http.client, "HTTPSConnection", Connection)
    values = admission(app, "openai-official", action="probe")
    receipt = post(app, values, action="probe")[2]
    assert received == ["api.openai.com", ("GET", "/v1/models", {"Accept": "application/json"})]
    assert receipt["status"] == "REDIRECT_REJECTED" and receipt["tls_verified"] and receipt["endpoint_reached"]
    assert not receipt["official_account_verified"] and not receipt["inference_completed"]
    assert receipt["evidence_digest"] is None and receipt["requested_model"] is None


@pytest.mark.parametrize(("mutation", "status", "completed"), [
    ("mismatched-id", "PROTOCOL_INVALID", False), ("thinking-only", "PROTOCOL_INVALID", False),
    ("truncated", "PROTOCOL_INVALID", False), ("malformed", "ANSWER_INVALID", True),
])
def test_fragmented_or_untyped_output_is_not_a_verified_fact(app, monkeypatch, mutation, status, completed):
    channel = wire.CHANNELS["local-openai"]
    out = completion(channel.model)
    choice = out["choices"][0]
    if mutation == "mismatched-id":
        out["model"] = "another-model"
    elif mutation == "thinking-only":
        choice["message"]["content"] = ""
    elif mutation == "truncated":
        choice["finish_reason"] = "length"
    else:
        choice["message"]["content"] = "unpublishable raw answer"
    monkeypatch.setattr(wire, "_loopback", lambda method, *args: (
        200, {"models": [{"name": channel.model, "digest": channel.manifest}]} if method == "GET" else out))
    receipt = post(app, admission(app))[2]
    assert receipt["status"] == status and receipt["inference_completed"] is completed
    assert "model_direction" not in receipt and "unpublishable" not in json.dumps(receipt)


@pytest.mark.parametrize(("prices", "change", "loss", "refs"), [
    ([100, 120, 90, 105, 100, 112], 12.0, 25.0, ["P2", "P3"]),
    ([100, 120, 90, 120, 90], -10.0, 25.0, ["P2", "P3"]),
    ([100, 100, 105], 5.0, 0.0, ["NONE", "NONE"]),
])
def test_window_source_metrics_and_earliest_tied_peak_trough(prices, change, loss, refs):
    rows = [{"ref": f"P{i}", "close": value} for i, value in enumerate(prices, 1)]
    assert source_facts(rows) == {"return_pct": change, "drawdown_pct": loss, "return_refs": ["P1", rows[-1]["ref"]],
                                  "drawdown_refs": refs}


@pytest.mark.parametrize("wrong", [False, True])
def test_window_route_binds_instrument_selected_cutoff_and_verifies_each_model_claim(app, monkeypatch, wrong):
    records = []
    for asset in ("A", "B"):
        for day, price in enumerate((100, 120, 90, 105, 100, 112, 7777, 9999), 1):
            stamp = f"2026-04-0{day}T15:00:00Z"
            known = "2026-04-09T20:00:00Z" if day == 7 else stamp
            close = price if asset == "B" else 6000 + day
            records.append(MarketObservation(asset, stamp, close, close, close, close, available_at=known))
    snap = DatasetSnapshot("private-data-source", tuple(records), mode="CAPTURED", as_of="2026-04-10T00:00:00Z")
    ref = app.research_service.snapshots.save(snap)
    query = {"snapshot_ref": [ref], "instrument": ["B"], "as_of": ["2026-04-07"], "task": ["window-explanation"]}
    status, _, view = app.route("GET", API, query=query)
    material = view["evidence"]
    assert status == 200 and len(material["observations"]) == 6
    assert material["as_of"] == material["effective_as_of"] == "2026-04-07T23:59:59.999999999+00:00"
    assert material["window_facts"]["return_pct"] == 12.0
    request = {k: material[k] for k in ("snapshot_ref", "instrument", "as_of", "task", "evidence_digest")}
    request.update(_csrf=app.csrf_token, authorized=True, request_id=view["request_id"], channel="local-openai")
    assert app.route("POST", API + "/run", body={**request, "as_of": "2026-04-05"})[0] == 409
    assert app.route("POST", API + "/run", body={**request, "instrument": "A"})[0] == 409
    assert app.route("POST", API + "/run", body={**request, "task": "price-direction"})[0] == 409
    assert app.route("GET", API, query={**query, "as_of": ["yesterday"]})[0] == 422
    answer = {"statement": "GAIN_WITH_PULLBACK", "return_pct": 12, "drawdown_pct": 23 if wrong else 25,
              "return_refs": ["P1", "P6"], "drawdown_refs": ["P1" if wrong else "P2", "P3"], "limitation": "WINDOW_ONLY"}
    entry = wire.CHANNELS["local-openai"]
    recorded = []

    def model(method, path, payload=None):
        if method == "GET":
            return 200, {"models": [{"name": entry.model, "digest": entry.manifest}]}
        packet = json.loads(payload["messages"][1]["content"])
        recorded.append(packet)
        raw = completion(entry.model)
        raw["choices"][0]["message"]["content"] = json.dumps(answer)
        return 200, raw

    monkeypatch.setattr(wire, "_loopback", model)
    status, _, receipt = app.route("POST", API + "/run", body=request)
    assert status == 200 and receipt["status"] == ("MISMATCH" if wrong else "MATCHED")
    assert receipt["inference_completed"] and receipt["inference_post_dispatched"] and receipt["task"] == "window-explanation"
    assert receipt["model_explanation"] == answer and receipt["source_window"]["drawdown_pct"] == 25
    assert {k for k, v in receipt["window_checks"].items() if not v} == ({"drawdown_refs", "drawdown_pct"} if wrong else set())
    assert recorded[0]["instrument"] == "B" and recorded[0]["observations"] == material["observations"]
    assert all(mark not in json.dumps(recorded) for mark in ("7777", "9999", "6001", "private-data-source", "2026-04-08"))
    status, _, html = app.route("POST", BASE, body={**request, "action": "run"})
    assert status == 200 and "模型选出的窗口解释" in html and material["as_of"] in html and len(recorded) == 1
