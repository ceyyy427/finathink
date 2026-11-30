"""Research can start with one input while retaining explicit choices and provenance."""
import shutil
from contextlib import closing
from html.parser import HTMLParser
from importlib.resources import files

import pytest

from finahinking.local_app import LocalAppConfig, LocalApplication
from finahinking.research.asset_catalog import ResearchAssetCatalog
from finahinking.research.asset_contracts import AssetLoadError
from finahinking.research.csv_intake import example
from finahinking.research.method_integrity import inspect_assets


class SubmittedForm(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.values = {}
        self.current = ""
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        name = attrs.get("name", "")
        if tag == "input" and name:
            self.values[name] = attrs.get("value", "")
        if tag == "select":
            self.current = name
            self.values[name] = ""
        if tag == "option" and self.current and "selected" in attrs:
            self.values[self.current] = attrs["value"]

    def handle_endtag(self, tag):
        if tag == "select":
            self.current = ""


def test_first_preview_infers_columns_then_only_needs_confirmation(tmp_path):
    text, _ = example()
    with closing(LocalApplication(LocalAppConfig(db_path=str(tmp_path / "state.db"), offline=True))) as app:
        def submit(**values):
            return app.route("POST", "/research/csv-intake", body={"_csrf": app.csrf_token, "csv": text, **values})

        status, _, html = submit(action="preview")
        assert status == 200 and "核对行情预览" in html
        fields = SubmittedForm(html).values
        assert fields["map.close"] == "收盘价"
        assert fields["price_currency"] == "UNKNOWN" and fields["retrieved_at"]
        assert "原始出处未提供" in fields["source_declaration"]
        assert not list((app.artifact_root / "snapshots").glob("*.json"))
        # Use only the editable form's fields, as a native browser does.
        submitted = {k: v for k, v in fields.items() if k.startswith("map.") or k in {
            "_csrf", "price_currency", "volume_unit", "adjustment", "retrieved_at", "source_declaration", "preview_ref"}}
        status, _, address = submit(action="freeze", **submitted)
        assert status == 303 and "快照已冻结" in app.route("GET", address)[2]
        assert len(list((app.artifact_root / "snapshots").glob("*.json"))) == 1
        assert submit(action="freeze", **{**submitted, "map.high": "最低价", "map.low": "最高价"})[0] >= 400


def test_unrecognized_columns_and_edited_provenance_are_retained(tmp_path):
    text, _ = example()
    custom = text.replace("最高价", "日内峰值", 1)
    with closing(LocalApplication(LocalAppConfig(db_path=str(tmp_path / "data.db"), offline=True))) as app:
        body = {"action": "preview", "_csrf": app.csrf_token, "csv": custom}
        status, _, form = app.route("POST", "/research/csv-intake", body=body)
        assert status == 200 and "请指定最高价的源列" in form and custom in form
        inferred = SubmittedForm(form).values
        assert inferred["map.close"] == "收盘价" and inferred["map.high"] == ""
        fixed = {k: v for k,v in inferred.items() if k.startswith("map.") or k in {
            "price_currency", "volume_unit", "adjustment", "retrieved_at", "source_declaration"}}
        status, _, preview = app.route("POST", "/research/csv-intake", body={
            **body, **fixed, "map.high": "日内峰值", "source_declaration": "我的授权日频档案"})
        assert status == 200 and "核对行情预览" in preview and "我的授权日频档案" in preview
        assert not list((app.artifact_root / "snapshots").glob("*.json"))


def test_method_file_check_detects_corruption_and_distinguishes_external_material(tmp_path):
    source = files("finahinking").joinpath("_package_data", "research_assets")
    root = tmp_path / "assets"
    shutil.copytree(source, root)
    catalog = ResearchAssetCatalog(root)
    receipt = inspect_assets(catalog)
    assert receipt["status"] == "VERIFIED" and len(receipt["manifest_ref"]) == 64
    assert receipt["availability"]["PACKAGED"] == len(receipt["files"])
    assert receipt["availability"]["UPSTREAM_ONLY"] > 0 and receipt["availability"]["MISSING"] > 0
    skill = catalog.get_skill("github-maintainer")
    target = catalog.get_resource(skill.main_resource)
    (root / target.path).write_text("unexpected revision")
    with pytest.raises(AssetLoadError, match="HASH_MISMATCH"):
        inspect_assets(catalog)
