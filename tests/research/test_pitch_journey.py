import json
from dataclasses import replace
from uuid import uuid4

import pandas as pd
import pytest

from finahinking.local_app import LocalAppConfig, LocalApplication
from finahinking.research import pitch_study
from finahinking.research.contracts import stable_digest
from finahinking.research.lab_inputs import lab_sample
from finahinking.research.lab_notebook import _scope
from finahinking.research.pitch_factors import (
    DEFAULT_QUESTION,
    DailyPanel,
    PitchError,
    candidate_specs,
)
from finahinking.research.pitch_observation import observe
from finahinking.research.pitch_routes import API, BASE
from finahinking.research.pitch_study import create, get_pitch, recent
from finahinking.research.provider_config import ProviderConfig
from finahinking.research.research_pools import ORIGINS, ResearchPoolStore


@pytest.fixture
def app(tmp_path):
    instance = LocalApplication(LocalAppConfig(db_path=str(tmp_path / "app.sqlite"), offline=True))
    yield instance
    instance.close()


def submit(app, values=None, path=API):
    return app.route("POST", path, body={"_csrf": app.csrf_token, **(values or {})})


def prefill(app, q):
    return app.route("GET", BASE, query=q)


def pool(pitch, name):
    return next(p for p in pitch["pools"] if p["origin"] == name)


def change_prices(row, multiplier):
    return replace(row, open=row.open * multiplier, high=row.high * multiplier, low=row.low * multiplier,
                   close=row.close * multiplier)


def test_sample_is_one_action_frozen_before_later_prices_and_reopenable(app):
    before = set(app.artifact_root.rglob("*"))
    assert prefill(app, {"question": ["低波动在留出期是否成立？"]})[0] == 200
    assert set(app.artifact_root.rglob("*")) == before and recent(app) == []
    code, _, pitch = submit(app)
    assert code == 201
    assert pitch["clock"] == "SYNTHETIC_REPLAY" and pitch["hypothesis_source"] == "local_rules"
    assert pitch["decision"]["status"] == "contradicted"
    assert pitch["validation"]["training_scheduled"] == 5 and pitch["validation"]["holdout_scheduled"] == 3
    assert all(t["train"]["observed"] == 5 for t in pitch["validation"]["training"])
    assert {p["origin"] for p in pitch["pools"]} == set(ORIGINS)
    assert all(not pool(pitch, kind)["members"] for kind in ("AUTO_SCAN", "MODEL", "USER", "PUBLIC_METHOD"))
    receipt = pitch["observation"]
    assert [r["status"] for r in receipt["rows"]] == ["observed", "observed", "observed", "not_matured"]
    first = receipt["rows"][0]
    expected = first["exit_close"] / first["entry_open"] * (1 - .0008) / (1 + .0008) - 1
    assert first["net"] == pytest.approx(expected)
    destination = submit(app, path=BASE)
    assert destination == (303, "text/plain", BASE + "?ref=" + pitch["pitch_ref"] + "#pitch-results")
    assert app.route("GET", API, query={"ref": [pitch["pitch_ref"]]})[2] == pitch
    assert len(recent(app)) == 1


def test_future_prices_cannot_change_candidates_or_membership(app):
    first = create(app, {"user_instrument": "EQ-A"})
    snapshot = lab_sample()
    formation = pd.Timestamp(first["formation"])
    edited = replace(snapshot, observations=tuple(change_prices(r, 1.7) if r.timestamp > formation else r
                                                  for r in snapshot.observations))
    second_ref = app.research_service.snapshots.save(edited)
    second = create(app, {"snapshot_ref": second_ref, "user_instrument": "EQ-A"})
    assert first["validation"] == second["validation"] and first["ranks"] == second["ranks"]
    memberships = lambda p: [(row["origin"], [m["instrument"] for m in row["members"]]) for row in p["pools"]]
    assert memberships(first) == memberships(second)
    assert first["prefix_ref"] == second["prefix_ref"] and first["snapshot_ref"] != second["snapshot_ref"]
    before = create(app, {"as_of": "2026-02-02"})
    assert before["validation"]["status"] == "insufficient" and not pool(before, "AUTO_SCAN")["members"]


