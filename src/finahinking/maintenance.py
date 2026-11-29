"""Offline, private backup, verification and upgrade of a stopped workspace."""

from __future__ import annotations

import argparse
import hashlib
import json
import ntpath
import os
import sqlite3
import stat
import tempfile
import unicodedata
import zipfile
import zlib
from contextlib import closing, contextmanager
from pathlib import Path, PurePosixPath, PureWindowsPath

from ._state_publication import PublishedSyncError, publish_directory, sync_file, sync_published

MAX_FILES = 20_000
MAX_BYTES = 1_073_741_824
MAX_FILE_BYTES = 67_108_864
MAX_MANIFEST_BYTES = 8_000_000
_CONFIGS = (".providers.json", ".data-connections.json")
_SIDECARS = ("-wal", "-shm", "-journal")
_SOURCE_CHANGED = "备份期间应用状态发生变化。请关闭应用后重新备份。"


def _reserved_component(name):
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(name)
    return PureWindowsPath(name).is_reserved()


def _relative(name):
    parts = name.split("/")
    if (not name or any(c in name for c in '\\:<>"|?*') or any(ord(c) < 32 for c in name)
            or any(p in {"", ".", ".."} or p.endswith((" ", ".")) or _reserved_component(p) for p in parts)):
        raise ValueError("备份包含不安全的文件名。")
    root_files = {"app.sqlite3", "app.providers.json", "app.data-connections.json", "manifest.json"}
    if name not in root_files and (len(parts) < 2 or parts[0] != "artifacts" or name.endswith(_SIDECARS)):
        raise ValueError("备份包含清单范围外的文件。")
    return PurePosixPath(name)


def _regular(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("备份不接受符号链接、硬链接或特殊文件。")
    return (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size)


def _source_db(db_path):
    supplied = Path(db_path).expanduser()
    _regular(supplied.lstat())
    return supplied.resolve(strict=True)


def _new_path(value):
    path = Path(value).expanduser().absolute()
    if path.exists() or path.is_symlink():
        raise FileExistsError("输出位置已经存在，请选择新的位置。")
    return path.parent.resolve(strict=True) / path.name


def _portable_path(path):
    # An absent macOS target can still alias a reserved filename after creation.
    return PurePosixPath(unicodedata.normalize("NFC", path.as_posix()).casefold())


def _workspace_output(db, value):
    target = _new_path(value)
    reserved = {db, *(db.with_suffix(s) for s in _CONFIGS), *(Path(str(db) + s) for s in _SIDECARS)}
    key = _portable_path(target)
    if key.is_relative_to(_portable_path(db.parent / "artifacts")) or any(key == _portable_path(p) for p in reserved):
        raise ValueError("请选择 artifacts 目录之外的位置，并避开应用数据库和配置文件名。")
    return target


def _files(db):
    files = {"app.sqlite3": db}
    for suffix in _CONFIGS:
        path = db.with_suffix(suffix)
        if path.exists() or path.is_symlink():
            files["app" + suffix] = path
    root = db.parent / "artifacts"
    if root.is_symlink():
        raise ValueError("备份不接受链接目录。")
    pending = [root] if root.exists() else []
    while pending:
        for path in sorted(pending.pop().iterdir()):
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                pending.append(path)
            elif not stat.S_ISREG(mode):
                raise ValueError("备份不接受链接文件或特殊文件。")
            elif not path.name.endswith(_SIDECARS):
                name = "artifacts/" + path.relative_to(root).as_posix()
                _relative(name)
                files[name] = path
                if len(files) > MAX_FILES:
                    raise ValueError("备份文件数量超过上限，请先归档不需要的研究。")
    return files


def _is_database(name):
    return name == "app.sqlite3" or name.endswith(".sqlite3")


def _source_stamps(files):
    stamps = {path: _regular(path.lstat()) for path in files.values()}
    _archive_limits([stamp[-1] for stamp in stamps.values()])
    for name, path in files.items():
        if _is_database(name):
            for suffix in _SIDECARS:
                sidecar = Path(str(path) + suffix)
                if sidecar.exists() or sidecar.is_symlink():
                    stamps[sidecar] = _regular(sidecar.lstat())
    return stamps


def _archive_limits(sizes):
    if (len(sizes) > MAX_FILES + 1 or sum(sizes) > MAX_BYTES
            or any(size < 0 or size > MAX_FILE_BYTES for size in sizes)):
        raise ValueError("备份数量或体积超过上限，清单也计入总大小。")


def _idle(path):
    # Every inspected database is a standalone private copy. Immutable mode
    # avoids creating WAL/SHM files next to the verified/restored database.
    with path.open("rb") as stream:
        if stream.read(16) != b"SQLite format 3\x00":
            raise ValueError("数据库文件头无效。")
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            if (db.execute("PRAGMA integrity_check(1)").fetchone() != ("ok",)
                    or db.execute("PRAGMA foreign_key_check").fetchone() is not None):
                raise ValueError("数据库完整性检查失败。")
            tables = {r[0] for r in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('jobs','codex_handoffs')"
            )}
            if "jobs" in tables and db.execute(
                "SELECT 1 FROM jobs WHERE status IS NULL OR status NOT IN "
                "('completed','failed','cancelled') LIMIT 1"
            ).fetchone():
                raise ValueError("仍有未结束的任务。请取消或等待完成，关闭应用后再备份。")
            if "codex_handoffs" in tables and db.execute(
                "SELECT 1 FROM codex_handoffs WHERE status IN ('AUTHORIZED','DISPATCHED','RETURNING') LIMIT 1"
            ).fetchone():
                raise ValueError("仍有已授权或正在回传的 Codex 任务。请结束交接并关闭应用后再备份。")
    except sqlite3.Error as exc:
        raise ValueError("数据库不可读取或已损坏。") from exc


