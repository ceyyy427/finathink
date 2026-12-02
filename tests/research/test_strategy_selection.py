"""Cover candidate dependence, chronology, family membership and portable append-only research."""

import csv
import io
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from dataclasses import replace

import numpy as np
import pytest

from finahinking.local_app import LocalAppConfig, LocalApplication
from finahinking.research.lab_notebook import digest
from finahinking.research.practice_inputs import PracticeInputError
from finahinking.research.return_evidence_routes import API as RETURNS
from finahinking.research.selection_inputs import INDUSTRIES, read_csv, sample_csv
from finahinking.research.selection_page import API, BASE
from finahinking.research.selection_statistics import REPLICATIONS, _holm, _joint_null
from finahinking.research.selection_study import archive, create, extend, verify


def frame():
    return list(csv.reader(io.StringIO(sample_csv())))


def document(rows):
    out = io.StringIO(newline="")
    csv.writer(out, lineterminator="\n").writerows(rows)
    return out.getvalue()


def study(rows, **options):
    return create({"source": "table", "csv": document(rows), **options})


@pytest.fixture
def app(tmp_path):
    with closing(LocalApplication(LocalAppConfig(db_path=str(tmp_path / "source" / "app.sqlite3"), offline=True))) as instance:
        yield instance


def post(app, values, target=API):
    return app.route("POST", target, body={"_csrf": app.csrf_token, **values})


def sign(item):
    item["study_ref"] = digest({k: v for k, v in item.items() if k != "study_ref"})
    return item


def test_sample_has_a_frozen_loser_in_holdout_and_matches_after_changes_to_other_candidates():
    rows = frame()
    initial = study(rows)
    training, h = initial["results"].values()
    assert training["selected"] == "趋势" and training["periods"] == 96
    assert training["reality_check_p"] == .087
    assert training["ranking"][0]["holm_p"] == pytest.approx(.2235)
    assert h["periods"] == 24 and h["mean_active_pp"] == pytest.approx(-.8678070833)
    for row in rows[97:]:
        row[2], row[4] = "", 900
    changed = study(rows)
    assert changed["results"] == initial["results"]
    assert changed["study_ref"] != initial["study_ref"]


def test_same_index_across_correlated_candidates_preserves_family_test_and_segment_weights():
    # Centered sums of perfectly anticorrelated columns cancel on every single draw.
    first = np.arange(15.)
    second = np.arange(30., 61.)
    runs = [np.column_stack((a, -a, a)) for a in (first, second)]
    means = np.concatenate(runs).mean(axis=0)
    null = _joint_null(runs, means, 3)
    assert null.shape == (REPLICATIONS, 3)
    np.testing.assert_array_equal(null[:, 0], -null[:, 1])
    np.testing.assert_array_equal(null[:, 0], null[:, 2])
    offsets = [np.array([120., -2., 55.]), np.array([-30., 6., -1.])]
    shifted = [run + delta for run, delta in zip(runs, offsets, strict=True)]
    np.testing.assert_allclose(_joint_null(shifted, np.concatenate(shifted).mean(axis=0), 3), null, atol=1e-12)
    assert _holm([.03, .002, .04, .03]) == pytest.approx([.09, .008, .09, .09])


def test_ties_keep_every_member_and_adding_an_identical_column_does_not_add_joint_draw_risk():
    raw = frame()
    rows = [["date", "benchmark", "A", "C"], *[[r[0], r[1], r[3], r[2]] for r in raw[1:]]]
    first = study(rows)["results"]["training"]
    for row in rows:
        row.append("B" if row is rows[0] else row[2])
    second = study(rows)["results"]["training"]
    assert second["tied"] == ["A", "B"] and second["selected"] == "A"
    assert second["reality_check_p"] == first["reality_check_p"]
    assert len(second["ranking"]) == 3
    flipped = study([[r[0], r[1], r[4], r[3], r[2]] for r in rows])
    assert flipped["results"]["training"] == second


