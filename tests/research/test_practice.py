"""Behavior at publication boundaries, hand-calculated outcomes and durable, scoped practice."""

import base64
import io
import sqlite3
import zipfile
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import pytest

from finahinking.local_app import LocalAppConfig, LocalApplication
from finahinking.research.lab_inputs import lab_sample
from finahinking.research.practice_catalog import PEOPLE
from finahinking.research.practice_engine import prepare
from finahinking.research.practice_french import aligned_months
from finahinking.research.practice_inputs import PracticeInputError, csv_text, sample
from finahinking.research.practice_page import API, BASE
from finahinking.research.practice_public import FENG_INTERVIEW, FILING_2023, FILING_2024
from finahinking.research.practice_store import read_practice
from finahinking.research.practice_uploads import MAX_FILE_BYTES, decode_table


@pytest.fixture
def app(tmp_path):
    instance = LocalApplication(LocalAppConfig(db_path=str(tmp_path / "app.sqlite3"), offline=True))
    yield instance
    instance.close()


def calculation(kind, rows, **options):
    return prepare(None, {"lesson": kind, "rows": rows, **options})["result"]


def test_momentum_difference_missing_reference_sentinel_and_duplicate_months():
    data = sample("momentum")
    data[0].pop("reference")
    data[1]["small_low"] = -99.99
    item = calculation("momentum", data)
    assert item["rows"][0]["mom_pct"] == 3 and item["rows"][0]["difference_pp"] is None
    assert item["rows"][1]["mom_pct"] is None
    assert item["rows"][2]["difference_pp"] == -.3
    assert item["metrics"] == {"calculated": 2, "compared": 1, "within_rounding": 0, "largest_gap_pp": .3}
    with pytest.raises(PracticeInputError, match="两次"):
        calculation("momentum", data + [dict(data[0])])


PORTFOLIOS = """Table explanation
Average Value Weighted Returns -- Monthly
,SMALL LoPRIOR,ME1 PRIOR2,SMALL HiPRIOR,BIG LoPRIOR,ME2 PRIOR2,BIG HiPRIOR
202501,0,99,2,2,99,4
202502,1,99,0,3,99,2

Average Equal Weighted Returns -- Monthly
,SMALL LoPRIOR,ME1 PRIOR2,SMALL HiPRIOR,BIG LoPRIOR,ME2 PRIOR2,BIG HiPRIOR
202501,0,0,0,0,0,0
"""
REFERENCE = """,Mom
202501,2
202502,-1

 Annual data
2025,76
"""


def zipped(content, name="returns.csv", extra=False):
    handle = io.BytesIO()
    with zipfile.ZipFile(handle, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, content)
        if extra:
            archive.writestr("other.csv", content)
    return handle.getvalue()


def encoded(content):
    return base64.b64encode(content).decode()


def test_two_raw_library_files_identified_by_content_in_either_order_and_reproducible():
    ordinary = prepare(None, {"lesson": "momentum", "source": "library", "reference": PORTFOLIOS,
                              "portfolios": REFERENCE, "first_month": "2025-02"})
    uploaded = prepare(None, {"lesson": "momentum", "source": "library", "file_a": encoded(zipped(REFERENCE)),
                              "file_b": encoded(PORTFOLIOS.encode()), "first_month": "2025-02"})
    assert uploaded == ordinary
    assert [r["mom_pct"] for r in ordinary["result"]["rows"]] == [-1]
    assert ordinary["result"]["metrics"]["largest_gap_pp"] == 0
    assert len(ordinary["provenance"]["reference_sha256"]) == 64
    assert len(aligned_months(PORTFOLIOS, REFERENCE)[0]) == 2
    with pytest.raises(PracticeInputError, match="同类"):
        prepare(None, {"lesson": "momentum", "source": "library", "portfolios": PORTFOLIOS, "reference": PORTFOLIOS})


@pytest.mark.parametrize("raw", [zipped("x", name="../test.csv"), zipped("x", name="data.exe"),
                                 zipped("x", extra=True), zipped(b"a" * (MAX_FILE_BYTES + 1)),
                                 b"PKbroken", b"\xf0\xffinvalid"])
