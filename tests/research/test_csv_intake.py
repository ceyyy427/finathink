from contextlib import closing

import pytest

from finahinking.data.local_price_file import LocalPriceFileError, price_snapshot
from finahinking.local_app import LocalAppConfig, LocalApplication
from finahinking.research.csv_intake import columns_and_mapping, example, preview
from finahinking.research.lab_inputs import format_example

API = "/api/research/csv-intake"


def test_csv_and_json_freeze_the_same_observations_and_declarations(tmp_path):
    csv, metadata = example()
    custom = '\ufeff' + csv.replace("标的代码", '"My,ID"').replace("收盘价", "我的收盘")
    with closing(LocalApplication(LocalAppConfig(db_path=str(tmp_path / "app.sqlite"), offline=True))) as app:
        def post(action, **values):
            status, _, payload = app.route("POST", API + "/" + action, body={**values, "_csrf": app.csrf_token})
            return status, payload

        assert app.route("GET", "/research/csv-intake?example=1")[0] == 200
        assert app.route("POST", API + "/columns", body={"csv": csv})[0] == 403
        status, detected = post("columns", csv=custom)
        assert status == 200 and detected["columns"][0] == "My,ID"
        assert not {"instrument", "close"} & detected["mapping"].keys()
        mapping = {**detected["mapping"], "instrument": "My,ID", "close": "我的收盘"}
        body = {"csv": custom, "mapping": mapping, "metadata": metadata}
        status, summary = post("preview", **body)
        expected = price_snapshot(format_example(), multi=True).fingerprint
        assert status == 200 and not summary["frozen"] and summary["snapshot_ref"] == expected
        proof = summary["preview_ref"]
        assert not (app.artifact_root / "snapshots" / (expected + ".json")).exists()
        for changed in ({"csv": custom + "\r\n"}, {"metadata": {**metadata, "source_declaration": "另一次确认"}}):
            assert post("freeze", **{**body, **changed}, preview_ref=proof)[0] == 409
        # Equivalent prices with different source columns still require a new preview.
        duplicate_close = custom.replace("我的收盘", "我的收盘,备用收盘", 1)
        dup_lines = duplicate_close.splitlines()
        for i in range(1, len(dup_lines)):
            values = dup_lines[i].split(",")
            values.insert(7, values[6])
            dup_lines[i] = ",".join(values)
        twice = "\r\n".join(dup_lines)
        document = {**body, "csv": twice}
        base = post("preview", **document)[1]
        assert base["snapshot_ref"] == expected
        swapped = {**document, "mapping": {**mapping, "close": "备用收盘"}}
        assert post("preview", **swapped)[1]["snapshot_ref"] == expected
        assert post("freeze", **swapped, preview_ref=base["preview_ref"])[0] == 409
        for _ in range(2):
            status, saved = post("freeze", **body, preview_ref=proof)
            assert status == 200 and saved["frozen"] and saved["snapshot_ref"] == expected
        assert len(list((app.artifact_root / "snapshots").glob("*.json"))) == 1
        assert app.route("GET", "/research/screener?snapshot_ref=" + expected)[0] == 200


def test_unknowns_ambiguous_columns_and_malformed_records():
    csv, meta = example()
    mapping = columns_and_mapping(csv)["mapping"]
    ambiguous = csv.replace("收盘价", "收盘价,close", 1)
    assert "close" not in columns_and_mapping(ambiguous)["mapping"]
    for content in ("代码, 代码 ", "A,a", '"unfinished', "A,\n1,2", "\n1,2", "x," * 64 + "y"):
        with pytest.raises(LocalPriceFileError):
            columns_and_mapping(content)
    for bad in (csv.replace("False", "未知"), csv.replace("False", "False,extra"),
                csv.replace("T16:15:00Z", "T15:00:00Z"), csv.replace("T16:15:00Z", "T16:15:00"),
                csv.replace(",EQUITY", ",混合")):
        with pytest.raises(LocalPriceFileError):
            preview(bad, mapping, meta)
    with pytest.raises(LocalPriceFileError):
        preview(csv, {**mapping, "open": mapping["close"]}, meta)
    snapshot, _ = preview(csv.replace("False", ""), mapping, meta)
    assert all(row.suspended is None for row in snapshot.observations)


def test_quoted_thousands_are_unambiguous_and_invalid_prices_name_the_column():
    csv, metadata = example()
    mapping = columns_and_mapping(csv)["mapping"]
    ref = price_snapshot(format_example(), multi=True).fingerprint
    grouped = csv.replace(",6000,", ',"6,000",')
    assert grouped != csv and preview(grouped, mapping, metadata)[0].fingerprint == ref
    for bad in ('"60,00"', "NaN", "Inf"):
        with pytest.raises(LocalPriceFileError, match="第 2 行的成交量"):
            preview(csv.replace(",6000,", "," + bad + ","), mapping, metadata)
