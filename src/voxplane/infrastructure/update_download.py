"""Keep cleanup tied to a file we created, including after the write handle closes."""
from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
import stat
from threading import Thread
from typing import BinaryIO


logger = logging.getLogger(__name__)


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
        # Only called after closing the file and detaching it from the controller.
        # A package can be up to 2 GiB. Don't re-read a large one on the UI thread.
        if self._size <= 1024 * 1024:
            self._remove_if_unchanged()
            return
        try:
            Thread(target=self._remove_if_unchanged, name="update-cleanup").start()
        except (RuntimeError, OSError, MemoryError):
            logger.warning("Could not schedule update cleanup", exc_info=True)

    def _remove_if_unchanged(self) -> None:
        try:
            if not self._matches(self.path.lstat()):
                return
            with self.path.open("rb") as stream:
                before = os.fstat(stream.fileno())
                if not self._matches(before) or hashlib.file_digest(stream, "sha256").digest() != self._hash.digest():
                    return
            after = self.path.lstat()
            if (self._matches(after) and before.st_mtime_ns == after.st_mtime_ns
                    and before.st_ctime_ns == after.st_ctime_ns):
                self.path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            logger.warning("Could not remove incomplete update", exc_info=True)
