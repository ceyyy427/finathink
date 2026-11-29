"""Opt-in first-report observations and their independent, per-person release gate."""
import json
import re
from concurrent.futures import ThreadPoolExecutor

import pytest

from finahinking import __version__, first_report_trial, first_report_trial_page
from finahinking.first_report import QUESTION
from finahinking.first_report_trial import BASE, TrialStore
from finahinking.local_app import LocalAppConfig, LocalApplication
from finahinking.trial_receipts import SCHEMA, aggregate, main, validate_receipt
from tests.research.test_application_service import wait_for


@pytest.fixture
def app(tmp_path):
    instance = LocalApplication(LocalAppConfig(db_path=str(tmp_path / "trial.sqlite3")))
    try:
        yield instance
    finally:
        instance.close()


def post(app, action, **values):
    return app.route("POST", BASE + "/" + action, body={"_csrf": app.csrf_token, **values})


def enrollment(person=17, attempt=36, *, kind="automation"):
    return {"trial": f"{attempt:032x}", "participant": f"{person:032x}", "kind": kind,
            "consent": kind == "human"}


def mark(app, trial, outcome="blocked", blocker="readiness", edits="none", **more):
    return post(app, "finish", trial=trial, outcome=outcome, blocker=blocker,
                maintainer_edits=edits, **more)


def example(person, attempt, *, outcome="blocked", edits="none", kind="human"):
    """Isolated test-only documents; never operator observations or release assets."""
    published = outcome == "report-opened"
    return {"schema": SCHEMA, "release": __version__, "participant_id": f"{person:032x}",
            "attempt_id": f"{attempt:032x}", "participant_type": kind, "consent": kind == "human",
            "source": "local-app" if published else "preinstall-form", "outcome": outcome,
            "blocker": None if published else "install", "maintainer_edits": edits,
            "data_mode": "SAMPLE" if published else None,
            "publication_digest": f"{attempt + 321:064x}" if published else None}


def test_enrollment_is_explicit_repeatable_and_off_the_normal_journey(app):
    path = TrialStore(app).path
    assert app.route("GET", "/start")[0] == 200
    assert app.route("GET", BASE)[0] == 200
    assert not path.exists()
    entry = enrollment(kind="human")
    assert post(app, "enroll", **{**entry, "consent": False})[0] == 422
    assert post(app, "enroll", **{**entry, "note": "private customer note"})[0] == 422
    assert app.route("POST", BASE + "/enroll", body=entry)[0] == 403
    assert not path.exists()
    with ThreadPoolExecutor(max_workers=2) as threads:
        returned = list(threads.map(lambda _: post(app, "enroll", **entry)[0], range(2)))
    assert returned == [200, 200]
    assert path.stat().st_mode & 0o777 == 0o600
    assert post(app, "enroll", **{**entry, "trial": "d" * 32})[0] == 200
    assert len(TrialStore(app).recent()) == 1
    assert post(app, "enroll", **{**entry, "participant": "c" * 32})[0] == 422
    assert app.route("GET", f"{BASE}/receipt/{entry['trial']}.json")[0] == 404
    assert app.research_service.list_jobs()["total"] == 0


def test_blockers_remain_immutable_across_retries_restart_and_scopes(app):
    first, retry = enrollment(), enrollment(attempt=37)
    post(app, "enroll", **first)
    assert mark(app, first["trial"], blocker="")[0] == 422
    assert mark(app, first["trial"], blocker="owner credentials: value")[0] == 422
    assert mark(app, first["trial"], report_status="AVAILABLE")[0] == 422
    assert mark(app, first["trial"])[0] == 200
    assert mark(app, first["trial"])[0] == 200
    assert mark(app, first["trial"], blocker="run")[0] == 422
    assert post(app, "enroll", **retry)[0] == 200
    assert mark(app, retry["trial"], blocker="run", edits="data")[0] == 200
    receipt_url = f"{BASE}/receipt/{first['trial']}.json"
    other = LocalApplication(LocalAppConfig(db_path=app.config.db_path, session_id="another-session"))
    try:
        assert other.route("GET", receipt_url)[0] == 404
        assert first["trial"] not in other.route("GET", BASE)[2]
    finally:
        other.close()
    history = app.route("GET", f"{BASE}/history/{retry['trial']}.json")[2]
    assert [r["blocker"] for r in history] == ["readiness", "run"]
    assert {r["participant_id"] for r in history} == {first["participant"]}
    assert all(r["participant_type"] == "automation" and r["consent"] is False for r in history)
    reopened = LocalApplication(LocalAppConfig(db_path=app.config.db_path))
    try:
        assert reopened.route("GET", receipt_url)[2] == history[0]
    finally:
        reopened.close()


