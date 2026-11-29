from dataclasses import replace
from html.parser import HTMLParser

import pytest

from finahinking.local_app import LocalAppConfig, LocalApplication
from finahinking.research.forward_lab_routes import API, BASE
from finahinking.research.lab_notebook import get_experiment, recent_experiments, replay
from tests.research.test_forward_lab import CUTOFF, EVALUATION, MOMENTUM, snapshot


class ValidationForm(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.in_form = False
        self.selected = None
        self.fields = {}
        self.links = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if tag == "a" and "href" in data:
            self.links.append(data["href"])
        if tag == "form":
            self.in_form = data.get("aria-labelledby") == "forward-inputs"
        if not self.in_form:
            return
        if tag in {"input", "button"} and data.get("name"):
            self.fields[data["name"]] = data.get("value", "")
        if tag == "select":
            self.selected = data.get("name")
        if tag == "option" and self.selected and "selected" in data:
            self.fields[self.selected] = data["value"]

    def handle_endtag(self, tag):
        if tag == "form":
            self.in_form = False
        if tag == "select":
            self.selected = None


@pytest.fixture
def app(tmp_path):
    app = LocalApplication(LocalAppConfig(db_path=str(tmp_path / "forward.sqlite"), offline=True))
    yield app
    app.close()


def test_get_and_prepare_never_archive_and_sample_can_run_from_form_or_api(app):
    before = set(app.artifact_root.rglob("*"))
    status, mime, empty = app.route("GET", BASE)
    assert status == 200 and mime.startswith("text/html") and "准备合成样例" in empty
    assert "排名验证" in empty and "导入自己的行情" in empty
    assert set(app.artifact_root.rglob("*")) == before
    token = {"_csrf": app.csrf_token}
    assert app.route("GET", API + "/sample")[0] == 405
    assert app.route("GET", BASE + "?snapshot_ref=" + "a" * 64)[0] == 404
    assert app.route("POST", API + "/sample", body={})[0] == 403
    assert app.route("POST", API + "/sample", body={**token, "from_screen": "a" * 64})[0] == 422
    assert app.route("POST", API, body=token)[0] == 422
    status, _, sample = app.route("POST", API + "/sample", body=token)
    assert status == 200 and sample["inputs"]["snapshot_ref"] == sample["snapshot_ref"]
    assert sample["inputs"]["evaluation_as_of"] == sample["inputs"]["as_of"]
    status, _, ready = app.route("POST", BASE, body={**token, "action": "sample"})
    assert status == 200 and ValidationForm(ready).fields["snapshot_ref"] == sample["snapshot_ref"]
    status, _, selected = app.route("GET", BASE + "?snapshot_ref=" + sample["snapshot_ref"])
    assert status == 200 and ValidationForm(selected).fields == ValidationForm(ready).fields
    assert recent_experiments(app)[0] == []
    form = ValidationForm(selected).fields
    assert app.route("POST", BASE, body={**form, "_csrf": ""})[0] == 403
    status, mime, html = app.route("POST", BASE, body=form)
    assert status == 200 and mime.startswith("text/html") and "4 / 6 期可比较前后组" in html
    assert "75.00%" in html and "事后研究" in html and "尚未到期" in html and "逐期复核" in html
    assert 'role="region"' in html and 'tabindex="0"' in html and '<th scope="col">' in html
    status, _, case = app.route("POST", API, body={**token, **sample["inputs"]})
    assert status == 201 and case["kind"] == "forward" and "source_ref" not in case
    assert "/research/notebook?ref=" + case["experiment_ref"] in ValidationForm(html).links
    assert len(recent_experiments(app)[0]) == 1
    assert replay(app, case["experiment_ref"])["status"] == "MATCH"
    status, _, invalid = app.route("POST", BASE, body={**form, "holding_periods": "100"})
    assert status == 422 and 'role="alert"' in invalid and "持有期数" in invalid
    assert ValidationForm(invalid).fields["holding_periods"] == "100"
    assert len(recent_experiments(app)[0]) == 1


def test_screen_lineage_uses_original_universe_source_rules_and_scope(app):
    frozen = snapshot(changes={("A", 3): {"suspended": True}})
    ref = app.research_service.snapshots.save(frozen)
    token = {"_csrf": app.csrf_token}
    status, _, parent = app.route("POST", "/api/research/screener", body={**token, "snapshot_ref": ref,
                                 "as_of": "2026-01-08T16:15:00Z", "weights": MOMENTUM, "lookback": 2})
    assert status == 201 and "A" not in {row["instrument"] for row in parent["result"]["rows"]}
    parent_ref = parent["experiment_ref"]
    parent_count = len(recent_experiments(app)[0])
    status, _, page = app.route("GET", BASE + "?from_screen=" + parent_ref)
    assert status == 200 and "来源筛选" in page
    form = ValidationForm(page).fields
    assert form["from_screen"] == parent_ref and form["snapshot_ref"] == ref
    assert form["as_of"] == parent["inputs"]["as_of"] and form["instruments"] == ""
    assert form["lookback"] == "2" and float(form["momentum_weight"]) == 1
    assert "/research/notebook?ref=" + parent_ref in ValidationForm(page).links
    assert len(recent_experiments(app)[0]) == parent_count

    params = {**token, "source_ref": parent_ref, "period_count": 2, "spacing_days": 1,
              "holding_periods": 1, "evaluation_as_of": EVALUATION}
    status, _, case = app.route("POST", API, body=params)
    assert status == 201 and case["source_ref"] == parent_ref
    assert case["inputs"].items() >= parent["inputs"].items()
    historical, final = case["result"]["periods"]
    assert "A" in {r["instrument"] for r in historical["rows"]}
    assert "A" not in {r["instrument"] for r in final["rows"]}
    assert replay(app, case["experiment_ref"])["status"] == "MATCH"
    status, _, changed = app.route("POST", BASE, body={**form, "lookback": "3"})
    assert status == 200 and "本次验证已修改来源筛选的回看期数" in changed
    assert get_experiment(app, parent_ref) == parent
    assert len(recent_experiments(app)[0]) == 3

    for submitted in [{**params, "as_of": CUTOFF}, {**params, "snapshot_ref": "f" * 64},
                      {**params, "from_screen": parent_ref}, {**params, "source_ref": case["experiment_ref"]}]:
        assert app.route("POST", API, body=submitted)[0] == 422
    assert app.route("GET", BASE, query={"from_screen": [parent_ref, parent_ref]})[0] == 422
    assert app.route("GET", BASE, query={"from_screen": [parent_ref], "snapshot_ref": [ref]})[0] == 422
    assert len(recent_experiments(app)[0]) == 3
    own = app.config
    for other in (replace(own, session_id="other-session"), replace(own, principal_id="other-person")):
        app.config = other
        assert app.route("GET", BASE + "?from_screen=" + parent_ref)[0] == 404
        assert app.route("POST", API, body={**params, "_csrf": app.csrf_token})[0] == 404
        assert recent_experiments(app)[0] == []