def test_clock_excludes_late_unknown_and_joint_missing_rows_without_rejoining_segments():
    rows = frame()
    rows[21][-1] = "2018-01-01T10:00:00+08:00"
    rows[45][-1] = ""
    rows[70][2] = ""
    rows[75][1] = ""
    rows[96][-1] = "2018-01-01T01:30:00+02:00"  # Still Dec 31 in UTC.
    res = study(rows)["results"]["training"]
    assert res["periods"] == 92 and res["expected"] == 96
    assert [e["reason"] for e in res["excluded"]] == ["late", "undated", "missing", "missing"]
    assert res["run_lengths"] == [20, 23, 24, 4, 21]
    assert res["selected"] and res["reality_check_p"] is None
    for r in rows[1:97]:
        r[-1] = ""
    assert study(rows)["results"]["training"]["clock"] == "retrospective"


def test_missing_months_count_towards_coverage_and_holdout_never_uses_the_training_month():
    raw = frame()
    rows = raw[:97] + raw[109:]  # Drop the first 12 of 24 later months.
    item = study(rows, train_end="2017-12")
    h = item["results"]["holdout"]
    assert h["periods"] == 12 and h["expected"] == 24 and h["hac_ci_pp"] is None
    sparse = study([raw[0], *raw[1:97:2], *raw[97:]], train_end="2017-12")
    assert sparse["results"]["training"]["expected"] == 96 and not sparse["results"]["training"]["selected"]
    held = sparse["results"]["holdout"]
    assert held["status"] == "unselected" and held["submitted"] == held["expected"] == 24
    assert held["mean_active_pp"] is None


def test_degenerate_nonpositive_and_no_joint_rows_are_explained():
    rows = frame()
    for r in rows[1:]:
        r[2] = float(r[1]) + 2
    t = study(rows)["results"]["training"]
    assert t["selected"] == "均衡" and t["reality_check_p"] is None
    for r in rows[1:]:
        r[2], r[3], r[4] = (float(r[1]) - abs(float(v)) - 1 for v in r[2:5])
    t = study(rows)["results"]["training"]
    assert t["reality_check_p"] == 1 and all(r["raw_p"] == 1 for r in t["ranking"])
    for r in rows[1:]:
        r[1] = ""
    s = study(rows)["results"]
    assert not s["training"]["ranking"] and s["holdout"]["status"] == "unselected"


@pytest.mark.parametrize("data", [
    "date,A,B\n2020-01,1,2", "date,benchmark,A,a\n2020-01,1,2,3", "date,benchmark,A,B\n2020-01,1,2",
    "date,benchmark,A,B\n2020-01,1,-101,2", "date,benchmark,A,B\n2020-01,1,nan,2",
    "date,benchmark,A,B\n2020-01,1,2,3\n2020-01,2,3,4",
    "date,benchmark,A,B,available_at\n2020-01,1,2,3,2020-01-01T00:00:00Z",
    "date,benchmark,A,B,break_before\n2020-01,1,2,3,maybe",
    "date,benchmark,A\n2020-01,1,2", "date,benchmark," + ",".join(f"s{i}" for i in range(21)),
])
def test_bad_tables_rejected(data):
    with pytest.raises(PracticeInputError):
        create({"csv": data})


def test_extend_idempotently_preserves_freeze_and_saved_raw_rows():
    rows = frame()
    base = study(rows[:97], train_end=rows[96][0])
    later = document([rows[0], *rows[97:]])
    item = extend(base, later)
    assert item == extend(base, later) == extend(item, later)
    assert base["results"]["holdout"]["status"] == "pending"
    assert base["results"]["training"] == item["results"]["training"]
    assert item["provenance"]["extensions"][0]["parent"] == base["study_ref"]
    assert item["results"] == study(rows, train_end=rows[96][0])["results"]
    assert verify(item)[1]["matches"]
    for wrong in (document([rows[0], rows[5]]), later.replace("均衡", "另一个"), later.replace(rows[100][2], "99")):
        with pytest.raises(PracticeInputError):
            extend(item, wrong)