def test_unfinished_older_release_can_be_revisited_without_blocking_a_new_enrollment(app, monkeypatch):
    old, new = enrollment(attempt=301), enrollment(attempt=302)
    old_release = "0.1.0"
    with monkeypatch.context() as prior:
        prior.setattr(first_report_trial, "__version__", old_release)
        prior.setattr(first_report_trial_page, "__version__", old_release)
        assert post(app, "enroll", **old)[0] == 200
    # Replaying or opening the old attempt presents its original release and recovery link.
    for result in (post(app, "enroll", **old), app.route("GET", f"{BASE}?trial={old['trial']}")):
        assert result[0] == 200 and "旧版本的未完成尝试" in result[2] and old_release in result[2]
        assert f"{BASE}?participant={old['participant']}" in result[2]
        assert f"/start?trial={old['trial']}" not in result[2]
    code, _, guide = app.route("GET", f"/start?trial={old['trial']}")
    assert code == 200 and f"{BASE}?trial={old['trial']}" in guide and 'id="start-submit"' not in guide
    assert post(app, "submit", trial=old["trial"], snapshot_ref="a" * 64, instrument="AAA",
                question=QUESTION, as_of="2026-10-01")[0] == 422
    assert post(app, "enroll", **{**new, "kind": "human", "consent": True})[0] == 422
    assert f"/start?trial={new['trial']}" in post(app, "enroll", **new)[2]
    assert f"/start?trial={new['trial']}" in post(app, "enroll", **enrollment(attempt=303))[2]
    store = TrialStore(app)
    assert len(store.recent()) == 2
    assert store.get(old["trial"])["receipt"] is None and store.get(new["trial"])["receipt"] is None
    assert mark(app, old["trial"], blocker="launch")[0] == 200
    assert mark(app, new["trial"], blocker="run")[0] == 200
    old_record, = app.route("GET", f"{BASE}/history/{old['trial']}.json")[2]
    new_record, = app.route("GET", f"{BASE}/history/{new['trial']}.json")[2]
    assert (old_record["release"], old_record["blocker"]) == (old_release, "launch")
    assert (new_record["release"], new_record["blocker"]) == (__version__, "run")
    assert old_record["participant_id"] == new_record["participant_id"]


def test_completion_requires_the_enrolled_job_and_a_real_intact_report(app):
    entry = enrollment()
    post(app, "enroll", **entry)
    trial = entry["trial"]
    _, _, sample = app.route("POST", "/api/research/snapshots/sample",
                             body={"_csrf": app.csrf_token, "instrument": "AAA"})
    values = {"snapshot_ref": sample["snapshot_ref"], "instrument": "AAA",
              "as_of": sample["as_of"][:10], "question": QUESTION}
    assert mark(app, trial, "report-opened", "")[0] == 422
    assert post(app, "submit", trial=trial, **{**values, "question": "another question"})[0] == 422
    assert post(app, "submit", trial=trial, **{**values, "as_of": "2000-01-01"})[0] == 422
    assert post(app, "submit", trial=trial, **values, idempotency_key="someone-elses-run")[0] == 422
    unrelated = app.research_service.submit({**values, "idempotency_key": "outside-the-trial"})
    status, _, queued = post(app, "submit", trial=trial, **values)
    assert status == 202
    assert post(app, "submit", trial=trial, **values)[2]["job_id"] == queued["job_id"]
    assert mark(app, trial, "report-opened", "", job_id=queued["job_id"])[0] == 422
    assert mark(app, trial, "report-opened", "")[0] == 422
    app.research_service.start()
    job = wait_for(app.research_service, queued["job_id"])
    assert job["status"] == "completed" and job["report_status"] == "AVAILABLE"
    assert wait_for(app.research_service, unrelated["job_id"])["status"] == "completed"
    store = TrialStore(app)
    with store.connect(write=True) as db:
        db.execute("UPDATE attempts SET job_id=? WHERE attempt=?", (unrelated["job_id"], trial))
    assert mark(app, trial, "report-opened", "")[0] == 422
    with store.connect(write=True) as db:
        db.execute("UPDATE attempts SET job_id=? WHERE attempt=?", (job["job_id"], trial))
    report = next((app.artifact_root / "reports").rglob(f"{job['run_id']}/complete_report.html"))
    original = report.read_bytes()
    report.write_bytes(original + b"x")
    assert mark(app, trial, "report-opened", "")[0] == 422
    report.write_bytes(original)
    assert mark(app, trial, "report-opened", "")[0] == 200
    value = app.route("GET", f"{BASE}/receipt/{trial}.json")[2]
    assert value["data_mode"] == "SAMPLE" and re.fullmatch("[a-f0-9]{64}", value["publication_digest"])
    assert value["outcome"] == "report-opened" and value["blocker"] is None
    assert all(private not in json.dumps(value, ensure_ascii=False)
               for private in (job["job_id"], job["run_id"], values["snapshot_ref"], QUESTION, "AAA"))
    assert post(app, "submit", trial=trial, **values)[0] == 422