@contextmanager
def _source_reader(path, stamps):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if _regular(os.fstat(stream.fileno())) != stamps[path]:
            raise ValueError(_SOURCE_CHANGED)
        yield stream


def _transfer(source, destination, limit):
    size = 0
    digest = hashlib.sha256()
    while block := source.read(1024 * 1024):
        size += len(block)
        if size > limit:
            raise ValueError("备份文件内容超出声明的大小。")
        destination.write(block)
        digest.update(block)
    return {"size": size, "sha256": digest.hexdigest()}


@contextmanager
def _snapshot_reader(name, path, stamps, work):
    sidecars = [s for s in ("-wal", "-journal") if Path(str(path) + s) in stamps]
    if not _is_database(name) or not sidecars:
        with _source_reader(path, stamps) as stream:
            yield stream
        return
    # SQLite may create sidecars even for a read-only WAL connection. Copy
    # the database and its recovery files before asking SQLite for a snapshot.
    with tempfile.TemporaryDirectory(dir=work) as directory:
        copied = Path(directory) / "db"
        for suffix in ("", *sidecars):
            original = Path(str(path) + suffix)
            with _source_reader(original, stamps) as stream, Path(str(copied) + suffix).open("xb") as dest:
                _transfer(stream, dest, stamps[original][-1])
        snapshot = Path(directory) / "snapshot"
        try:
            with closing(sqlite3.connect(copied)) as source, closing(sqlite3.connect(snapshot)) as dest:
                source.backup(dest)
        except sqlite3.Error as exc:
            raise ValueError("数据库快照失败，请检查数据库及其日志。") from exc
        with snapshot.open("rb") as stream:
            yield stream


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("备份清单包含重复字段。")
        result[key] = value
    return result