def test_out_of_sample_scores_do_not_reselect_the_training_candidate(app):
    first = create(app, {})
    snapshot = lab_sample()
    split = pd.Timestamp(first["validation"]["split_at"])
    edited = replace(snapshot, observations=tuple(change_prices(r, 1.25 if r.instrument == "EQ-A" else 1.04)
                                                  if r.timestamp > split and r.timestamp.day % 3 else r
                                                  for r in snapshot.observations))
    ref = app.research_service.snapshots.save(edited)
    second = create(app, {"snapshot_ref": ref})
    assert first["validation"]["training"] == second["validation"]["training"]
    assert first["validation"]["selected_ref"] == second["validation"]["selected_ref"]
    assert first["validation"]["holdout"] != second["validation"]["holdout"]


def test_unknown_basis_delayed_prices_suspension_ties_and_contradictory_calendar(app):
    snapshot = lab_sample()
    pitch = create(app, {"user_instrument": "EQ-A"})
    formation = pd.Timestamp(pitch["formation"])
    targets = sorted({row.timestamp for row in snapshot.observations if row.timestamp > formation})
    def evaluate(rows):
        ref = app.research_service.snapshots.save(replace(snapshot, observations=tuple(rows)))
        return observe(app, {"pitch_ref": pitch["pitch_ref"], "observation_ref": ref})
    # Leave the missing bar in the observed common calendar using the other names.
    partial = evaluate([replace(r, suspended=True) if r.instrument == "EQ-A" and r.timestamp == targets[0] else r
                        for r in snapshot.observations])
    first = next(row for row in partial["rows"] if row["instrument"] == "EQ-A" and row["horizon"] == 1)
    assert first["status"] == "coverage_gap" and first["issue"] == "suspended" and "net" not in first
    corrected = evaluate(snapshot.observations)
    assert next(r for r in corrected["rows"] if r["instrument"] == "EQ-A")["status"] == "observed"
    revised = evaluate([change_prices(r, 1.2) if r.instrument == "EQ-A" and r.timestamp == targets[0] else r
                        for r in snapshot.observations])
    # A changed T+1 open and close preserve the ratio but still conflict with the original mark.
    assert next(r for r in revised["rows"] if r["instrument"] == "EQ-A")["status"] == "revision"
    with pytest.raises(PitchError, match="日期"):
        evaluate([r for r in snapshot.observations if r.timestamp != targets[0]])
    with pytest.raises(PitchError, match="形成时"):
        evaluate([change_prices(r, 2) if r.timestamp < formation else r for r in snapshot.observations])
    unknown = replace(snapshot, provenance={**snapshot.provenance, "adjustment": "UNKNOWN"})
    ref = app.research_service.snapshots.save(unknown)
    insufficient = create(app, {"snapshot_ref": ref})
    assert insufficient["validation"]["status"] == "insufficient" and all(not p["members"] for p in insufficient["pools"])
    tied = replace(snapshot, observations=tuple(replace(r, open=10, high=10, low=10, close=10) for r in snapshot.observations))
    assert all(not p["members"] for p in create(app, {"snapshot_ref": app.research_service.snapshots.save(tied)})["pools"])
    target = targets[0]
    delayed = replace(snapshot, observations=tuple(replace(r, available_at=targets[-1]) if r.timestamp == target else r
                                                   for r in snapshot.observations), as_of=targets[3])
    frame = DailyPanel(delayed)
    assert target.normalize() not in frame.grid(delayed.as_of)


def test_same_name_across_origins_counted_once_and_later_dataset_matures(app):
    p = create(app, {"user_instrument": "ETF-B"})
    receipt = observe(app, {"pitch_ref": p["pitch_ref"]})
    assert receipt["unique_instruments"] == 1 and receipt["origin_memberships"] == 2
    assert {group["origin"] for group in receipt["pools"] if group["horizons"][1]["observed"]} == {"USER", "QUANT_BASELINE"}
    # No future rows at formation, then extend to the complete original snapshot.
    snapshot = lab_sample()
    cutoff = pd.Timestamp(p["formation"])
    bounded = replace(snapshot, observations=tuple(r for r in snapshot.observations if r.available_at <= cutoff), as_of=cutoff)
    earlier = create(app, {"snapshot_ref": app.research_service.snapshots.save(bounded), "as_of": cutoff.isoformat(),
                           "user_instrument": "ETF-B"})
    assert {r["status"] for r in observe(app, {"pitch_ref": earlier["pitch_ref"]})["rows"]} == {"not_matured"}
    completed = observe(app, {"pitch_ref": earlier["pitch_ref"], "observation_ref": snapshot.fingerprint})
    assert completed["rows"][0]["status"] == "observed" and completed["rows"][-1]["status"] == "not_matured"


