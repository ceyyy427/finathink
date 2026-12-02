"""Check evidence boundaries, historical parents, and portable reruns through their user-facing routes."""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from datetime import date, timedelta

import pytest

from finahinking.local_app import LocalAppConfig, LocalApplication
from finahinking.research.lab_notebook import digest
from finahinking.research.selection_inputs import sample_csv
from finahinking.research.selection_replay_page import API, BASE

SELECTION = "/api/research/strategy-selection"
RETURNS = "/api/research/return-evidence"


def session(path):
    return closing(LocalApplication(LocalAppConfig(db_path=str(path / "workspace.sqlite"), offline=True)))


def post(app, path, value):
    return app.route("POST", path, body={"_csrf": app.csrf_token, **value})


def read(app, path, ref):
    return app.route("GET", path, query={"ref": [ref]})


def sign(doc):
    doc["study_ref"] = digest({k: v for k, v in doc.items() if k != "study_ref"})
    return doc


def test_old_parent_survives_export_restore_and_parameter_changes_without_upstream_database(tmp_path):
    with session(tmp_path / "source") as app:
        old = post(app, SELECTION, {"source": "sample"})[2]
        status, _, replay = post(app, API, {"selection_ref": old["study_ref"]})
        assert status == 200 and replay["parent"] == old
        assert (replay["results"]["summary"]["expected"], old["results"]["holdout"]["periods"]) == (24, 24)
        assert read(app, API + "/parent", replay["study_ref"])[2] == old
        assert "候选策略比较报告" in read(app, BASE + "/parent", replay["study_ref"])[2]
    ref = replay["study_ref"]
    with session(tmp_path / "recipient") as new:
        assert new.route("GET", API)[2]["recent"] == []
        status, _, rc = post(new, API + "/verify", {"document": replay})
        assert status == 200 and rc["matches"] and rc["study_ref"] == ref
        assert rc["checked"] == rc["parent_checked"] + rc["replay_checked"] and rc["difference_count"] == 0
        assert read(new, API, ref)[0] == 404
        assert read(new, SELECTION, old["study_ref"])[0] == 404
        assert post(new, API + "/restore", {"document": replay}) == (200, "application/json", replay)
        assert read(new, API, ref)[2] == replay
        with ThreadPoolExecutor(4) as pool:
            refs = list(pool.map(lambda _: post(new, API + "/restore", {"document": replay})[2]["study_ref"], range(4)))
        assert refs == [ref] * 4 and len(new.route("GET", API)[2]["recent"]) == 1
        renewed = post(new, API, {"replay_ref": ref, "lookback": 36, "holding": 6, "switch_bps": 0})[2]
        assert renewed["parent"] == old and renewed["study_ref"] != ref
        assert read(new, API, ref)[2]["settings"] == replay["settings"]
        assert read(new, SELECTION, old["study_ref"])[0] == 404
        with closing(LocalApplication(replace(new.config, session_id="another-session"))) as other:
            assert read(other, API + "/parent", ref)[0] == 404
            assert post(other, RETURNS, {"replay_ref": ref})[0] == 404


def test_one_csv_run_creates_evidence_and_hands_off_only_the_common_net_path(tmp_path):
    with session(tmp_path) as app:
        sample = post(app, API, {"source": "sample"})[2]
        values = {"source": "table", "csv": sample_csv(), "title": "我的三种方案", "currency": "CNY", "basis": "net"}
        study = post(app, API, values)[2]
        assert study["parent"]["inputs"]["train_end"] == "2014-12-31"
        assert study["results"] == sample["results"] and study["study_ref"] != sample["study_ref"]
        left = post(app, API, {**values, "train_end": "2017-12"})[2]
        assert left["results"]["summary"]["expected"] == 24
        returns = post(app, RETURNS, {"replay_ref": study["study_ref"]})[2]
        assert returns["provenance"]["replay_ref"] == study["study_ref"]
        assert returns["provenance"]["price_currency"] == "CNY" and returns["provenance"]["data_mode"] == "user"
        for row, p in zip(returns["inputs"]["rows"], study["results"]["periods"], strict=True):
            assert (row["date"], row["portfolio"], row["benchmark"]) == (p["date"], p["net_pct"], p["fixed_pct"])
        assert post(app, RETURNS + "/verify", {"document": returns})[2]["matches"]
        query = {"ref": [study["study_ref"]]}
        full = app.route("GET", API + "/report", query=query)[2]
        summary = app.route("GET", API + "/report", query={**query, "view": ["summary"]})[2]
        assert all(study["study_ref"] in html and '每次重选的依据与持有区间' in html for html in (full, summary))
        assert '逐月持有与收益' in full and '逐月持有与收益' not in summary
        assert all(x not in summary for x in ("<script", "<form", app.csrf_token))


