"""Package-level state commands, prior archive format and crash-safe publication."""

import hashlib
import json
import os
import sqlite3
import stat
import zipfile
from contextlib import closing
from pathlib import Path

import pytest

from finahinking import maintenance
from finahinking.local_app import LocalAppConfig, LocalApplication


def make_db(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE notes (note TEXT)")
        db.execute("INSERT INTO notes VALUES ('old research')")
    return path


def old_archive(path, members, adjust=None):
    """Build the format that the v0.2.8 writer published, independent of today's writer."""
    files = {name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
             for name, data in members.items()}
    manifest = {"format_version": 1, "private": True,
                "credentials": "Keychain/environment values not read", "files": files}
    encoded = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode()
    if adjust:
        encoded = adjust(manifest, encoded)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for name, data in members.items():
            bundle.writestr(name, data)
        bundle.writestr("manifest.json", encoded)


def workspace_bytes(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def columns(path, table):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        return {r[1] for r in db.execute("SELECT * FROM pragma_table_info(?)", (table,))}


def test_verify_reads_previous_format_with_spaces_and_no_workspace(tmp_path, capsys):
    raw = make_db(tmp_path / "source" / "app.sqlite3").read_bytes()
    members = {"app.sqlite3": raw, "artifacts/reports/原研究/complete_report.html": b"saved report"}
    archive = tmp_path / "previous release.zip"
    old_archive(archive, members)
    before = workspace_bytes(tmp_path)
    assert maintenance.main(["verify", "--archive", str(archive), "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "status": "verified", "archive": str(archive), "format_version": 1,
        "file_count": 2, "total_bytes": sum(map(len, members.values())),
    }
    assert workspace_bytes(tmp_path) == before
    restored = maintenance.restore_state(archive, tmp_path / "old restored")
    assert (restored.parent / "artifacts/reports/原研究/complete_report.html").read_bytes() == b"saved report"


def test_upgrade_migrates_main_and_queue_before_publication_and_keeps_rollback(tmp_path, capsys, monkeypatch):
    from finahinking.research.runtime_service import ResearchRuntimeService

    source = tmp_path / "previous workspace"
    db = make_db(source / "研究 database.sqlite")
    with closing(LocalApplication(LocalAppConfig(db_path=str(db), offline=True))) as app:
        queue = app.research_service.queue.path
    with closing(sqlite3.connect(db)) as connection, connection:
        connection.execute("ALTER TABLE p7_projections DROP COLUMN room_id")
    with closing(sqlite3.connect(queue)) as connection, connection:
        connection.execute("ALTER TABLE factor_studies DROP COLUMN validation_key")
    config = b'{"schema_version": 1, "providers": []}'
    data_config = b'{"schema_version": 1, "connections": []}'
    db.with_suffix(".providers.json").write_bytes(config)
    db.with_suffix(".data-connections.json").write_bytes(data_config)
    before = workspace_bytes(source)
    archive = tmp_path / "rollback copy.zip"
    target = tmp_path / "current workspace"

    def worker_started(self):
        pytest.fail("offline migration started a worker")

    monkeypatch.setattr(ResearchRuntimeService, "start_supervisor", worker_started)
    assert maintenance.main(["upgrade", "--db", str(db), "--backup", str(archive),
                             "--to", str(target), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "upgraded" and result["backup"] == str(archive)
    assert result["file_count"] == maintenance.verify_state(archive)["file_count"]
    assert Path(result["db"]) == target / "app.sqlite3"
    assert workspace_bytes(source) == before
    assert "room_id" in columns(target / "app.sqlite3", "p7_projections")
    assert "validation_key" in columns(target / "artifacts" / queue.name, "factor_studies")
    assert (target / "app.providers.json").read_bytes() == config
    assert (target / "app.data-connections.json").read_bytes() == data_config
    with closing(sqlite3.connect(result["db"])) as checked:
        assert checked.execute("SELECT note FROM notes").fetchone() == ("old research",)
    rolled_back = maintenance.restore_state(archive, tmp_path / "rollback workspace")
    assert "room_id" not in columns(rolled_back, "p7_projections")
    assert "validation_key" not in columns(rolled_back.parent / "artifacts" / queue.name, "factor_studies")
    if os.name != "nt":
        assert stat.S_IMODE(archive.stat().st_mode) == 0o600
        assert stat.S_IMODE(target.stat().st_mode) == 0o700


@pytest.mark.parametrize("defect", ["duplicate_json_key", "bool_version", "fraction_size", "bad_hash",
                                    "empty_sqlite", "foreign_key", "conflicting_paths", "wal_member", "device"])
def test_verify_and_restore_reject_inconsistent_v1_archives(tmp_path, defect):
    path = make_db(tmp_path / "small.sqlite")
    if defect == "foreign_key":
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE identities (id INTEGER PRIMARY KEY)")
            db.execute("CREATE TABLE items (owner INTEGER REFERENCES identities(id))")
            db.execute("INSERT INTO items VALUES (8)")
    members = {"app.sqlite3": b"" if defect == "empty_sqlite" else path.read_bytes()}
    if defect == "conflicting_paths":
        members.update({"artifacts/Some/file": b"file", "artifacts/some": b"not a directory"})
    if defect == "wal_member":
        members["artifacts/research-jobs.sqlite3-wal"] = b"journal"
    if defect == "device":
        members["artifacts/CON.txt"] = b"unusable file"

    def adjust(manifest, original):
        if defect == "duplicate_json_key":
            return original.replace(b'"format_version": 1', b'"format_version": 99, "format_version": 1')
        if defect == "bool_version":
            manifest["format_version"] = True
        if defect == "fraction_size":
            manifest["files"]["app.sqlite3"]["size"] = float(len(members["app.sqlite3"]))
        if defect == "bad_hash":
            manifest["files"]["app.sqlite3"]["sha256"] = "0" * 64
        return json.dumps(manifest).encode()

    archive = tmp_path / "invalid.zip"
    old_archive(archive, members, adjust)
    original = archive.read_bytes()
    with pytest.raises(ValueError):
        maintenance.verify_state(archive)
    target = tmp_path / "restore"
    with pytest.raises(ValueError):
        maintenance.restore_state(archive, target)
    assert archive.read_bytes() == original and not target.exists()


@pytest.mark.parametrize("status", ["AUTHORIZED", "DISPATCHED", "RETURNING"])
def test_terminal_job_cannot_mask_a_live_codex_handoff(tmp_path, status):
    db = make_db(tmp_path / "source" / "app.sqlite3")
    queue = make_db(db.parent / "artifacts" / "research-jobs.sqlite3")
    with closing(sqlite3.connect(queue)) as connection, connection:
        connection.executescript("CREATE TABLE jobs (status TEXT); INSERT INTO jobs VALUES ('completed');"
                                 "CREATE TABLE codex_handoffs (status TEXT)")
        connection.execute("INSERT INTO codex_handoffs VALUES (?)", (status,))
    archive, target = tmp_path / "backup.zip", tmp_path / "target"
    with pytest.raises(ValueError, match="Codex"):
        maintenance.upgrade_state(db, archive, target)
    assert not archive.exists() and not target.exists()
    old_archive(archive, {"app.sqlite3": db.read_bytes(), "artifacts/research-jobs.sqlite3": queue.read_bytes()})
    with pytest.raises(ValueError, match="Codex"):
        maintenance.verify_state(archive)


def test_uncheckpointed_commits_survive_while_all_source_bytes_remain_intact(tmp_path):
    live = make_db(tmp_path / "live" / "working.sqlite")
    stopped = tmp_path / "stopped workspace" / "private.sqlite"
    stopped.parent.mkdir()
    with closing(sqlite3.connect(live)) as connection, connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA wal_autocheckpoint=0")
        connection.execute("INSERT INTO notes VALUES ('committed in WAL')")
        connection.commit()
        # The on-disk state of a stopped process before its last checkpoint.
        for suffix in ("", "-wal"):
            Path(str(stopped) + suffix).write_bytes(Path(str(live) + suffix).read_bytes())
    before = workspace_bytes(stopped.parent)
    result = maintenance.upgrade_state(stopped, tmp_path / "rollback.zip", tmp_path / "new")
    rollback = maintenance.restore_state(result["backup"], tmp_path / "old")
    for path in (result["db"], rollback):
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("SELECT note FROM notes ORDER BY rowid").fetchall() == [
                ("old research",), ("committed in WAL",)]
    assert workspace_bytes(stopped.parent) == before


def test_commit_during_backup_aborts_before_publication_even_when_db_file_is_unchanged(tmp_path, monkeypatch):
    db = make_db(tmp_path / "source" / "app.sqlite3")
    archive = tmp_path / "backup.zip"
    extract_verified = maintenance._extract_verified
    with closing(sqlite3.connect(db)) as connection, connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA wal_autocheckpoint=0")
        connection.execute("INSERT INTO notes VALUES ('first')")
        connection.commit()
        before = db.read_bytes()

        def writer_commits(bundle, stage):
            summary = extract_verified(bundle, stage)
            connection.execute("INSERT INTO notes VALUES ('concurrent commit')")
            connection.commit()
            assert db.read_bytes() == before
            return summary

        monkeypatch.setattr(maintenance, "_extract_verified", writer_commits)
        with pytest.raises(ValueError, match="发生变化"):
            maintenance.backup_state(db, archive)
    assert not archive.exists()


def test_failed_migration_keeps_verified_backup_and_no_partial_target(tmp_path):
    db = make_db(tmp_path / "source" / "app.sqlite3")
    with closing(sqlite3.connect(db)) as source, source:
        source.execute("CREATE TABLE p7_principals (incompatible_column TEXT)")
    before = workspace_bytes(db.parent)
    archive, target = tmp_path / "rollback.zip", tmp_path / "upgraded"
    with pytest.raises(ValueError, match="已校验的备份"):
        maintenance.upgrade_state(db, archive, target)
    assert not target.exists() and workspace_bytes(db.parent) == before
    assert maintenance.verify_state(archive)["status"] == "verified"
    restored = maintenance.restore_state(archive, tmp_path / "recovered")
    assert columns(restored, "p7_principals") == {"incompatible_column"}


def test_restore_does_not_replace_empty_directory_created_during_verification(tmp_path, monkeypatch):
    db = make_db(tmp_path / "source" / "app.sqlite")
    archive = maintenance.backup_state(db, tmp_path / "snapshot.zip")
    target = tmp_path / "another process"
    publish = maintenance.publish_directory
    original_stats = []

    def concurrent_publish(staged, destination):
        destination.mkdir()
        original_stats.append(destination.stat())
        publish(staged, destination)

    monkeypatch.setattr(maintenance, "publish_directory", concurrent_publish)
    with pytest.raises(FileExistsError):
        maintenance.restore_state(archive, target)
    assert os.path.samestat(original_stats[0], target.stat()) and not list(target.iterdir())


def test_upgrade_rejects_occupied_or_source_output_before_creating_archive(tmp_path):
    db = make_db(tmp_path / "source" / "app.sqlite")
    archive, target = tmp_path / "backup.zip", tmp_path / "target"
    target.mkdir()
    with pytest.raises(FileExistsError):
        maintenance.upgrade_state(db, archive, target)
    assert not archive.exists() and not list(target.iterdir())
    for unsafe in (db.parent / "artifacts", db.with_suffix(".providers.json"), Path(str(db) + "-wal"), archive):
        with pytest.raises(ValueError):
            maintenance.upgrade_state(db, archive, unsafe)
        assert not archive.exists() and not unsafe.exists()


def test_failure_to_flush_staged_state_never_publishes_it(tmp_path, monkeypatch):
    from finahinking import _state_publication

    db = make_db(tmp_path / "old" / "app.db")
    archive, target = tmp_path / "rollback.zip", tmp_path / "upgraded"

    def failed_flush(path):
        raise OSError("simulated storage failure")

    monkeypatch.setattr(_state_publication, "sync_file", failed_flush)
    with pytest.raises(ValueError, match="迁移或发布"):
        maintenance.upgrade_state(db, archive, target)
    assert not target.exists()
    assert maintenance.verify_state(archive)["status"] == "verified"


def test_reserved_output_names_and_two_outputs_use_portable_equivalence(tmp_path):
    db = make_db(tmp_path / "source" / "café.sqlite3")
    archive = tmp_path / "rollback.zip"
    for name in ("CAFÉ.PROVIDERS.JSON", "Café.sqlite3-WAL", "ARTIFACTS"):
        with pytest.raises(ValueError, match="避开"):
            maintenance.backup_state(db, db.parent / name)
    with pytest.raises(ValueError, match="不同"):
        maintenance.upgrade_state(db, archive, tmp_path / "Rollback.ZIP")
    assert not archive.exists()


def test_published_name_reports_unconfirmed_directory_sync(tmp_path, monkeypatch):
    from finahinking import _state_publication

    db = make_db(tmp_path / "old" / "app.db")
    archive = tmp_path / "private.zip"

    def failed_directory_sync(path):
        raise OSError("simulated sync failure")

    monkeypatch.setattr(_state_publication, "sync_directory", failed_directory_sync)
    with pytest.raises(_state_publication.PublishedSyncError, match="输出已写到"):
        maintenance.backup_state(db, archive)
    assert maintenance.verify_state(archive)["status"] == "verified"
