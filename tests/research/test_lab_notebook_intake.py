"""Regression coverage at the frozen-file and scope-local experiment boundaries."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from copy import deepcopy
from threading import Barrier

import pytest

from finahinking.data.local_price_file import LocalPriceFileError, price_snapshot
from finahinking.local_app import LocalAppConfig, LocalApplication
from finahinking.research import lab_notebook
from finahinking.research.lab_inputs import format_example
from tests.research.test_screening_lab import CUTOFF, frozen

NOTEBOOK = "/api/research/notebook"
SCREENER = "/api/research/screener"


@pytest.fixture
def workspace(tmp_path):
    with ExitStack() as stack:
        def open_app(principal="researcher-a", session="session-a"):
            config = LocalAppConfig(db_path=str(tmp_path / "workspace.sqlite"), principal_id=principal,
                                    session_id=session, offline=True)
            return stack.enter_context(closing(LocalApplication(config)))

        yield open_app


def _screen_inputs(app):
    snapshot = frozen(as_of=CUTOFF)
    return {"snapshot_ref": app.research_service.snapshots.save(snapshot), "as_of": CUTOFF, "lookback": 2}


def _submit(app, params):
    status, _, case = app.route("POST", SCREENER, body={"_csrf": app.csrf_token, **params})
    assert status == 201, case
    return case


def _history(app):
    status, _, data = app.route("GET", NOTEBOOK)
    assert status == 200
    return [item["experiment_ref"] for item in data["experiments"]]


def _matrix_screen(app):
    status, _, data = app.route("GET", "/api/research/capability-matrix")
    assert status == 200
    return next(item for item in data["capabilities"] if item["id"] == "screen")


def test_account_and_session_each_bind_history_detail_matrix_and_handoff(workspace):
    owner = workspace()
    params = _screen_inputs(owner)
    case = _submit(owner, params)
    ref = case["experiment_ref"]
    detail = "/research/notebook?ref=" + ref
    handoff = "/research/stress?from_screen=" + ref + "&instrument=A"
    assert _history(owner) == [ref] and _matrix_screen(owner)["latest_experiment"] == detail
    assert owner.route("GET", handoff)[0] == 200

    for index, (principal, session) in enumerate((("researcher-b", "session-a"), ("researcher-a", "session-b")), 1):
        other = workspace(principal, session)
        assert other.artifact_root == owner.artifact_root
        assert _history(other) == [] and "latest_experiment" not in _matrix_screen(other)
        assert other.route("GET", NOTEBOOK + "?ref=" + ref)[0] == 404
        assert other.route("GET", detail)[0] == 404
        assert other.route("GET", "/research/notebook/export?ref=" + ref)[0] == 404
        assert other.route("GET", handoff)[0] == 404
        assert other.route("POST", NOTEBOOK + "/replay", body={"ref": ref, "_csrf": other.csrf_token})[0] == 404
        separate = _submit(other, {**params, "weights": {"momentum": index, "volatility": 0, "liquidity": 1}})
        own_ref = separate["experiment_ref"]
        assert _history(other) == [own_ref]
        assert _matrix_screen(other)["latest_experiment"] == "/research/notebook?ref=" + own_ref
        assert owner.route("GET", NOTEBOOK + "?ref=" + own_ref)[0] == 404
    assert _history(owner) == [ref] and _matrix_screen(owner)["latest_experiment"] == detail


def test_concurrent_first_submissions_reuse_one_archive_and_one_timestamp(workspace):
    app = workspace()
    params = _screen_inputs(app)
    workers = 8
    first_write = Barrier(workers)

    def submit_together():
        first_write.wait(timeout=15)
        return _submit(app, params)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        jobs = [pool.submit(submit_together) for _ in range(workers)]
        cases = [job.result(timeout=30) for job in jobs]
    original = cases[0]
    assert all(case == original for case in cases)
    history, more = lab_notebook.recent_experiments(app)
    assert not more and [row["experiment_ref"] for row in history] == [original["experiment_ref"]]
    assert _submit(app, original["inputs"]) == original
    assert lab_notebook.recent_experiments(app) == (history, False)


def test_modified_archive_is_rejected_on_read_replay_and_duplicate_submit(workspace):
    app = workspace()
    original = _submit(app, _screen_inputs(app))
    ref = original["experiment_ref"]
    path = app.artifact_root / "research-experiments.sqlite3"
    with closing(sqlite3.connect(path)) as conn, conn:
        encoded, = conn.execute("SELECT payload FROM experiments WHERE ref=?", (ref,)).fetchone()
        damaged = json.loads(encoded)
        damaged["result"]["rows"][0]["score"] += 1
        conn.execute("UPDATE experiments SET payload=? WHERE ref=?", (lab_notebook.canonical(damaged), ref))
    assert app.route("GET", NOTEBOOK + "?ref=" + ref)[0] == 422
    assert app.route("POST", NOTEBOOK + "/replay", body={"ref": ref, "_csrf": app.csrf_token})[0] == 422
    assert app.route("POST", SCREENER, body={"_csrf": app.csrf_token, **original["inputs"]})[0] == 422
    with pytest.raises(ValueError):
        lab_notebook.get_experiment(app, ref)


@pytest.mark.parametrize("change", ["as_of", "method_version", "kind"])
def test_incomparable_experiments_keep_factual_changes_without_numeric_deltas(workspace, change):
    app = workspace()
    original = _submit(app, _screen_inputs(app))
    if change == "kind":
        inputs = {"snapshot_ref": original["inputs"]["snapshot_ref"], "as_of": original["inputs"]["as_of"],
                  "holdings": [{"instrument": "A", "weight_pct": 60, "shock_pct": -10}],
                  "cash_pct": 40, "loss_budget_pct": 10}
        status, _, second = app.route("POST", "/api/research/stress", body={**inputs, "_csrf": app.csrf_token})
        assert status == 201
    else:
        inputs, result = deepcopy(original["inputs"]), deepcopy(original["result"])
        inputs["lookback"] += 1
        result["rows"][0]["score"] += 5
        if change == "as_of":
            inputs["as_of"] = "2026-01-07T17:30:00+00:00"
        else:
            result["method_version"] = "alternative-test-method.v2"
        second = lab_notebook.record_experiment(app, "screen", inputs, result)
    status, _, comparison = app.route("GET", NOTEBOOK, query={"ref": [original["experiment_ref"]],
                                                              "compare": [second["experiment_ref"]]})
    assert status == 200 and not comparison["comparable"]
    assert any(item["field"] == ["lookback"] for item in comparison["inputs"]["items"])
    assert all("delta" not in item for item in comparison["inputs"]["items"])
    if change == "kind":
        assert comparison["results"] is None
    else:
        assert change in comparison["different_context"]
        changes = comparison["results"]["items"]
        assert any(item["field"][-1] == "score" for item in changes)
        assert all("delta" not in item for item in changes)


def test_notebook_writer_on_platform_without_o_nofollow(workspace, monkeypatch):
    app = workspace()
    params = _screen_inputs(app)
    monkeypatch.delattr(lab_notebook.os, "O_NOFOLLOW", raising=False)
    case = _submit(app, params)
    assert lab_notebook.get_experiment(app, case["experiment_ref"]) == case
    assert lab_notebook.replay(app, case["experiment_ref"])["status"] == "MATCH"


def test_optional_fields_preserve_unknown_false_and_zero_independent_of_row_order():
    document = format_example()
    rows = document["records"]
    rows[0].pop("suspended")
    rows[1].update(suspended=None, amount=None, industry=None)
    rows[2].update(suspended=False, amount=0, industry="industry-A")
    rows[3].update(suspended=True, amount=123, industry="industry-B")
    original = price_snapshot(document, multi=True)
    reverse = price_snapshot({**document, "records": list(reversed(rows))}, multi=True)
    assert original.fingerprint == reverse.fingerprint
    observed = [(r.suspended, r.amount, r.industry) for r in original.observations if r.instrument == rows[0]["instrument"]]
    assert observed == [(None, None, None), (None, None, None), (False, 0, "industry-A"), (True, 123, "industry-B")]
    no_nulls = [{key: value for key, value in row.items() if value is not None} for row in rows]
    assert price_snapshot({**document, "records": no_nulls}, multi=True).fingerprint == original.fingerprint


@pytest.mark.parametrize("field", ["timestamp", "available_at", "retrieved_at"])
def test_nanosecond_price_file_clocks_are_rejected_instead_of_truncated(field):
    document = format_example()
    target = document if field == "retrieved_at" else document["records"][0]
    target[field] = target[field].replace("Z", ".000000001Z")
    with pytest.raises(LocalPriceFileError, match="6 位小数秒"):
        price_snapshot(document, multi=True)
    target[field] = target[field].replace(".000000001Z", ".000001Z")
    snapshot = price_snapshot(document, multi=True)
    if field == "retrieved_at":
        assert ".000001" in snapshot.provenance["retrieved_at"]
    else:
        assert getattr(snapshot.observations[0], field).microsecond == 1


def test_duplicate_daily_bars_use_the_utc_date_across_offsets():
    document = format_example()
    first, second = document["records"][:2]
    first["timestamp"] = "2026-04-06T12:00:00-04:00"
    second["timestamp"] = "2026-04-07T00:30:00+09:00"
    with pytest.raises(LocalPriceFileError, match="UTC 行情日期重复"):
        price_snapshot(document, multi=True)
    # Both local dates are now April 7, but the first UTC date is April 6.
    first["timestamp"] = "2026-04-07T01:00:00+09:00"
    second["timestamp"] = "2026-04-07T10:00:00-04:00"
    assert len(price_snapshot(document, multi=True).observations) == len(document["records"])


def test_forward_comparison_aligns_signal_instants_and_discloses_different_evidence_cutoffs():
    def record(evaluation, periods):
        return {"kind": "forward", "version": 1, "experiment_ref": "a" * 64,
                "inputs": {"snapshot_ref": "b" * 64, "as_of": CUTOFF, "evaluation_as_of": evaluation},
                "result": {"method_version": "v1", "periods": periods}}

    row = {"signal_as_of": "2026-01-01T16:00:00Z", "spread": 0.1}
    later = {"signal_as_of": "2026-01-08T16:00:00Z", "spread": 0.2}
    first = record("2026-02-01", [later])
    aligned = lab_notebook.compare(first, record("2026-02-01", [row, later]))
    assert aligned["comparable"] and aligned["results"]["count"] == 1
    assert aligned["results"]["items"][0]["field"] == ["periods", row["signal_as_of"]]
    different = lab_notebook.compare(first, record("2026-02-03", [{**later, "spread": 0.4}]))
    assert not different["comparable"] and different["different_context"] == ["evaluation_as_of"]
    assert "delta" not in different["results"]["items"][0]


def test_persisted_ref_cannot_override_integrity_check(workspace):
    app = workspace()
    case = _submit(app, _screen_inputs(app))
    ref = case["experiment_ref"]
    with closing(sqlite3.connect(app.artifact_root / "research-experiments.sqlite3")) as conn, conn:
        encoded, = conn.execute("SELECT payload FROM experiments WHERE ref=?", (ref,)).fetchone()
        stored = {**json.loads(encoded), "experiment_ref": ref}
        conn.execute("UPDATE experiments SET payload=? WHERE ref=?", (json.dumps(stored), ref))
    with pytest.raises(ValueError, match="指纹"):
        lab_notebook.get_experiment(app, ref)
    assert app.route("GET", NOTEBOOK + "?ref=" + ref)[0] == 422


def test_difference_of_finite_values_can_exceed_json_finite_range():
    changes = lab_notebook.differences({"amount": -1e308}, {"amount": 1e308})
    assert changes["count"] == 1 and "delta" not in changes["items"][0]
    assert lab_notebook.canonical(changes)
