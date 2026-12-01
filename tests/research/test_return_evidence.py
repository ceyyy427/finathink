"""The same published inputs survive handoff, archival, independent replay, and time filters."""

import base64
import io
import json
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256

import pytest

from finahinking.local_app import LocalAppConfig, LocalApplication
from finahinking.research import benchmark_lab
from finahinking.research.lab_notebook import digest, record_experiment
from finahinking.research.practice_inputs import PracticeInputError
from finahinking.research.practice_store import write_practice
from finahinking.research.return_archive import recent
from finahinking.research.return_evidence_routes import API, BASE
from finahinking.research.return_panel import normalize
from finahinking.research.return_sources import example_csv, french_months

from .test_portfolio_labs import DAY, inputs, prices


@pytest.fixture
def app(tmp_path):
    with closing(LocalApplication(LocalAppConfig(db_path=str(tmp_path / "source" / "app.sqlite3")))) as instance:
        yield instance


def post(app, values, target=API):
    return app.route("POST", target, body={"_csrf": app.csrf_token, **values})


def saved(app, values):
    code, _, item = post(app, values)
    assert code == 200, item
    return item


def stamp(item):
    item["study_ref"] = digest({k: v for k, v in item.items() if k != "study_ref"})
    return item


def test_user_entry_points_restore_and_independent_numerical_replay(app, tmp_path):
    assert app.route("GET", API)[2]["recent"] == []
    assert not (app.artifact_root / "return-evidence.sqlite3").exists()
    assert app.route("POST", API, body={})[0] == 403
    assert app.route("POST", API + "/verify", body={})[0] == 403
    item = saved(app, {"source": "sample"})
    metrics = {k: v["metrics"] for k, v in item["results"].items()}
    assert all(r["status"] == "ok" for r in item["results"].values())
    assert metrics["uncertainty"]["mean_active_pp"] == pytest.approx(-.10288206)
    assert metrics["tail"]["forecast_count"] == 240
    assert metrics["tail"]["breach_count"] == 15
    assert metrics["attribution"]["alpha_pp"] == pytest.approx(-.13552601)
    assert item["provenance"]["coverage"]["used"] == 300
    assert item["provenance"]["data_mode"] == "synthetic"
    ref = item["study_ref"]
    assert post(app, {"source": "sample"}, BASE) == (303, "text/plain", BASE + "?ref=" + ref + "#return-results")
    assert len(recent(app)) == 1
    assert app.route("GET", API + "?ref=" + ref)[2] == item
    assert app.route("GET", API + "/example")[2] == example_csv()
    copied = saved(app, {"source": "table", "csv": example_csv(), "source_name": "教学文件"})
    assert copied["inputs"] == item["inputs"] and copied["results"] == item["results"]
    assert copied["study_ref"] != ref
    report = app.route("GET", API + "/report?ref=" + ref)
    assert report[0] == 200 and "<html" in report[2] and "<script" not in report[2]
    assert app.csrf_token not in report[2]
    with closing(LocalApplication(app.config)) as reopened:
        assert reopened.route("GET", API + "?ref=" + ref)[2] == item
    with closing(LocalApplication(replace(app.config, session_id="separate"))) as other:
        assert other.route("GET", API + "?ref=" + ref)[0] == 404
    with closing(LocalApplication(LocalAppConfig(db_path=str(tmp_path / "clean" / "app.sqlite3")))) as empty:
        check = post(empty, {"document": json.dumps(item)}, API + "/verify")[2]
        assert check["matches"] and check["checked"] > 2000 and check["difference_count"] == 0
        assert not recent(empty)
        changed = deepcopy(item)
        changed["results"]["uncertainty"]["metrics"]["mean_active_pp"] += .01
        assert post(empty, {"document": changed}, API + "/verify")[0] == 422
        check = post(empty, {"document": stamp(changed)}, API + "/verify")[2]
        assert not check["matches"] and check["difference_count"] == 1
        assert check["differences"][0]["path"] == "results.uncertainty.metrics.mean_active_pp"
        assert not (empty.artifact_root / "return-evidence.sqlite3").exists()


def test_restore_then_change_model_in_a_separate_workspace_without_original_source(app, tmp_path):
    original = saved(app, {"source": "sample"})
    with closing(LocalApplication(LocalAppConfig(db_path=str(tmp_path / "receiver" / "app.sqlite3")))) as other:
        imported = post(other, {"document": original}, API + "/restore")
        assert imported == (200, "application/json", original)
        assert post(other, {"document": original}, API + "/restore") == imported
        assert len(recent(other)) == 1
        ref = original["study_ref"]
        assert post(other, {"study_ref": ref}, API + "/rerun")[2] == original
        code, _, revised = post(other, {"study_ref": ref, "options": {"model": "ff3", "window": 36}}, API + "/rerun")
        assert code == 200 and revised["study_ref"] != ref
        assert revised["inputs"]["rows"] == original["inputs"]["rows"]
        assert revised["results"]["uncertainty"] == original["results"]["uncertainty"]
        assert revised["results"]["attribution"]["model"] == "ff3"
        assert revised["results"]["tail"]["metrics"]["forecast_count"] == 264
        assert revised["provenance"]["parent_study_ref"] == ref
        assert post(other, {"document": revised}, API + "/verify")[2]["matches"]
        assert other.route("GET", API + "?ref=" + ref)[2] == original
        forged = deepcopy(original)
        forged["results"]["tail"]["metrics"]["forecast_count"] += 1
        rejected = post(other, {"document": stamp(forged)}, API + "/restore")
        assert rejected[0] == 409 and rejected[2]["difference_count"] == 1
        assert other.route("GET", API + "?ref=" + forged["study_ref"])[0] == 404
        assert post(other, {"study_ref": ref, "rows": []}, API + "/rerun")[0] == 422