def _manifest(bundle):
    entries = bundle.infolist()
    _archive_limits([item.file_size for item in entries])
    names = set()
    directories = set()
    for item in entries:
        path = _relative(item.orig_filename)
        if (item.is_dir() or item.flag_bits & 1
                or stat.S_IFMT(item.external_attr >> 16) not in {0, stat.S_IFREG}):
            raise ValueError("备份包含加密、链接或特殊文件。")
        key = unicodedata.normalize("NFC", path.as_posix()).casefold()
        parents = {p.as_posix() for p in PurePosixPath(key).parents}
        if key in names or key in directories or parents & names:
            raise ValueError("备份文件名重复或文件与目录冲突。")
        names.add(key)
        directories.update(parents)
    if "manifest.json" not in names or bundle.getinfo("manifest.json").file_size > MAX_MANIFEST_BYTES:
        raise ValueError("备份缺少有效清单。")
    try:
        manifest = json.loads(bundle.read("manifest.json"), object_pairs_hook=_unique_keys)
        files = manifest["files"]
        valid = (type(manifest["format_version"]) is int and manifest["format_version"] == 1
                 and manifest["private"] is True and isinstance(files, dict) and "app.sqlite3" in files
                 and set(files) == {i.filename for i in entries} - {"manifest.json"})
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise ValueError("备份清单格式无效。") from exc
    if not valid:
        raise ValueError("备份版本或文件清单无效。")
    for name, declaration in files.items():
        if (not isinstance(declaration, dict) or type(declaration.get("size")) is not int
                or declaration["size"] != bundle.getinfo(name).file_size
                or not isinstance(declaration.get("sha256"), str) or len(declaration["sha256"]) != 64):
            raise ValueError("备份文件大小或指纹声明无效。")
    return files


def _extract_verified(archive, restored):
    restored.mkdir(mode=0o700)
    try:
        with zipfile.ZipFile(archive) as bundle:
            files = _manifest(bundle)
            for name, declaration in files.items():
                path = restored.joinpath(*_relative(name).parts)
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with bundle.open(name) as source, path.open("xb") as dest:
                    os.chmod(path, 0o600)
                    actual = _transfer(source, dest, declaration["size"])
                if actual["size"] != declaration["size"] or actual["sha256"] != declaration["sha256"]:
                    raise ValueError("备份文件内容与指纹不一致。")
                if _is_database(name):
                    _idle(path)
    except (zipfile.BadZipFile, EOFError, zlib.error, NotImplementedError) as exc:
        raise ValueError("ZIP 文件损坏或使用了不支持的压缩格式。") from exc
    return {"format_version": 1, "file_count": len(files),
            "total_bytes": sum(item["size"] for item in files.values())}


def _backup(db, archive, restored):
    values = _files(db)
    before = _source_stamps(values)
    with tempfile.TemporaryDirectory(prefix=".finathink-backup-", dir=archive.parent) as directory:
        work = Path(directory)
        bundle_path = work / "state.zip"
        files = {}
        with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            for name, path in values.items():
                with _snapshot_reader(name, path, before, work) as source, bundle.open(name, "w") as dest:
                    files[name] = _transfer(source, dest, MAX_FILE_BYTES)
            manifest = {"format_version": 1, "private": True,
                        "credentials": "Keychain/environment values not read", "files": files}
            encoded = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")
            _archive_limits([item["size"] for item in files.values()] + [len(encoded)])
            if len(encoded) > MAX_MANIFEST_BYTES:
                raise ValueError("备份清单超过上限。")
            bundle.writestr("manifest.json", encoded)
        summary = _extract_verified(bundle_path, restored)
        if before != _source_stamps(_files(db)):
            raise ValueError(_SOURCE_CHANGED)
        os.chmod(bundle_path, 0o600)
        sync_file(bundle_path)
        os.link(bundle_path, archive)
        sync_published(archive)
    return summary


def backup_state(db_path, output):
    """Publish a verified format-v1 archive without opening the source databases."""
    db = _source_db(db_path)
    archive = _workspace_output(db, output)
    with tempfile.TemporaryDirectory(prefix=".finathink-verify-", dir=archive.parent) as directory:
        _backup(db, archive, Path(directory) / "state")
    return archive


def verify_state(archive_path):
    """Verify the archive without modifying it or publishing a workspace."""
    archive = Path(archive_path).expanduser().resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix=".finathink-verify-") as directory:
        summary = _extract_verified(archive, Path(directory) / "state")
    return {"status": "verified", "archive": str(archive), **summary}