def test_true_forward_freezes_at_submission_and_duplicate_submit_is_stable(app):
    snapshot = replace(lab_sample(), mode="CAPTURED")
    ref = app.research_service.snapshots.save(snapshot)
    inputs = {"snapshot_ref": ref, "request_id": uuid4().hex, "user_instrument": "EQ-A"}
    p = create(app, inputs)
    assert p["clock"] == "PROSPECTIVE"
    assert pd.Timestamp(p["decision_at"]) > snapshot.as_of and pd.Timestamp(p["formation"]) == snapshot.as_of
    store = ResearchPoolStore(app.research_service.queue, scope_id=_scope(app))
    assert all(pd.Timestamp(store.get_cohort(c)["decision_at"]) == pd.Timestamp(p["decision_at"]) for c in p["cohort_refs"])
    assert create(app, inputs) == p and len(recent(app)) == 1
    assert all(row["status"] == "not_matured" for row in observe(app, {"pitch_ref": p["pitch_ref"]})["rows"])
    assert submit(app, {**inputs, "question": "换一个趋势问题"})[0] == 409


def test_malformed_escapes_missing_as_of_and_scope(app, tmp_path):
    q = "反转<测试>"
    assert "反转&lt;测试&gt;" in prefill(app, {"question": [q]})[2]
    assert prefill(app, {"question": [q, q]})[0] == 422
    assert prefill(app, {"question": ["x" * 301]})[0] == 422
    assert submit(app, {"snapshot_ref": "f" * 64})[0] == 404
    assert submit(app, {"as_of": "1900-01-01"})[0] == 422
    assert submit(app, {"cost_bps": -1})[0] == 422
    assert submit(app, {"user_instrument": "missing"})[0] == 422
    assert app.route("POST", API, body={})[0] == 403
    p = create(app, {"question": "这家公司的法律诉讼公布了吗？"})
    assert p["decision"]["status"] == "proxy_only" and not pool(p, "AUTO_SCAN")["members"]
    other = LocalApplication(LocalAppConfig(db_path=str(tmp_path / "app.sqlite"), session_id="separate"))
    try:
        assert other.route("GET", API, query={"ref": [p["pitch_ref"]]})[0] == 404
    finally:
        other.close()


@pytest.mark.parametrize("failure_point", ["member", "publish"])
def test_failed_member_or_publication_never_leaves_a_partial_cohort(app, monkeypatch, failure_point):
    if failure_point == "publish":
        def fail(*_):
            raise OSError("simulated storage failure")
        monkeypatch.setattr(pitch_study, "_save", fail)
    else:
        original = ResearchPoolStore._append_entry
        def reject_second(self, entry, *, transaction=None):
            if entry["decision_origin"] == "USER":
                raise ValueError("simulated second member failure")
            return original(self, entry, transaction=transaction)
        monkeypatch.setattr(ResearchPoolStore, "_append_entry", reject_second)
    assert submit(app, {"user_instrument": "EQ-A"})[0] in (422, 503)
    with app.research_service.queue._connect() as db:
        for table in ("phase26_pool_entries", "phase26_pool_cohorts"):
            assert db.execute(f"SELECT count(*) FROM {table} WHERE scope_id=?", (_scope(app),)).fetchone()[0] == 0
    assert not recent(app)


class ModelReply:
    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def request(self, method, url, *, headers, json, timeout):
        self.calls.append((method, url, json))
        return {"status_code": 200, "json": {"choices": [{"finish_reason": "stop", "message": {"content": self.answer}}]}}