def test_partial_paths_preserve_months_gaps_and_disclosure_clock_at_handoff(tmp_path):
    csv = sample_csv().splitlines()
    del csv[64]
    for i in range(1, 61):
        csv[i] = csv[i].rsplit(",", 1)[0] + ","
    with session(tmp_path) as app:
        study = post(app, API, {"csv": "\n".join(csv)})[2]
        assert study["results"]["summary"]["status"] == "incomplete"
        port = post(app, RETURNS, {"replay_ref": study["study_ref"]})[2]
        rows = port["inputs"]["rows"]
        assert len(rows) == 60 and rows[3]["portfolio"] is None
        # The fixed choice was retrospective, so a later dated outcome cannot certify that choice's availability.
        assert all(row["available_at"] is None for row in rows)
        assert port["results"]["uncertainty"]["metrics"]["paired_observations"] == study["results"]["summary"]["paired"]


def test_changed_decisions_or_original_training_are_detected_before_restore(tmp_path):
    with session(tmp_path) as app:
        original = post(app, API, {"source": "sample"})[2]
        for where in ("parent", "replay"):
            altered = deepcopy(original)
            if where == "parent":
                altered["parent"]["results"]["training"]["selected"] = "防守"
                sign(altered["parent"])
                altered["provenance"]["selection_ref"] = altered["parent"]["study_ref"]
            else:
                altered["results"]["periods"][0]["net_pct"] += 1
            sign(altered)
            status, _, receipt = post(app, API + "/verify", {"document": altered})
            assert status == 200 and not receipt["matches"] and receipt["difference_count"] > 0
            assert any(where == "replay" or x["path"].startswith("parent.results") for x in receipt["differences"])
            assert (receipt["replay_checked"] == 0) == (where == "parent")
            assert post(app, API + "/restore", {"document": altered})[0] == 409
            assert read(app, API, altered["study_ref"])[0] == 404
        broken = deepcopy(original)
        broken["settings"]["holding"] = 1
        assert post(app, API + "/verify", {"document": broken})[0] == 422


@pytest.mark.parametrize("body", [{"source": "sample", "lookback": 2}, {"source": "sample", "holding": True},
                                  {"source": "sample", "switch_bps": "nan"}, {"unexpected": 1},
                                  {"source": "sample", "csv": "secret"}, {"source": "sample", "replay_ref": "a" * 64}])
def test_invalid_settings_and_mixed_sources_preserve_empty_workspace(tmp_path, body):
    with session(tmp_path) as app:
        assert post(app, API, body)[0] == 422
        assert app.route("POST", API, body=body)[0] == 403
        assert app.route("GET", API)[2]["recent"] == []


def test_completed_training_can_wait_for_new_months_and_irregular_sources_are_explained(tmp_path):
    with session(tmp_path) as app:
        pending = post(app, API, {"csv": sample_csv(), "train_end": "2019-12"})[2]
        assert pending["results"]["summary"]["status"] == "pending"
        assert "首个决策日后还没有收益" in read(app, BASE, pending["study_ref"])[2]
        assert post(app, RETURNS, {"replay_ref": pending["study_ref"]})[0] == 422
        # Explicit observation frequency remains an upstream choice even for month-end intervals.
        head, *raw = sample_csv().splitlines()
        source = "\n".join([head, *(f'{date(2010, 1, 1) + timedelta(days=i)},{",".join(r.split(",")[1:-1])},'
                                      for i, r in enumerate(raw))])
        irregular = post(app, SELECTION, {"csv": source, "frequency": "observation"})[2]
        assert irregular["results"]["training"]["selected"]
        assert "比较定期重选" not in read(app, "/research/strategy-selection", irregular["study_ref"])[2]
        assert post(app, API, {"selection_ref": irregular["study_ref"]})[0] == 422

