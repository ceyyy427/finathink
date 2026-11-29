from html.parser import HTMLParser

import pytest

from finahinking.local_app import LocalAppConfig, LocalApplication
from finahinking.research.lab_notebook import recent_experiments, replay
from finahinking.research.screening_lab_routes import API, BASE
from tests.research.test_screening_lab import CUTOFF, frozen


class ScreenForm(HTMLParser):
    def __init__(self, content):
        super().__init__()
        self.fields = {}
        self.candidates = []
        self.links = []
        self.feed(content)

    def handle_starttag(self, tag, attrs):
        item = dict(attrs)
        if tag == "input" and item.get("name"):
            self.fields[item["name"]] = item.get("value", "")
            if item["name"] == "instrument":
                self.candidates.append((item["value"], "checked" in item))
        if tag == "a" and "href" in item:
            self.links.append(item["href"])


@pytest.fixture
def app(tmp_path):
    app = LocalApplication(LocalAppConfig(db_path=str(tmp_path / "screen.sqlite")))
    yield app
    app.close()


def test_first_get_and_prepare_are_distinct_from_running_and_archiving(app):
    before = set(app.artifact_root.rglob("*"))
    status, content, page = app.route("GET", BASE)
    assert status == 200 and content.startswith("text/html") and "横截面多因子筛选" in page
    assert ScreenForm(page).fields["_csrf"] == app.csrf_token
    assert set(app.artifact_root.rglob("*")) == before
    token = {"_csrf": app.csrf_token}
    assert app.route("GET", API + "/sample")[0] == 405
    assert app.route("POST", API + "/sample", body={})[0] == 403
    assert app.route("POST", API + "/sample", body={**token, "weights": {}})[0] == 422
    assert app.route("POST", API, body=token)[0] == 422
    status, _, sample = app.route("POST", API + "/sample", body=token)
    assert status == 200 and sample["mode"] == "SAMPLE" and len(sample["instruments"]) == 6
    assert app.route("POST", BASE, body={**token, "action": "sample"})[0] == 200
    assert recent_experiments(app)[0] == []
    payload = {**token, **sample["inputs"]}
    status, _, case = app.route("POST", API, body=payload)
    assert status == 201 and case["kind"] == "screen" and case["result"]["coverage"]["eligible"] == 6
    assert case["inputs"]["snapshot_ref"] == sample["snapshot_ref"]
    assert app.route("POST", API, body=payload)[2]["experiment_ref"] == case["experiment_ref"]
    assert len(recent_experiments(app)[0]) == 1
    assert replay(app, case["experiment_ref"])["status"] == "MATCH"


def test_native_result_preserves_inputs_and_selected_candidates_reach_stress_form(app):
    snapshot = frozen(as_of=CUTOFF)
    ref = app.research_service.snapshots.save(snapshot)
    status, _, initial = app.route("GET", BASE + "?snapshot_ref=" + ref)
    assert status == 200 and ScreenForm(initial).fields["lookback"] == "2"
    form = {"_csrf": app.csrf_token, "action": "run", "snapshot_ref": ref, "as_of": CUTOFF,
            "instruments": "", "asset_class": "ALL", "lookback": "2", "max_age_days": "5",
            "momentum_weight": "50", "volatility_weight": "30", "liquidity_weight": "20"}
    status, content, page = app.route("POST", BASE, body=form)
    assert status == 200 and content.startswith("text/html")
    rendered = ScreenForm(page)
    assert [(asset, checked) for asset, checked in rendered.candidates] == [("A", True), ("B", True), ("C", True)]
    case_ref = rendered.fields["from_screen"]
    assert "/research/notebook?ref=" + case_ref in rendered.links
    assert "逐日复核第一名 · A" in page and "65.00" in page
    status, _, stress = app.route("GET", "/research/stress", query={"from_screen": [case_ref], "instrument": ["A", "B"]})
    assert status == 200
    values = ScreenForm(stress).fields
    assert values["snapshot_ref"] == ref
    assert [float(values["weight." + key]) for key in ("A", "B", "C")] == [50, 50, 0]
    assert len(recent_experiments(app)[0]) == 1
    status, _, error = app.route("POST", BASE, body={**form, "lookback": "0"})
    assert status == 422 and 'role="alert"' in error and "回看期数" in error
    assert recent_experiments(app)[0][0]["experiment_ref"] == case_ref
    assert app.route("POST", API, body={"_csrf": app.csrf_token, "snapshot_ref": "f" * 64})[0] == 404
