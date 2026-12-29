"""Keep cleanup tied to a file we created, including after the write handle closes."""
from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
import stat
from threading import Thread
from time import sleep
from typing import BinaryIO


logger = logging.getLogger(__name__)


_SMALL = 1024 * 1024
_RETRY_DELAYS = (0.05, 0.15, 0.35, 0.7)
_SHARING_VIOLATIONS = (32, 33)  # ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION


def _open_windows_download(path: str, flags: int) -> int:
    """Pin one file for verification and removal. Never delete on open."""
    from _winapi import CloseHandle, CreateFile, NULL, OPEN_EXISTING
    from msvcrt import open_osfhandle

    # A live reader must close first. Do not follow a replacement symlink.
    generic_read, delete, open_reparse_point = 0x80000000, 0x10000, 0x00200000
    handle = CreateFile(path, generic_read | delete, 0, NULL, OPEN_EXISTING, open_reparse_point, NULL)
    try:
        return open_osfhandle(handle, flags | os.O_BINARY | os.O_NOINHERIT)
    except BaseException:
        CloseHandle(handle)
        raise


def _delete_windows_download(stream: BinaryIO) -> None:
    """Delete the verified file on close, without looking up its path again."""
    import ctypes
    from ctypes import wintypes
    from msvcrt import get_osfhandle

    set_info = ctypes.WinDLL("kernel32", use_last_error=True).SetFileInformationByHandle
    set_info.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    set_info.restype = wintypes.BOOL
    disposition = ctypes.c_ubyte(1)  # FILE_DISPOSITION_INFO.DeleteFile
    file_disposition_info = 4
    if not set_info(get_osfhandle(stream.fileno()), file_disposition_info,
                    ctypes.byref(disposition), ctypes.sizeof(disposition)):
        raise ctypes.WinError(ctypes.get_last_error())


class UpdateDownload:
    """One exclusively created package. Only its writer may record bytes."""

    def __init__(self, output: BinaryIO):
        self.path = Path(output.name)
        self._created = os.fstat(output.fileno())
        self._size = 0
        self._hash = hashlib.sha256()

    def record(self, chunk: bytes) -> None:
        self._size += len(chunk)
        self._hash.update(chunk)

    def _matches(self, info: os.stat_result) -> bool:
        return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size == self._size
                and bool(info.st_ino) and os.path.samestat(self._created, info))

    def complete(self, size: int, digest: str) -> bool:
        return (self._size == size and self._hash.hexdigest() == digest
                and self._matches(self.path.lstat()))

    def discard(self) -> None:
        # A package can be up to 2 GiB. Never wait for another reader on the UI thread.
        if self._size <= _SMALL and self._try_discard():
            return
        try:
            Thread(target=self._discard_in_background, name="update-cleanup").start()
        except (RuntimeError, OSError, MemoryError):
            logger.warning("Could not schedule update cleanup", exc_info=True)

    def _discard_in_background(self) -> None:
        if self._size > _SMALL and self._try_discard():
            return
        for delay in _RETRY_DELAYS:
            sleep(delay)
            if self._try_discard():
                return
        logger.warning("Incomplete update is still in use")

    def _try_discard(self) -> bool:
        """Return False only for a transient lock. Revalidate ownership on each try."""
        try:
            self._remove_if_unchanged()
        except FileNotFoundError:
            pass
        except OSError as error:
            if getattr(error, "winerror", None) in _SHARING_VIOLATIONS:
                return False
            logger.warning("Could not remove incomplete update", exc_info=True)
        return True

    def _remove_if_unchanged(self) -> None:
        entry = self.path.lstat()
        # On Windows a path query can lack a file ID. Compare both ID and
        # contents using the exclusive handle before marking that file for deletion.
        windows = os.name == "nt"
        if not stat.S_ISREG(entry.st_mode) or (not windows and not self._matches(entry)):
            return
        opener = _open_windows_download if windows else None
        with open(self.path, "rb", opener=opener) as stream:
            before = os.fstat(stream.fileno())
            if not self._matches(before) or hashlib.file_digest(stream, "sha256").digest() != self._hash.digest():
                return
            after = os.fstat(stream.fileno()) if windows else self.path.lstat()
            if not (self._matches(after) and before.st_mtime_ns == after.st_mtime_ns
                    and before.st_ctime_ns == after.st_ctime_ns):
                return
            if windows:
                _delete_windows_download(stream)
            else:
                self.path.unlink()