def test_upload_reads_only_one_bounded_text_member(raw):
    with pytest.raises(PracticeInputError):
        decode_table(encoded(raw))


def _bar(day, opened, closed):
    return {"open_at": f"2025-04-{day:02}T09:30:00+08:00", "close_at": f"2025-04-{day:02}T15:00:00+08:00",
            "open": opened, "close": closed}


def test_crossover_waits_for_next_open_tracks_cash_cost_equality_late_signal_and_unknown_halt():
    rows = [_bar(i, o, c) for i, (o, c) in enumerate(
        [(10, 10), (9, 9), (9, 9), (10, 12), (16, 10), (8, 8), (8, 9)], 1)]
    payload = calculation("sma", rows, fast=1, slow=2, fee_bps=100)
    assert [s["signal"] for s in payload["rows"]] == ["", "", "", "上穿", "下穿", "", "上穿"]
    assert [s["fill_price"] for s in payload["rows"] if s["fill"]] == [16, 8]
    assert payload["metrics"]["pending_signal"] == "上穿"
    assert payload["metrics"]["net_return_pct"] == pytest.approx((8 * .99 / (16 * 1.01) - 1) * 100)
    rows[3]["available_at"] = rows[4]["open_at"]
    assert calculation("sma", rows, fast=1, slow=2)["metrics"]["fills"] == 0
    rows[3].pop("available_at")
    rows[4]["tradable"] = "未知"
    halted = calculation("sma", rows, fast=1, slow=2)
    assert not any(s["fill"] for s in halted["rows"])
    assert "重新热身" in halted["rows"][4]["note"]


def test_event_baseline_matches_sessions_and_does_not_fill_an_unobserved_window():
    rows = sample("event")
    opts = {"published_at": "2025-03-03T16:00:00+08:00"}
    result = calculation("event", rows, **opts)
    assert result["metrics"]["gap_excess_pp"] == pytest.approx(9)
    assert [r["ar_pp"] for r in result["rows"]] == [1, -1]
    assert result["metrics"]["car_pp"] == 0
    late = calculation("event", rows, **opts, received_at=rows[1]["open_at"], horizon=1)
    assert late["rows"][0]["start_at"].startswith("2025-03-05")
    pending = calculation("event", rows, **opts, as_of=rows[1]["close_at"])
    assert pending["status"] == "pending" and pending["metrics"]["car_pp"] is None
    rows[1]["tradable"] = False
    assert calculation("event", rows, **opts)["metrics"]["skipped_initial_sessions"] == 1
    rows[2]["available_at"] = "2025-03-20T19:00:00+08:00"
    assert calculation("event", rows, **opts, as_of=rows[4]["close_at"])["metrics"]["car_pp"] is None


def test_holdings_compare_one_revision_as_known_and_never_estimate_cash_from_shares():
    rows = sample("holdings")
    earlier = calculation("holdings", rows, as_of="2025-05-31T00:00:00Z")
    assert earlier["rows"][-1]["delta_shares"] == 250
    assert earlier["rows"][-1]["reported_flow"] is None
    assert earlier["metrics"]["after_cutoff"] == 2
    assert "修订" not in str(earlier["rows"])
    later = calculation("holdings", list(reversed(rows)))
    assert later["rows"][1]["delta_shares"] == 100 and later["metrics"]["superseded"] == 1
    assert later["rows"][-1]["reported_flow"] == 850 and later["rows"][-1]["currency"] == "CNY"
    rows[-1]["basis"] = "拆股前原股数"
    assert calculation("holdings", rows)["rows"][-1]["delta_shares"] is None
    rows[-1]["currency"] = ""
    with pytest.raises(PracticeInputError, match="币种"):
        calculation("holdings", rows)