def restore_state(archive_path, destination):
    """Verify and publish the complete original workspace to a new directory."""
    target = _new_path(destination)
    with tempfile.TemporaryDirectory(prefix=".finathink-restore-", dir=target.parent) as directory:
        staged = Path(directory) / "state"
        _extract_verified(Path(archive_path).expanduser(), staged)
        publish_directory(staged, target)
    return target / "app.sqlite3"


def _migrate_workspace(staged):
    from .local_app import LocalAppConfig, LocalApplication

    db = staged / "app.sqlite3"
    # Application startup owns the additive main, run-index and queue schemas.
    # Compose the research service without starting its worker or issuing calls.
    config = LocalAppConfig(db_path=str(db), offline=True)
    with (
        closing(sqlite3.connect(db)) as connection,
        closing(LocalApplication(config, connection=connection)) as app,
    ):
        queue = app.research_service.queue.path
    for path in (db, staged / "artifacts" / "research-index.sqlite3", queue):
        _idle(path)


def upgrade_state(db_path, backup, destination):
    """Keep a verified rollback ZIP, then migrate and publish an offline copy."""
    db = _source_db(db_path)
    archive = _workspace_output(db, backup)
    target = _workspace_output(db, destination)
    if _portable_path(target) == _portable_path(archive):
        raise ValueError("备份文件和升级目录必须使用不同的位置。")
    with tempfile.TemporaryDirectory(prefix=".finathink-upgrade-", dir=target.parent) as directory:
        staged = Path(directory) / "state"
        summary = _backup(db, archive, staged)
        try:
            _migrate_workspace(staged)
            publish_directory(staged, target)
        except PublishedSyncError:
            raise
        except (ValueError, OSError, sqlite3.Error) as exc:
            raise ValueError("升级副本未能迁移或发布。可用已校验的备份恢复到另一个新目录。") from exc
    return {"status": "upgraded", "backup": str(archive), "db": str(target / "app.sqlite3"), **summary}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Finathink 私密状态维护。请先结束任务并关闭应用。")
    commands = parser.add_subparsers(dest="command", required=True)
    backup = commands.add_parser("backup", help="备份指定应用状态（最多 1 GiB）")
    backup.add_argument("--db", required=True, type=Path)
    backup.add_argument("--output", required=True, type=Path)
    restore = commands.add_parser("restore", help="校验后恢复到一个新目录")
    restore.add_argument("--archive", required=True, type=Path)
    restore.add_argument("--to", required=True, type=Path)
    verify = commands.add_parser("verify", help="离线校验备份清单、文件指纹及数据库")
    verify.add_argument("--archive", required=True, type=Path)
    upgrade = commands.add_parser("upgrade", help="先保存可回退的备份，再迁移到新目录")
    upgrade.add_argument("--db", required=True, type=Path)
    upgrade.add_argument("--backup", required=True, type=Path)
    upgrade.add_argument("--to", required=True, type=Path)
    for command in (verify, upgrade):
        command.add_argument("--json", action="store_true", help="输出 JSON 格式的结果")
    args = parser.parse_args(argv)
    try:
        if args.command == "backup":
            print(f"私密备份已保存：{backup_state(args.db, args.output)}")
        elif args.command == "restore":
            print(f"已恢复，可用 --db 指定此数据库启动：{restore_state(args.archive, args.to)}")
        elif args.command == "verify":
            result = verify_state(args.archive)
            print(json.dumps(result, ensure_ascii=False) if args.json else
                  f"备份校验通过，共 {result['file_count']} 个文件：{result['archive']}")
        else:
            result = upgrade_state(args.db, args.backup, args.to)
            print(json.dumps(result, ensure_ascii=False) if args.json else
                  f"升级完成，可用 --db 指定此数据库启动：{result['db']}\n回退备份：{result['backup']}")
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.exit(1, f"维护未完成：{exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