def test_source_filter_uses_acquisition_times_and_never_connects_across_gaps(app):
    rows = [{"date": d, "portfolio": v, "available_at": t} for d, v, t in (
        ("2020-05-31", -.2, "2020-06-01T00:00:00Z"), ("2020-01-31", 1, "2020-02-01T00:00:00Z"),
        ("2020-02-29", None, "2020-07-01T00:00:00Z"), ("2020-03-31", 2, "2020-04-01T00:00:00Z"))]
    item = saved(app, {"rows": rows, "as_of": "2020-06-15T00:00:00Z"})
    assert item["inputs"]["frequency"] == "monthly"
    assert [r["segment"] for r in item["inputs"]["rows"]] == [0, 1, 2]
    assert item["provenance"]["coverage"]["after_as_of"] == 1
    assert item["results"]["uncertainty"]["status"] == "unavailable"
    assert item["results"]["attribution"]["status"] == "unavailable"
    assert post(app, {"rows": [{**rows[0], "available_at": None}], "as_of": "2021-01-01T00:00:00Z"})[0] == 422
    assert post(app, {"rows": rows + [rows[0]]})[0] == 422


FACTOR = """Research data in percent
,Mkt-RF,SMB,HML,RF
202001,1.2,0.3,-0.4,0.1
202003,-2,-99.99,1,0.1

Annual Factors: January-December
2020,99,99,99,99
"""


def zipped(document):
    f = io.BytesIO()
    with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("FF.csv", document.encode())
    return base64.b64encode(f.getvalue()).decode()


def test_factor_zip_matches_months_leaves_returns_and_controls_vintage(app):
    rows = [{"date": "2020-0" + str(i), "portfolio": .7 * i, "benchmark": .3 * i,
             "available_at": "2020-04-02T00:00:00Z"} for i in (1, 2, 3)]
    v = {"rows": rows, "factor_file": zipped(FACTOR)}
    item = saved(app, v)
    data = item["inputs"]["rows"]
    assert [x["portfolio"] for x in data] == [.7, 1.4, pytest.approx(2.1)]
    assert [x["mkt_rf"] for x in data] == [1.2, None, -2.0]
    assert [x["smb"] for x in data] == [.3, None, None]
    assert item["provenance"]["factor_table"]["matched"] == 2
    assert item["provenance"]["factor_table"]["unmatched"] == 1
    assert item["provenance"]["factor_table"]["csv_sha256"] == sha256(FACTOR.encode()).hexdigest()
    assert saved(app, {"rows": rows, "factor_csv": FACTOR}) == item
    cutoff = "2020-06-01T00:00:00Z"
    assert post(app, {**v, "as_of": cutoff})[0] == 422
    assert post(app, {**v, "as_of": cutoff, "factor_available_at": "2020-12-01T00:00:00Z"})[0] == 422
    vintage = saved(app, {**v, "as_of": cutoff, "factor_available_at": "2020-04-02T00:00:00Z"})
    assert post(app, {"document": vintage}, API + "/verify")[2]["matches"]
    assert post(app, {**v, "rows": [{**r, "rf": .1} for r in rows]})[0] == 422
    assert post(app, {**v, "frequency": "observation"})[0] == 422
    assert post(app, {**v, "currency": "CNY"})[0] == 422
    assert saved(app, {**v, "currency": "usd"})["provenance"]["price_currency"] == "USD"
    assert post(app, {**v, "end": "2020-01", "factor_available_at": "2020-02-01T00:00:00Z"})[0] == 422
    invalid_rf = FACTOR.replace("0.1", "-101")
    assert post(app, {"rows": rows, "factor_csv": invalid_rf})[0] == 422


def test_scope_local_exercise_handoff_keeps_winners_and_losers(app):
    study = post(app, {"lesson": "momentum", "source": "sample"}, "/api/research/practice")[2]
    ref = study["practice_ref"]
    route = BASE + "?practice_ref=" + ref
    assert route in app.route("GET", "/research/practice?ref=" + ref)[2]
    assert app.route("GET", route)[0] == 200
    assert ref in app.route("GET", BASE + "?source=practice")[2]
    item = saved(app, {"source": "practice", "practice_ref": ref})
    assert item["provenance"]["practice_ref"] == ref and item["provenance"]["data_mode"] == "synthetic"
    assert [(r["portfolio"], r["benchmark"]) for r in item["inputs"]["rows"]] == [
        (r["winners_pct"], r["losers_pct"]) for r in study["result"]["rows"]]
    other = post(app, {"lesson": "sma", "source": "sample"}, "/api/research/practice")[2]
    assert post(app, {"practice_ref": other["practice_ref"]})[0] == 422
    with closing(LocalApplication(replace(app.config, principal_id="second"))) as second:
        assert post(second, {"practice_ref": ref})[0] == 404