def test_api_restores_original_fingerprints_after_integer_valued_floats_are_reserialized(tmp_path):
    lines = sample_csv().splitlines()
    # Include integer-valued input cells as well as the common 0.0 fees and 1.0 coverage.
    cells = lines[1].split(",")
    cells[1:5] = ["0", "1", "2", "-1"]
    lines[1] = ",".join(cells)
    with session(tmp_path / "source") as app:
        doc = post(app, API, {"csv": "\n".join(lines)})[2]
    raw = json.dumps(doc, ensure_ascii=False)
    compact = re.sub(r"(-?\d+)\.0(?=[,}\]])", r"\1", raw)
    assert json.loads(compact) == doc and digest(json.loads(compact)) != digest(doc)
    with session(tmp_path / "receiver") as app:
        for field, changed in [("switch_bps", 9), ("holding", False)]:
            bad = json.loads(compact)
            bad["settings"][field] = changed
            assert post(app, API + "/restore", {"document": bad})[0] == 422
        altered = json.loads(compact)
        altered["parent"]["inputs"]["rows"][0]["benchmark"] = 4
        assert post(app, API + "/restore", {"document": altered})[0] == 422
        assert app.route("GET", API)[2]["recent"] == []
        status, _, restored = post(app, API + "/restore", {"document": json.loads(compact)})
        assert status == 200 and restored["study_ref"] == doc["study_ref"]
        assert digest(restored) == digest(doc)
        assert post(app, API + "/verify", {"document": compact})[2]["matches"]


def test_imported_pending_can_append_idempotently_and_keep_historical_folds(tmp_path):
    head, *months = sample_csv().splitlines()
    with session(tmp_path / "source") as app:
        pending = post(app, API, {"csv": "\n".join([head, *months[:60]]), "holding": 3, "switch_bps": 20})[2]
    with session(tmp_path / "receiver") as app:
        post(app, API + "/restore", {"document": pending})
        def add(ref, rows):
            return post(app, API + "/extend", {"replay_ref": ref, "csv": "\n".join([head, *rows])})

        first = add(pending["study_ref"], months[60:66])[2]
        assert first["settings"] == pending["settings"] and len(first["results"]["folds"]) == 2
        assert add(first["study_ref"], months[60:66])[2] == first
        changed = months[60].split(",")
        changed[1] = "83.12"
        assert add(first["study_ref"], [",".join(changed)])[0] == 422
        second = add(first["study_ref"], months[66:72])[2]
        assert second["results"]["folds"][:2] == first["results"]["folds"]
        assert second["results"]["periods"][:6] == first["results"]["periods"]
        assert second["provenance"]["freeze_ref"] == pending["provenance"]["freeze_ref"]
        assert post(app, API + "/verify", {"document": second})[2]["matches"]
        assert read(app, API, pending["study_ref"])[2]["results"]["summary"]["status"] == "pending"
        assert read(app, SELECTION, pending["parent"]["study_ref"])[0] == 404


def test_as_of_handoff_preserves_a_calendar_gap_and_rejects_an_undated_observation(tmp_path):
    head, *rows = sample_csv().splitlines()
    del rows[64]
    with session(tmp_path) as app:
        archive = post(app, API, {"csv": "\n".join([head, *rows[:71]])})[2]
        query = {"replay_ref": archive["study_ref"], "as_of": "2016-01-01T00:00:00Z"}
        status, _, returns = post(app, RETURNS, query)
        assert status == 200 and returns["results"]["uncertainty"]["metrics"]["paired_observations"] == 11
        assert len(returns["inputs"]["rows"]) == 12
        assert returns["inputs"]["rows"][4]["portfolio"] is None
        assert post(app, RETURNS + "/verify", {"document": returns})[2]["matches"]
        rows[65] = rows[65].rsplit(",", 1)[0] + ","
        undated = post(app, API, {"csv": "\n".join([head, *rows[:71]])})[2]
        assert post(app, RETURNS, {**query, "replay_ref": undated["study_ref"]})[0] == 422
