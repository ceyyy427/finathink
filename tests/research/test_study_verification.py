"""Check discrete fields exactly while comparing measured returns within tolerance."""

from contextlib import closing
from copy import deepcopy

import pytest

from finahinking.local_app import LocalAppConfig, LocalApplication
from finahinking.research.lab_notebook import digest
from finahinking.research.selection_replay_page import API
from finahinking.research.study_verification import compare_results


@pytest.mark.parametrize(("submitted", "recalculated", "matches"), [
    (1.0, 1, True), (0.0, 0, True), (1.0000000001, 1, False), (1e-11, 0, False),
    (float(2**53), 2**53 + 1, False),
    (True, 1, False), (1, True, False), (False, 0.0, False), (0.0, False, False),
    (True, True, True), (False, True, False),
    (1, 1.0000000001, True), (1e-11, 0.0, True), (1e-7, 0.0, False),
])
def test_numeric_comparison_follows_recomputed_field_type(submitted, recalculated, matches):
    receipt = compare_results("record", "method", {"value": submitted}, {"value": recalculated})
    assert receipt["matches"] is matches
    assert receipt["differences"] == ([] if matches else [
        {"path": "results.value", "expected": submitted, "actual": recalculated}])


def test_re_signed_fractional_fold_index_cannot_be_restored(tmp_path):
    with closing(LocalApplication(LocalAppConfig(db_path=str(tmp_path / "app.sqlite"), offline=True))) as app:
        code, _, original = app.route("POST", API, body={"_csrf": app.csrf_token, "source": "sample"})
        assert code == 200
        edited = deepcopy(original)
        edited["results"]["folds"][0]["fold"] = 1.0000000001
        edited["study_ref"] = digest({k: v for k, v in edited.items() if k != "study_ref"})
        body = {"_csrf": app.csrf_token, "document": edited}
        code, _, receipt = app.route("POST", API + "/verify", body=body)
        assert code == 200 and not receipt["matches"]
        assert receipt["differences"] == [
            {"path": "results.folds[0].fold", "expected": 1.0000000001, "actual": 1}]
        assert app.route("POST", API + "/restore", body=body)[0] == 409
        assert app.route("GET", API, query={"ref": [edited["study_ref"]]})[0] == 404
        assert app.route("GET", API, query={"ref": [original["study_ref"]]})[2] == original
