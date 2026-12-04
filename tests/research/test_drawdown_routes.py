"""Exercise archived and restored research through the ordinary workbench API."""

from copy import deepcopy

import pytest

from tests.research.test_selection_replay_routes import post, session

BASE = "/research/drawdown-recovery"
API = "/api" + BASE
RETURNS = "/api/research/return-evidence"
REPLAY = "/api/research/selection-replay"


def test_teaching_path_is_read_only_reproducible_and_has_an_offline_report(tmp_path):
    with session(tmp_path) as app:
        before = app.route("GET", RETURNS)[2]["recent"]
        status, _, result = app.route("GET", API)
        assert status == 200 and result["source"]["kind"] == "sample"
        assert all(t["summary"]["valid"] == 36 for t in result["tracks"].values())
        assert app.route("GET", RETURNS)[2]["recent"] == before
        report = app.route("GET", API + "/report")[2]
        assert "<script" not in report and result["study_ref"] in report
        assert app.route("POST", API + "/verify", body={"document": result})[0] == 403
        assert post(app, API + "/verify", {"document": result})[2]["matches"]
        changed = deepcopy(result)
        changed["tracks"]["relative"]["points"][4]["depth_pct"] = -20.5
        receipt = post(app, API + "/verify", {"document": changed})[2]
        assert not receipt["matches"] and receipt["difference_count"] == 1
        tiny = deepcopy(result)
        tiny["tracks"]["portfolio"]["points"][0]["depth_pct"] = -1e-11
        assert post(app, API + "/verify", {"document": tiny})[2]["difference_count"] == 1
        changed["source"]["title"] = "不同的原件"
        assert post(app, API + "/verify", {"document": changed})[0] == 422


@pytest.mark.parametrize("url", [API + "?return_ref=", API + "?return_ref=abc", API + "?other=x",
                                  API + "?return_ref=&replay_ref=", API + "?k=1&k=2", API + "/report?view=bad"])
def test_invalid_request_cannot_silently_fall_back_to_sample(tmp_path, url):
    with session(tmp_path) as app:
        assert app.route("GET", url)[0] == 422


@pytest.mark.parametrize("parent_api,key,kind", [(RETURNS, "return_ref", "return"), (REPLAY, "replay_ref", "rolling")])
def test_archived_parent_is_a_complete_portable_prerequisite(tmp_path, parent_api, key, kind):
    with session(tmp_path / "source") as app:
        parent = post(app, parent_api, {"source": "sample"})[2]
        link = "?" + key + "=" + parent["study_ref"]
        result = app.route("GET", API + link)[2]
        assert result["source"]["kind"] == kind
        assert result["source"]["ref"] == parent["study_ref"]
        full = app.route("GET", API + "/report" + link)[2]
        summary = app.route("GET", API + "/report" + link + "&view=summary")[2]
        assert full != summary
        assert BASE + link in app.route("GET", parent_api[4:] + "?ref=" + parent["study_ref"])[2]
    with session(tmp_path / "receiver") as new:
        assert new.route("GET", API + link)[0] == 404
        assert post(new, API + "/verify", {"document": result})[0] == 404
        assert post(new, parent_api + "/restore", {"document": parent})[0] == 200
        assert new.route("GET", API + link)[2] == result
        assert new.route("GET", API + "/report" + link)[2] == full
        assert new.route("GET", API + "/report" + link + "&view=summary")[2] == summary
        assert post(new, API + "/verify", {"document": result})[2]["difference_count"] == 0


def test_frozen_return_filter_and_breaks_survive_in_each_track(tmp_path):
    csv = ("date,portfolio,benchmark,break_before\n2020-01,-20,-5,false\n"
           "2020-02,-10,0,false\n2020-03,5,4,true\n2020-04,-10,,false\n2020-06,2,3,false")
    with session(tmp_path) as app:
        parent = post(app, RETURNS, {"source": "table", "csv": csv, "start": "2020-02"})[2]
        result = app.route("GET", API + "?return_ref=" + parent["study_ref"])[2]
        assert result["source"]["start"] == "2020-02-29"
        p, r = result["tracks"]["portfolio"], result["tracks"]["relative"]
        assert p["summary"]["segments"] == 3 and p["summary"]["valid"] == 4
        assert r["summary"]["valid"] == 3 and r["points"][2]["segment"] is None
        assert p["episodes"][0]["status"] == "interrupted"
