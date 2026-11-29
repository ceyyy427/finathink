"""Both browser forms keep usable snapshots accessible in bounded, damaged histories."""

from dataclasses import replace

import pytest

from finahinking.data.snapshot_store import SnapshotStore
from finahinking.local_app import LocalAppConfig, LocalApplication
from finahinking.research.lab_snapshot_picker import PICKER_LIMIT
from tests.research.test_screening_lab import frozen


@pytest.mark.parametrize("base", ["/research/screener", "/research/stress"])
def test_selected_snapshot_outside_bounded_history_and_unrelated_corruption(tmp_path, monkeypatch, base):
    app = LocalApplication(LocalAppConfig(db_path=str(tmp_path / "app.sqlite3")))
    try:
        # Write directly through the store: GET requests must leave the research service unopened.
        store = SnapshotStore(app.artifact_root / "snapshots")
        series = frozen()
        refs = sorted(store.save(replace(series, dataset_id=f"history-{i}")) for i in range(PICKER_LIMIT + 2))
        broken = "0" * 64
        (store.root / (broken + ".json")).write_text("incomplete snapshot", encoding="utf-8")
        stamps = {p: p.stat().st_mtime_ns for p in app.artifact_root.rglob("*")}
        original_load = SnapshotStore.load
        loaded = []

        def observe_load(self, ref):
            loaded.append(ref)
            return original_load(self, ref)

        monkeypatch.setattr(SnapshotStore, "load", observe_load)
        code, _, index = app.route("GET", base)
        assert code == 200 and len(loaded) == PICKER_LIMIT
        assert f'<option value="{refs[0]}"' in index and f'<option value="{refs[-1]}"' not in index
        assert "1 份快照无法读取" in index and "按完整指纹载入快照" in index

        loaded.clear()
        code, _, selected = app.route("GET", base, query={"snapshot_ref": [refs[-1]]})
        assert code == 200 and f'<option value="{refs[-1]}" selected>' in selected
        assert loaded.count(refs[-1]) == 1 and len(loaded) <= PICKER_LIMIT
        assert "按完整指纹载入快照" in selected

        assert app.route("GET", base, query={"snapshot_ref": ["f" * 64]})[0] == 404
        code, _, damaged = app.route("GET", base, query={"snapshot_ref": [broken]})
        assert code == 422 and "所选快照未通过完整性校验" in damaged and "重新选择行情" in damaged
        assert app._research_application is None
        assert {p: p.stat().st_mtime_ns for p in app.artifact_root.rglob("*")} == stamps
    finally:
        app.close()