def test_actual_provider_contract_consent_and_untrusted_response(tmp_path):
    transport = ModelReply('{"mechanism":"reversal","window":3}')
    instance = LocalApplication(LocalAppConfig(db_path=str(tmp_path / "model.sqlite"), offline=False), provider_transport=transport)
    try:
        instance._provider_configs.save(ProviderConfig("research-ai", "openai_compatible", "user-model",
                                                        endpoint="https://quant-lab.org/v1/chat/completions"))
        inputs = {"provider": "research-ai", "request_id": uuid4().hex, "question": DEFAULT_QUESTION}
        assert submit(instance, inputs)[0] == 403 and not transport.calls
        inputs["allow_model"] = True
        code, _, p = submit(instance, inputs)
        assert code == 201 and p["model"]["provider"] == "research-ai" and pool(p, "MODEL")["members"]
        assert len(transport.calls) == 1 and "EQ-A" not in json.dumps(transport.calls[0])
        assert p["validation"]["training"][0]["formula"] == "negate(return(close,3))"
        assert submit(instance, inputs)[2]["pitch_ref"] == p["pitch_ref"] and len(transport.calls) == 1
        transport.answer = '{"mechanism":"__import__","window":3,"source":"file"}'
        broken = {**inputs, "request_id": uuid4().hex}
        assert submit(instance, broken)[0] == 422 and len(transport.calls) == 2
        assert submit(instance, broken)[0] == 422 and len(transport.calls) == 2
        assert len(recent(instance)) == 1
    finally:
        instance.close()


def test_public_method_requires_verified_same_snapshot_and_frozen_method_manifest(app, monkeypatch):
    snapshot = lab_sample()
    ref = app.research_service.snapshots.save(snapshot)
    job = {"job_id": "frozen-method", "status": "completed", "report_status": "AVAILABLE", "run_id": "verified",
           "snapshot_ref": ref, "instrument": "EQ-A", "execution_mode": "offline", "as_of": snapshot.as_of.isoformat()}
    loaded = {"methods": [{"skill_id": "niu-san-distillation"}]}
    source = {"method_factor_snapshot": {"snapshot_ref": ref, "factor_spec_fingerprint": "aa",
                                         "methods_digest": "bb", "method_manifest_digest": stable_digest(loaded)},
              "factor_study": {"phase": "TEST", "test_summary": {"failure_reason": None}, "selected_candidate": "test",
                               "charter": {"method_binding": {"method_manifest_snapshot": loaded}}}}
    manifest = {"created_at": snapshot.as_of.isoformat(), "source_snapshot": source}
    monkeypatch.setattr(app.research_service, "get_job", lambda _: job)
    monkeypatch.setattr(app.research_service.runs, "get_run", lambda _: {"report_status": "AVAILABLE", "manifest": manifest})
    p = create(app, {"snapshot_ref": ref, "method_job": "frozen-method"})
    m = pool(p, "PUBLIC_METHOD")["members"]
    assert m and m[0]["instrument"] == "EQ-A" and m[0]["source"]["report_ref"] == pitch_study.digest(manifest)
    loaded["methods"][0]["skill_id"] = "other"
    assert submit(app, {"snapshot_ref": ref, "method_job": "frozen-method"})[0] == 422
    assert get_pitch(app, p["pitch_ref"]) == p
    with pytest.raises(PitchError):
        candidate_specs([{"mechanism": "momentum", "window": False}])