def test_aggregation_retains_blockers_and_nonrespondents_and_separates_automation(tmp_path, capsys):
    records = [
        example(1, 10), example(1, 11, outcome="report-opened"), example(2, 12, outcome="report-opened"),
        example(3, 13, outcome="report-opened"), example(4, 14, outcome="report-opened"),
        example(5, 15), example(6, 16, outcome="report-opened", kind="automation"),
        example(7, 17, outcome="report-opened"),
    ]
    roster = [f"{person:032x}" for person in (1, 2, 3, 4, 5, 8)]
    summary = aggregate([*records, records[0]], roster)
    assert summary["status"] == "TARGET_MET"
    assert summary["authorized_participants"] == 6 and summary["authorized_with_outcome"] == 5
    assert summary["authorized_without_outcome"] == [roster[-1]]
    assert summary["completed_without_maintainer_edits"] == summary["completed_participants"] == 4
    assert summary["authorized_blocked_attempts_by_reason"] == {"install": 2}
    assert summary["blocked_without_completion"] == 1
    assert summary["unconfirmed_human_participants"] == summary["automation_attempts"] == 1
    assert len(summary["attempts"]) == len(records)
    assert aggregate(records)["status"] == "PENDING"
    assert aggregate(records)["authorized_with_outcome"] == 0
    for field in ("unknown", "code", "both", "data"):
        checked = aggregate([records[0], {**records[1], "maintainer_edits": field}, *records[2:]], roster)
        assert checked["status"] == "PENDING" and checked["completed_without_maintainer_edits"] == 3
    assert aggregate([{**records[0], "maintainer_edits": "code"}, *records[1:]], roster)["status"] == "PENDING"

    enrolled = tmp_path / "participants.txt"
    enrolled.write_text("\n".join(roster) + "\n")
    single, batch = tmp_path / "single.json", tmp_path / "local-history.json"
    single.write_text(json.dumps(records[0]))
    batch.write_text(json.dumps(records))
    assert main(["aggregate", "--roster", str(enrolled), str(single), str(batch)]) == 0
    assert json.loads(capsys.readouterr().out) == summary
    assert main(["aggregate"]) == 0
    assert json.loads(capsys.readouterr().out)["authorized_participants"] == 0


def test_forged_fields_conflicting_duplicates_and_mixed_releases_cannot_be_counted(tmp_path):
    base = example(1, 10)
    success = example(1, 11, outcome="report-opened")
    invalid = (
        {**base, "consent": 1}, {**base, "publication_digest": "0" * 64},
        {**base, "meets_target": True}, {**base, "blocker": "snapshot"},
        {**success, "source": "preinstall-form"}, {**success, "publication_digest": None},
        {**success, "data_mode": "https://private.invalid"}, {**success, "consent": False},
        {**base, "maintainer_edits": []}, {**base, "participant_id": "name@example.invalid"},
    )
    for changed in invalid:
        with pytest.raises(ValueError):
            validate_receipt(changed)
    for changed in (
        {**base, "blocker": "launch"},
        {**success, "attempt_id": "a" * 32},
        {**base, "attempt_id": "b" * 32, "participant_type": "automation", "consent": False},
        {**base, "release": "0.1.0"},
    ):
        with pytest.raises(ValueError):
            aggregate([base, success, changed])
    with pytest.raises(ValueError):
        aggregate([base], [base["participant_id"]] * 2)
    duplicate = tmp_path / "ambiguous.json"
    duplicate.write_text(json.dumps(base)[:-1] + ', "consent": true}')
    with pytest.raises(SystemExit) as error:
        main(["aggregate", str(duplicate)])
    assert error.value.code == 1
