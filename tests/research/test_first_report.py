"""Ordinary first use across immutable local prices, read-only preparation and existing jobs."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from finahinking.data.local_price_file import LocalPriceFileError, import_price_document
from finahinking.data.snapshot_store import SnapshotStore
from finahinking.data.user_api_contracts import DataConnectionConfig, DataSourceCredentialRef
from finahinking.first_report import IMPORT
from finahinking.local_app import LocalAppConfig, LocalApplication

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "first_report" / "synthetic_prices.json"


def prices():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_local_file_preserves_prices_source_units_and_retry_identity(tmp_path):
    store = SnapshotStore(tmp_path)
    doc = prices()
    with ThreadPoolExecutor(max_workers=3) as executor:
        refs = list(executor.map(lambda _: import_price_document(doc, store).fingerprint, range(3)))
    assert len(set(refs)) == 1
    snapshot, = store.list_snapshots()
    assert snapshot.mode == "CAPTURED" and snapshot.instruments == ("DEMO35",)
    assert all(row.provider == "local-json" for row in snapshot.observations)
    assert [row.close for row in snapshot.observations] == [row["close"] for row in doc["records"]]
    assert snapshot.provenance["source_declaration"] == doc["source_declaration"]
    assert snapshot.provenance["units"] == {"price_currency": "USD", "volume_unit": "shares"}
    assert snapshot.provenance["retrieved_at"] == "2026-01-13T18:00:00+00:00"
    assert snapshot.pit_available()
    doc["records"][-1]["volume"] += 10
    assert import_price_document(doc, store).fingerprint != refs[0]


@pytest.mark.parametrize("mutation", [
    lambda d: d.update(records=[]),
    lambda d: d.update(records=d["records"] * 90),
    lambda d: d.update(source_declaration="local file /Users/example/private-export.json"),
    lambda d: d.update(retrieved_at="2026-01-01T15:00:00Z"),
    lambda d: d.update(price_currency="unspecified"),
    lambda d: d.update(adjustment="forward"),
    lambda d: d["records"][0].pop("available_at"),
    lambda d: d["records"][1].update(instrument="OTHER"),
    lambda d: d["records"][1].update(timestamp="2026-01-03"),
    lambda d: d["records"][1].update(available_at="2026-01-02T12:00:00Z"),
    lambda d: d["records"][1].update(timestamp=d["records"][0]["timestamp"]),
    lambda d: d["records"][-1].update(volume=True),
    lambda d: d["records"][-1].update(low=1000),
])
def test_invalid_local_files_leave_snapshot_store_empty(tmp_path, mutation):
    doc = prices()
    mutation(doc)
    store = SnapshotStore(tmp_path)
    with pytest.raises(LocalPriceFileError):
        import_price_document(doc, store)
    assert store.list_snapshots() == ()


def test_empty_guide_does_not_read_credentials_or_fetch_submit(tmp_path):
    class Untouched:
        def __getattr__(self, name):
            pytest.fail(f"unexpected credential or transport operation: {name}")

    app = LocalApplication(LocalAppConfig(db_path=str(tmp_path / "app.sqlite3")),
                           data_credential_store=Untouched(), data_transport=Untouched())
    try:
        config = DataConnectionConfig("my-prices", "我的行情接口", "https://example.org/prices",
            DataSourceCredentialRef(env_var="FINATHINK_UNUSED_SOURCE"), "bearer", {"close": "px"})
        app._data_connections.save(config)
        assert "生成第一份研究报告" in app.route("GET", "/")[2]
        status, kind, markup = app.route("GET", "/start")
        assert status == 200 and "text/html" in kind
        assert all(value in markup for value in ("我的行情接口", 'id="start-file"', 'id="start-sample"',
                                                  'href="/start/trial"', 'id="start-submit"'))
        assert all(value not in markup for value in ("example.org", "FINATHINK_UNUSED_SOURCE"))
        assert not app.research_service.snapshots.list_snapshots() and app.research_service.list_jobs()["total"] == 0
        assert app.route("GET", IMPORT)[0] == 405
        assert app.route("POST", IMPORT, body={"document": prices()})[0] == 403
        assert app.route("GET", "/start?trial=" + "a"*32)[0] == 404
        assert not (app.artifact_root / "first-report-trials.sqlite3").exists()
    finally:
        app.close()


def test_import_saved_snapshot_resume_and_repair_links_are_read_only(tmp_path):
    app = LocalApplication(LocalAppConfig(db_path=str(tmp_path / "app.sqlite3")))
    try:
        body = {"_csrf": app.csrf_token, "document": prices()}
        status, _, summary = app.route("POST", IMPORT, body=body)
        assert status == 201 and summary["mode"] == "CAPTURED" and summary["record_count"] == 12
        assert summary == app.route("POST", IMPORT, body=body)[2]
        path = "/start?snapshot=" + summary["snapshot_ref"] + "&instrument=DEMO35"
        status, kind, page = app.route("GET", path)
        assert status == 200 and "text/html" in kind and "NEEDS_REVIEW" in page
        assert summary["snapshot_ref"] in page and prices()["source_declaration"] in page
        for query, expected in (("?snapshot=" + "0"*64, 404), ("?snapshot=wrong", 422),
                                ("?job=unknown", 404), ("?snapshot=one&snapshot=two", 422)):
            code, mime, page = app.route("GET", "/start" + query)
            assert code == expected and "text/html" in mime and "返回首份报告向导" in page
        assert app.research_service.list_jobs()["total"] == 0
    finally:
        app.close()


def test_real_http_opt_in_snapshot_projection_preserves_default_contract(tmp_path):
    from threading import Thread
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    from finahinking.local_app import create_server

    app = LocalApplication(LocalAppConfig(db_path=str(tmp_path / "http.sqlite3"), offline=True))
    server = create_server(app, host="127.0.0.1", port=0)
    owner = Thread(target=server.serve_forever, daemon=True)
    owner.start()
    base = "http://127.0.0.1:" + str(server.server_port)
    def fetch(path, values=None):
        data = None if values is None else json.dumps(values).encode()
        request = Request(base + path, data=data, headers={"Content-Type": "application/json"})
        try:
            reply = urlopen(request, timeout=5)
        except HTTPError as exc:
            reply = exc
        with reply:
            return reply.status, json.load(reply)
    try:
        path = "/api/research/snapshots/sample"
        view = path + "?view=first-report"
        assert fetch(view, {"instrument": "AAA"})[0] == 403
        protected = {"_csrf": app.csrf_token, "instrument": "AAA"}
        code, original = fetch(path, protected)
        assert code == 201 and set(original) == {"snapshot_ref", "instruments", "record_count", "mode", "as_of", "pit_status"}
        code, expanded = fetch(view, protected)
        assert code == 201 and expanded["source"][0] == "内置合成样例 · SAMPLE"
        assert expanded["conventions"]["retrieved_at"] and expanded["snapshot_ref"] == original["snapshot_ref"]
        assert fetch("/api/research/snapshots")[1]["snapshots"] == [original]
        assert app.research_service.list_jobs()["total"] == 0
    finally:
        server.shutdown()
        server.server_close()
        owner.join(timeout=3)
        app.close()