def test_real_entry_points_scoped_storage_restore_tamper_detection_and_downstream(app, tmp_path):
    assert not archive.recent(app)
    assert app.route("POST", API, body={})[0] == 403
    assert app.route("GET", API + "/other")[0] == 404
    assert post(app, {"source": "sample"}, API + "?source=x")[0] == 422
    code, _, item = post(app, {"source": "sample"})
    assert code == 200 and len(archive.recent(app)) == 1
    ref = item["study_ref"]
    assert app.route("GET", API + "?ref=" + ref)[2] == item
    assert post(app, {}, BASE) == (303, "text/plain", BASE + "?ref=" + ref + "#selection-results")
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert all(stored == item for stored in pool.map(lambda _: archive.save(app, item), range(5)))
    assert app.route("GET", "/research/return-evidence?selection_ref=" + ref)[0] == 200
    code, _, returns = post(app, {"selection_ref": ref}, RETURNS)
    assert code == 200 and returns["provenance"]["selection_freeze_ref"] == item["results"]["training"]["freeze_ref"]
    assert returns["provenance"]["data_mode"] == "synthetic" and returns["inputs"]["rows"][0]["date"] == "2018-01-31"
    assert returns["results"]["uncertainty"]["metrics"]["mean_active_pp"] == item["results"]["holdout"]["mean_active_pp"]
    assert post(app, {"document": returns}, RETURNS + "/verify")[2]["matches"]
    with closing(LocalApplication(replace(app.config, session_id="another"))) as other:
        assert other.route("GET", API + "?ref=" + ref)[0] == 404
        assert post(other, {"selection_ref": ref}, RETURNS)[0] == 404
    with closing(LocalApplication(LocalAppConfig(db_path=str(tmp_path / "other" / "a.sqlite")))) as other:
        receipt = post(other, {"document": json.dumps(item)}, API + "/verify")[2]
        assert receipt["matches"] and receipt["checked"] >= 30 and archive.recent(other) == []
        tampered = deepcopy(item)
        tampered["results"]["training"]["reality_check_p"] = .99
        assert post(other, {"document": tampered}, API + "/verify")[0] == 422
        code, _, diff = post(other, {"document": sign(tampered)}, API + "/restore")
        assert code == 409 and diff["differences"][0]["path"] == "results.training.reality_check_p"
        assert not archive.recent(other)
        assert post(other, {"document": item}, API + "/restore")[2] == item
        assert other.route("GET", API + "/report?ref=" + ref)[2].find("<script") == -1


def test_french_value_weighted_table_only_missing_market_and_industry_sentinels():
    hdr = "This file was created using the 202609 CRSP database.\n"
    monthly = "Average Value Weighted Returns -- Monthly\n," + ",".join(INDUSTRIES) + "\n"
    cells = ",".join(["1.00"] * 9 + ["-99.99"])
    data = hdr + monthly + f"200001,{cells}\n\nAverage Equal Weighted Returns -- Monthly\n"
    market = hdr + ",Mkt-RF,SMB,HML,RF\n200001,1.1,0,0,.2\n200002,-999,0,0,.3\n\n"
    params = {"source": "french", "industry_csv": data, "market_csv": market}
    s = create(params)
    first, second = s["inputs"]["rows"]
    assert first["benchmark"] == 1.3 and second["benchmark"] is None
    assert first["values"][sorted(INDUSTRIES).index("Other")] is None and second["values"] == [None]*10
    assert verify(s)[1]["matches"]
    with pytest.raises(PracticeInputError):
        create({**params, "market_csv": market.removeprefix(hdr)})
    with pytest.raises(PracticeInputError):
        create({**params, "industry_csv": data.replace("Value Weighted", "Equal Weighted")})
    assert read_csv("\ufeff日期,基准,策略１,策略二\n2020-01,1,2,3")[0] == ["策略1", "策略二"]


def test_strong_positive_family_never_has_a_zero_monte_carlo_pvalue():
    raw = frame()
    # Shift a varying candidate by ten percentage points on every training date.
    for row in raw[1:97]:
        row[3] = str(float(row[3]) + 10)
    t = study(raw)["results"]["training"]
    assert t["selected"] == "趋势"
    assert t["reality_check_p"] == t["ranking"][0]["raw_p"] == 1 / (1 + REPLICATIONS)
    assert t["ranking"][0]["holm_p"] == 3 / (1 + REPLICATIONS)


def test_irregular_period_cutoff_must_end_a_submitted_interval_and_preserve_frequency():
    with pytest.raises(PracticeInputError, match="区间终点"):
        create({"csv": "date,benchmark,A,B\n2024-01-03,0,1,2\n2024-01-17,0,2,3",
                "frequency": "observation", "train_end": "2024-01-10"})
