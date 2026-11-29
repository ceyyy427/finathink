"""Publish an already verified directory in one no-overwrite filesystem operation."""

import ctypes
import errno
import os
import sys
from pathlib import Path


def sync_file(path):
    with path.open("rb+") as handle:
        os.fsync(handle.fileno())


def sync_directory(path):
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


class PublishedSyncError(OSError):
    """The complete name is visible, but the directory sync did not complete."""


def sync_published(path):
    try:
        sync_directory(path.parent)
    except OSError as exc:
        raise PublishedSyncError(f"输出已写到 {path}，目录同步失败，持久性待确认。请先检查该位置并保留原工作区。") from exc


def _raise_walk_error(error):
    raise error


def publish_directory(staged, target):
    # Persist child contents and directory entries before making the verified tree visible.
    for root, _, files in os.walk(staged, topdown=False, onerror=_raise_walk_error):
        directory = Path(root)
        for name in files:
            sync_file(directory / name)
        sync_directory(directory)

    if os.name == "nt":
        # Windows rename already fails when the destination exists.
        os.rename(staged, target)
        return

    # POSIX rename alone can silently replace an existing empty directory.
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        rename = libc.renamex_np
        rename.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
        args = (os.fsencode(staged), os.fsencode(target), 0x00000004)  # RENAME_EXCL
    elif sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        rename = libc.renameat2
        rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
        at_fdcwd = -100
        args = (at_fdcwd, os.fsencode(staged), at_fdcwd, os.fsencode(target), 1)  # RENAME_NOREPLACE
    else:
        raise OSError(errno.ENOTSUP, "当前系统不支持将完整目录安全发布到新位置。")
    rename.restype = ctypes.c_int
    if rename(*args) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), os.fspath(target))
    sync_published(target)