def test_original_publication_and_actual_receipt_both_gate_visibility():
    rows = sample("holdings")
    rows[2]["received_at"] = "2025-08-06T18:00:00+08:00"
    result = calculation("holdings", rows, as_of="2025-08-05T00:00:00Z")
    assert result["metrics"]["after_cutoff"] == 1
    assert result["rows"][1]["quantity"] == 1250
    rows = sample("investor")
    rows[0]["received_at"] = "2025-03-08T18:00:00+08:00"
    result = calculation("investor", rows, person="fengliu", as_of="2025-03-05T00:00:00Z")
    assert [r["grade"] for r in result["rows"]] == ["线索"]


def test_six_lenses_keep_identity_and_timing_separate_and_preserve_counterevidence():
    exercises = [prepare(None, {"lesson": "investor", "person": person}) for person in PEOPLE]
    assert len({x["result"]["hypothesis"] for x in exercises}) == len(PEOPLE) == 6
    assert all(x["result"]["metrics"]["named_primary"] == 0 for x in exercises)
    rows = sample("investor")
    rows += [{**rows[0], "source_kind": "一手访谈", "identity": "本人署名", "subject": "冯柳",
              "source_ref": "练习自行提供的访谈原件 X", "instrument": "教学证券", "observation": "需核对原件的教学反例"}]
    selected = calculation("investor", rows, person="fengliu", as_of="2025-03-03T18:00:00+08:00")
    assert selected["metrics"]["named_primary"] == 1 and selected["metrics"]["after_cutoff"] == 2
    assert [r["instrument"] for r in selected["rows"] if r["grade"] == "待核署名原件"] == ["教学证券"]
    assert calculation("investor", rows, person="linyuan")["metrics"]["named_primary"] == 0
    with pytest.raises(PracticeInputError, match="重复"):
        calculation("investor", rows + rows[-1:], person="fengliu")


def test_native_json_csv_receipts_scope_backup_and_safe_reentry(app):
    assert app.route("GET", API)[0] == 200
    assert not (app.artifact_root / "research-practice.sqlite3").exists()
    token = {"_csrf": app.csrf_token}
    request = {"lesson": "investor", "person": "fengliu", "source": "custom",
               "csv": csv_text("investor", sample("investor")), **token}
    assert app.route("POST", API, body={"lesson": "investor"})[0] == 403
    status, _, item = app.route("POST", API, body=request)
    assert status == 200
    status, _, location = app.route("POST", BASE, body=request)
    assert status == 303 and parse_qs(urlsplit(location).query)["ref"] == [item["practice_ref"]]
    assert urlsplit(location).fragment == "practice-result"
    assert "带着问题进入 Pitch" in app.route("GET", location.split("#")[0])[2]
    assert "practice_ref=" + item["practice_ref"] in app.route("GET", location.split("#")[0])[2]
    assert app.route("GET", API + "?ref=" + item["practice_ref"])[2] == item
    assert app.route("GET", BASE)[2].count(item["practice_ref"]) == 1
    other = LocalApplication(replace(app.config, session_id="other-session"))
    try:
        assert other.route("GET", API + "?ref=" + item["practice_ref"])[0] == 404
    finally:
        other.close()
    with sqlite3.connect(app.artifact_root / "research-practice.sqlite3") as conn:
        conn.execute("UPDATE practices SET payload='{}' WHERE ref=?", (item["practice_ref"],))
    with pytest.raises(PracticeInputError, match="指纹"):
        read_practice(app, item["practice_ref"])


def test_frozen_bars_use_next_close_and_unrelated_lessons_refuse_a_price_snapshot(app):
    snap = lab_sample()
    ref = app.research_service.snapshots.save(snap)
    status, _, html = app.route("GET", BASE + "?lesson=sma&snapshot_ref=" + ref)
    assert status == 200 and "研究哪只标的" in html
    symbol = snap.instruments[0]
    item = prepare(app, {"lesson": "sma", "snapshot_ref": ref, "instrument": symbol})
    assert item["result"]["metrics"]["fill_model"] == "next_close"
    assert item["provenance"]["snapshot_mode"] == "SAMPLE"
    assert app.route("GET", BASE + "?lesson=event&snapshot_ref=" + ref)[0] == 422