def test_one_missing_basket_never_erases_the_other_in_a_legacy_practice_receipt(app):
    data = [{"month": "2020-01", "small_high": 2, "big_high": 4, "small_low": -99.99,
             "big_low": 1, "reference": 0}]
    study = post(app, {"lesson": "momentum", "rows": data}, "/api/research/practice")[2]
    returned = study["result"]["rows"][0]
    assert (returned["winners_pct"], returned["losers_pct"], returned["reference_pct"]) == (3, None, 0)
    legacy = deepcopy(study)
    del legacy["practice_ref"]
    legacy["result"]["rows"][0]["winners_pct"] = None
    legacy_ref = write_practice(app, legacy)["practice_ref"]
    original = saved(app, {"practice_ref": legacy_ref})
    row = original["inputs"]["rows"][0]
    assert row["portfolio"] == 3 and row["benchmark"] is None
    assert original["results"]["tail"]["metrics"]["valid_observations"] == 1
    assert original["results"]["uncertainty"]["metrics"]["paired_observations"] == 0


def test_benchmark_handoff_carries_actual_quote_clocks_and_archive_interval_breaks(app):
    snap = prices({"A": [100, 102, None, 105, 107], "B": [100, 101, 103, 104, 106]})
    rows = tuple(replace(r, available_at=DAY + timedelta(days=4, hours=1))
                 if r.instrument == "A" and r.timestamp == DAY + timedelta(days=1) else r for r in snap.observations)
    snap = replace(snap, observations=rows, as_of=DAY + timedelta(days=5))
    app.research_service.snapshots.save(snap)
    raw = inputs(snap, {"A": 100}, benchmark="B")
    clean, result = benchmark_lab.evaluate(snap, raw)
    case = record_experiment(app, "benchmark", clean, result)
    ref = case["experiment_ref"]
    item = saved(app, {"benchmark_ref": ref})
    assert item["provenance"]["price_currency"] == "CNY" and item["provenance"]["snapshot_ref"] == snap.fingerprint
    assert [r["segment"] for r in item["inputs"]["rows"]] == [0, 1]
    assert [r["available_at"] for r in item["inputs"]["rows"]] == [
        (DAY + timedelta(days=4, hours=1)).isoformat(), (DAY + timedelta(days=4, minutes=15)).isoformat()]
    assert item["results"]["uncertainty"]["metrics"]["mean_active_pp"] == pytest.approx(result["summary"]["excess_mean_pct"])
    assert item["results"]["attribution"]["status"] == "unavailable"
    assert app.route("GET", BASE + "?benchmark_ref=" + ref)[0] == 200
    assert ref in app.route("GET", BASE + "?source=benchmark")[2]


@pytest.mark.parametrize("fields", [
    {"source": []}, {"frequency": []}, {"options": []}, {"lags": True}, {"block_length": 0}, {"confidence": .3},
    {"model": "future"}, {"source": "sample", "rows": []}, {"lags": 1, "options": {"lags": 1}},
    {"factor_available_at": "2025-01-01T00:00:00Z"}, {"rows": [{"date": "2020-01", "portfolio": float("inf")}]},
    {"csv": "date,portfolio,组合收益\n2020-01,12,12"}, {"factor_csv": "not a table"},
])
def test_parameter_rejection_does_not_persist(app, fields):
    assert post(app, fields)[0] == 422
    assert not recent(app)


def test_bounded_replay_rejects_duplicate_json_keys_and_rehashed_unsupported_settings(app):
    item = saved(app, {"rows": [{"date": "2020-01", "portfolio": None}]})
    assert post(app, {"document": '{"schema":1,"schema":2}'}, API + "/verify")[0] == 422
    changed = deepcopy(item)
    changed["inputs"]["options"]["window"] = 40_000
    changed["provenance"]["input_ref"] = digest(changed["inputs"])
    assert post(app, {"document": stamp(changed)}, API + "/verify")[0] == 422
    changed = deepcopy(item)
    changed["inputs"]["rows"][0]["segment"] = 1
    changed["provenance"]["input_ref"] = digest(changed["inputs"])
    assert post(app, {"document": stamp(changed)}, API + "/verify")[0] == 422
    with pytest.raises(PracticeInputError):
        french_months(FACTOR.replace("202003", "202001"))
    with pytest.raises(PracticeInputError):
        normalize([{"date": "2020-01", "portfolio": 1}] * 5001, "monthly")


def test_concurrent_identical_submissions_share_one_immutable_receipt(app):
    data = {"rows": [{"date": "2021-01", "portfolio": 2.1, "benchmark": .8}]}
    with ThreadPoolExecutor(max_workers=4) as executor:
        refs = list(executor.map(lambda _: saved(app, data)["study_ref"], range(6)))
    assert len(set(refs)) == 1 and len(recent(app)) == 1