def test_real_public_method_frozen_study_reaches_the_fifth_pool(app, monkeypatch):
    from math import sin

    from finahinking.p8_2.data_sources import FixtureMarketDataSource
    from tests.research.test_factor_study_application import wait_study
    from tests.research.test_method_factor_journey import prepared

    service = app.research_service
    # Positive control: later synthetic returns are caused by the already observed
    # low-turnover signal. This fixture has no empirical or portfolio interpretation.
    load_fixture = FixtureMarketDataSource.snapshot

    def positive_control(source, symbol):
        raw = load_fixture(source, symbol)
        prior, bars = 100, []
        for idx, row in enumerate(raw.observations):
            price = prior * (1.001 - .007 * sin((idx - 3) / 3))
            bars.append(replace(row, open=prior, high=max(prior, price) * 1.002,
                                low=min(prior, price) * .998, close=price))
            prior = price
        return replace(raw, observations=tuple(bars))

    monkeypatch.setattr(FixtureMarketDataSource, 'snapshot', positive_control)
    original = service.export_method_handoff
    # Reuse the existing complete proposal fixture, with the actual public-behaviour
    # skill routed by the application alongside factor discovery before export.
    monkeypatch.setattr(service, 'export_method_handoff', lambda job_id, request:
                        original(job_id, replace(request, purposes=('public-behavior', 'factor-mining'))))
    job, handoff, artifact, _, fields = prepared(service)
    attachment = service.attach_research_fields(job['job_id'], fields)
    service.start()
    created = service.create_method_factor_study(job['job_id'], handoff, artifact['artifact_ref'],
                                                attachment_ref=attachment['attachment_ref'], idempotency_key='pitch-study')
    validated = wait_study(service, created['study_id'], 'validation')
    service.freeze_factor_study(created['study_id'], validated['validation']['experiments'][0]['experiment_id'])
    service.test_factor_study(created['study_id'], 'pitch-once')
    tested = wait_study(service, created['study_id'], 'test')
    evidence_job = tested['test_job_id']
    assert (evidence_job, job['instrument']) in pitch_study.source_jobs(app, job['snapshot_ref'])
    pitch = create(app, {'snapshot_ref': job['snapshot_ref'], 'method_job': evidence_job})
    source = pool(pitch, 'PUBLIC_METHOD')['members'][0]
    assert source['instrument'] == job['instrument'] and source['source']['job_id'] == evidence_job
    before_test = {'snapshot_ref': job['snapshot_ref'], 'method_job': evidence_job, 'as_of': '2026-03-01'}
    assert submit(app, before_test)[0] == 422


@pytest.mark.parametrize('question', ['低关注公司中，现金流稳定的一组能否优于低质量组？',
                                      '公告披露后次日上涨的概率是多少？', '成交占比能比绝对额更好解释价格波动吗？'])
def test_external_mechanisms_cannot_be_falsified_by_only_prices(app, question):
    p = create(app, {'question': question})
    assert p['decision']['status'] == 'proxy_only'
    assert not pool(p, 'AUTO_SCAN')['members'] and not pool(p, 'MODEL')['members']


def test_older_observation_cannot_hide_the_latest_matured_prices(app):
    p = submit(app, {'user_instrument': 'EQ-A'})[2]
    old = replace(lab_sample(), as_of=p['formation'])
    ref = app.research_service.snapshots.save(old)
    assert submit(app, {'pitch_ref': p['pitch_ref'], 'observation_ref': ref}, path=API + '/observe')[0] == 409
    assert app.route('GET', API, query={'ref': [p['pitch_ref']]})[2]['observation'] == p['observation']
    response = submit(app, {'action': 'observe', 'pitch_ref': p['pitch_ref'], 'observation_ref': ref}, path=BASE)
    assert response[0] == 409 and '五种来源分别表现如何' in response[2] and '逐标的远期核对' in response[2]


def test_error_form_and_reopened_pitch_preserve_data_question_and_choices(app):
    data = replace(lab_sample(), mode='CAPTURED', dataset_id='my-table')
    ref = app.research_service.snapshots.save(data)
    default = prefill(app, {})[2]
    assert f'value="{ref}" selected' in default
    values = {'snapshot_ref': ref, 'user_instrument': 'EQ-A', 'as_of': '2026-04-02T16:20:00+00:00', 'cost_bps': 14}
    invalid = submit(app, {**values, 'cost_bps': -1}, path=BASE)
    assert invalid[0] == 422 and f'value="{ref}" selected' in invalid[2] and 'value="EQ-A"' in invalid[2]
    assert 'value="2026-04-02T16:20:00+00:00"' in invalid[2] and '<details open><summary>调整观察' in invalid[2]
    pitch = submit(app, values)[2]
    opened = prefill(app, {'ref': [pitch['pitch_ref']]})[2]
    assert 'value="2026-04-02T16:20:00+00:00"' in opened and 'value="14.0"' in opened
    assert 'value="EQ-A"' in opened and f'value="{ref}" selected' in opened
    assert submit(app, {'snapshot_ref': ['broken']}, BASE)[0] == 422