@pytest.mark.parametrize("request_body", [
    {"lesson": "event", "rows": sample("event"), "published_at": "2025-03-04"},
    {"lesson": "momentum", "csv": "月份,恶意列\n2025-03,1"},
    {"lesson": "sma", "fast": True}, {"lesson": "sma", "slow": 10000},
    {"lesson": []}, {"lesson": "investor", "person": []},
    {"lesson": "momentum", "source": "sample", "rows": sample("momentum")},
])
def test_bad_inputs_offer_actionable_error_without_creating_receipts(app, request_body):
    status, _, html = app.route("POST", BASE, body={"_csrf": app.csrf_token, **request_body})
    assert status == 422 and 'role="alert"' in html
    assert not (app.artifact_root / "research-practice.sqlite3").exists()


def test_official_disclosures_name_the_fund_and_separate_unreported_cashflows(app):
    token = {"_csrf": app.csrf_token}
    inputs = {"lesson": "holdings", "source": "public"}
    status, _, item = app.route("POST", API, body={**token, **inputs})
    assert status == 200 and item["source"] == "public"
    result = item["result"]
    assert [r["quantity"] for r in result["rows"]] == [427000000, 385950050]
    assert result["rows"][1]["delta_shares"] == -41049950
    assert all(row["reported_flow"] is None and "基金" in row["manager"] for row in result["rows"])
    assert result["metrics"]["reported_flows"] == 0
    html = app.route("GET", BASE, query={"ref": [item["practice_ref"]]})[2]
    assert f'href="{FILING_2023}"' in html and f'href="{FILING_2024}"' in html
    assert len(prepare(None, {**inputs, "as_of": "2025-04-19T15:00:00+08:00"})["result"]["rows"]) == 1
    interview = prepare(None, {"lesson": "investor", "person": "fengliu", "source": "public"})
    fact, = interview["result"]["rows"]
    assert fact["grade"] == "具名访谈原件" and fact["source_ref"] == FENG_INTERVIEW
    assert "现金流" not in fact["observation"] and "现金流" in interview["result"]["hypothesis"]


def test_incomplete_library_coverage_and_disclosure_pair_identify_what_was_missing():
    extended = REFERENCE.replace("202502,-1", "202502,-1"+chr(10)+"202503,0")
    aligned = prepare(None, {"lesson": "momentum", "source": "library", "portfolios": PORTFOLIOS, "reference": extended})
    assert aligned["provenance"]["alignment"]["reference_only"] == ["202503"]
    rows = sample("holdings")
    rows[2]["received_at"] = "2025-09-15T18:00:00+08:00"
    row = calculation("holdings", rows)["rows"][-1]
    assert row["delta_known_at"].startswith("2025-09-15") and row["available_at"].startswith("2025-08-04")


def test_snapshot_rows_obey_knowledge_cutoff_and_halted_marks_use_last_available_price(app):
    snap = lab_sample()
    symbol = snap.instruments[0]
    visible = sorted((r for r in snap.observations if r.instrument == symbol), key=lambda r: r.timestamp)
    cutoff = visible[45].available_at
    observations = tuple(replace(r, volume=0) if r == visible[30] else r for r in snap.observations)
    snapshot = replace(snap, as_of=cutoff, observations=observations)
    item = prepare(app, {"lesson": "sma", "snapshot_ref": app.research_service.snapshots.save(snapshot),
                         "instrument": symbol})
    assert len(item["inputs"]) == 46
    assert item["inputs"][30]["tradable"] is False
    assert item["provenance"]["snapshot_as_of"] == cutoff.isoformat()
    empty = replace(snap, as_of="1999-01-01T12:00:00Z")
    with pytest.raises(PracticeInputError, match="截止时"):
        prepare(app, {"lesson": "sma", "snapshot_ref": app.research_service.snapshots.save(empty),
                      "instrument": symbol})
    rows = [_bar(i, o, c) for i, (o, c) in enumerate([(9, 9), (8, 8), (12, 12), (14, 15), (1000, 9999)], 1)]
    rows[-1]["tradable"] = False
    halted = calculation("sma", rows, fast=1, slow=2)["rows"]
    assert halted[-1]["equity"] == halted[-2]["equity"] and "估值沿用" in halted[-1]["note"]
